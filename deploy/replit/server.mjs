// Production web server for AdCraft on Replit.
//
// - Serves the built frontend (apps/web/dist) with the same cache rules as deploy/nginx.conf.
// - Streams /api/* and /media/* to the API on 127.0.0.1:8000. Client-supplied forwarding
//   headers are always discarded and replaced.
// - Credential settings (API Space) and model-call records are owner-only. The API already
//   restricts those routes to loopback clients, so this server reports 127.0.0.1 to the API
//   only for browsers holding the owner cookie (issued by /owner after entering
//   ADCRAFT_OWNER_PASSWORD) and a non-loopback address for everyone else. Without that
//   secret configured, nobody is treated as the owner.
//
// No third-party dependencies: only Node's standard library.

import { createHmac, timingSafeEqual } from "node:crypto";
import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import http from "node:http";
import https from "node:https";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const DIST_DIR = path.resolve(process.env.WEB_DIST_DIR ?? path.join(ROOT, "apps/web/dist"));
const PORT = Number(process.env.PORT ?? 5000);
const API_HOST = "127.0.0.1";
const API_PORT = Number(process.env.API_PORT ?? 8000);
const OWNER_PASSWORD = process.env.ADCRAFT_OWNER_PASSWORD ?? "";
const SESSION_SECRET = process.env.SESSION_SECRET ?? "";
const OWNER_COOKIE = "adcraft_owner";
const OWNER_SESSION_SECONDS = 7 * 24 * 60 * 60;

// Cache rules mirrored from apps/web/mediaCachePolicy.ts and deploy/nginx.conf.
const API_METADATA_CACHE_CONTROL = "no-store, no-cache, must-revalidate";
const VERSIONED_CACHE_CONTROL = "public, max-age=31536000, immutable";
const REVALIDATED_MEDIA_CACHE_CONTROL = "public, max-age=0, must-revalidate";

// Address reported to the API for visitors who are not signed in as the owner
// (TEST-NET-1, never loopback). The API's own LocalSettingsAccessPolicy then denies
// every credential/API Space route for them, so the API stays the single source of
// truth for which routes are owner-only.
const NON_OWNER_CLIENT_ADDRESS = "192.0.2.1";

const CONTENT_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".map": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".avif": "image/avif",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".otf": "font/otf",
  ".eot": "application/vnd.ms-fontobject",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".txt": "text/plain; charset=utf-8",
  ".wasm": "application/wasm",
};

const HOP_BY_HOP = new Set([
  "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
  "te", "trailer", "transfer-encoding", "upgrade",
]);
const CLIENT_FORWARDING_HEADERS = new Set([
  "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
  "x-forwarded-port", "x-real-ip", "x-client-ip", "cf-connecting-ip", "true-client-ip",
]);

if (!SESSION_SECRET) {
  console.warn("[web] SESSION_SECRET is not set; owner sign-in is disabled.");
}
if (!OWNER_PASSWORD) {
  console.warn("[web] ADCRAFT_OWNER_PASSWORD is not set; API Space credential settings are locked.");
}

// ---------- Owner session ----------

function sign(value) {
  return createHmac("sha256", SESSION_SECRET).update(value).digest("base64url");
}

function safeEqual(a, b) {
  const left = Buffer.from(String(a));
  const right = Buffer.from(String(b));
  return left.length === right.length && timingSafeEqual(left, right);
}

function passwordMatches(candidate) {
  // Compare fixed-length digests so the password length is not leaked through timing.
  const digest = (value) => createHmac("sha256", "adcraft-owner-password").update(value).digest();
  return Boolean(OWNER_PASSWORD) && timingSafeEqual(digest(candidate), digest(OWNER_PASSWORD));
}

function issueOwnerCookie() {
  const expires = Math.floor(Date.now() / 1000) + OWNER_SESSION_SECONDS;
  const value = `owner.${expires}`;
  return `${OWNER_COOKIE}=${value}.${sign(value)}; Path=/; Max-Age=${OWNER_SESSION_SECONDS}; HttpOnly; Secure; SameSite=Strict`;
}

function parseCookies(header) {
  const cookies = {};
  for (const part of (header ?? "").split(";")) {
    const index = part.indexOf("=");
    if (index > 0) cookies[part.slice(0, index).trim()] = part.slice(index + 1).trim();
  }
  return cookies;
}

function isOwner(request) {
  if (!OWNER_PASSWORD || !SESSION_SECRET) return false;
  const raw = parseCookies(request.headers.cookie)[OWNER_COOKIE];
  if (!raw) return false;
  const lastDot = raw.lastIndexOf(".");
  if (lastDot < 0) return false;
  const value = raw.slice(0, lastDot);
  const signature = raw.slice(lastDot + 1);
  const match = /^owner\.(\d+)$/.exec(value);
  return Boolean(match) && Number(match[1]) > Date.now() / 1000 && safeEqual(signature, sign(value));
}

