"use client";
import { useCallback, useEffect, useState } from "react";
import { Eye, Loader2, MailCheck, Play, Power, Reply, Search } from "lucide-react";
import { api } from "../lib/api";
import { safeWebUrl } from "../lib/crm-display";
import MailboxCards from "./MailboxCards";

const FLAGS = { ae: "UAE", qa: "Qatar", it: "Italy", uk: "UK", us: "US", ca: "Canada" };
const STATUS = { new: "Queued", emailed: "Emailed", no_email: "No email", skip: "Skipped", bad: "Refused", pending: "Reading site" };

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function ago(iso) {
  if (!iso) return "";
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  if (m < 1440) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} d ago`;
}

export default function EmailEngine({ notify }) {
  const [tracker, setTracker] = useState({ sent: [], total: 0 });
  const [now, setNow] = useState(Date.now());
  const [view, setView] = useState("all");
  const [test, setTest] = useState({ to: "editme589@gmail.com", mailbox_id: "" });
  const [state, setState] = useState(null);
  const [data, setData] = useState({ total: 0, leads: [] });
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [country, setCountry] = useState("");
  const [profile, setProfile] = useState(null);
  const [suppress, setSuppress] = useState("");
  const [preview, setPreview] = useState(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams({ q, status, country, limit: "100" });
      const [s, d, t] = await Promise.all([api("engine/state"), api(`engine/leads?${params}`), api("engine/tracker?limit=200")]);
      setState(s);
      setData(d);
      setTracker(t);
      setProfile((p) => p || s.profile);
    } catch (error) {
      setMessage(error.message);
    }
  }, [q, status, country]);

  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 10000);
    return () => clearInterval(timer);
  }, [load]);

  async function act(key, path, options, done) {
    setBusy(key);
    setMessage("");
    try {
      const result = await api(path, options);
      if (done) notify?.(done);
      await load();
      return result;
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy("");
    }
  }

  const put = (body, done) => act("settings", "engine/settings", { method: "PUT", body: JSON.stringify(body) }, done);
  const saveProfile = (e) => {
    e.preventDefault();
    put({ profile }, "Sender profile saved.");
  };
  const putPlan = (body, done) => act("plan", "engine/plan", { method: "PUT", body: JSON.stringify(body) }, done);
  const toggleSend = () => put({ auto_send: !state.auto_send }, state.auto_send ? "Auto send is off." : "Auto send is on.");
  const toggleFind = () => put({ auto_find: !state.auto_find, ...(state.auto_find ? { auto_send: false } : {}) });
  async function show(lead) {
    setMessage("");
    try {
      setPreview({ ...(await api(`engine/leads/${lead.id}/preview`)), name: lead.name });
    } catch (error) {
      setMessage(error.message);
    }
  }
  const sendTest = async (e) => {
    e.preventDefault();
    const result = await act("test", "engine/test", { method: "POST", body: JSON.stringify({ to: test.to, mailbox_id: test.mailbox_id || null }) });
    if (result) notify?.(`Test email sent to ${result.to} from ${result.from}${result.tracked ? "." : ". Open tracking is off, so opens will not register."}`);
  };
  const addSuppress = async (e) => {
    e.preventDefault();
    const result = await act("suppress", "engine/suppress", { method: "POST", body: JSON.stringify({ emails: suppress.split(/[\s,;]+/).filter(Boolean) }) });
    if (result) {
      notify?.(`${result.added} address(es) will never be emailed.`);
      setSuppress("");
    }
  };

  if (!state) return <div className="social-leads"><section className="panel">{message || "Loading…"}</section></div>;
  const pct = Math.min(100, Math.round((state.found_today / state.target) * 100));
  const tr = state.tracking;
  const secondsLeft = state.next_send_at ? (new Date(state.next_send_at).getTime() - now) / 1000 : null;
  const sendLine = !state.auto_send
    ? "Auto send is off."
    : state.send_state === "full"
      ? "Every mailbox has reached today's cap. Sending resumes tomorrow."
      : state.send_state === "idle"
        ? "Nothing queued right now. Waiting for new leads."
        : state.send_state === "error"
          ? "The last send failed; retrying shortly."
          : secondsLeft === null
            ? "Starting up…"
            : secondsLeft > 0
              ? `Next email in ${clock(secondsLeft)}`
              : "Sending the next email now…";
  const rows = tracker.sent.filter((r) => (view === "opened" ? r.opens : view === "replied" ? r.replied_at : view === "bounced" ? r.bounced_at : true));

  return (
    <div className="social-leads">
      <section className="social-hero">
        <div>
          <h2>Email engine</h2>
          <p>
            Finds small businesses that could use AI automation in small cities across the US, UK and Canada (rotating city by city and niche by niche), reads the email they
            publish, and, when auto send is on, emails them from your connected mailboxes. It looks for at least {state.target} new emails a day.
          </p>
        </div>
        <button className="button" onClick={toggleSend} disabled={busy === "settings"}>
          {busy === "settings" ? <Loader2 className="spin" size={16} /> : <Power size={16} />} {state.auto_send ? "Turn off auto send" : "Turn on auto send"}
        </button>
      </section>

      <section className="social-stats">
        <div><span>Emails found today</span><strong>{state.found_today}<small>/ {state.target} target</small></strong><small>{pct}% of target{state.pairs_today >= state.max_pairs ? " · search budget used up for today" : ""}</small></div>
        <div><span>Sent today</span><strong>{state.emailed_today}<small>room for {state.send_room_today} more</small></strong><small>{state.mailboxes} mailbox(es) in rotation, each with a daily cap</small></div>
        <div><span>Queued to send</span><strong>{state.queued}</strong><small>{state.total} businesses · {state.with_email} of {state.goal} goal with email · {state.emailed} emailed</small></div>
      </section>

      {message && <section className="panel"><small>{message}</small></section>}

      <section className="panel" style={{ display: "grid", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", alignItems: "baseline" }}>
          <strong style={{ fontSize: 18 }}>{sendLine}</strong>
          <small>
            {state.emailed_today} sent today · room for {state.send_room_today} more · {state.queued} queued
            {state.send_room_today > 0 && state.queued > 0 ? ` · about ${Math.ceil((Math.min(state.send_room_today, state.queued) * 195) / 60)} min to finish today's batch` : ""}
          </small>
        </div>
        <div className="social-stats" style={{ margin: 0 }}>
          <div><span><MailCheck size={14} /> Sent</span><strong>{tr.sent}</strong></div>
          <div><span><Eye size={14} /> Opened</span><strong>{tr.opened}<small>{tr.sent ? `${Math.round((tr.opened / tr.sent) * 100)}%` : ""}</small></strong></div>
          <div><span><Reply size={14} /> Replied</span><strong>{tr.replied}<small>{tr.sent ? `${Math.round((tr.replied / tr.sent) * 100)}%` : ""}</small></strong></div>
          <div><span>Bounced</span><strong>{tr.bounced}</strong></div>
        </div>
        <MailboxCards boxes={state.mailbox_list || []} schedule={state.mailbox_schedule} autoSend={state.auto_send} now={now} />
        <form onSubmit={sendTest} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <strong>Send a tracked test now</strong>
          <input type="email" required value={test.to} onChange={(e) => setTest({ ...test, to: e.target.value })} placeholder="Your own address" style={{ flex: 1, minWidth: 200 }} />
          <select value={test.mailbox_id} onChange={(e) => setTest({ ...test, mailbox_id: e.target.value })}>
            <option value="">Auto (most room left)</option>
            {(state.mailbox_list || []).map((b) => <option key={b.id} value={b.id}>{b.email}</option>)}
          </select>
          <button className="button" type="submit" disabled={busy === "test"}>{busy === "test" ? <Loader2 className="spin" size={14} /> : <MailCheck size={14} />} Send test</button>
        </form>
        {!tr.opens_enabled && (
          <small>Open tracking is off: it needs a public https address for this backend. Set TRACKING_BASE_URL in backend/.env (for example an ngrok URL) and restart. Opens are approximate: some mail apps preload images and others block them.</small>
        )}
        {tr.no_reply_tracking.length > 0 && (
          <small>Replies cannot be seen for {tr.no_reply_tracking.join(", ")}. On the Mailboxes tab press "Reconnect to track replies" (it only lets the app see who wrote in the threads it started, never message text).</small>
        )}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {[["all", "All sent"], ["opened", "Opened"], ["replied", "Replied"], ["bounced", "Bounced"]].map(([v, l]) => (
            <button key={v} className={`button ${view === v ? "" : "secondary"}`} onClick={() => setView(v)}>{l}</button>
          ))}
          <button className="button secondary" onClick={() => act("replies", "engine/check-replies", { method: "POST" }, "Checked for replies.")} disabled={busy === "replies"}>
            {busy === "replies" ? <Loader2 className="spin" size={14} /> : <Reply size={14} />} Check replies now
          </button>
        </div>
        {rows.length === 0 && <small>{tracker.total === 0 ? "Nothing has been sent yet." : "No emails in this view yet."}</small>}
        {rows.map((r) => (
          <div key={r.id} style={{ display: "grid", gap: 2, paddingTop: 8, borderTop: "1px solid var(--line, rgba(128,128,128,.25))" }}>
            <strong>
              {r.name} · {r.email}
              {r.replied_at && <span> · Replied {ago(r.replied_at)}</span>}
              {!r.replied_at && r.bounced_at && <span> · Bounced</span>}
              {!r.replied_at && !r.bounced_at && r.opens > 0 && <span> · Opened{r.opens > 1 ? ` ${r.opens}×` : ""}</span>}
            </strong>
            <small>
              Sent {new Date(r.emailed_at).toLocaleString()} ({ago(r.emailed_at)}) from {r.mailbox}
              {r.first_open_at ? ` · first opened ${ago(r.first_open_at)}${r.opens > 1 ? `, last ${ago(r.last_open_at)}` : ""}` : tr.opens_enabled ? " · not opened yet" : ""}
              {r.auto_reply_at ? " · auto-reply received" : ""}
            </small>
            {r.reply_snippet && <small>“{r.reply_snippet}”</small>}
          </div>
        ))}
      </section>

      <section className="panel" style={{ display: "grid", gap: 10 }}>
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
          <label><input type="checkbox" checked={state.auto_find} onChange={toggleFind} /> Auto find leads</label>
          <button className="button secondary" onClick={() => act("run", "engine/run?pairs=2", { method: "POST" }, "Searching two more cities now.")} disabled={state.discovering || busy === "run"}>
            {state.discovering ? <Loader2 className="spin" size={16} /> : <Search size={16} />} {state.discovering ? "Searching…" : "Search now"}
          </button>
          <small>
            Searched {state.pairs_today} city/niche combinations today · emails found: {Object.entries(FLAGS).map(([code, name]) => `${name} ${state.by_country[code] ?? 0}`).join(", ")}
          </small>
        </div>
        {state.last_discovery && (
          <small>
            Last search: {state.last_discovery.searched.join("; ") || "nothing"} · {state.last_discovery.leads} businesses, {state.last_discovery.emails} new emails
            {state.last_discovery.error ? ` · ${state.last_discovery.error}` : ""}
          </small>
        )}
        {state.last_send && (
          <small>
            Last send: {state.last_send.ok ? `${state.last_send.name || ""} ${state.last_send.to} from ${state.last_send.from}` : `failed (${state.last_send.error})`}
          </small>
        )}
        {state.mailboxes === 0 && <small>No mailbox is connected, so nothing can send. Connect one on the Mailboxes tab.</small>}
        {state.mailboxes > 0 && state.mailboxes * 20 < state.target && <small>With {state.mailboxes} mailbox(es) at 20 a day you can send up to {state.mailboxes * 20} a day; connect more mailboxes to email everyone found.</small>}
      </section>

      {state.plan && <SendingPlan plan={state.plan} busy={busy === "plan"} onSave={putPlan} />}

      <section className="panel" style={{ display: "grid", gap: 8 }}>
        <strong>Sender name (needed before auto send can start)</strong>
        <small>Emails are signed with this name and end with a line that lets people opt out.</small>
        <form onSubmit={saveProfile} style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input placeholder="Your name" value={profile?.sender_name || ""} onChange={(e) => setProfile({ ...profile, sender_name: e.target.value })} style={{ flex: 1 }} />
          <button className="button secondary" type="submit" disabled={busy === "settings"}>Save</button>
        </form>
        {state.profile_problem && <small>{state.profile_problem}</small>}
      </section>

      <section className="panel" style={{ display: "grid", gap: 8 }}>
        <strong>Never email these ({state.suppressed})</strong>
        <small>Anyone who replies is added here automatically. Add other addresses yourself, for example if someone asks to stop by phone.</small>
        <form onSubmit={addSuppress} style={{ display: "flex", gap: 8 }}>
          <input placeholder="name@company.com, another@company.com" value={suppress} onChange={(e) => setSuppress(e.target.value)} style={{ flex: 1 }} />
          <button className="button secondary" type="submit" disabled={!suppress.trim()}>Add</button>
        </form>
      </section>

      <section className="panel" style={{ display: "grid", gap: 12 }}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search business, city, email" style={{ flex: 1, minWidth: 180 }} />
          <select value={country} onChange={(e) => setCountry(e.target.value)}>
            <option value="">All countries</option>
            {Object.entries(FLAGS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {Object.entries(STATUS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
        {data.leads.length === 0 && <p>No businesses yet. Turn on auto find or press Search now.</p>}
        {data.leads.map((l) => (
          <div key={l.id} style={{ display: "grid", gap: 3 }}>
            <strong>
              {l.name}
              {" · "}{l.city} ({FLAGS[l.country]}){" · "}{STATUS[l.status] || l.status}
            </strong>
            <small>
              {l.email ? <>{l.email} <em>({l.email_source || "listing"})</em></> : "No published email"}
              {l.owner ? ` · ${l.owner}` : ""}{l.phone ? ` · ${l.phone}` : ""}
              {safeWebUrl(l.website) && (<> · <a href={safeWebUrl(l.website)} target="_blank" rel="noreferrer">website</a></>)}
              {safeWebUrl(l.source_url) && (<> · <a href={safeWebUrl(l.source_url)} target="_blank" rel="noreferrer">found via {l.source}</a></>)}
              {l.emailed_at ? ` · sent ${new Date(l.emailed_at).toLocaleString()} from ${l.mailbox}` : ""}
            </small>
            {l.email && l.status !== "emailed" && (
              <div style={{ display: "flex", gap: 8 }}>
                <button className="button secondary" onClick={() => show(l)}><Play size={14} /> Preview email</button>
                <button className="button secondary" onClick={() => act(l.id, `engine/leads/${l.id}/status`, { method: "PUT", body: JSON.stringify({ status: l.status === "skip" ? "new" : "skip" }) })}>
                  {l.status === "skip" ? "Re-queue" : "Skip"}
                </button>
              </div>
            )}
          </div>
        ))}
        {data.total > data.leads.length && <small>Showing {data.leads.length} of {data.total}. Use the filters to narrow down.</small>}
      </section>

      {state.events.length > 0 && (
        <section className="panel" style={{ display: "grid", gap: 4 }}>
          <strong>Activity</strong>
          {state.events.map((e, i) => <small key={i}>{new Date(e.at).toLocaleTimeString()} · {e.message}</small>)}
        </section>
      )}

      {preview && (
        <section className="panel" style={{ display: "grid", gap: 8 }}>
          <strong>Preview for {preview.name} → {preview.to}</strong>
          <small>Subject: {preview.subject}</small>
          <pre style={{ whiteSpace: "pre-wrap", font: "inherit", fontSize: 13, margin: 0 }}>{preview.body}</pre>
          <button className="button secondary" onClick={() => setPreview(null)} style={{ justifySelf: "start" }}>Close</button>
        </section>
      )}
    </div>
  );
}

function SendingPlan({ plan, busy, onSave }) {
  const [daily, setDaily] = useState(plan.daily_limit);
  const [dayCap, setDayCap] = useState(plan.day_limit);
  useEffect(() => {
    setDaily(plan.daily_limit);
    setDayCap(plan.day_limit);
  }, [plan.daily_limit, plan.day_limit]);
  const { used } = plan;
  const sessions = [
    ["day", "Day session", "Countries that work during Nigeria's day"],
    ["night", "Night session", "Countries whose business hours fall in Nigeria's evening and night"],
  ];
  return (
    <section className="panel" style={{ display: "grid", gap: 12 }}>
      <strong>When emails go out</strong>
      <small>
        An email only goes out inside the business hours of the country it is going to (Monday to Friday, and Sunday to Thursday for Qatar). The times below are shown in Nigerian time. Each session paces itself, so the day and night sessions run at their own rhythm.
      </small>
      <div className="fu-day" style={{ gridTemplateColumns: "1fr" }}>
        <span>
          <strong>Sent today: {used.total} of {plan.daily_limit}</strong>
          <small> · day session {used.day} of {plan.day_limit} · night {used.night}</small>
        </span>
        <div className="fu-bar-track"><div style={{ width: `${Math.min(100, (used.total / Math.max(1, plan.daily_limit)) * 100)}%` }} /></div>
      </div>
      <form
        style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "end" }}
        onSubmit={(e) => {
          e.preventDefault();
          onSave({ daily_limit: Number(daily), day_limit: Number(dayCap) }, "Sending plan saved.");
        }}
      >
        <label className="field" style={{ width: 150 }}>
          Emails per day
          <input type="number" min={1} max={500} value={daily} onChange={(e) => setDaily(e.target.value)} />
        </label>
        <label className="field" style={{ width: 190 }}>
          At most in the day session
          <input type="number" min={0} max={500} value={dayCap} onChange={(e) => setDayCap(e.target.value)} />
        </label>
        <button className="button secondary" type="submit" disabled={busy}>Save</button>
        <small style={{ flex: 1, minWidth: 220 }}>Whatever the day session does not use is still available at night, so the daily total is always reached when there are leads.</small>
      </form>
      {sessions.map(([key, title, hint]) => (
        <div key={key}>
          <strong>{title}</strong> <small>{hint}</small>
          <div className="table-scroll">
            <table className="ob-table">
              <thead>
                <tr><th>Country</th><th>Their hours</th><th>In Nigerian time</th><th>Days</th><th>Queued</th><th>Sent today</th><th>On</th></tr>
              </thead>
              <tbody>
                {plan.countries.filter((c) => c.session === key).map((c) => (
                  <tr key={c.code}>
                    <td><strong>{c.name}</strong>{c.open_now && <small> · open now</small>}</td>
                    <td>{c.local_hours}</td>
                    <td>{c.nigeria_hours}</td>
                    <td>{c.days}</td>
                    <td>{c.queued}</td>
                    <td>{c.sent_today}</td>
                    <td>
                      <input type="checkbox" checked={c.enabled} disabled={busy} aria-label={`Email ${c.name}`} onChange={(e) => onSave({ countries: { [c.code]: e.target.checked } }, `${c.name} ${e.target.checked ? "on" : "off"}.`)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </section>
  );
}
