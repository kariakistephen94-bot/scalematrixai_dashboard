import { access, clientAddress, cookieHeader, createLimiter, isLocalRequest, safeEqual, sameOrigin, sessionValue } from "../../../lib/auth.mjs";

export const dynamic = "force-dynamic";

const limiter = createLimiter();
const json = (body, status = 200, headers = {}) => Response.json(body, { status, headers: { "Cache-Control": "no-store", ...headers } });
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Is this browser signed in? */
export async function GET(request) {
  const result = access(request);
  return json({ authed: result.ok, required: Boolean(process.env.APP_PASSCODE), code: result.ok ? null : result.code, detail: result.ok ? null : result.detail });
}

/** Check the passcode and start a session. */
export async function POST(request) {
  if (!sameOrigin(request)) return json({ detail: "This request did not come from the app.", code: "origin" }, 403);
  const passcode = process.env.APP_PASSCODE;
  if (!passcode) {
    if (isLocalRequest(request)) return json({ authed: true, required: false });
    return json({ detail: "This site has no passcode set. Set APP_PASSCODE and redeploy.", code: "locked" }, 403);
  }
  const address = clientAddress(request);
  const wait = limiter.blockedFor(address);
  if (wait > 0) {
    return json({ detail: `Too many wrong passcodes. Try again in ${Math.ceil(wait / 60)} minutes.`, code: "limited" }, 429, { "Retry-After": String(wait) });
  }
  let given = "";
  try {
    const body = await request.json();
    if (typeof body?.passcode === "string") given = body.passcode.slice(0, 200);
  } catch {
    // an unreadable body counts as a wrong passcode
  }
  if (!given || !safeEqual(given, passcode)) {
    limiter.fail(address);
    await pause(400);
    return json({ detail: "That passcode is not right.", code: "passcode" }, 401);
  }
  limiter.clear(address);
  return json({ authed: true, required: true }, 200, { "Set-Cookie": cookieHeader(sessionValue()) });
}

/** Sign out on this device. */
export async function DELETE(request) {
  if (!sameOrigin(request)) return json({ detail: "This request did not come from the app.", code: "origin" }, 403);
  return json({ authed: false }, 200, { "Set-Cookie": cookieHeader("") });
}