function ownerPage(response, { status = 200, message = "", signedIn = false } = {}) {
  const escape = (text) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const body = signedIn
    ? `<p>You are signed in as the owner on this browser. You can manage provider keys in API Space.</p>
       <p><a href="/">Open AdCraft</a></p>
       <form method="post" action="/owner/logout"><button type="submit">Sign out</button></form>`
    : `<p>Sign in as the owner to manage provider API keys in API Space.</p>
       ${OWNER_PASSWORD && SESSION_SECRET ? `<form method="post" action="/owner">
         <label>Owner password <input type="password" name="password" autocomplete="current-password" required autofocus></label>
         <button type="submit">Sign in</button>
       </form>` : "<p><strong>Owner sign-in is not configured.</strong> Set the ADCRAFT_OWNER_PASSWORD secret and republish.</p>"}`;
  response.writeHead(status, {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
  });
  response.end(`<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AdCraft owner sign-in</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:420px;margin:15vh auto;padding:0 20px;color:#111}
input{display:block;width:100%;margin:6px 0 12px;padding:8px;font:inherit;box-sizing:border-box}
button{padding:8px 16px;font:inherit;cursor:pointer}.msg{color:#b00020}</style></head>
<body><h1>AdCraft owner</h1>${message ? `<p class="msg">${escape(message)}</p>` : ""}${body}</body></html>`);
}

const failedAttempts = new Map();

function readForm(request, limit = 4096) {
  return new Promise((resolve, reject) => {
    let data = "";
    request.setEncoding("utf8");
    request.on("data", (chunk) => {
      data += chunk;
      if (data.length > limit) {
        reject(new Error("form too large"));
        request.destroy();
      }
    });
    request.on("end", () => resolve(new URLSearchParams(data)));
    request.on("error", reject);
  });
}

async function handleOwner(request, response, pathname) {
  if (pathname === "/owner/logout" && request.method === "POST") {
    response.writeHead(303, {
      Location: "/owner",
      "Set-Cookie": `${OWNER_COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict`,
    });
    return response.end();
  }
  if (pathname !== "/owner") return ownerPage(response, { status: 404, message: "Not found." });
  if (request.method === "GET") return ownerPage(response, { signedIn: isOwner(request) });
  if (request.method !== "POST") return ownerPage(response, { status: 405, message: "Method not allowed." });

  // Simple per-client throttle against password guessing.
  // The rightmost X-Forwarded-For entry is the one added by Replit's edge proxy.
  const client = String(request.headers["x-forwarded-for"] ?? request.socket.remoteAddress ?? "").split(",").pop().trim();
  const now = Date.now();
  const record = failedAttempts.get(client);
  if (record && record.count >= 5 && now - record.since < 15 * 60 * 1000) {
    return ownerPage(response, { status: 429, message: "Too many attempts. Try again in 15 minutes." });
  }
  let form;
  try {
    form = await readForm(request);
  } catch {
    return ownerPage(response, { status: 413, message: "Request too large." });
  }
  if (passwordMatches(form.get("password") ?? "") && SESSION_SECRET) {
    failedAttempts.delete(client);
    response.writeHead(303, { Location: "/owner", "Set-Cookie": issueOwnerCookie() });
    return response.end();
  }
  const next = record && now - record.since < 15 * 60 * 1000 ? { ...record, count: record.count + 1 } : { count: 1, since: now };
  failedAttempts.set(client, next);
  return ownerPage(response, { status: 401, message: "Incorrect password." });
}

// ---------- API proxy ----------

function filterForwardedCookies(cookieHeader) {
  if (!cookieHeader) return null;
  const kept = cookieHeader
    .split(";")
    .map((part) => part.trim())
    .filter((part) => part && !part.startsWith(`${OWNER_COOKIE}=`));
  return kept.length ? kept.join("; ") : null;
}

function proxyHeaders(request, owner) {
  const headers = {};
  for (const [name, value] of Object.entries(request.headers)) {
    if (!HOP_BY_HOP.has(name) && !CLIENT_FORWARDING_HEADERS.has(name) && name !== "cookie") {
      headers[name] = value;
    }
  }
  const forwardedCookies = filterForwardedCookies(request.headers.cookie);
  if (forwardedCookies) {
    headers.cookie = forwardedCookies;
  }
  // uvicorn runs with --proxy-headers --forwarded-allow-ips 127.0.0.1, so this value
  // becomes request.client.host in the API.
  const clientAddress = owner ? "127.0.0.1" : NON_OWNER_CLIENT_ADDRESS;
  headers["x-forwarded-for"] = clientAddress;
  headers["x-real-ip"] = clientAddress;
  headers["x-forwarded-proto"] = "https";
  return headers;
}

