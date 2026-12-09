"""Product asset ingestion: SKU URL scraping and remote front-image download."""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
import ipaddress
import json
from pathlib import PurePosixPath
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field


MAX_SKU_HTML_BYTES = 2 * 1024 * 1024
MAX_PRODUCT_IMAGE_BYTES = 15 * 1024 * 1024
SKU_FETCH_TIMEOUT_SECONDS = 15.0
MAX_CANDIDATE_IMAGES = 8

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_ALLOWED_IMAGE_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/gif",
}


class ProductAssetIngestionError(RuntimeError):
    """Safe, structured error for SKU scraping or remote image downloads."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(message)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProductSkuScrapeRequestV2(_StrictModel):
    url: str = Field(min_length=1, max_length=2048)


class ProductSkuScrapeResponseV2(_StrictModel):
    source_url: str
    display_name: str = ""
    brand: str = ""
    description: str = ""
    front_image_url: str | None = None
    candidate_image_urls: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class ProductAssetFromSkuRequestV2(_StrictModel):
    sku_url: str = Field(min_length=1, max_length=2048)
    brand: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    front_image_url: str = Field(min_length=1, max_length=2048)
    display_name: str | None = Field(default=None, max_length=200)
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class DownloadedProductImage:
    content: bytes
    mime_type: str
    filename: str
    resolved_url: str


def validate_public_http_url(raw_url: str) -> str:
    """Ensure a URL is http(s) and resolves only to public IP addresses."""

    cleaned = raw_url.strip()
    if not cleaned:
        raise ProductAssetIngestionError("sku_url_invalid", "Please provide a valid SKU URL.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ProductAssetIngestionError(
            "sku_url_invalid",
            "SKU URL must start with http:// or https:// and include a valid domain.",
        )
    hostname = parsed.hostname.strip().lower()
    if hostname in {"localhost"} or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise ProductAssetIngestionError(
            "sku_url_blocked",
            "Private or local network URLs are not allowed.",
        )
    _assert_hostname_public(hostname)
    return cleaned


def _assert_hostname_public(hostname: str) -> None:
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if not ip_obj.is_global:
            raise ProductAssetIngestionError(
                "sku_url_blocked",
                "Private or non-public IP addresses are not allowed.",
            )
        return
    try:
        addr_infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError as error:
        raise ProductAssetIngestionError(
            "sku_url_unreachable",
            f"Could not resolve host '{hostname}'.",
            status_code=502,
        ) from error
    if not addr_infos:
        raise ProductAssetIngestionError(
            "sku_url_unreachable",
            f"Could not resolve host '{hostname}'.",
            status_code=502,
        )
    for info in addr_infos:
        addr = info[4][0]
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if not resolved_ip.is_global:
            raise ProductAssetIngestionError(
                "sku_url_blocked",
                "Target URL resolves to a private or non-public network address.",
            )


class _ProductHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.json_ld_blocks: list[str] = []
        self.img_urls: list[str] = []
        self.title_parts: list[str] = []
        self._in_title = False
        self._in_json_ld = False
        self._json_ld_buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        if lower == "title":
            self._in_title = True
        elif lower == "script":
            script_type = attr_map.get("type", "").lower()
            if "ld+json" in script_type:
                self._in_json_ld = True
                self._json_ld_buffer = []
        elif lower == "meta":
            key = (
                attr_map.get("property")
                or attr_map.get("name")
                or attr_map.get("itemprop")
                or ""
            ).lower()
            content = attr_map.get("content", "")
            if key and content:
                self.meta.setdefault(key, []).append(content)
        elif lower == "img":
            for candidate_attr in ("src", "data-src", "data-original", "data-lazy-src"):
                val = attr_map.get(candidate_attr, "")
                if val and not val.startswith("data:"):
                    self.img_urls.append(val)
                    break

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = False
        elif lower == "script" and self._in_json_ld:
            self._in_json_ld = False
            raw = "".join(self._json_ld_buffer).strip()
            if raw:
                self.json_ld_blocks.append(raw)
            self._json_ld_buffer = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._in_json_ld:
            self._json_ld_buffer.append(data)


def parse_product_sku_html(html: str, *, base_url: str) -> ProductSkuScrapeResponseV2:
    """Extract brand, display name, description, and front image candidates from SKU HTML."""

    parser = _ProductHtmlParser()
    parser.feed(html)
    parser.close()

    ld_product = _extract_json_ld_product(parser.json_ld_blocks)

    title = _first_non_empty(
        _clean_text(ld_product.get("name")),
        _first_meta(parser.meta, "og:title", "twitter:title", "title"),
        _clean_text("".join(parser.title_parts)),
    )
    brand = _first_non_empty(
        _clean_text(ld_product.get("brand")),
        _first_meta(parser.meta, "product:brand", "og:brand", "brand", "og:site_name"),
        _infer_brand_from_title(title),
    )
    description = _first_non_empty(
        _clean_text(ld_product.get("description")),
        _first_meta(parser.meta, "og:description", "twitter:description", "description"),
    )

    raw_images: list[str] = []
    ld_images = ld_product.get("images")
    if isinstance(ld_images, list):
        raw_images.extend(str(item) for item in ld_images if isinstance(item, str))
    for meta_key in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        raw_images.extend(parser.meta.get(meta_key, ()))
    raw_images.extend(parser.img_urls)

    candidates: list[str] = []
    seen: set[str] = set()
    for raw_img in raw_images:
        resolved = _normalize_image_url(raw_img, base_url=base_url)
        if not resolved or resolved in seen:
            continue
        if _is_unlikely_product_image(resolved):
            continue
        seen.add(resolved)
        candidates.append(resolved)
        if len(candidates) >= MAX_CANDIDATE_IMAGES:
            break

    warnings: list[str] = []
    if not brand:
        warnings.append("未能自动识别品牌，请手动补充。")
    if not description:
        warnings.append("未能自动提取产品简介，请手动补充。")
    if not candidates:
        warnings.append("未从页面抓取到可用的产品正面图，可切换为本地上传。")

    return ProductSkuScrapeResponseV2(
        source_url=base_url,
        display_name=title,
        brand=brand,
        description=description,
        front_image_url=candidates[0] if candidates else None,
        candidate_image_urls=tuple(candidates),
        warnings=tuple(warnings),
    )


def scrape_product_from_sku_url(url: str) -> ProductSkuScrapeResponseV2:
    """Fetch a public SKU URL and parse structured product metadata."""

    target_url = validate_public_http_url(url)
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=SKU_FETCH_TIMEOUT_SECONDS,
            headers=headers,
        ) as client:
            with client.stream("GET", target_url) as response:
                final_url = str(response.url)
                validate_public_http_url(final_url)
                if response.status_code >= 400:
                    raise ProductAssetIngestionError(
                        "sku_fetch_failed",
                        f"SKU page returned HTTP {response.status_code}.",
                        status_code=502,
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_SKU_HTML_BYTES:
                        chunks.append(chunk[: MAX_SKU_HTML_BYTES - (total - len(chunk))])
                        break
                    chunks.append(chunk)
                raw_bytes = b"".join(chunks)
                encoding = response.encoding or "utf-8"
                html = raw_bytes.decode(encoding, errors="replace")
    except ProductAssetIngestionError:
        raise
    except httpx.TimeoutException as error:
        raise ProductAssetIngestionError(
            "sku_fetch_timeout",
            "Timed out while fetching the SKU page.",
            status_code=504,
        ) from error
    except httpx.HTTPError as error:
        raise ProductAssetIngestionError(
            "sku_fetch_failed",
            f"Unable to fetch SKU page: {error}",
            status_code=502,
        ) from error

    return parse_product_sku_html(html, base_url=final_url)


def download_remote_product_image(image_url: str) -> DownloadedProductImage:
    """Download and validate a remote product front image from a public URL."""

    target_url = validate_public_http_url(image_url)
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=SKU_FETCH_TIMEOUT_SECONDS,
            headers=headers,
        ) as client:
            with client.stream("GET", target_url) as response:
                final_url = str(response.url)
                validate_public_http_url(final_url)
                if response.status_code >= 400:
                    raise ProductAssetIngestionError(
                        "product_image_download_failed",
                        f"Product image URL returned HTTP {response.status_code}.",
                        status_code=502,
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_PRODUCT_IMAGE_BYTES:
                        raise ProductAssetIngestionError(
                            "product_image_too_large",
                            "Remote product image exceeds the 15 MB size limit.",
                            status_code=422,
                        )
                    chunks.append(chunk)
                content = b"".join(chunks)
                header_ct = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    except ProductAssetIngestionError:
        raise
    except httpx.TimeoutException as error:
        raise ProductAssetIngestionError(
            "product_image_download_timeout",
            "Timed out while downloading the product front image.",
            status_code=504,
        ) from error
    except httpx.HTTPError as error:
        raise ProductAssetIngestionError(
            "product_image_download_failed",
            f"Unable to download product front image: {error}",
            status_code=502,
        ) from error

    if not content:
        raise ProductAssetIngestionError(
            "product_image_empty",
            "Downloaded product front image was empty.",
            status_code=422,
        )

    mime_type = _resolve_image_mime_type(header_ct, content)
    if mime_type is None:
        raise ProductAssetIngestionError(
            "product_image_invalid_type",
            "Remote URL did not return a supported image (PNG, JPEG, WebP, or GIF).",
            status_code=422,
        )

    filename = PurePosixPath(urlparse(final_url).path).name or "product-front.jpg"
    if "." not in filename:
        ext = mime_type.split("/")[-1].replace("jpeg", "jpg")
        filename = f"{filename}.{ext}"

    return DownloadedProductImage(
        content=content,
        mime_type=mime_type,
        filename=filename,
        resolved_url=final_url,
    )


def _resolve_image_mime_type(header_ct: str, content: bytes) -> str | None:
    if header_ct in _ALLOWED_IMAGE_MIME_TYPES:
        return "image/jpeg" if header_ct == "image/jpg" else header_ct
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


def _extract_json_ld_product(blocks: list[str]) -> dict[str, object]:
    for raw in blocks:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        product = _find_product_node(payload)
        if product is None:
            continue
        brand_value = product.get("brand")
        if isinstance(brand_value, dict):
            brand_text = str(brand_value.get("name") or "")
        elif isinstance(brand_value, list) and brand_value:
            first_brand = brand_value[0]
            brand_text = (
                str(first_brand.get("name") or "")
                if isinstance(first_brand, dict)
                else str(first_brand)
            )
        elif isinstance(brand_value, str):
            brand_text = brand_value
        else:
            brand_text = ""

        images: list[str] = []
        raw_image = product.get("image")
        _collect_ld_images(raw_image, images)

        return {
            "name": str(product.get("name") or ""),
            "brand": brand_text,
            "description": str(product.get("description") or ""),
            "images": images,
        }
    return {}


def _find_product_node(node: object) -> dict[str, object] | None:
    if isinstance(node, list):
        for item in node:
            found = _find_product_node(item)
            if found is not None:
                return found
        return None
    if not isinstance(node, dict):
        return None
    node_type = node.get("@type")
    if isinstance(node_type, str) and node_type.lower() == "product":
        return node
    if isinstance(node_type, list) and any(
        isinstance(entry, str) and entry.lower() == "product" for entry in node_type
    ):
        return node
    graph = node.get("@graph")
    if graph is not None:
        return _find_product_node(graph)
    return None


def _collect_ld_images(raw_image: object, out: list[str]) -> None:
    if isinstance(raw_image, str):
        out.append(raw_image)
    elif isinstance(raw_image, list):
        for item in raw_image:
            _collect_ld_images(item, out)
    elif isinstance(raw_image, dict):
        url = raw_image.get("url") or raw_image.get("contentUrl")
        if isinstance(url, str):
            out.append(url)


def _first_meta(meta: dict[str, list[str]], *keys: str) -> str:
    for key in keys:
        values = meta.get(key.lower())
        if values:
            cleaned = _clean_text(values[0])
            if cleaned:
                return cleaned
    return ""


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = unescape(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _first_non_empty(*values: str) -> str:
    for value in values:
        if value:
            return value
    return ""


def _infer_brand_from_title(title: str) -> str:
    if not title:
        return ""
    for sep in (" - ", " | ", "｜", "·", "—"):
        if sep in title:
            parts = [p.strip() for p in title.split(sep) if p.strip()]
            if len(parts) >= 2 and 1 <= len(parts[-1]) <= 32:
                return parts[-1]
    return ""


def _normalize_image_url(raw: str, *, base_url: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned or cleaned.startswith("data:"):
        return None
    if cleaned.startswith("//"):
        parsed_base = urlparse(base_url)
        cleaned = f"{parsed_base.scheme or 'https'}:{cleaned}"
    resolved = urljoin(base_url, cleaned)
    parsed = urlparse(resolved)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    return resolved


def _is_unlikely_product_image(url: str) -> bool:
    lower = url.lower()
    if lower.endswith(".svg") or ".svg?" in lower:
        return True
    if any(token in lower for token in ("favicon", "sprite", "pixel.gif", "1x1", "spacer")):
        return True
    return False
