const HYBRID_STORAGE_ERROR_EVENT = "hybrid-storage:error";
const STORAGE_WARNING_MESSAGE =
  "Browser localStorage is unavailable in this embedded context. Workspace preferences will stay in memory for this session.";

let warningMessage: string | null = null;
let fallbackStorage: Storage | null = null;

function createMemoryStorage(): Storage {
  const map = new Map<string, string>();
  return {
    get length() {
      return map.size;
    },
    clear() {
      map.clear();
    },
    getItem(key: string) {
      return map.has(key) ? (map.get(key) ?? null) : null;
    },
    key(index: number) {
      return [...map.keys()][index] ?? null;
    },
    removeItem(key: string) {
      map.delete(key);
    },
    setItem(key: string, value: string) {
      map.set(String(key), String(value));
    },
  };
}

function reportStorageUnavailable() {
  if (warningMessage !== null) return;
  warningMessage = STORAGE_WARNING_MESSAGE;
  if (typeof window !== "undefined" && typeof CustomEvent === "function") {
    try {
      window.dispatchEvent(
        new CustomEvent(HYBRID_STORAGE_ERROR_EVENT, {
          detail: { message: STORAGE_WARNING_MESSAGE },
        }),
      );
    } catch {
      // Ignore event dispatch failures in restricted environments.
    }
  }
}

export function browserStorageWarning(): string | null {
  return warningMessage;
}

export function browserLocalStorage(): Storage {
  if (typeof window !== "undefined") {
    try {
      const storage = window.localStorage;
      storage.getItem("__adcraft_storage_probe__");
      return storage;
    } catch {
      reportStorageUnavailable();
    }
  }
  if (!fallbackStorage) fallbackStorage = createMemoryStorage();
  return fallbackStorage;
}
