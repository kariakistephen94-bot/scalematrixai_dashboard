"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Search } from "lucide-react";
import { api } from "../lib/api";
import { Badge } from "./ui";

const when = (iso) => (iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");
const date = (seconds) => (seconds ? new Date(seconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "—");

const FILTERS = [
  ["ready", "Can be contacted"],
  ["manual", "Message by hand"],
  ["pushed", "Sent to campaigns"],
  ["contacted", "Contacted"],
  ["skip", "Skipped"],
  ["all", "All"],
];

function filterParams(filter) {
  if (filter === "ready") return { status: "new", contact: "contact" };
  if (filter === "manual") return { status: "new", contact: "manual" };
  if (filter === "all") return { status: "all" };
  return { status: filter };
}

function Account({ account, setup, onChange, notify }) {
  const [busy, setBusy] = useState(false);
  async function connect() {
    setBusy(true);
    try {
      const { url } = await api("tiktok/connect/start", { method: "POST", body: "{}" });
      window.location.href = url;
    } catch (error) {
      notify?.(error.message);
      setBusy(false);
    }
  }
  async function disconnect() {
    if (!window.confirm("Disconnect your TikTok account from this dashboard?")) return;
    setBusy(true);
    try {
      await api("tiktok/disconnect", { method: "POST", body: "{}" });
      notify?.("TikTok disconnected.");
      await onChange();
    } catch (error) {
      notify?.(error.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel ob-pad" style={{ display: "grid", gap: 10 }}>
      <div className="fu-head">
        <div>
          <h3>Your TikTok account</h3>
          <small>
            Connects your own account through TikTok's official login. It shows who is connected here and keeps a login the app can use for your own account later,
            for example posting your demo videos. It does not search for clients: finding businesses is the search below.
          </small>
        </div>
        {account.connected && <Badge tone="green">Connected</Badge>}
      </div>

      {account.connected && (
        <div style={{ display: "flex", gap: 14, alignItems: "center", flexWrap: "wrap" }}>
          {account.avatar_url && <img src={account.avatar_url} alt="" width={48} height={48} style={{ borderRadius: "50%" }} />}
          <div style={{ flex: 1, minWidth: 180 }}>
            <strong>{account.display_name || "TikTok account"}</strong>
            <br />
            <small>Connected {when(account.connected_at)} · login valid until {date(account.login_expires_at)}</small>
          </div>
          <button className="button secondary" onClick={disconnect} disabled={busy}>Disconnect</button>
        </div>
      )}

      {!account.connected && !setup.redirect_is_https && (
        <div className="tt-steps">
          <strong>TikTok's web login needs an https address, so a tunnel is needed for local use</strong>
          <ol>
            <li>Sign up free at <a href="https://ngrok.com" target="_blank" rel="noreferrer">ngrok.com</a>, install ngrok, and add your auth token once: <code>ngrok config add-authtoken …</code></li>
            <li>In the ngrok dashboard, under Domains, copy your free static domain (it looks like <code>something.ngrok-free.app</code>).</li>
            <li>In <code>backend/.env</code> set <code>TIKTOK_REDIRECT_URI=https://YOUR-DOMAIN/tiktok/callback</code> and restart the app.</li>
            <li>Run <code>./scripts/tiktok-tunnel.sh</code> and leave it running while you connect. Stop it afterwards: it opens this app's backend to the internet.</li>
            <li>Register that exact https address as the redirect address in TikTok (below).</li>
          </ol>
          <small>The first time, ngrok may show a "visit site" warning page: click through it once.</small>
        </div>
      )}

      {account.connected ? null : !account.ready ? (
        <div className="tt-steps">
          <strong>Set up the connection (one time)</strong>
          <ol>
            <li>Create an app at <a href={setup.console} target="_blank" rel="noreferrer">developers.tiktok.com/apps</a> and add the <b>Login Kit</b> product.</li>
            <li>Under Login Kit, register this redirect address exactly: <code>{setup.redirect_uri}</code> and the scope <code>{setup.scope}</code>.</li>
            <li>Copy the app's client key and secret into <code>backend/.env</code> as {setup.needs.map((name, i) => <span key={name}>{i > 0 && " and "}<code>{name}</code></span>)}, then restart the app.</li>
          </ol>
          <small>
            TikTok decides which redirect addresses it accepts. If it refuses a local address, use an https address that reaches this app (for example a tunnel) and set <code>TIKTOK_REDIRECT_URI</code> to match.
            New apps start in TikTok's sandbox, where only accounts you add as test users can sign in.
          </small>
        </div>
      ) : (
        <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
          <button className="button" onClick={connect} disabled={busy}>{busy ? "Opening TikTok…" : "Connect TikTok"}</button>
          <small>You sign in on TikTok's own page. This app never sees your password.</small>
        </div>
      )}
    </section>
  );
}

function Contacts({ p }) {
  const chips = [];
  if (p.wa_number) chips.push(<a key="w" href={`https://wa.me/${p.wa_number}`} target="_blank" rel="noreferrer"><Badge tone="green">WhatsApp {p.wa_number}</Badge></a>);
  else if (p.phone) chips.push(<Badge key="p">Phone {p.phone}</Badge>);
  if (p.email) chips.push(<a key="e" href={`mailto:${p.email}`}><Badge tone="purple">{p.email}</Badge></a>);
  if (p.website) chips.push(<a key="s" href={p.website} target="_blank" rel="noreferrer"><Badge>Website</Badge></a>);
  return chips.length ? <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>{chips}</div> : <small>No contact shown</small>;
}

export default function TikTok({ notify }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ niche: "", location: "", country: "NG" });
  const [searching, setSearching] = useState(false);
  const [result, setResult] = useState(null);
  const [filter, setFilter] = useState("ready");
  const [q, setQ] = useState("");
  const [list, setList] = useState({ total: 0, profiles: [] });
  const [offset, setOffset] = useState(0);
  const [note, setNote] = useState({});
  const limit = 25;

  const load = useCallback(async () => {
    try {
      setState(await api("tiktok"));
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, []);
  const loadList = useCallback(async () => {
    const params = new URLSearchParams({ ...filterParams(filter), limit: String(limit), offset: String(offset) });
    if (q.trim()) params.set("q", q.trim());
    try {
      setList(await api(`tiktok/profiles?${params}`));
    } catch (e) {
      setError(e.message);
    }
  }, [filter, q, offset]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    loadList();
  }, [loadList]);

  async function search(event) {
    event.preventDefault();
    setSearching(true);
    setResult(null);
    try {
      const out = await api("tiktok/search", { method: "POST", body: JSON.stringify({ ...form, queries: 3 }) });
      setResult(out);
      await Promise.all([load(), loadList()]);
    } catch (e) {
      setResult({ error: e.message });
    } finally {
      setSearching(false);
    }
  }

  async function update(handle, body, done) {
    try {
      await api(`tiktok/profiles/${encodeURIComponent(handle)}`, { method: "PUT", body: JSON.stringify(body) });
      if (done) notify?.(done);
      await Promise.all([load(), loadList()]);
    } catch (e) {
      notify?.(e.message);
    }
  }

  if (!state && !error) return <div className="panel ob-loading">Loading TikTok…</div>;
  if (!state) return <div className="error-box">{error}</div>;
  const { engine, account } = state;
  const c = engine.counts;
  const pages = Math.max(1, Math.ceil(list.total / limit));

  return (
    <div className="ob fu">
      {error && <div className="error-box">{error}</div>}
      <Account account={account} setup={account.setup} onChange={load} notify={notify} />

      <section className="panel ob-pad" style={{ display: "grid", gap: 10 }}>
        <div className="fu-head">
          <div>
            <h3>Find clients on TikTok</h3>
            <small>
              Searches for TikTok accounts of local businesses and reads what their bios show: a WhatsApp number, phone, email or website. TikTok only serves its pages to real
              browsers, so the search goes through a search API. Accounts with a way to reach them go to your campaigns; the rest are kept for you to message by hand.
            </small>
          </div>
          <Badge tone={engine.ready ? "green" : "red"}>{engine.ready ? `${engine.provider === "serper" ? "Serper" : "Brave"} · ${engine.budget_left} of ${engine.queries_per_day} searches left today` : "Search key missing"}</Badge>
        </div>

        {!engine.ready && (
          <div className="tt-steps">
            <strong>Add a search key (one time)</strong>
            <ol>
              <li>Create an API key at <a href="https://serper.dev" target="_blank" rel="noreferrer">serper.dev</a> (new accounts get free credits).</li>
              <li>Put it in <code>backend/.env</code> on the line <code>SERPER_API_KEY=</code>, then restart the app. Brave Search (<code>BRAVE_SEARCH_API_KEY</code>) works instead if you prefer it.</li>
            </ol>
            <small>Each search costs credit, so a daily limit (TIKTOK_QUERIES_PER_DAY, now {engine.queries_per_day}) keeps your credits from running out.</small>
          </div>
        )}

        <form onSubmit={search} style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "end" }}>
          <label className="field" style={{ flex: 1, minWidth: 180 }}>
            Kind of business
            <input list="tt-niches" value={form.niche} onChange={(e) => setForm({ ...form, niche: e.target.value })} placeholder="e.g. med spa" required minLength={2} />
            <datalist id="tt-niches">
              {state.niches.map((n) => <option key={n.key} value={n.label} />)}
            </datalist>
          </label>
          <label className="field" style={{ flex: 1, minWidth: 160 }}>
            City
            <input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} placeholder="e.g. Lagos" required minLength={2} />
          </label>
          <label className="field" style={{ width: 180 }}>
            Country
            <select value={form.country} onChange={(e) => setForm({ ...form, country: e.target.value })}>
              {state.countries.map((k) => <option key={k.code} value={k.code}>{k.name}</option>)}
            </select>
          </label>
          <button className="button" type="submit" disabled={searching || !engine.ready || engine.budget_left === 0}>
            {searching ? <><Loader2 className="spin" size={15} /> Searching…</> : <><Search size={15} /> Search TikTok</>}
          </button>
        </form>

        {result && (
          <div className={result.error && !result.queries ? "error-box" : "fu-note panel ob-pad"}>
            {result.queries > 0 && (
              <strong>
                {result.queries} searches · {result.found} accounts found · {result.new} new · {result.with_contact} with a way to contact them.
              </strong>
            )}
            {result.error && <div>{result.error}</div>}
          </div>
        )}
      </section>

      <div className="stat-grid ob-stats">
        <div className="stat-card"><div><span>Accounts found</span></div><strong>{c.total}</strong><small>all searches</small></div>
        <div className="stat-card"><div><span>Can be contacted</span></div><strong>{c.with_contact}</strong><small>WhatsApp, phone or email in the bio</small></div>
        <div className="stat-card"><div><span>Message by hand</span></div><strong>{c.manual}</strong><small>no contact shown</small></div>
        <div className="stat-card"><div><span>Sent to campaigns</span></div><strong>{c.pushed}</strong><small>now in WhatsApp or email</small></div>
        <div className="stat-card"><div><span>Contacted by hand</span></div><strong>{c.contacted}</strong><small>marked by you</small></div>
      </div>

      <section className="panel ob-pad">
        <h3>Accounts found</h3>
        <div className="tabs ob-tabs" role="tablist">
          {FILTERS.map(([value, text]) => (
            <button key={value} role="tab" aria-selected={filter === value} className={filter === value ? "active" : ""} onClick={() => { setFilter(value); setOffset(0); }}>{text}</button>
          ))}
        </div>
        <div className="ob-row ob-toolbar">
          <input placeholder="Search name, handle, bio or city" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        </div>
        {list.profiles.length === 0 ? (
          <div className="ob-empty">Nothing here yet. Run a search above.</div>
        ) : (
          <div className="table-scroll">
            <table className="ob-table fu-table">
              <thead>
                <tr><th>Account</th><th>Bio</th><th>Contact</th><th>Fit</th><th>Your notes</th><th></th></tr>
              </thead>
              <tbody>
                {list.profiles.map((p) => (
                  <tr key={p.handle}>
                    <td>
                      <strong>{p.name}</strong>
                      <small><a href={p.url} target="_blank" rel="noreferrer">@{p.handle}</a>{p.followers ? ` · ${p.followers.toLocaleString("en-GB")} followers` : ""}</small>
                      <small>{p.niche} · {p.location}</small>
                    </td>
                    <td style={{ maxWidth: 280 }}><small>{p.bio || "—"}</small></td>
                    <td><Contacts p={p} /></td>
                    <td><Badge tone={p.score >= 60 ? "green" : p.score >= 35 ? "purple" : "neutral"}>{p.score}</Badge></td>
                    <td>
                      <input
                        placeholder="Add a note"
                        value={note[p.handle] ?? p.note ?? ""}
                        onChange={(e) => setNote({ ...note, [p.handle]: e.target.value })}
                        onBlur={() => note[p.handle] !== undefined && note[p.handle] !== p.note && update(p.handle, { note: note[p.handle] })}
                      />
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        <a className="button secondary" href={p.url} target="_blank" rel="noreferrer">Open</a>
                        {p.status !== "contacted" && <button className="button secondary" onClick={() => update(p.handle, { status: "contacted" })}>Contacted</button>}
                        {p.status !== "skip" && <button className="button secondary" onClick={() => update(p.handle, { status: "skip" })}>Skip</button>}
                        {p.status !== "new" && <button className="button secondary" onClick={() => update(p.handle, { status: "new" })}>Reset</button>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="ob-row fu-pager">
          <small>{list.total} accounts</small>
          <button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
          <small>Page {Math.floor(offset / limit) + 1} of {pages}</small>
          <button className="button secondary" disabled={offset + limit >= list.total} onClick={() => setOffset(offset + limit)}>Next</button>
        </div>
        <small>TikTok only lets you message accounts that allow it. Contacting by hand means opening the account and sending a direct message yourself; the dashboard never sends anything on TikTok.</small>
      </section>

      {engine.runs.length > 0 && (
        <section className="panel ob-pad">
          <h3>Recent searches</h3>
          <div className="table-scroll">
            <table className="ob-table">
              <thead><tr><th>When</th><th>Searched for</th><th>Results</th><th>New accounts</th></tr></thead>
              <tbody>
                {engine.runs.map((r, i) => (
                  <tr key={i}>
                    <td>{when(r.at)}</td>
                    <td><small>{r.query}</small></td>
                    <td>{r.error ? <Badge tone="red">{r.error}</Badge> : r.results}</td>
                    <td>{r.error ? "—" : r.new_profiles}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
