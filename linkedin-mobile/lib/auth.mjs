// Server-only: the passcode gate. Imported by the route handlers, never by a client component.
import { createHash, createHmac, timingSafeEqual } from "node:crypto";

export const COOKIE = "li_session";
export const SESSION_DAYS = 30;
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);
const LOOPBACK = /^(127\.\d+\.\d+\.\d+|::1|::ffff:127\.\d+\.\d+\.\d+)$/;

const digest = (text) => createHash("sha256").update(String(text)).digest();

/** Compares two strings without leaking where they differ or how long they are. */
export function safeEqual(a, b) {
  return timingSafeEqual(digest(a), digest(b));
}

function key(env) {
  return digest(`linkedin-mobile:session:${env.COOKIE_SECRET || ""}:${env.APP_PASSCODE || ""}`);
}

function sign(expires, env) {
  return createHmac("sha256", key(env)).update(`session.${expires}`).digest("base64url");
}

/** The cookie value: an expiry time and an HMAC of it. It does not contain the passcode. */
export function sessionValue(env = process.env, now = Date.now()) {
  const expires = now + SESSION_DAYS * 86400000;
  return `${expires}.${sign(expires, env)}`;
}

export function validSession(value, env = process.env, now = Date.now()) {
  if (!env.APP_PASSCODE || typeof value !== "string") return false;
  const [expires, mac, ...rest] = value.split(".");
  if (rest.length || !/^\d{1,16}$/.test(expires || "") || !mac) return false;
  if (Number(expires) <= now) return false;
  return safeEqual(mac, sign(Number(expires), env));
}

export function readCookie(request, name = COOKIE) {
  const header = request.headers.get("cookie") || "";
  for (const part of header.split(";")) {
    const index = part.indexOf("=");
    if (index > 0 && part.slice(0, index).trim() === name) return part.slice(index + 1).trim();
  }
  return null;
}

export function cookieHeader(value, env = process.env) {
  const secure = env.NODE_ENV === "production" ? "; Secure" : "";
  const age = value ? SESSION_DAYS * 86400 : 0;
  return `${COOKIE}=${value}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${age}${secure}`;
}

function hostname(value) {
  try {
    return new URL(`http://${value}`).hostname;
  } catch {
    return "";
  }
}

/** True only for a request made on this computer. Used when no passcode is set. Never true on a hosted deploy. */
export function isLocalRequest(request, env = process.env) {
  if (env.VERCEL || env.NETLIFY || env.RENDER || env.FLY_APP_NAME) return false;
  let urlHost = "";
  try {
    urlHost = new URL(request.url).hostname;
  } catch {
    return false;
  }
  if (!LOCAL_HOSTS.has(urlHost)) return false;
  for (const name of ["host", "x-forwarded-host"]) {
    const value = request.headers.get(name);
    if (value && !value.split(",").every((entry) => LOCAL_HOSTS.has(hostname(entry.trim())))) return false;
  }
  const forwarded = request.headers.get("x-forwarded-for");
  if (forwarded && !forwarded.split(",").every((entry) => LOOPBACK.test(entry.trim()))) return false;
  return true;
}

/** A browser on another site must not be able to make this app act. Requests with an Origin header must come from this app. */
export function sameOrigin(request) {
  const origin = request.headers.get("origin");
  if (!origin) return true;
  try {
    const host = request.headers.get("x-forwarded-host") || request.headers.get("host") || new URL(request.url).host;
    return new URL(origin).host === host.split(",")[0].trim();
  } catch {
    return false;
  }
}

/**
 * Decides whether a request may use the app.
 * Returns { ok: true } or { ok: false, status, code, detail }.
 */
export function access(request, env = process.env, now = Date.now()) {
  if (!sameOrigin(request)) return { ok: false, status: 403, code: "origin", detail: "This request did not come from the app." };
  if (!env.APP_PASSCODE) {
    if (isLocalRequest(request, env)) return { ok: true, open: true };
    return { ok: false, status: 403, code: "locked", detail: "This site has no passcode set, so it only works on the computer it runs on. Set APP_PASSCODE and redeploy." };
  }
  if (validSession(readCookie(request), env, now)) return { ok: true };
  return { ok: false, status: 401, code: "passcode", detail: "Enter the passcode to continue." };
}

// ---- attempt limiting on the passcode route ----
// Kept in memory. On a serverless host each warm instance has its own count, so this slows guessing rather than stopping it
// outright: the passcode itself must be long. The second, shared bucket caps guesses that arrive from many addresses.
export const MAX_ATTEMPTS = 5;
export const MAX_ATTEMPTS_ALL = 40;
export const WINDOW_MS = 15 * 60000;

export function createLimiter({ max = MAX_ATTEMPTS, maxAll = MAX_ATTEMPTS_ALL, windowMs = WINDOW_MS } = {}) {
  const failures = new Map(); // key -> timestamps of failed attempts
  const ALL = "*";
  const recent = (name, now) => {
    const list = (failures.get(name) || []).filter((time) => now - time < windowMs);
    if (list.length) failures.set(name, list);
    else failures.delete(name);
    return list;
  };
  return {
    /** Seconds to wait before another attempt is allowed, or 0. */
    blockedFor(name, now = Date.now()) {
      const mine = recent(name, now);
      const all = recent(ALL, now);
      const wait = Math.max(mine.length >= max ? mine[0] + windowMs - now : 0, all.length >= maxAll ? all[0] + windowMs - now : 0);
      return Math.ceil(wait / 1000);
    },
    fail(name, now = Date.now()) {
      if (failures.size > 5000) for (const entry of failures.keys()) recent(entry, now);
      failures.set(name, [...recent(name, now), now]);
      failures.set(ALL, [...recent(ALL, now), now]);
    },
    clear(name) {
      failures.delete(name);
    },
  };
}

export function clientAddress(request) {
  const forwarded = request.headers.get("x-forwarded-for") || request.headers.get("x-real-ip") || "";
  return forwarded.split(",")[0].trim().slice(0, 64) || "local";
}
