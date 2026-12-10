import { createRequestQueue } from "../collections/requestQueue.ts";

const MEDIA_CACHE_NAME = "adcraft-media-v1";
const MAX_MEMORY_ENTRIES = 36;
const MAX_MEMORY_BYTES = 24 * 1024 * 1024;
const MAX_PERSISTED_ENTRIES = 80;
const MAX_PERSISTED_BLOB_BYTES = 8 * 1024 * 1024;

// Keep concurrency bounded while allowing visible canvas cards to hydrate swiftly.
const mediaDownloads = createRequestQueue(4);

type MemoryMediaEntry = {
  objectUrl: string | null;
  promise: Promise<string> | null;
  lastAccessed: number;
  activeConsumers: number;
  bytes: number;
};

const memoryMedia = new Map<string, MemoryMediaEntry>();
let memoryMediaBytes = 0;

/** Versioned same-origin media is safe to persist because a new AssetVersion changes the key. */
export function isStableMediaUrl(sourceUrl?: string | null): sourceUrl is string {
  if (!sourceUrl?.trim()) return false;
  if (!/[?&](v|cache_key)=/.test(sourceUrl)) return false;
  if (/^(data:|blob:|https?:\/\/|\/\/)/i.test(sourceUrl)) {
    if (!sourceUrl.startsWith("/")) {
      if (typeof window === "undefined") return false;
      try {
        return new URL(sourceUrl, window.location.href).origin === window.location.origin;
      } catch {
        return false;
      }
    }
  }
  return true;
}

export function cachedStableMediaUrl(sourceUrl?: string | null): string | null {
  if (!sourceUrl) return null;
  const entry = memoryMedia.get(sourceUrl);
  if (!entry?.objectUrl) return null;
  entry.lastAccessed = Date.now();
  touchMemoryEntry(sourceUrl, entry);
  return entry.objectUrl;
}

/** Keep a resolved media object URL alive while a preview is mounted. */
export function retainStableMedia(sourceUrl?: string | null): () => void {
  if (!sourceUrl) return () => undefined;
  const entry = memoryMedia.get(sourceUrl);
  if (!entry) return () => undefined;
  entry.activeConsumers += 1;
  entry.lastAccessed = Date.now();
  touchMemoryEntry(sourceUrl, entry);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const current = memoryMedia.get(sourceUrl);
    if (!current) return;
    current.activeConsumers = Math.max(0, current.activeConsumers - 1);
    current.lastAccessed = Date.now();
    touchMemoryEntry(sourceUrl, current);
    if (current.activeConsumers === 0) trimMemoryCache();
  };
}

/**
 * Resolve an image/poster to a browser-local object URL. Requests are shared by
 * URL, and Cache Storage survives page reloads without changing the backend.
 */
export async function loadStableMedia(sourceUrl: string, signal?: AbortSignal): Promise<string> {
  if (!isStableMediaUrl(sourceUrl) || typeof fetch === "undefined") return sourceUrl;

  const existing = memoryMedia.get(sourceUrl);
  if (existing) {
    existing.lastAccessed = Date.now();
    touchMemoryEntry(sourceUrl, existing);
    if (existing.promise) return existing.promise;
    if (existing.objectUrl) return existing.objectUrl;
  }

  const promise = loadStableMediaBlob(sourceUrl, signal).then((blob) => {
    const objectUrl = typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
      ? URL.createObjectURL(blob)
      : null;
    const bytes = Number.isFinite(blob.size) ? Math.max(0, blob.size) : 0;
    const entry = memoryMedia.get(sourceUrl);
    if (entry) {
      memoryMediaBytes = Math.max(0, memoryMediaBytes - entry.bytes) + bytes;
      entry.promise = null;
      entry.objectUrl = objectUrl;
      entry.bytes = bytes;
      entry.lastAccessed = Date.now();
      entry.activeConsumers = entry.activeConsumers ?? 0;
      touchMemoryEntry(sourceUrl, entry);
    } else {
      memoryMediaBytes += bytes;
      memoryMedia.set(sourceUrl, {
        objectUrl,
        promise: null,
        lastAccessed: Date.now(),
        activeConsumers: 0,
        bytes,
      });
    }
    trimMemoryCache(sourceUrl);
    return objectUrl ?? sourceUrl;
  }).catch((error) => {
    const entry = memoryMedia.get(sourceUrl);
    if (entry) {
      memoryMediaBytes = Math.max(0, memoryMediaBytes - entry.bytes);
      memoryMedia.delete(sourceUrl);
    }
    throw error;
  });

  memoryMedia.set(sourceUrl, {
    objectUrl: null,
    promise,
    lastAccessed: Date.now(),
    activeConsumers: 0,
    bytes: 0,
  });
  trimMemoryCache(sourceUrl);
  return promise;
}

