"use client";
import { useCallback, useEffect, useState } from "react";
import { Loader2, Mail, Plus, Send, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import MailboxCards from "./MailboxCards";

const REGIONS = [
  ["com", "Zoho .com (US/global)"],
  ["eu", "Zoho .eu (Europe)"],
  ["in", "Zoho .in (India)"],
  ["au", "Zoho .com.au (Australia)"],
  ["jp", "Zoho .jp (Japan)"],
];
const blankZoho = { email: "", app_password: "", region: "com", label: "", from_name: "" };

export default function Mailboxes({ notify }) {
  const [data, setData] = useState({ mailboxes: [], google_ready: true, redirect_uri: "" });
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const [zoho, setZoho] = useState(blankZoho);
  const [test, setTest] = useState({ to: "", mailbox_id: "" });
  const [engine, setEngine] = useState(null);
  const [now, setNow] = useState(Date.now());

  const load = useCallback(async () => {
    try {
      setData(await api("mail/mailboxes"));
      api("engine/state").then(setEngine).catch(() => {});
    } catch (error) {
      setMessage(error.message);
    }
  }, []);

  useEffect(() => {
    load();
    const refresh = setInterval(load, 10000);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(refresh);
      clearInterval(tick);
    };
  }, [load]);

  async function run(key, fn, done) {
    setBusy(key);
    setMessage("");
    try {
      await fn();
      if (done) notify?.(done);
      await load();
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy("");
    }
  }

  const connectGmail = () =>
    run("gmail", async () => {
      const { url } = await api("mail/google/start", { method: "POST", body: "{}" });
      window.location.href = url;
    });

  const connectZohoOAuth = () =>
    run("zohoauth", async () => {
      const { url } = await api("mail/zoho/start", { method: "POST", body: JSON.stringify({ region: zoho.region }) });
      window.location.href = url;
    });

  const addZoho = (e) => {
    e.preventDefault();
    run("zoho", async () => {
      await api("mail/zoho", { method: "POST", body: JSON.stringify(zoho) });
      setZoho(blankZoho);
    }, "Zoho mailbox connected.");
  };

  const patch = (box, changes) => run(box.id, () => api(`mail/mailboxes/${box.id}`, { method: "PUT", body: JSON.stringify(changes) }));
  const remove = (box) => {
    if (!window.confirm(`Disconnect ${box.email}? Its saved credentials are deleted from this computer.`)) return;
    run(box.id, () => api(`mail/mailboxes/${box.id}`, { method: "DELETE" }), "Mailbox disconnected.");
  };
  const sendTest = (e) => {
    e.preventDefault();
    run("test", () => api("mail/send", {
      method: "POST",
      body: JSON.stringify({ to: test.to, mailbox_id: test.mailbox_id || null, subject: "Test email", body: "This is a test email sent from your ScaleMatrix dashboard. If you can read it, this mailbox works." }),
    }), `Test email sent to ${test.to}.`);
  };

  const total = data.mailboxes.reduce((n, b) => n + b.sent_today, 0);
  const cap = data.mailboxes.filter((b) => b.enabled && b.status === "connected").reduce((n, b) => n + b.daily_cap, 0);

  return (
    <div className="social-leads">
      <section className="social-hero">
        <div>
          <h2>Sending mailboxes</h2>
          <p>
            Connect as many Gmail accounts as you like through Google's sign-in (the app can only send, never read your inbox), plus a Zoho Mail address. Emails rotate across mailboxes that still have room today, each with its own daily cap.
          </p>
        </div>
      </section>
      <section className="social-stats">
        <div><span>Mailboxes</span><strong>{data.mailboxes.length}</strong></div>
        <div><span>Sent today</span><strong>{total}</strong></div>
        <div><span>Room today</span><strong>{Math.max(0, cap - total)}</strong></div>
      </section>

      <section className="panel" style={{ display: "grid", gap: 12 }}>
        <strong>Gmail</strong>
        {!data.google_ready && (
          <small>
            One-time setup: in Google Cloud Console enable the Gmail API, create an OAuth client of type "Web application" with the redirect URI{" "}
            <code>{data.redirect_uri}</code>, add your Gmail addresses as test users, then put GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in backend/.env and restart the backend.
          </small>
        )}
        <div>
          <button className="button" onClick={connectGmail} disabled={!data.google_ready || busy === "gmail"}>
            {busy === "gmail" ? <Loader2 className="spin" size={16} /> : <Plus size={16} />} Connect a Gmail account
          </button>
        </div>
        <small>Repeat for each Gmail account; pick a different Google account each time.</small>
      </section>

      <section className="panel" style={{ display: "grid", gap: 8 }}>
        <strong>Zoho Mail</strong>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <select value={zoho.region} onChange={(e) => setZoho({ ...zoho, region: e.target.value })}>
            {REGIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <button className="button" type="button" onClick={connectZohoOAuth} disabled={!data.zoho_ready || busy === "zohoauth"}>
            {busy === "zohoauth" ? <Loader2 className="spin" size={16} /> : <Plus size={16} />} Sign in with Zoho (recommended)
          </button>
        </div>
        {!data.zoho_ready && (
          <small>
            One-time setup: at api-console.zoho.com (use your region's console) add a "Server-based Application" with the redirect URI <code>{data.zoho_redirect_uri}</code>,
            then put ZOHO_CLIENT_ID and ZOHO_CLIENT_SECRET in backend/.env and restart the backend. This uses Zoho's mail API, so it works even when SMTP is blocked on the free plan.
          </small>
        )}
        <small>
          Or use SMTP instead: create an app password at accounts.zoho.com &gt; Security &gt; App Passwords, and make sure SMTP access is enabled for the mailbox. Zoho's free plan
          can block SMTP; if the login is rejected, that is usually why.
        </small>
        <form onSubmit={addZoho} style={{ display: "grid", gap: 8 }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input type="email" required placeholder="you@yourdomain.com" value={zoho.email} onChange={(e) => setZoho({ ...zoho, email: e.target.value })} style={{ flex: 2 }} />
            <input type="password" required autoComplete="new-password" placeholder="App password" value={zoho.app_password} onChange={(e) => setZoho({ ...zoho, app_password: e.target.value })} style={{ flex: 1 }} />
            <select value={zoho.region} onChange={(e) => setZoho({ ...zoho, region: e.target.value })}>
              {REGIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input placeholder="Sender name (optional)" value={zoho.from_name} onChange={(e) => setZoho({ ...zoho, from_name: e.target.value })} style={{ flex: 1 }} />
            <input placeholder="Label (optional)" value={zoho.label} onChange={(e) => setZoho({ ...zoho, label: e.target.value })} style={{ flex: 1 }} />
          </div>
          <button className="button secondary" type="submit" disabled={busy === "zoho"} style={{ justifySelf: "start" }}>
            {busy === "zoho" ? <Loader2 className="spin" size={16} /> : <Mail size={16} />} Connect Zoho
          </button>
        </form>
      </section>

      {message && <section className="panel"><small>{message}</small></section>}

      {data.mailboxes.length === 0 && <section className="panel"><p>No mailboxes connected yet.</p></section>}
      <MailboxCards
        boxes={data.mailboxes}
        schedule={engine?.mailbox_schedule}
        autoSend={engine?.auto_send}
        now={now}
        onPatch={(b, changes) => patch(b, changes)}
        onReconnect={(b) => (b.provider === "gmail" ? connectGmail() : connectZohoOAuth())}
        onRemove={remove}
      />

      {data.mailboxes.length > 0 && (
        <section className="panel">
          <form onSubmit={sendTest} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <strong>Send a test</strong>
            <input type="email" required placeholder="Send to (your own address)" value={test.to} onChange={(e) => setTest({ ...test, to: e.target.value })} style={{ flex: 1 }} />
            <select value={test.mailbox_id} onChange={(e) => setTest({ ...test, mailbox_id: e.target.value })}>
              <option value="">Auto (most room left)</option>
              {data.mailboxes.map((b) => <option key={b.id} value={b.id}>{b.email}</option>)}
            </select>
            <button className="button" type="submit" disabled={busy === "test"}>
              {busy === "test" ? <Loader2 className="spin" size={16} /> : <Send size={16} />} Send
            </button>
          </form>
        </section>
      )}
    </div>
  );
}
