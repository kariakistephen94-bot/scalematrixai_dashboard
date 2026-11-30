import assert from "node:assert/strict";
import test from "node:test";

import { COOKIE, access, cookieHeader, createLimiter, isLocalRequest, safeEqual, sessionValue, validSession } from "../lib/auth.mjs";

const ENV = { APP_PASSCODE: "correct horse battery", NODE_ENV: "production" };
const request = (url, headers = {}) => new Request(url, { headers });

test("passcodes are compared whole, whatever their length", () => {
  assert.equal(safeEqual("abc", "abc"), true);
  assert.equal(safeEqual("abc", "abd"), false);
  assert.equal(safeEqual("abc", "abcd"), false);
  assert.equal(safeEqual("", "abc"), false);
});

test("the session cookie is signed, expires, and does not contain the passcode", () => {
  const now = Date.parse("2026-11-26T12:00:00Z");
  const value = sessionValue(ENV, now);
  assert.equal(value.includes(ENV.APP_PASSCODE), false);
  assert.equal(validSession(value, ENV, now), true);
  assert.equal(validSession(value, ENV, now + 31 * 86400000), false);
  const [expires, mac] = value.split(".");
  assert.equal(validSession(`${Number(expires) + 1}.${mac}`, ENV, now), false); // a later expiry needs a new signature
  assert.equal(validSession(`${expires}.${mac.slice(0, -2)}xx`, ENV, now), false);
  assert.equal(validSession(value, { ...ENV, APP_PASSCODE: "another passcode" }, now), false); // changing the passcode signs everyone out
  assert.equal(validSession(value, { ...ENV, COOKIE_SECRET: "s" }, now), false);
  assert.equal(validSession(value, {}, now), false);
  for (const junk of [null, "", "abc", "1.2.3", `${expires}.`]) assert.equal(validSession(junk, ENV, now), false);
});

test("the cookie is httpOnly and SameSite=Lax, and Secure in production", () => {
  const live = cookieHeader("v", ENV);
  assert.match(live, /HttpOnly/);
  assert.match(live, /SameSite=Lax/);
  assert.match(live, /; Secure/);
  assert.doesNotMatch(cookieHeader("v", { NODE_ENV: "development" }), /Secure/);
  assert.match(cookieHeader("", ENV), /Max-Age=0/);
});

test("with a passcode set, only a valid session gets in", () => {
  const now = Date.now();
  const url = "https://tracker.example.com/api/linkedin";
  assert.deepEqual(access(request(url), ENV, now).code, "passcode");
  assert.equal(access(request(url), ENV, now).status, 401);
  assert.equal(access(request(url, { cookie: `other=1; ${COOKIE}=${sessionValue(ENV, now)}` }), ENV, now).ok, true);
  assert.equal(access(request(url, { cookie: `${COOKIE}=forged.value` }), ENV, now).ok, false);
  // even on localhost the passcode is required once it is set
  assert.equal(access(request("http://localhost:3002/api/linkedin", { host: "localhost:3002" }), ENV, now).ok, false);
});

test("with no passcode set, only this computer gets in", () => {
  assert.equal(access(request("http://localhost:3002/api/linkedin", { host: "localhost:3002" }), {}).ok, true);
  assert.equal(access(request("http://127.0.0.1:3002/api/linkedin", { host: "127.0.0.1:3002", "x-forwarded-for": "::ffff:127.0.0.1" }), {}).ok, true);
  const refused = access(request("https://tracker.example.com/api/linkedin", { host: "tracker.example.com" }), {});
  assert.deepEqual([refused.ok, refused.status, refused.code], [false, 403, "locked"]);
  assert.equal(isLocalRequest(request("http://localhost:3002/", { host: "tracker.example.com" }), {}), false);
  assert.equal(isLocalRequest(request("http://localhost:3002/", { host: "localhost:3002", "x-forwarded-host": "tracker.example.com" }), {}), false);
  assert.equal(isLocalRequest(request("http://localhost:3002/", { host: "localhost:3002", "x-forwarded-for": "203.0.113.9" }), {}), false);
  assert.equal(isLocalRequest(request("http://localhost:3002/", { host: "localhost:3002" }), { VERCEL: "1" }), false);
  assert.equal(isLocalRequest(request("http://localhost.evil.test/", { host: "localhost.evil.test" }), {}), false);
});

test("a request from another site is refused", () => {
  const now = Date.now();
  const cookie = `${COOKIE}=${sessionValue(ENV, now)}`;
  const url = "https://tracker.example.com/api/linkedin/prospects/1";
  assert.equal(access(request(url, { cookie, host: "tracker.example.com", origin: "https://tracker.example.com" }), ENV, now).ok, true);
  const crossSite = access(request(url, { cookie, host: "tracker.example.com", origin: "https://evil.example" }), ENV, now);
  assert.deepEqual([crossSite.ok, crossSite.code], [false, "origin"]);
});

test("wrong passcodes are limited per address and overall, and the block lifts after the window", () => {
  const limiter = createLimiter({ max: 3, maxAll: 5, windowMs: 1000 });
  const start = 1000000;
  assert.equal(limiter.blockedFor("a", start), 0);
  for (let i = 0; i < 3; i += 1) limiter.fail("a", start + i);
  assert.equal(limiter.blockedFor("a", start + 10), 1);
  assert.equal(limiter.blockedFor("b", start + 10), 0);
  assert.equal(limiter.blockedFor("a", start + 1001), 0);
  limiter.fail("b", start + 2000);
  limiter.clear("b");
  assert.equal(limiter.blockedFor("b", start + 2001), 0);
  const spread = createLimiter({ max: 3, maxAll: 5, windowMs: 1000 });
  for (let i = 0; i < 5; i += 1) spread.fail(`addr-${i}`, start);
  assert.equal(spread.blockedFor("someone-new", start + 1) > 0, true); // many addresses guessing at once are capped together
  assert.equal(spread.blockedFor("someone-new", start + 1001), 0);
});
