"use client";

import { useCallback, useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import { Badge } from "./ui";

const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "");
const pct = (value) => (value === null || value === undefined ? "n/a" : `${value}%`);

const STAGES = [
  ["new", "To contact"],
  ["requested", "Request sent"],
  ["accepted", "Accepted"],
  ["messaged", "Message sent"],
  ["followup1", "Follow-up 1 sent"],
  ["followup2", "Follow-up 2 sent"],
  ["replied", "Replied"],
  ["call_booked", "Call booked"],
  ["pilot", "Pilot"],
  ["client", "Client"],
  ["not_interested", "Not interested"],
];
const STAGE_LABEL = Object.fromEntries(STAGES);
const STAGE_TONE = { replied: "green", call_booked: "green", pilot: "green", client: "green", not_interested: "red", accepted: "purple", messaged: "purple", followup1: "purple", followup2: "purple" };
const TABS = [["due", "Do next"], ["all", "Everyone"], ...STAGES];

// What you are waiting to do for someone, and the stage that doing it moves them to.
const DUE = {
  first_message: { text: "Send the first message", button: "Message sent", stage: "messaged" },
  followup1: { text: "Follow-up 1 is due", button: "Follow-up 1 sent", stage: "followup1" },
  followup2: { text: "Follow-up 2 is due", button: "Follow-up 2 sent", stage: "followup2" },
  book_call: { text: "Reply now and offer a day and time", button: "Call booked", stage: "call_booked" },
  withdraw: { text: "No answer in 3 weeks. Withdraw the request", button: "Close", stage: "not_interested" },
};

// The usual next step from each stage, shown as the row's main button when nothing is overdue.
function nextStep(p) {
  if (p.due) return DUE[p.due];
  if (p.stage === "new") return p.channel === "open" ? { button: "Message sent", stage: "messaged" } : { button: "Request sent", stage: "requested" };
  if (p.stage === "requested") return { button: "Accepted", stage: "accepted" };
  if (p.stage === "call_booked") return { button: "Pilot started", stage: "pilot" };
  if (p.stage === "pilot") return { button: "Became a client", stage: "client" };
  return null;
}

const canReply = (p) => ["requested", "accepted", "messaged", "followup1", "followup2"].includes(p.stage);

function Meter({ label, used, cap, note }) {
  const over = used >= cap;
  return (
    <div className="li-meter">
      <div>
        <span>{label}</span>
        <strong className={over ? "over" : ""}>
          {used} of {cap}
        </strong>
      </div>
      <div className="fu-bar-track">
        <div style={{ width: `${Math.min(100, (100 * used) / cap)}%`, background: over ? "#c2453d" : undefined }} />
      </div>
      <small>{over ? "Stop here. Sending more risks a restriction." : note}</small>
    </div>
  );
}

const EMPTY = { name: "", company: "", title: "", url: "", niche: "", location: "", channel: "connect" };

/** "Name, Company, Profile link" on each line. Commas inside a field are not supported; the link may be left out. */
function parseLines(text, shared) {
  return text
    .split("\n")
    .map((line) => line.split(/[,\t]/).map((part) => part.trim()))
    .filter((parts) => parts[0])
    .map(([name, company = "", url = ""]) => ({ ...shared, name, company, url }));
}

