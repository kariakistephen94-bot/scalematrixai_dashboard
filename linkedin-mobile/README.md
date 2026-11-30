# LinkedIn tracker for your phone

A small, separate website for ticking LinkedIn steps (request sent, accepted, message sent, follow-ups, replies) from your phone. It uses the same tracker as the dashboard, so anything you tick here shows up on the dashboard's LinkedIn page and the other way round.

It never contacts LinkedIn. You send by hand and record each step here.

## How it fits together

```
phone browser  ->  this site (Next.js)  ->  dashboard backend (FastAPI, port 8001, on your laptop)
```

- The browser only talks to this site. This site forwards the LinkedIn tracker's endpoints to the backend and adds the backend token on the server side. The token is never sent to the browser.
- The backend runs on your laptop. A deployed copy of this site can only reach it through a public tunnel address. When the laptop is asleep or the tunnel is off, the site keeps working from the list saved on your phone and holds your changes until you press **Move to server**.

## Settings

Copy `.env.example` to `.env.local` and fill it in. Real `.env` files are ignored by git.

| Name | What it is |
| --- | --- |
| `LINKEDIN_SERVER_URL` | Where the backend is. Locally `http://127.0.0.1:8001`. Deployed: the tunnel's https address. |
| `LINKEDIN_SERVER_TOKEN` | The same value as `DASHBOARD_API_TOKEN` in `backend/.env`. |
| `APP_PASSCODE` | The passcode you type on your phone. Make it long (12 characters or more). |
| `COOKIE_SECRET` | Optional. A long random string that signs the session cookie. If empty, the key comes from the passcode. |

If `APP_PASSCODE` is empty, the site refuses every request that does not come from the computer it runs on. A deployed copy with no passcode is locked for everyone.

## Run it on your laptop

```
cd linkedin-mobile
npm install
cp .env.example .env.local   # then fill it in
npm run dev                  # http://127.0.0.1:3003
```

The backend must be running on port 8001 (the `backend` entry in `.claude/launch.json`). `npm test` runs the unit tests and `npm run build` makes the production build.

## Deploy it

It is a standard Next.js app, so any Next.js host works. On Vercel:

1. Import the repository and set the project's root directory to `linkedin-mobile`.
2. Add the settings above as environment variables. `APP_PASSCODE` is required.
3. Deploy, open the address on your phone, and enter the passcode. Add the page to your home screen if you like.

### Reaching the backend from the deployed site

The deployed site needs a public https address for the backend on your laptop. This repo already tunnels the backend with ngrok for TikTok login (see `scripts/tiktok-tunnel.sh`), and the same tunnel works here:

```
ngrok http --url=https://<your ngrok domain> 8001
```

Set `LINKEDIN_SERVER_URL=https://<your ngrok domain>` in the host's settings and redeploy.

While the tunnel runs, the internet can reach the backend. Every dashboard route still needs the backend token, but stop the tunnel when you are done for the day. The site does not need it to stay useful: with the tunnel off it works from the saved list and queues your changes.

## Working offline

- The last list and numbers loaded from the server are saved on the phone.
- When a change cannot reach the server (no connection, a timeout, or a server error), it is saved on the phone, shown in the list straight away, and a banner says "Server offline. N changes saved on this device".
- Once anything is waiting, later changes wait behind it so they arrive in the order you made them.
- The site checks every 20 seconds whether the server is back and tells you. It never sends the saved changes by itself.
- **Move to server** checks the server, sends the changes oldest first, and removes each one from the phone only after the server confirms it. Then it reloads the list.
- A change the server refuses (for example the person was deleted on the dashboard) stays on the phone with the reason shown, until you discard it.
- Each saved change keeps the time you tapped it, so the tracker's dates and daily counts stay true. Changes older than 30 days are recorded with the time they reach the server.
- A refusal from the server while you are online (a validation error) is shown as an error and is not saved for later.

Saved changes live in this browser's storage on this phone. Clearing the browser's site data, or using a private tab, removes them. The page itself still has to load from the site, so open it while you have a connection.

## Passcode and sessions

- The passcode is checked on the server with a constant-time comparison.
- A correct passcode sets a cookie that is httpOnly, SameSite=Lax, and Secure in production. It holds an expiry time and a signature, not the passcode. It lasts 30 days. Changing `APP_PASSCODE` or `COOKIE_SECRET` signs every device out.
- Five wrong passcodes from one address lock that address out for 15 minutes, and 40 wrong passcodes in total lock everyone out for 15 minutes. On a serverless host these counts are kept per running instance, so treat them as a brake and rely on a long passcode.

## Files

| Path | What it does |
| --- | --- |
| `app/api/linkedin/[[...path]]/route.js` | The proxy to the backend's LinkedIn endpoints. |
| `app/api/session/route.js` | Passcode check, sign in, sign out. |
| `lib/auth.mjs` | Cookie signing, the passcode gate, attempt limiting. |
| `lib/queue.mjs` | The offline queue and the Move to server replay. |
| `lib/steps.mjs` | Stage names, next-step buttons and due rules, matching the dashboard. |
| `components/Tracker.jsx` | The page. |
| `tests/` | Unit tests, run with `npm test`. |
