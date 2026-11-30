// Browser side: one way to call this app's own /api routes. It never throws; the answer always says what kind of result it was.
import { classify } from "./queue.mjs";

const TIMEOUT_MS = 10000; // the proxy gives the server 6 seconds, so this only trips when the site itself cannot be reached

/**
 * Resolves { kind, status, data, message, code } where kind is "ok", "offline", "auth" or "rejected".
 */
export async function call(path, { method = "GET", body } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(`/api/${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
      signal: controller.signal,
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    const code = data && typeof data.code === "string" ? data.code : "";
    const kind = classify(response.status, code);
    return { kind, status: response.status, data, code, message: kind === "ok" ? "" : detail(data) || `The server answered ${response.status}.` };
  } catch {
    return { kind: "offline", status: 0, data: null, code: "", message: "No connection. Your changes are kept on this device." };
  } finally {
    clearTimeout(timer);
  }
}

/** FastAPI puts a string in `detail` for its own errors and a list of problems for validation errors. */
function detail(data) {
  if (!data) return "";
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) return data.detail.map((entry) => entry?.msg).filter(Boolean).join(". ");
  return "";
}

/** Everyone in the tracker. The server gives at most 100 people at a time. */
export async function loadEveryone() {
  const people = [];
  for (let offset = 0; offset < 5000; offset += 100) {
    const page = await call(`linkedin/prospects?stage=all&limit=100&offset=${offset}`);
    if (page.kind !== "ok") return page;
    if (!page.data || !Array.isArray(page.data.prospects)) return { kind: "offline", status: 0, data: null, code: "", message: "The server sent something this app could not read." };
    people.push(...page.data.prospects);
    if (people.length >= page.data.total || page.data.prospects.length === 0) break;
  }
  return { kind: "ok", status: 200, data: people, code: "", message: "" };
}
