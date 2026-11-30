function isSameLocalOrigin(origin, target) {
  try {
    const source = new URL(origin);
    const local = new Set(["localhost", "127.0.0.1", "[::1]"]);
    return (
      local.has(source.hostname) &&
      local.has(target.hostname) &&
      source.protocol === target.protocol &&
      source.port === target.port
    );
  } catch {
    return false;
  }
}

const allowed = [
  ["GET", /^students$/],
  ["POST", /^students\/[a-f0-9-]{36}\/resend$/],
  ["GET", /^training(\/submissions)?$/],
  ["PUT", /^training\/weeks\/\d{1,2}$/],
  ["PUT", /^training\/submissions\/[a-f0-9-]{36}$/],
  ["POST", /^training\/images$/],
  ["POST", /^training\/submissions\/[a-f0-9-]{36}\/mark$/],
  ["GET", /^campaigns(\/readiness)?$/],
  ["GET", /^leads\/by-niche(\/[a-z_]+)?$/],
  ["POST", /^campaigns(\/draft)?$/],
  ["GET", /^campaigns\/[a-f0-9]{12}(\/leads)?$/],
  ["PUT", /^campaigns\/[a-f0-9]{12}$/],
  ["DELETE", /^campaigns\/[a-f0-9]{12}$/],
  ["POST", /^campaigns\/[a-f0-9]{12}\/(status|discover)$/],
  ["GET", /^engine\/(state|leads|tracker)$/],
  ["GET", /^engine\/leads\/\w+\/preview$/],
  ["PUT", /^engine\/(settings|plan|followups\/settings|leads\/\w+\/status)$/],
  ["GET", /^engine\/followups(\/\w+)?$/],
  ["GET", /^tiktok(\/profiles)?$/],
  ["POST", /^tiktok\/(search|connect\/start|disconnect)$/],
  ["PUT", /^tiktok\/profiles\/[\w.]+$/],
  ["GET", /^facebook(\/pages)?$/],
  ["POST", /^facebook\/search$/],
  ["GET", /^linkedin(\/prospects)?$/],
  ["POST", /^linkedin\/prospects$/],
  ["PUT", /^linkedin\/prospects\/\d+$/],
  ["DELETE", /^linkedin\/prospects\/\d+$/],
  ["PUT", /^facebook\/pages\/[\w.:\-]+$/],
  ["POST", /^engine\/(run|suppress|check-replies|test)$/],
  ["GET", /^followups\/sequence$/],
  ["PUT", /^followups\/sequence$/],
  ["GET", /^mail\/mailboxes$/],
  ["PUT", /^mail\/mailboxes\/\w+$/],
  ["DELETE", /^mail\/mailboxes\/\w+$/],
  ["POST", /^mail\/(google\/start|zoho|zoho\/start|send)$/],
];

async function proxy(request, context) {
  const { path } = await context.params;
  const endpoint = path.join("/");
  if (
    !allowed.some(
      ([method, expression]) =>
        method === request.method && expression.test(endpoint),
    )
  ) {
    return Response.json({ detail: "Not found." }, { status: 404 });
  }
  const url = new URL(request.url);
  const origin = request.headers.get("origin");
  // This is a local, single-owner app. Do not expose this BFF without adding user authentication.
  if (
    !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) ||
    (origin && !isSameLocalOrigin(origin, url))
  ) {
    return Response.json(
      { detail: "Use the local dashboard to access this workspace." },
      { status: 403 },
    );
  }
  if (!process.env.DASHBOARD_API_TOKEN) {
    return Response.json(
      { detail: "Run scripts/setup_env.py to configure the local dashboard." },
      { status: 503 },
    );
  }
  try {
    const response = await fetch(
      `${process.env.BACKEND_URL || "http://127.0.0.1:8001"}/${endpoint}${url.search}`,
      {
        method: request.method,
        headers: {
          "Content-Type": "application/json",
          "X-Dashboard-Token": process.env.DASHBOARD_API_TOKEN,
        },
        body: request.method === "GET" ? undefined : await request.text(),
        signal: AbortSignal.timeout(40000),
        cache: "no-store",
      },
    );
    return new Response(await response.text(), {
      status: response.status,
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      },
    });
  } catch {
    return Response.json(
      { detail: "FastAPI is not reachable. Start the backend on port 8001." },
      { status: 503 },
    );
  }
}

export {
  proxy as GET,
  proxy as PUT,
  proxy as POST,
  proxy as PATCH,
  proxy as DELETE,
};
