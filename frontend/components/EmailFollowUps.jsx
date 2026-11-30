"use client";

import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { Badge } from "./ui";

const zone = "Africa/Lagos";
const dayFmt = new Intl.DateTimeFormat("en-GB", { timeZone: zone, weekday: "short", day: "numeric", month: "short" });
const timeFmt = new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit", hour12: false });
const dayLabel = (iso) => (iso ? dayFmt.format(new Date(iso)) : "—");
const timeLabel = (iso) => (iso ? timeFmt.format(new Date(iso)) : "");
const isoDay = (day) => dayFmt.format(new Date(`${day}T12:00:00Z`));
const COUNTRIES = { ae: "UAE", qa: "Qatar", it: "Italy", uk: "UK", us: "US", ca: "Canada" };

const STATES = {
  scheduled: ["Scheduled", "purple"],
  due: ["Due now", "purple"],
  blocked: ["Can't send", "red"],
  complete: ["All 3 sent", "green"],
  replied: ["Replied, stopped", "green"],
  bounced: ["Bounced", "red"],
  opted_out: ["Opted out", "red"],
  expired: ["Too old", "neutral"],
  not_started: ["Not emailed yet", "neutral"],
  excluded: ["Skipped", "neutral"],
};

const FILTERS = [
  ["active", "Active"],
  ["not_started", "Not emailed yet"],
  ["complete", "Finished"],
  ["stopped", "Stopped"],
  ["all", "All"],
];

const RULES = [
  "A follow-up goes out only if the business has not replied. The mailbox's thread is checked again right before every follow-up, and a reply stops the whole sequence.",
  "Automatic replies (out of office, auto-acknowledgements) are ignored: the sequence carries on.",
  "Anyone who replies, even with \"no thanks\", is never emailed again. Bounced addresses are dropped.",
  "Each follow-up is a reply in the same email thread, sent from the same mailbox as the first email, so it reads as a continuation.",
  "Days are counted from the first email, but a follow-up never goes out sooner than 3 days after the previous one, so a business reached late is not hit twice in a row.",
  "Emails only go out inside the business hours of the business's own country. A follow-up due at night or on a weekend there waits for the next morning.",
  "On a follow-up day, only follow-ups go out. No new business is emailed that day. A follow-up day is any day a follow-up is due or has gone out.",
  "Follow-ups count toward the daily total, and are sent before new businesses.",
  "Every email is signed with your name and ends with the opt-out line. That line is added automatically and can't be edited away.",
  "A business first emailed more than three weeks ago is left alone.",
];

function StepCell({ step, on, state, reason }) {
  if (step.status === "sent") {
    return (
      <div className="fu-step sent">
        <strong>Sent</strong>
        <small>{dayLabel(step.sent_at)} {timeLabel(step.sent_at)}</small>
      </div>
    );
  }
  if (step.status === "cancelled" || state === "excluded") return <div className="fu-step muted">—</div>;
  if (state === "not_started") return <div className="fu-step muted"><small>{step.days} days after the first email</small></div>;
  if (state === "blocked") return <div className="fu-step muted"><small>{reason}</small></div>;
  if (!step.send_from) return <div className="fu-step muted"><small>{state === "expired" ? "too long ago" : "—"}</small></div>;
  return (
    <div className={`fu-step ${step.status === "next" ? "next" : "later"}`}>
      <strong>{dayLabel(step.send_from)}</strong>
      <small>{on ? "" : "on hold · "}from {timeLabel(step.send_from)}</small>
    </div>
  );
}