// ---------- Clerk Frontend API proxy (production) ----------

const CLERK_PROXY_PATH = "/api/__clerk";
const CLERK_FAPI_HOST = "frontend-api.clerk.dev";

function getClerkProxyHost(request) {
  const forwarded = request.headers["x-forwarded-host"];
  const raw = Array.isArray(forwarded) ? forwarded[0] : forwarded;
  const firstHop = raw?.split(",")[0]?.trim();
  return firstHop || request.headers.host?.trim() || "";
}

function proxyClerk(request, response, url) {
  const secretKey = process.env.CLERK_SECRET_KEY ?? "";
  if (!secretKey) {
    response.writeHead(404, { "Content-Type": "text/plain" });
    return response.end("Clerk proxy not configured");
  }
  const protocol = String(request.headers["x-forwarded-proto"] ?? "https").split(",")[0].trim() || "https";
  const host = getClerkProxyHost(request);
  const targetPath = (url.pathname.slice(CLERK_PROXY_PATH.length) || "/") + url.search;
  const headers = {};
  for (const [name, value] of Object.entries(request.headers)) {
    if (!HOP_BY_HOP.has(name) && name !== "host") {
      headers[name] = value;
    }
  }
  headers.host = CLERK_FAPI_HOST;
  headers["clerk-proxy-url"] = `${protocol}://${host}${CLERK_PROXY_PATH}`;
  headers["clerk-secret-key"] = secretKey;
  const xff = request.headers["x-forwarded-for"];
  const clientIp = (Array.isArray(xff) ? xff[0] : xff)?.split(",")[0]?.trim() || request.socket?.remoteAddress || "";
  if (clientIp) headers["x-forwarded-for"] = clientIp;

  const upstream = https.request(
    { host: CLERK_FAPI_HOST, port: 443, method: request.method, path: targetPath, headers },
    (upstreamResponse) => {
      const resHeaders = {};
      for (const [name, value] of Object.entries(upstreamResponse.headers)) {
        if (!HOP_BY_HOP.has(name)) resHeaders[name] = value;
      }
      const statusCode = upstreamResponse.statusCode ?? 502;
      const hasLength = resHeaders["content-length"] !== undefined;
      const bodyless = request.method === "HEAD" || statusCode === 204 || statusCode === 304;
      if (hasLength || bodyless) {
        response.writeHead(statusCode, resHeaders);
        upstreamResponse.pipe(response);
        return;
      }
      // Buffer dynamic chunked responses so the deployment edge receives a Content-Length.
      const chunks = [];
      upstreamResponse.on("data", (chunk) => chunks.push(chunk));
      upstreamResponse.on("end", () => {
        const body = Buffer.concat(chunks);
        delete resHeaders["transfer-encoding"];
        resHeaders["content-length"] = String(body.length);
        response.writeHead(statusCode, resHeaders);
        response.end(body);
      });
    },
  );
  upstream.on("error", (error) => {
    console.error(`[web] clerk proxy error ${request.method} ${url.pathname}: ${error.message}`);
    if (!response.headersSent) {
      response.writeHead(502, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ error: "Clerk proxy unavailable" }));
    }
  });
  request.pipe(upstream);
}

function cacheControlFor(pathname, searchParams) {
  const versioned = searchParams.has("v") || searchParams.has("cache_key");
  if (pathname.startsWith("/media/")) return versioned ? VERSIONED_CACHE_CONTROL : REVALIDATED_MEDIA_CACHE_CONTROL;
  if (/^\/api\/v2\/assets\/[^/]+\/content$/.test(pathname) && versioned) return VERSIONED_CACHE_CONTROL;
  return API_METADATA_CACHE_CONTROL;
}

function proxy(request, response, url) {
  const upstream = http.request(
    { host: API_HOST, port: API_PORT, method: request.method, path: url.pathname + url.search, headers: proxyHeaders(request, isOwner(request)) },
    (upstreamResponse) => {
      const headers = {};
      for (const [name, value] of Object.entries(upstreamResponse.headers)) {
        if (!HOP_BY_HOP.has(name)) headers[name] = value;
      }
      headers["cache-control"] = cacheControlFor(url.pathname, url.searchParams);
      if (headers["cache-control"] === API_METADATA_CACHE_CONTROL) headers.pragma = "no-cache";
      else delete headers.pragma;
      response.writeHead(upstreamResponse.statusCode ?? 502, headers);
      upstreamResponse.pipe(response);
    },
  );
  upstream.setTimeout(3600 * 1000, () => upstream.destroy(new Error("upstream timeout")));
  upstream.on("error", (error) => {
    console.error(`[web] proxy error ${request.method} ${url.pathname}: ${error.message}`);
    if (!response.headersSent) {
      response.writeHead(502, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ detail: { code: "api_unavailable", message: "The API is unavailable." } }));
    } else {
      response.destroy();
    }
  });
  request.on("aborted", () => upstream.destroy());
  response.on("close", () => { if (!response.writableFinished) upstream.destroy(); });
  request.pipe(upstream);
}

