"""Clerk session cookie verification and profile lookup."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import logging
import os
import threading
import time
from typing import Any

import httpx
import jwt
from jwt import PyJWKClient

logger = logging.getLogger(__name__)

_CLERK_API_BASE = "https://api.clerk.com/v1"
_PROFILE_CACHE_TTL_SECONDS = 300.0
_JWKS_CACHE_LIFESPAN_SECONDS = 3600


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified user identity resolved from a Clerk session."""

    user_id: str
    email: str | None = None
    display_name: str = ""
    avatar_url: str | None = None
    is_anonymous_dev_fallback: bool = False


def is_clerk_auth_configured() -> bool:
    """Return True when Clerk credentials are configured in the environment."""

    if os.environ.get("ADCRAFT_OBAC_ENFORCE", "").strip().lower() in {"1", "true", "yes"}:
        return True
    if os.environ.get("ADCRAFT_OBAC_DISABLE", "").strip().lower() in {"1", "true", "yes"}:
        return False
    return bool(
        os.environ.get("CLERK_PUBLISHABLE_KEY", "").strip()
        or os.environ.get("CLERK_SECRET_KEY", "").strip()
    )


def clerk_frontend_api_from_publishable_key(publishable_key: str) -> str | None:
    """Decode Clerk's publishable key into its Frontend API hostname."""

    raw = publishable_key.strip()
    if not raw:
        return None
    parts = raw.split("_", 2)
    if len(parts) != 3 or parts[0] != "pk":
        return None
    encoded = parts[2]
    padding = "=" * (-len(encoded) % 4)
    try:
        decoded = base64.b64decode(encoded + padding).decode("utf-8")
    except Exception:
        return None
    host = decoded.rstrip("$").strip()
    return host or None


class ClerkSessionVerifier:
    """Verifies Clerk `__session` JWT cookies using Clerk's JWKS endpoint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jwk_clients: dict[str, PyJWKClient] = {}
        self._profile_cache: dict[str, tuple[float, AuthenticatedUser]] = {}

    def _get_jwk_client(self, jwks_url: str) -> PyJWKClient:
        with self._lock:
            client = self._jwk_clients.get(jwks_url)
            if client is None:
                client = PyJWKClient(
                    jwks_url,
                    cache_keys=True,
                    lifespan=_JWKS_CACHE_LIFESPAN_SECONDS,
                    timeout=5,
                )
                self._jwk_clients[jwks_url] = client
            return client

    def _resolve_jwks_url(self, token: str) -> tuple[str | None, str | None]:
        """Resolve (jwks_url, expected_issuer) from env or token issuer."""

        pub_key = os.environ.get("CLERK_PUBLISHABLE_KEY", "").strip()
        fapi_host = clerk_frontend_api_from_publishable_key(pub_key) if pub_key else None
        if fapi_host:
            issuer = f"https://{fapi_host}"
            return f"{issuer}/.well-known/jwks.json", issuer

        # Fallback: inspect unverified issuer when CLERK_PUBLISHABLE_KEY is not set
        # (e.g. custom domain with only CLERK_SECRET_KEY configured).
        try:
            unverified = jwt.decode(token, options={"verify_signature": False})
            iss = str(unverified.get("iss") or "").rstrip("/")
            if iss.startswith("https://"):
                return f"{iss}/.well-known/jwks.json", iss
        except Exception:
            pass
        return None, None

    def _fetch_clerk_profile(self, user_id: str) -> AuthenticatedUser | None:
        now = time.monotonic()
        with self._lock:
            cached = self._profile_cache.get(user_id)
            if cached and cached[0] > now:
                return cached[1]

        secret_key = os.environ.get("CLERK_SECRET_KEY", "").strip()
        if not secret_key:
            return None

        try:
            response = httpx.get(
                f"{_CLERK_API_BASE}/users/{user_id}",
                headers={"Authorization": f"Bearer {secret_key}"},
                timeout=4.0,
            )
            if response.status_code != 200:
                return None
            payload = response.json()
            email: str | None = None
            primary_id = payload.get("primary_email_address_id")
            for item in payload.get("email_addresses") or []:
                if not isinstance(item, dict):
                    continue
                addr = str(item.get("email_address") or "").strip().lower()
                if not addr:
                    continue
                if primary_id and item.get("id") == primary_id:
                    email = addr
                    break
                if email is None:
                    email = addr
            first = str(payload.get("first_name") or "").strip()
            last = str(payload.get("last_name") or "").strip()
            username = str(payload.get("username") or "").strip()
            display_name = " ".join(part for part in (first, last) if part) or username or (email or user_id)
            avatar_url = str(payload.get("image_url") or "").strip() or None
            user = AuthenticatedUser(
                user_id=user_id,
                email=email,
                display_name=display_name,
                avatar_url=avatar_url,
            )
            with self._lock:
                self._profile_cache[user_id] = (now + _PROFILE_CACHE_TTL_SECONDS, user)
            return user
        except Exception as exc:
            logger.debug("Clerk user profile lookup failed for %s: %s", user_id, exc)
            return None

    def verify_session_token(self, token: str) -> AuthenticatedUser | None:
        """Verify a Clerk session JWT and return AuthenticatedUser, or None if invalid."""

        raw_token = token.strip()
        if not raw_token:
            return None

        jwt_key = os.environ.get("CLERK_JWT_KEY", "").strip()
        claims: dict[str, Any] | None = None
        try:
            if jwt_key:
                claims = jwt.decode(
                    raw_token,
                    jwt_key,
                    algorithms=["RS256"],
                    options={"verify_aud": False},
                    leeway=15,
                )
            else:
                jwks_url, expected_issuer = self._resolve_jwks_url(raw_token)
                if not jwks_url:
                    return None
                signing_key = self._get_jwk_client(jwks_url).get_signing_key_from_jwt(raw_token)
                decode_kwargs: dict[str, Any] = {
                    "algorithms": ["RS256"],
                    "options": {"verify_aud": False},
                    "leeway": 15,
                }
                if expected_issuer:
                    decode_kwargs["issuer"] = expected_issuer
                claims = jwt.decode(raw_token, signing_key.key, **decode_kwargs)
        except Exception as exc:
            logger.debug("Clerk JWT verification failed: %s", exc)
            return None

        if not isinstance(claims, dict):
            return None
        user_id = str(claims.get("sub") or "").strip()
        if not user_id:
            return None

        claim_email = str(claims.get("email") or "").strip().lower() or None
        claim_name = str(claims.get("name") or claims.get("full_name") or "").strip()
        if claim_email:
            return AuthenticatedUser(
                user_id=user_id,
                email=claim_email,
                display_name=claim_name or claim_email,
                avatar_url=str(claims.get("image_url") or "").strip() or None,
            )

        profile = self._fetch_clerk_profile(user_id)
        if profile is not None:
            return profile

        return AuthenticatedUser(
            user_id=user_id,
            email=None,
            display_name=claim_name or user_id,
        )


_default_verifier = ClerkSessionVerifier()


def get_clerk_verifier() -> ClerkSessionVerifier:
    """Return the process-wide ClerkSessionVerifier."""

    return _default_verifier