function Detail({ id }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api(`engine/followups/${id}`)
      .then((d) => live && setDetail(d))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [id]);
  if (error) return <div className="error-box">{error}</div>;
  if (!detail) return <div className="ob-empty">Loading…</div>;
  return (
    <div>
      <small>
        First email: <strong>{detail.first.subject}</strong> · {dayLabel(detail.first.at)} {timeLabel(detail.first.at)} · from {detail.mailbox || "—"} to {detail.email}
        {detail.reason ? ` · ${detail.reason}` : ""}
      </small>
      <div className="fu-detail">
        {detail.steps.map((s) => (
          <div key={s.n} className={`fu-msg ${s.status}`}>
            <div className="fu-msg-head">
              <strong>Follow-up {s.n}</strong>
              <small>day {s.days}</small>
              {s.status === "sent" && <Badge tone="green">Sent {dayLabel(s.sent_at)} {timeLabel(s.sent_at)}</Badge>}
              {s.status === "next" && s.send_from && <Badge tone="purple">Next · from {dayLabel(s.send_from)} {timeLabel(s.send_from)}</Badge>}
              {s.status === "later" && s.send_from && <Badge>From {dayLabel(s.send_from)} {timeLabel(s.send_from)}</Badge>}
              {s.status === "cancelled" && <Badge>Cancelled</Badge>}
            </div>
            <small>Subject: {s.subject}</small>
            <p>{s.body}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function EmailFollowUps({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("active");
  const [country, setCountry] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(null);
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState("");
  const limit = 25;

  const load = useCallback(async () => {
    const params = new URLSearchParams({ status, limit: String(limit), offset: String(offset) });
    if (country) params.set("country", country);
    if (q.trim()) params.set("q", q.trim());
    try {
      setData(await api(`engine/followups?${params}`));
      setError("");
    } catch (e) {
      setError(e.message || "The email follow-up schedule is unavailable.");
    }
  }, [status, country, q, offset]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 20000);
    return () => clearInterval(timer);
  }, [load]);

  async function save(body, done) {
    setBusy("save");
    try {
      await api("engine/followups/settings", { method: "PUT", body: JSON.stringify(body) });
      if (done) notify?.(done);
      await load();
      return true;
    } catch (e) {
      notify?.(e.message);
      return false;
    } finally {
      setBusy("");
    }
  }

  async function toggle() {
    if (!data.on) {
      const waiting = data.counts.scheduled + data.counts.due;
      if (!window.confirm(`Turn email follow-ups on? ${waiting} businesses have follow-ups lined up, exactly as scheduled below. Nothing goes out outside each country's business hours.`)) return;
    }
    await save({ on: !data.on }, data.on ? "Email follow-ups are off." : "Email follow-ups are on.");
  }

  async function saveWording(event) {
    event.preventDefault();
    if (await save({ messages: editing.messages, days: editing.days.map(Number) }, "Saved. The new wording is used for every follow-up not yet sent.")) setEditing(null);
  }

  if (!data && !error) return <div className="panel ob-loading">Loading email follow-ups…</div>;
  if (!data) return <div className="error-box">{error}</div>;

  const { on, counts, calendar, examples } = data;
  const maxDay = Math.max(1, ...calendar.map((d) => d.count));
  const stat = (title, value, sub) => (
    <div className="stat-card">
      <div><span>{title}</span></div>
      <strong>{value}</strong>
      <small>{sub}</small>
    </div>
  );
  const pages = Math.max(1, Math.ceil(data.total / limit));

  return (
    <div className="ob fu">
      {error && <div className="error-box">{error}</div>}

      <section className="panel ob-pad fu-bar">
        <div>
          <Badge tone={on ? "green" : "neutral"}>{on ? "Email follow-ups are on" : "Email follow-ups are off"}</Badge>
          <p>
            {on
              ? "Follow-ups go out automatically as scheduled below, inside each country's business hours."
              : "Nothing is being followed up by email right now, so new businesses are being emailed as normal. Check the schedule below, then turn follow-ups on."}
          </p>
          {on && !data.auto_send && <p><Badge tone="red">Email sending is off</Badge> Nothing goes out until you switch auto-send on in the Email Engine.</p>}
          {on && (
            <p>
              <Badge tone={data.followUpDayToday ? "purple" : "green"}>{data.followUpDayToday ? "Today is a follow-up day" : "Today is a new-business day"}</Badge>{" "}
              {data.followUpDayToday ? "Only follow-ups are going out. No new businesses are emailed today." : "No follow-ups are due, so new businesses are being emailed."}
            </p>
          )}
        </div>
        <button className={on ? "button secondary" : "button"} disabled={busy === "save"} onClick={toggle}>
          {on ? "Turn follow-ups off" : "Turn follow-ups on"}
        </button>
      </section>

      <section className="panel ob-pad">
        <div className="fu-head">
          <div>
            <h3>How it works</h3>
            <small>Every business gets the same 3 follow-ups, in the same email thread. Shown here for a sample business, in your own words.</small>
          </div>
          {!editing && (
            <button className="button secondary" onClick={() => setEditing({ messages: [...data.messages], days: [...data.days] })}>
              Edit wording and days
            </button>
          )}
        </div>

        {!editing && (
          <div className="fu-timeline">
            {examples.map((ex, i) => (
              <div key={i} className={`fu-card ${i === 0 ? "first" : ""}`}>
                <div className="fu-card-head">
                  <strong>{i === 0 ? "First email" : `Follow-up ${i}`}</strong>
                  <Badge tone={i === 0 ? "green" : "purple"}>{i === 0 ? "Day 0" : `Day ${data.days[i - 1]}`}</Badge>
                </div>
                <small>Subject: {ex.subject}</small>
                <p>{ex.body}</p>
              </div>
            ))}
          </div>
        )}

        {editing && (
          <form className="fu-edit" onSubmit={saveWording}>
            {editing.messages.map((text, i) => (
              <label className="field" key={i}>
                <span className="fu-edit-label">
                  Follow-up {i + 1}, sent on day
                  <input type="number" min={1} max={30} value={editing.days[i]} onChange={(e) => setEditing({ ...editing, days: editing.days.map((d, j) => (j === i ? e.target.value : d)) })} />
                </span>
                <textarea rows={7} maxLength={1500} value={text} onChange={(e) => setEditing({ ...editing, messages: editing.messages.map((t, j) => (j === i ? e.target.value : t)) })} />
              </label>
            ))}
            <small>
              Write only the message. Your name and the opt-out line are added for you. Placeholders: {"{greeting}"} ("Hi there,"), {"{name}"}, {"{city}"}, {"{singular}"} (for example "med spa"), {"{label}"} (for example "med spas"), {"{problem}"}, {"{fix}"}. Days must increase, for example 3, 7, 12.
            </small>
            <div className="ob-row">
              <button className="button" type="submit" disabled={busy === "save"}>Save</button>
              <button className="button secondary" type="button" onClick={() => setEditing(null)}>Cancel</button>
            </div>
          </form>
        )}

        <ul className="fu-rules">
          {RULES.map((rule) => <li key={rule}>{rule}</li>)}
        </ul>
      </section>

      <div className="stat-grid ob-stats">
        {stat("Scheduled", counts.scheduled, "waiting for their day")}
        {stat("Due now", counts.due, "going out in turn")}
        {stat("Follow-ups sent", data.sent_total, "so far")}
        {stat("Stopped", counts.replied + counts.bounced + counts.opted_out, `${counts.replied} replied · ${counts.bounced} bounced`)}
        {stat("Finished all 3", counts.complete, "sequence complete")}
        {stat("Not emailed yet", counts.not_started, "first email pending")}
      </div>

      {counts.blocked > 0 && (
        <section className="panel ob-pad fu-note">
          <strong>{counts.blocked} businesses can't be followed up right now.</strong>
          <small> Their mailbox was removed (for example the old Zoho one), is off or needs reconnecting, or their country is switched off. Open the "Active" list to see the reason for each.</small>
        </section>
      )}

      <section className="panel ob-pad">
        <h3>The next two weeks</h3>
        <small>
          On a follow-up day only follow-ups go out and no new businesses are emailed. Every other working day is a new-business day.
          {!on ? " This applies once follow-ups are on." : ""}
        </small>
        <div className="fu-days">
          {calendar.map((d) => (
            <div key={d.day} className="fu-day">
              <span>{isoDay(d.day)}{d.today ? " · today" : ""}</span>
              <div className="fu-bar-track">{d.kind === "followup" && d.count > 0 && <div style={{ width: `${(d.count / maxDay) * 100}%` }} />}</div>
              <strong className={`fu-kind ${d.kind}`}>
                {d.kind === "followup" ? `Follow-ups only${d.count ? ` · ${d.count}` : ""}` : d.kind === "new" ? "New businesses" : "No sending"}
              </strong>
            </div>
          ))}
        </div>
        <small>Based on the businesses already emailed, in Nigerian time. Each new batch adds its own follow-up days later.</small>
      </section>

      <section className="panel ob-pad">
        <h3>Schedule for each business</h3>
        <div className="tabs ob-tabs" role="tablist">
          {FILTERS.map(([value, text]) => (
            <button key={value} role="tab" aria-selected={status === value} className={status === value ? "active" : ""} onClick={() => { setStatus(value); setOffset(0); setOpen(null); }}>
              {text}
            </button>
          ))}
        </div>
        <div className="ob-row ob-toolbar">
          <select value={country} onChange={(e) => { setCountry(e.target.value); setOffset(0); }} aria-label="Country">
            <option value="">All countries</option>
            {Object.entries(COUNTRIES).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select>
          <input placeholder="Search business, city or email" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        </div>
        {data.items.length === 0 ? (
          <div className="ob-empty">Nothing here yet.</div>
        ) : (
          <div className="table-scroll">
            <table className="ob-table fu-table">
              <thead>
                <tr><th>Business</th><th>First email</th><th>Follow-up 1</th><th>Follow-up 2</th><th>Follow-up 3</th><th>Status</th></tr>
              </thead>
              <tbody>
                {data.items.map((item) => {
                  const [label, tone] = STATES[item.state] || [item.state, "neutral"];
                  const hold = !on && (item.state === "scheduled" || item.state === "due");
                  return (
                    <Fragment key={item.id}>
                      <tr className="fu-row" onClick={() => setOpen(open === item.id ? null : item.id)}>
                        <td>
                          <strong>{item.name}</strong>
                          <small>{COUNTRIES[item.country] || item.country} · {item.email}</small>
                        </td>
                        <td>
                          {item.first_email_at ? (
                            <div className="fu-step sent"><strong>Sent</strong><small>{dayLabel(item.first_email_at)} {timeLabel(item.first_email_at)}</small></div>
                          ) : (
                            <div className="fu-step muted"><small>queued</small></div>
                          )}
                        </td>
                        {item.steps.map((step) => (
                          <td key={step.n}><StepCell step={step} on={on} state={item.state} reason={item.reason} /></td>
                        ))}
                        <td><Badge tone={hold ? "neutral" : tone}>{hold ? "On hold" : label}</Badge></td>
                      </tr>
                      {open === item.id && (
                        <tr className="fu-open"><td colSpan={6}><Detail id={item.id} /></td></tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="ob-row fu-pager">
          <small>{data.total} businesses</small>
          <button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
          <small>Page {Math.floor(offset / limit) + 1} of {pages}</small>
          <button className="button secondary" disabled={offset + limit >= data.total} onClick={() => setOffset(offset + limit)}>Next</button>
        </div>
      </section>
    </div>
  );
}
