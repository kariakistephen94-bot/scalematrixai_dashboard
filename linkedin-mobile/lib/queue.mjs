// The offline queue: changes that could not reach the server, kept on this device until "Move to server" is pressed.
// Plain module with the storage passed in, so it runs under `node --test` as well as in the browser.

export const QUEUE_KEY = "li-mobile:queue:v1";
export const CACHE_KEY = "li-mobile:cache:v1";
const MAX_BACKDATE = 29 * 86400000; // the server refuses a change dated more than 30 days back

/**
 * Wraps localStorage (or anything with getItem/setItem/removeItem). Every call is guarded: private mode, a full disk or a
 * blocked store must never throw into the page. A copy is kept in memory so the page keeps working when nothing can be saved.
 */
export function createStore(storage) {
  const memory = new Map();
  let persistent = true;
  return {
    /** False once a write has failed: changes then live only as long as this page stays open. */
    get persistent() {
      return persistent;
    },
    read(key, fallback) {
      try {
        const raw = storage.getItem(key);
        if (raw !== null && raw !== undefined) return JSON.parse(raw);
        if (persistent) {
          // Storage works and holds nothing: another tab cleared it, so the copy in memory is out of date.
          memory.delete(key);
          return fallback;
        }
      } catch {
        // fall through to the in-memory copy
      }
      return memory.has(key) ? memory.get(key) : fallback;
    },
    write(key, value) {
      memory.set(key, value);
      try {
        storage.setItem(key, JSON.stringify(value));
        persistent = true;
        return true;
      } catch {
        persistent = false;
        return false;
      }
    },
    remove(key) {
      memory.delete(key);
      try {
        storage.removeItem(key);
      } catch {
        // nothing to do
      }
    },
  };
}

function newId() {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  }
}

const valid = (item) =>
  item && typeof item.id === "string" && Number.isInteger(item.prospectId) && item.change && typeof item.change === "object" && typeof item.at === "string";

export function readQueue(store) {
  const items = store.read(QUEUE_KEY, []);
  return Array.isArray(items) ? items.filter(valid) : [];
}

function writeQueue(store, items) {
  if (items.length) store.write(QUEUE_KEY, items);
  else store.remove(QUEUE_KEY);
  return items;
}

/**
 * Save one change. `change` is { stage } or { note }. `at` is when the user tapped it.
 * Returns the new queue.
 */
export function enqueue(store, { prospectId, name = "", change, at = new Date().toISOString() }) {
  const item = { id: newId(), prospectId, name, change, at };
  return writeQueue(store, [...readQueue(store), item]);
}

/** Throw away chosen changes (the user pressed Discard). Returns the new queue. */
export function discard(store, ids) {
  const gone = new Set(ids);
  return writeQueue(store, readQueue(store).filter((item) => !gone.has(item.id)));
}

/** The request body for a queued change. A stage change carries the time it was tapped unless that is too old for the server to accept. */
export function bodyFor(item, now = Date.now()) {
  const body = { ...item.change };
  const age = now - Date.parse(item.at);
  if (body.stage && age >= 0 && age < MAX_BACKDATE) body.at = item.at;
  return body;
}

/** Sort a response from this app's proxy into what the queue should do with it. */
export function classify(status, code) {
  if (status >= 200 && status < 300) return "ok";
  if (status === 401 || (status === 403 && code === "locked")) return "auth";
  if (status >= 500 || status === 408 || status === 429 || status === 0) return "offline";
  return "rejected";
}

/**
 * Send the queue to the server, oldest first.
 *
 *   ping()      resolves true when the server answers. Nothing is sent unless it does.
 *   send(item)  resolves { kind: "ok" } | { kind: "rejected", status, message } | { kind: "offline" | "auth", message }.
 *
 * Each change is removed from storage as soon as the server confirms it, before the next one is sent, so an interrupted run
 * leaves exactly the unsent changes behind. If the page dies between the server's answer and that removal, the change is sent
 * once more on the next run: that is harmless because the server ignores a stage the person is already in and keeps the first
 * recorded date, and a note is simply set to the same text again.
 *
 * A change the server refuses (for example 404 because the person was deleted) stays in the queue with the reason attached.
 * "offline" or "auth" stops the run and leaves everything that is left untouched.
 */
export async function replay({ store, ping, send, onProgress }) {
  const result = { sent: 0, failed: [], stopped: null, message: "", remaining: readQueue(store).length };
  if (!result.remaining) return result;
  let up = false;
  try {
    up = await ping();
  } catch {
    up = false;
  }
  if (!up) return { ...result, stopped: "offline", message: "The server is not reachable yet." };

  const seen = new Set();
  for (;;) {
    // Read from storage every time round: it is the single record of what is still unsent.
    const item = readQueue(store).find((entry) => !seen.has(entry.id));
    if (!item) break;
    seen.add(item.id);
    let outcome;
    try {
      outcome = await send(item);
    } catch (error) {
      outcome = { kind: "offline", message: error?.message || "The server did not answer." };
    }
    if (outcome.kind === "ok") {
      writeQueue(store, readQueue(store).filter((entry) => entry.id !== item.id));
      result.sent += 1;
    } else if (outcome.kind === "rejected") {
      const error = { status: outcome.status || 0, message: outcome.message || "The server refused this change.", at: new Date().toISOString() };
      writeQueue(store, readQueue(store).map((entry) => (entry.id === item.id ? { ...entry, error } : entry)));
      result.failed.push({ ...item, error });
    } else {
      result.stopped = outcome.kind;
      result.message = outcome.message || "";
      break;
    }
    onProgress?.({ sent: result.sent, failed: result.failed.length, left: readQueue(store).length });
  }
  result.remaining = readQueue(store).length;
  return result;
}

/** The last list and numbers the server gave us, so the page is usable while it is away. */
export function readCache(store) {
  const cache = store.read(CACHE_KEY, null);
  if (!cache || !Array.isArray(cache.prospects)) return null;
  return cache;
}

export function writeCache(store, { state, prospects }) {
  const cache = { savedAt: new Date().toISOString(), state, prospects };
  store.write(CACHE_KEY, cache);
  return cache;
}