// ---------- Static files ----------

function staticCacheControl(pathname, searchParams) {
  if (pathname === "/index.html" || pathname.endsWith(".html")) return "no-cache, must-revalidate";
  if (/^\/assets\/(?:.*\/)?[^/]+-[a-zA-Z0-9_-]{8}\.(?:js|mjs|css|map|woff2?|ttf|otf|eot|svg|png|jpe?g|gif|webp|avif|ico)$/.test(pathname)) {
    return VERSIONED_CACHE_CONTROL;
  }
  if (/^\/imgs\/agent-role-icons\/[^/]+\.png$/.test(pathname)) {
    return searchParams.has("v") ? VERSIONED_CACHE_CONTROL : "public, max-age=300, must-revalidate";
  }
  return "public, max-age=300, must-revalidate";
}

async function resolveStatic(pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return null;
  }
  const filePath = path.resolve(DIST_DIR, `.${decoded}`);
  if (filePath !== DIST_DIR && !filePath.startsWith(DIST_DIR + path.sep)) return null;
  try {
    const info = await stat(filePath);
    if (info.isFile()) return { filePath, info };
    if (info.isDirectory()) {
      const index = path.join(filePath, "index.html");
      const indexInfo = await stat(index);
      if (indexInfo.isFile()) return { filePath: index, info: indexInfo };
    }
  } catch {
    // Not found.
  }
  return null;
}

async function serveStatic(request, response, url) {
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.writeHead(405, { Allow: "GET, HEAD" });
    return response.end();
  }
  let found = await resolveStatic(url.pathname);
  let cacheControl = found
    ? (found.filePath.endsWith(".html") ? "no-cache, must-revalidate" : staticCacheControl(url.pathname, url.searchParams))
    : null;
  if (!found) {
    // Missing hashed assets must 404; everything else falls back to the SPA shell.
    if (url.pathname.startsWith("/assets/") || path.extname(url.pathname)) {
      response.writeHead(404, { "Content-Type": "text/plain" });
      return response.end("Not found");
    }
    found = await resolveStatic("/index.html");
    cacheControl = "no-cache, must-revalidate";
    if (!found) {
      response.writeHead(500, { "Content-Type": "text/plain" });
      return response.end("Frontend build is missing.");
    }
  }
  response.writeHead(200, {
    "Content-Type": CONTENT_TYPES[path.extname(found.filePath).toLowerCase()] ?? "application/octet-stream",
    "Content-Length": found.info.size,
    "Cache-Control": cacheControl,
    "Last-Modified": found.info.mtime.toUTCString(),
    "X-Content-Type-Options": "nosniff",
  });
  if (request.method === "HEAD") return response.end();
  createReadStream(found.filePath).pipe(response);
}

// ---------- Server ----------

const server = http.createServer(async (request, response) => {
  let url;
  try {
    url = new URL(request.url ?? "/", "http://adcraft.local");
  } catch {
    response.writeHead(400);
    return response.end();
  }
  try {
    if (url.pathname === "/owner" || url.pathname.startsWith("/owner/")) {
      return await handleOwner(request, response, url.pathname);
    }
    if (url.pathname === CLERK_PROXY_PATH || url.pathname.startsWith(`${CLERK_PROXY_PATH}/`)) {
      return proxyClerk(request, response, url);
    }
    if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/media/")) {
      return proxy(request, response, url);
    }
    return await serveStatic(request, response, url);
  } catch (error) {
    console.error(`[web] ${request.method} ${url.pathname}: ${error.stack ?? error}`);
    if (!response.headersSent) response.writeHead(500);
    response.end();
  }
});

server.requestTimeout = 0; // Long uploads and event streams.
server.headersTimeout = 60_000;
server.keepAliveTimeout = 65_000;
server.listen(PORT, "0.0.0.0", () => {
  console.log(`[web] Serving ${path.relative(ROOT, DIST_DIR)} on 0.0.0.0:${PORT}; API at ${API_HOST}:${API_PORT}.`);
});

// Exit promptly on shutdown even with open event streams, so the start script can
// run the final App Storage backup before the platform kills the VM.
for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, () => {
    server.close(() => process.exit(0));
    server.closeAllConnections();
    setTimeout(() => process.exit(0), 3000).unref();
  });
}