export default function LinkedIn({ notify }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("due");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [list, setList] = useState({ total: 0, prospects: [] });
  const [form, setForm] = useState(EMPTY);
  const [bulk, setBulk] = useState(false);
  const [lines, setLines] = useState("");
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState({});
  const limit = 25;

  const load = useCallback(async () => {
    try {
      setState(await api("linkedin"));
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, []);
  const loadList = useCallback(async () => {
    const params = new URLSearchParams({ stage: tab, limit: String(limit), offset: String(offset) });
    if (q.trim()) params.set("q", q.trim());
    try {
      setList(await api(`linkedin/prospects?${params}`));
    } catch (e) {
      setError(e.message);
    }
  }, [tab, q, offset]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    loadList();
  }, [loadList]);

  const refresh = () => Promise.all([load(), loadList()]);

  async function add(event) {
    event.preventDefault();
    const shared = { niche: form.niche, location: form.location, channel: form.channel };
    const prospects = bulk ? parseLines(lines, shared) : [form];
    if (!prospects.length) return;
    setSaving(true);
    try {
      const out = await api("linkedin/prospects", { method: "POST", body: JSON.stringify({ prospects }) });
      const skipped = out.skipped.length ? ` ${out.skipped.length} already tracked.` : "";
      notify?.(`${out.added.length} added.${skipped}`);
      setForm({ ...EMPTY, niche: form.niche, location: form.location, channel: form.channel });
      setLines("");
      setTab("new");
      setOffset(0);
      await refresh();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setSaving(false);
    }
  }

  async function update(id, body) {
    try {
      await api(`linkedin/prospects/${id}`, { method: "PUT", body: JSON.stringify(body) });
      await refresh();
    } catch (e) {
      notify?.(e.message);
    }
  }

  async function remove(p) {
    if (!window.confirm(`Remove ${p.name} from the tracker?`)) return;
    try {
      await api(`linkedin/prospects/${p.id}`, { method: "DELETE" });
      await refresh();
    } catch (e) {
      notify?.(e.message);
    }
  }

  if (!state && !error) return <div className="panel ob-loading">Loading LinkedIn…</div>;
  if (!state) return <div className="error-box">{error}</div>;
  const { limits, total, week, stages } = state;
  const pages = Math.max(1, Math.ceil(list.total / limit));
  const count = (key) => (key === "due" ? state.due_total : key === "all" ? state.people : stages[key]);
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  return (
    <div className="ob fu li">
      {error && <div className="error-box">{error}</div>}

      <section className="panel ob-pad">
        <div className="fu-head">
          <div>
            <h3>Today's sending</h3>
            <small>
              You send on LinkedIn by hand and tick each step here. LinkedIn does not publish its limits, so these are the cautious figures for a warmed-up profile. On a new
              profile, stay at half for the first three weeks.
            </small>
          </div>
        </div>
        <div className="li-meters">
          <Meter label="Connection requests today" used={limits.requests_today} cap={limits.requests_per_day} note="Spread them through the day." />
          <Meter label="Connection requests, last 7 days" used={limits.requests_week} cap={limits.requests_per_week} note="This is the limit LinkedIn enforces." />
          <Meter label="Open-profile messages today" used={limits.open_today} cap={limits.open_per_day} note="Free messages. They do not use up requests." />
        </div>
      </section>

      {state.advice.map((line) => (
        <div key={line} className="fu-note panel ob-pad">
          <strong>{line}</strong>
        </div>
      ))}

      <div className="stat-grid ob-stats">
        <div className="stat-card"><div><span>Requests sent</span></div><strong>{total.requests}</strong><small>{week.requests} in the last 7 days</small></div>
        <div className="stat-card"><div><span>Acceptance rate</span></div><strong>{pct(total.acceptance_rate)}</strong><small>{total.accepted} accepted · aim for 25% or more</small></div>
        <div className="stat-card"><div><span>Reply rate</span></div><strong>{pct(total.reply_rate)}</strong><small>{total.replied} of {total.messaged} messaged · aim for 6% or more</small></div>
        <div className="stat-card"><div><span>Calls booked</span></div><strong>{total.calls}</strong><small>{week.calls} in the last 7 days</small></div>
        <div className="stat-card"><div><span>Clients</span></div><strong>{total.clients}</strong><small>{total.pilots} pilots started</small></div>
      </div>

      <section className="panel ob-pad">
        <div className="fu-head">
          <div>
            <h3>Add people</h3>
            <small>Add someone when you find them, then tick each step as you do it on LinkedIn.</small>
          </div>
          <button type="button" className="button secondary" onClick={() => setBulk(!bulk)}>
            {bulk ? "Add one person" : "Paste a list"}
          </button>
        </div>
        <form onSubmit={add} className="li-form">
          {bulk ? (
            <label className="field li-wide">
              One person per line: Name, Company, Profile link
              <textarea rows={5} value={lines} onChange={(e) => setLines(e.target.value)} placeholder={"Ada Obi, Talent Co, https://www.linkedin.com/in/ada-obi\nBen Smit, Smit Recruitment"} required />
            </label>
          ) : (
            <>
              <label className="field">
                Name
                <input value={form.name} onChange={set("name")} required maxLength={120} />
              </label>
              <label className="field">
                Company
                <input value={form.company} onChange={set("company")} maxLength={120} />
              </label>
              <label className="field">
                Job title
                <input value={form.title} onChange={set("title")} placeholder="e.g. Founder" maxLength={120} />
              </label>
              <label className="field li-wide">
                Profile link
                <input value={form.url} onChange={set("url")} placeholder="https://www.linkedin.com/in/…" maxLength={300} />
              </label>
            </>
          )}
          <label className="field">
            Niche
            <input value={form.niche} onChange={set("niche")} placeholder="e.g. Recruitment" maxLength={80} />
          </label>
          <label className="field">
            Location
            <input value={form.location} onChange={set("location")} placeholder="e.g. Amsterdam" maxLength={80} />
          </label>
          <label className="field">
            How you reach them
            <select value={form.channel} onChange={set("channel")}>
              <option value="connect">Connection request</option>
              <option value="open">Open-profile message</option>
            </select>
          </label>
          <button className="button" type="submit" disabled={saving}>
            <Plus size={15} /> {bulk ? "Add list" : "Add person"}
          </button>
        </form>
      </section>

      <section className="panel ob-pad">
        <h3>People</h3>
        <div className="tabs ob-tabs" role="tablist">
          {TABS.map(([value, text]) => (
            <button key={value} role="tab" aria-selected={tab === value} className={tab === value ? "active" : ""} onClick={() => { setTab(value); setOffset(0); }}>
              {text} <span>{count(value)}</span>
            </button>
          ))}
        </div>
        <div className="ob-row ob-toolbar">
          <input placeholder="Search name, company, niche or location" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        </div>
        {list.prospects.length === 0 ? (
          <div className="ob-empty">
            {tab === "due" ? "Nothing is waiting on you. Send today's requests, or add more people above." : "Nobody here yet."}
          </div>
        ) : (
          <div className="table-scroll">
            <table className="ob-table fu-table">
              <thead>
                <tr><th>Person</th><th>Stage</th><th>Dates</th><th>Next step</th><th>Your notes</th><th></th></tr>
              </thead>
              <tbody>
                {list.prospects.map((p) => {
                  const step = nextStep(p);
                  return (
                    <tr key={p.id}>
                      <td>
                        <strong>{p.url ? <a href={p.url} target="_blank" rel="noreferrer">{p.name}</a> : p.name}</strong>
                        <small>{[p.title, p.company].filter(Boolean).join(" at ") || "No company"}</small>
                        <small>{[p.niche, p.location, p.channel === "open" ? "open profile" : ""].filter(Boolean).join(" · ")}</small>
                      </td>
                      <td>
                        <Badge tone={STAGE_TONE[p.stage] || "neutral"}>{STAGE_LABEL[p.stage]}</Badge>
                      </td>
                      <td>
                        {p.requested_at && <small>Requested {day(p.requested_at)}</small>}
                        {p.accepted_at && <small>Accepted {day(p.accepted_at)}</small>}
                        {p.messaged_at && <small>Messaged {day(p.messaged_at)}</small>}
                        {p.followup1_at && <small>Follow-up 1 {day(p.followup1_at)}</small>}
                        {p.followup2_at && <small>Follow-up 2 {day(p.followup2_at)}</small>}
                        {p.replied_at && <small>Replied {day(p.replied_at)}</small>}
                        {p.call_at && <small>Call booked {day(p.call_at)}</small>}
                        {!p.requested_at && !p.messaged_at && <small>Added {day(p.created_at)}</small>}
                      </td>
                      <td>
                        {p.due && <small className="li-due">{DUE[p.due].text}</small>}
                        <div className="li-actions">
                          {step && <button className="button" onClick={() => update(p.id, { stage: step.stage })}>{step.button}</button>}
                          {canReply(p) && <button className="button secondary" onClick={() => update(p.id, { stage: "replied" })}>They replied</button>}
                        </div>
                      </td>
                      <td>
                        <input
                          placeholder="Add a note"
                          aria-label={`Note for ${p.name}`}
                          value={note[p.id] ?? p.note ?? ""}
                          onChange={(e) => setNote({ ...note, [p.id]: e.target.value })}
                          onBlur={() => note[p.id] !== undefined && note[p.id] !== p.note && update(p.id, { note: note[p.id] })}
                        />
                      </td>
                      <td>
                        <div className="li-actions">
                          <select aria-label={`Change stage for ${p.name}`} value={p.stage} onChange={(e) => update(p.id, { stage: e.target.value })}>
                            {STAGES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                          </select>
                          <button className="icon-button" aria-label={`Remove ${p.name}`} onClick={() => remove(p)}>
                            <Trash2 size={16} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="ob-row fu-pager">
          <small>{list.total} people</small>
          <button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
          <small>Page {Math.floor(offset / limit) + 1} of {pages}</small>
          <button className="button secondary" disabled={offset + limit >= list.total} onClick={() => setOffset(offset + limit)}>Next</button>
        </div>
        <small>
          Follow-up 1 is due {state.followup_days[0]} days after the first message and follow-up 2 after {state.followup_days[1]}. The dashboard never sends anything on LinkedIn.
        </small>
      </section>
    </div>
  );
}
