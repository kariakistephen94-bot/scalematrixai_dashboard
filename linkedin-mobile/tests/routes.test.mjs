// Calls the route handlers directly, with the backend replaced by a stub. No server is started.
import assert from "node:assert/strict";
import test from "node:test";

import { COOKIE } from "../lib/auth.mjs";
import * as proxy from "../app/api/linkedin/[[...path]]/route.js";
import * as session from "../app/api/session/route.js";

const SITE = "https://tracker.example.com";
const realFetch = globalThis.fetch;
let calls = [];

function backend(handler) {
  calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), options });
    return handler(String(url), options);
  };
}
const jsonReply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function setEnv(values) {
  for (const key of ["APP_PASSCODE", "COOKIE_SECRET", "LINKEDIN_SERVER_URL", "LINKEDIN_SERVER_TOKEN", "VERCEL"]) delete process.env[key];
  Object.assign(process.env, values);
}
const FULL = { APP_PASSCODE: "correct horse battery", LINKEDIN_SERVER_URL: "https://laptop.example.net/", LINKEDIN_SERVER_TOKEN: "server-token-for-tests" };

const ask = (handler, path, { method = "GET", cookie, body, base = SITE, headers = {} } = {}) =>
  handler(
    new Request(`${base}/api/linkedin${path ? `/${path}` : ""}`, {
      method,
      headers: { host: new URL(base).host, ...(cookie ? { cookie } : {}), ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
    { params: Promise.resolve({ path: path ? path.split("?")[0].split("/") : undefined }) },
  );

async function signIn(passcode = FULL.APP_PASSCODE, address = "198.51.100.7") {
  const response = await session.POST(
    new Request(`${SITE}/api/session`, { method: "POST", headers: { host: "tracker.example.com", "x-forwarded-for": address }, body: JSON.stringify({ passcode }) }),
  );
  const setCookie = response.headers.get("set-cookie") || "";
  return { response, setCookie, cookie: setCookie.split(";")[0] };
}

test.afterEach(() => {
  globalThis.fetch = realFetch;
});

test("the passcode route sets a signed httpOnly cookie and the proxy then lets requests through", async () => {
  setEnv(FULL);
  backend(() => jsonReply({ people: 60 }));
  const refused = await ask(proxy.GET, "");
  assert.equal(refused.status, 401);
  assert.equal((await refused.json()).code, "passcode");
  assert.equal(calls.length, 0); // the backend is never contacted without a session

  const wrong = await signIn("not it", "198.51.100.8");
  assert.equal(wrong.response.status, 401);
  assert.equal(wrong.setCookie, "");

  const { response, setCookie, cookie } = await signIn();
  assert.equal(response.status, 200);
  assert.match(setCookie, new RegExp(`^${COOKIE}=\\d+\\.[\\w-]+; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000`));
  assert.equal(setCookie.includes(FULL.APP_PASSCODE), false);

  const allowed = await ask(proxy.GET, "", { cookie });
  assert.equal(allowed.status, 200);
  assert.deepEqual(await allowed.json(), { people: 60 });
  assert.equal(calls[0].url, "https://laptop.example.net/linkedin");
  assert.equal(calls[0].options.headers["X-Dashboard-Token"], "server-token-for-tests");

  const status = await session.GET(new Request(`${SITE}/api/session`, { headers: { host: "tracker.example.com", cookie } }));
  assert.deepEqual(await status.json(), { authed: true, required: true, code: null, detail: null });
});

test("the token never appears in anything sent back to the browser", async () => {
  setEnv(FULL);
  const { cookie } = await signIn();
  backend(() => jsonReply({ detail: "nope" }, 422));
  for (const reply of [await ask(proxy.GET, "", { cookie }), await ask(proxy.GET, ""), await ask(proxy.GET, "secrets", { cookie })]) {
    const text = (await reply.text()) + JSON.stringify([...reply.headers]);
    assert.equal(text.includes("server-token-for-tests"), false);
  }
});

test("only the LinkedIn endpoints are forwarded", async () => {
  setEnv(FULL);
  const { cookie } = await signIn();
  backend(() => jsonReply({ ok: true }));
  const put = await ask(proxy.PUT, "prospects/12", { method: "PUT", cookie, body: { stage: "requested", at: "2026-11-26T10:00:00.000Z" } });
  assert.equal(put.status, 200);
  assert.equal(calls[0].url, "https://laptop.example.net/linkedin/prospects/12");
  assert.equal(calls[0].options.method, "PUT");
  assert.deepEqual(JSON.parse(calls[0].options.body), { stage: "requested", at: "2026-11-26T10:00:00.000Z" });

  const list = await ask(proxy.GET, "prospects?stage=all&limit=100&offset=0", { cookie });
  assert.equal(list.status, 200);
  assert.equal(calls[1].url, "https://laptop.example.net/linkedin/prospects?stage=all&limit=100&offset=0");

  const before = calls.length;
  for (const [handler, path, method] of [
    [proxy.GET, "prospects/12", "GET"],
    [proxy.PUT, "prospects", "PUT"],
    [proxy.PUT, "prospects/12/extra", "PUT"],
    [proxy.PUT, "prospects/abc", "PUT"],
    [proxy.GET, "../engine/state", "GET"],
    [proxy.POST, "", "POST"],
    [proxy.DELETE, "", "DELETE"],
  ]) {
    assert.equal((await ask(handler, path, { method, cookie, body: method === "GET" || method === "DELETE" ? undefined : {} })).status, 404, `${method} ${path}`);
  }
  assert.equal(calls.length, before);
});

test("an unreachable server, a switched-off tunnel or a missing setting all give a clear 503", async () => {
  setEnv(FULL);
  const { cookie } = await signIn();
  backend(() => {
    throw new TypeError("fetch failed");
  });
  const down = await ask(proxy.PUT, "prospects/1", { method: "PUT", cookie, body: { stage: "requested" } });
  assert.equal(down.status, 503);
  assert.equal((await down.json()).code, "offline");

  backend(() => new Response("<html>Tunnel not found</html>", { status: 404, headers: { "content-type": "text/html" } }));
  assert.equal((await ask(proxy.PUT, "prospects/1", { method: "PUT", cookie, body: { stage: "requested" } })).status, 503); // not mistaken for "person deleted"

  backend(() => jsonReply({ detail: "Invalid token" }, 401));
  const badToken = await ask(proxy.GET, "", { cookie });
  assert.equal(badToken.status, 502); // must not look like an expired passcode to the page

  setEnv({ APP_PASSCODE: FULL.APP_PASSCODE });
  backend(() => jsonReply({}));
  const unset = await ask(proxy.GET, "", { cookie });
  assert.equal(unset.status, 503);
  assert.equal(calls.length, 0);
});

test("the server's own refusals pass through unchanged", async () => {
  setEnv(FULL);
  const { cookie } = await signIn();
  backend(() => jsonReply({ detail: "That person is not in the tracker." }, 404));
  const gone = await ask(proxy.PUT, "prospects/999", { method: "PUT", cookie, body: { stage: "requested" } });
  assert.equal(gone.status, 404);
  assert.equal((await gone.json()).detail, "That person is not in the tracker.");
});

test("with no passcode set, a deployed site refuses everything and localhost is allowed", async () => {
  setEnv({ LINKEDIN_SERVER_URL: FULL.LINKEDIN_SERVER_URL, LINKEDIN_SERVER_TOKEN: FULL.LINKEDIN_SERVER_TOKEN });
  backend(() => jsonReply({ people: 1 }));
  const remote = await ask(proxy.GET, "");
  assert.equal(remote.status, 403);
  assert.equal((await remote.json()).code, "locked");
  assert.equal((await signIn("anything")).response.status, 403);
  assert.equal(calls.length, 0);
  assert.equal((await ask(proxy.GET, "", { base: "http://localhost:3002" })).status, 200);
  process.env.VERCEL = "1";
  assert.equal((await ask(proxy.GET, "", { base: "http://localhost:3002" })).status, 403);
});

test("a request from another site is refused even with a valid cookie", async () => {
  setEnv(FULL);
  const { cookie } = await signIn();
  backend(() => jsonReply({ ok: true }));
  const reply = await ask(proxy.PUT, "prospects/1", { method: "PUT", cookie, body: { stage: "requested" }, headers: { origin: "https://evil.example" } });
  assert.equal(reply.status, 403);
  assert.equal(calls.length, 0);
});

test("repeated wrong passcodes are blocked, including the right one, until the wait is over", async () => {
  setEnv(FULL);
  const address = "203.0.113.50";
  for (let i = 0; i < 5; i += 1) assert.equal((await signIn("wrong", address)).response.status, 401);
  const blocked = await signIn(FULL.APP_PASSCODE, address);
  assert.equal(blocked.response.status, 429);
  assert.ok(Number(blocked.response.headers.get("retry-after")) > 0);
  assert.equal((await signIn(FULL.APP_PASSCODE, "203.0.113.51")).response.status, 200); // someone else is not locked out
});