/** Warm the cache without forcing a component to mount an image. */
export function primeStableMedia(sourceUrl?: string | null): Promise<string> | null {
  if (!sourceUrl || !isStableMediaUrl(sourceUrl)) return null;
  return loadStableMedia(sourceUrl).catch(() => sourceUrl);
}

export function __resetStableMediaCacheForTests() {
  for (const entry of memoryMedia.values()) revokeObjectUrl(entry.objectUrl);
  memoryMedia.clear();
  memoryMediaBytes = 0;
}

async function loadStableMediaBlob(sourceUrl: string, signal?: AbortSignal): Promise<Blob> {
  const cache = await openMediaCache();
  if (cache) {
    const cached = await cache.match(sourceUrl);
    if (cached?.ok) return cached.blob();
  }

  const { blob, cacheResponse } = await mediaDownloads.schedule(async () => {
    const response = await fetch(sourceUrl, {
      credentials: "same-origin",
      cache: "force-cache",
      signal,
    });
    if (!response.ok) throw new Error(`Media request failed with ${response.status}.`);
    const cacheResponse = response.clone();
    // A response still occupies its connection until the body is consumed.
    const blob = await response.blob();
    return { blob, cacheResponse };
  }, { signal });
  if (cache && blob.size <= MAX_PERSISTED_BLOB_BYTES) {
    try {
      await cache.put(sourceUrl, cacheResponse);
      await pruneMediaCache(cache, sourceUrl);
    } catch {
      // Cache Storage can be unavailable or full; the memory result remains useful.
    }
  }
  return blob;
}

async function pruneMediaCache(cache: Cache, sourceUrl: string) {
  let current: URL | null = null;
  try {
    current = new URL(sourceUrl, typeof window === "undefined" ? "http://adcraft.local" : window.location.href);
  } catch {
    current = null;
  }
  const keys = await cache.keys();
  const toDelete: Request[] = [];
  const retained: Request[] = [];
  for (const key of keys) {
    if (current) {
      try {
        const candidate = new URL(key.url, current.href);
        if (candidate.pathname === current.pathname && candidate.search !== current.search) {
          toDelete.push(key);
          continue;
        }
      } catch {
        // Keep unparseable keys in retained list for size pruning.
      }
    }
    retained.push(key);
  }
  const overflow = Math.max(0, retained.length - MAX_PERSISTED_ENTRIES);
  if (overflow > 0) toDelete.push(...retained.slice(0, overflow));
  if (toDelete.length > 0) {
    await Promise.all(toDelete.map((key) => cache.delete(key)));
  }
}

async function openMediaCache(): Promise<Cache | null> {
  if (typeof caches === "undefined") return null;
  try {
    return await caches.open(MEDIA_CACHE_NAME);
  } catch {
    return null;
  }
}

function touchMemoryEntry(sourceUrl: string, entry: MemoryMediaEntry) {
  memoryMedia.delete(sourceUrl);
  memoryMedia.set(sourceUrl, entry);
}

function trimMemoryCache(protectedKey?: string) {
  while (memoryMedia.size > MAX_MEMORY_ENTRIES || memoryMediaBytes > MAX_MEMORY_BYTES) {
    const oldest = [...memoryMedia.entries()]
      .filter(([key, entry]) => (
        key !== protectedKey && entry.activeConsumers === 0 && entry.promise === null
      ))
      .sort(([, left], [, right]) => left.lastAccessed - right.lastAccessed)[0];
    if (!oldest) return;
    memoryMedia.delete(oldest[0]);
    memoryMediaBytes = Math.max(0, memoryMediaBytes - oldest[1].bytes);
    revokeObjectUrl(oldest[1].objectUrl);
  }
}

function revokeObjectUrl(sourceUrl: string | null) {
  if (sourceUrl && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(sourceUrl);
  }
}
