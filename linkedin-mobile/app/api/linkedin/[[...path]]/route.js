import { access } from "../../../../lib/auth.mjs";

export const dynamic = "force-dynamic";

// Only the LinkedIn tracker's own endpoints are forwarded. Anything else is a 404 here, whatever the backend offers.
const allowed = [
  ["GET", /^$/],
  ["GET", /^prospects$/],
  ["POST", /^prospects$/],
  ["PUT", /^prospects\/\d{1,12}$/],
  ["DELETE", /^prospects\/\d{1,12}$/],
];
const TIMEOUT_MS = 6000;
const MAX_BODY = 200000;

const json = (body, status) => Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
const offline = (detail) => json({ detail, code: "offline" }, 503);

async function proxy(request, context) {
  const { path = [] } = await context.params;
  const endpoint = path.join("/");
  if (!allowed.some(([method, expression]) => method === request.method && expression.test(endpoint))) {
    return json({ detail: "Not found." }, 404);
  }
  const gate = access(request);
  if (!gate.ok) return json({ detail: gate.detail, code: gate.code }, gate.status);

  const server = (process.env.LINKEDIN_SERVER_URL || "").replace(/\/+$/, "");
  const token = process.env.LINKEDIN_SERVER_TOKEN;
  if (!server || !token) return offline("This site is not connected to a server yet. Set LINKEDIN_SERVER_URL and LINKEDIN_SERVER_TOKEN.");

  let body;
  if (request.method !== "GET" && request.method !== "DELETE") {
    body = await request.text();
    if (body.length > MAX_BODY) return json({ detail: "That is too much to send at once." }, 413);
  }
  let response;
  let text;
  try {
    response = await fetch(`${server}/linkedin${endpoint ? `/${endpoint}` : ""}${new URL(request.url).search}`, {
      method: request.method,
      headers: {
        "Content-Type": "application/json",
        "X-Dashboard-Token": token,
        "ngrok-skip-browser-warning": "1", // a free ngrok tunnel otherwise answers with a warning page
      },
      body,
      signal: AbortSignal.timeout(TIMEOUT_MS),
      cache: "no-store",
      redirect: "manual",
    });
    text = await response.text();
  } catch {
    return offline("The server is not reachable. Your changes are kept on this device.");
  }
  // The backend refusing this app's token is a setup fault, not the user's: report it as the server being unavailable.
  if (response.status === 401 || response.status === 403) {
    return json({ detail: "The server did not accept this site's token. Check LINKEDIN_SERVER_TOKEN.", code: "offline" }, 502);
  }
  // A tunnel that is switched off answers with its own HTML page (often a 404). Only JSON can have come from the backend.
  if (!(response.headers.get("content-type") || "").includes("application/json")) {
    return offline("The server is not reachable. Your changes are kept on this device.");
  }
  return new Response(text, { status: response.status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as DELETE };
