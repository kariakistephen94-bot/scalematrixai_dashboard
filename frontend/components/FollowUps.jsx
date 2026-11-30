"use client";

import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { outreachApi } from "../lib/outreach";
import { Badge } from "./ui";
import EmailFollowUps from "./EmailFollowUps";

const zone = "Africa/Lagos";
const dayFmt = new Intl.DateTimeFormat("en-GB", { timeZone: zone, weekday: "short", day: "numeric", month: "short" });
const timeFmt = new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit", hour12: false });
const dayLabel = (ms) => (ms ? dayFmt.format(new Date(ms)) : "—");
const timeLabel = (ms) => (ms ? timeFmt.format(new Date(ms)) : "");
const isoDay = (iso) => dayFmt.format(new Date(`${iso}T12:00:00Z`));

const STATES = {
  scheduled: ["Scheduled", "purple"],
  due: ["Due now", "purple"],
  complete: ["All 3 sent", "green"],
  replied: ["Replied, stopped", "green"],
  opted_out: ["Opted out", "red"],
  not_started: ["Not messaged yet", "neutral"],
};

const FILTERS = [
  ["active", "Active"],
  ["not_started", "Not messaged yet"],
  ["complete", "Finished"],
  ["replied", "Replied"],
  ["opted_out", "Opted out"],
  ["all", "All"],
];

const RULES = [
  "A follow-up goes out only if the business has not replied. A real reply stops the whole sequence at once.",
  "Automatic replies (\"we'll get back to you\") are ignored: the sequence carries on.",
  "Anyone who says stop is never messaged again.",
  "Days are counted from the first message, not from the previous follow-up.",
  "Messages go out Monday to Friday, 09:00 to 17:30 Lagos time, one at a time at each WhatsApp account's pace. A follow-up due on a weekend goes out Monday morning.",
  "On a follow-up day, only follow-ups go out. No new business is messaged that day, in any campaign. A follow-up day is any day a follow-up is due or has gone out.",
  "Follow-ups count toward the campaign's daily limit.",
  "The greeting always matches the time it is sent: good morning, afternoon or evening.",
];

function StepCell({ step, paused, state, windowStart }) {
  if (step.status === "sent") {
    return (
      <div className="fu-step sent">
        <strong>Sent</strong>
        <small>{dayLabel(step.sentAt)} {timeLabel(step.sentAt)}</small>
      </div>
    );
  }
  if (step.status === "cancelled") return <div className="fu-step muted">—</div>;
  if (state === "not_started") {
    return (
      <div className="fu-step muted">
        <small>{step.days} days after the first message</small>
      </div>
    );
  }
  const when = step.sendFrom ?? step.dueAt;
  const late = step.status === "next" && state === "due";
  return (
    <div className={`fu-step ${step.status === "next" ? "next" : "later"}`}>
      <strong>{late && !paused ? "Due now" : dayLabel(when)}</strong>
      <small>
        {paused ? "on hold · " : ""}
        {late && !paused ? "going out in turn" : `from ${timeLabel(when) || windowStart}`}
      </small>
    </div>
  );
}

function Detail({ id }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    outreachApi(`followups/${id}`)
      .then((d) => live && setDetail(d))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [id]);
  if (error) return <div className="error-box">{error}</div>;
  if (!detail) return <div className="ob-empty">Loading…</div>;
  return (
    <div className="fu-detail">
      {detail.steps.map((s) => (
        <div key={s.n} className={`fu-msg ${s.status}`}>
          <div className="fu-msg-head">
            <strong>Follow-up {s.n}</strong>
            <small>day {s.days}</small>
            {s.status === "sent" && <Badge tone="green">Sent {dayLabel(s.sentAt)} {timeLabel(s.sentAt)}</Badge>}
            {s.status === "next" && <Badge tone="purple">Next · from {dayLabel(s.sendFrom)} {timeLabel(s.sendFrom)}</Badge>}
            {s.status === "later" && s.sendFrom && <Badge>From {dayLabel(s.sendFrom)} {timeLabel(s.sendFrom)}</Badge>}
            {s.status === "cancelled" && <Badge>Cancelled</Badge>}
          </div>
          <p>{s.text}</p>
        </div>
      ))}
    </div>
  );
}

function WhatsAppFollowUps({ notify }) {
  const [data, setData] = useState(null);
  const [seq, setSeq] = useState(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("active");
  const [campaign, setCampaign] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(null);
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState("");
  const limit = 25;

  const load = useCallback(async () => {
    const params = new URLSearchParams({ status, limit: String(limit), offset: String(offset) });
    if (campaign) params.set("campaign", campaign);
    if (q.trim()) params.set("q", q.trim());
    const [list, sequence] = await Promise.allSettled([outreachApi(`followups?${params}`), api("followups/sequence")]);
    if (list.status === "fulfilled") {
      setData(list.value);
      setError("");
    } else setError(list.reason?.message || "The follow-up schedule is unavailable.");
    if (sequence.status === "fulfilled") setSeq(sequence.value);
  }, [status, campaign, q, offset]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 20000);
    return () => clearInterval(timer);
  }, [load]);

  async function toggle() {
    const turningOn = data.paused;
    if (turningOn) {
      const waiting = data.counts.scheduled + data.counts.due;
      if (!window.confirm(`Turn follow-ups on? ${waiting} businesses have follow-ups lined up, exactly as scheduled below. Nothing goes out outside the sending window.`)) return;
    }
    setBusy("toggle");
    try {
      await outreachApi("control", { method: "POST", body: JSON.stringify({ action: turningOn ? "resume_followups" : "pause_followups" }) });
      notify?.(turningOn ? "Follow-ups are on." : "Follow-ups are off. Nothing will be sent until you turn them on.");
      await load();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setBusy("");
    }
  }

  async function saveWording(event) {
    event.preventDefault();
    setBusy("save");
    try {
      const result = await api("followups/sequence", {
        method: "PUT",
        body: JSON.stringify({ messages: editing.messages, days: editing.days.map(Number) }),
      });
      notify?.(`Saved. ${result.businesses_updated} businesses waiting for a follow-up now have the new wording.`);
      setEditing(null);
      await load();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setBusy("");
    }
  }

  if (!data && !error) return <div className="panel ob-loading">Loading follow-ups…</div>;
  if (!data) return <div className="error-box">{error}</div>;

  const { paused, counts, calendar } = data;
  const windowOf = (id) => (data.campaigns.find((c) => c.id === id)?.window || "09:00-17:30").split("-")[0];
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
          <Badge tone={paused ? "neutral" : "green"}>{paused ? "Follow-ups are off" : "Follow-ups are on"}</Badge>
          <p>
            {paused
              ? "Nothing is being followed up right now, so new businesses are being messaged as normal. Check the schedule below, then turn follow-ups on."
              : "Follow-ups go out automatically as scheduled below, inside the sending window."}
          </p>
          {!paused && (
            <p>
              <Badge tone={data.followUpDayToday ? "purple" : "green"}>{data.followUpDayToday ? "Today is a follow-up day" : "Today is a new-business day"}</Badge>{" "}
              {data.followUpDayToday ? "Only follow-ups are going out. No new businesses are messaged today." : "No follow-ups are due, so new businesses are being messaged."}
            </p>
          )}
        </div>
        <button className={paused ? "button" : "button secondary"} disabled={busy === "toggle"} onClick={toggle}>
          {paused ? "Turn follow-ups on" : "Turn follow-ups off"}
        </button>
      </section>

      {data.legacy.overdue > 0 && !data.legacy.enabled && (
        <section className="panel ob-pad fu-note">
          <strong>Old solar list: {data.legacy.overdue} follow-ups are overdue, and none will be sent.</strong>
          <small> That list is switched off, so it is not part of this schedule.</small>
        </section>
      )}

      <section className="panel ob-pad">
        <div className="fu-head">
          <div>
            <h3>How it works</h3>
            <small>
              Every business gets the same {seq?.days?.length || 3} follow-ups, counted from the first message. Shown here for a sample business, in your own words.
            </small>
          </div>
          {seq && !editing && (
            <button className="button secondary" onClick={() => setEditing({ messages: [...seq.messages], days: [...seq.days] })}>
              Edit wording and days
            </button>
          )}
        </div>

        {seq && !editing && (
          <div className="fu-timeline">
            {[{ label: "First message", day: 0, text: seq.examples[0] }, ...seq.messages.map((_, i) => ({ label: `Follow-up ${i + 1}`, day: seq.days[i], text: seq.examples[i + 1] }))].map((s, i) => (
              <div key={i} className={`fu-card ${i === 0 ? "first" : ""}`}>
                <div className="fu-card-head">
                  <strong>{s.label}</strong>
                  <Badge tone={i === 0 ? "green" : "purple"}>{i === 0 ? "Day 0" : `Day ${s.day}`}</Badge>
                </div>
                <p>{s.text}</p>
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
                  <input
                    type="number"
                    min={1}
                    max={30}
                    value={editing.days[i]}
                    onChange={(e) => setEditing({ ...editing, days: editing.days.map((d, j) => (j === i ? e.target.value : d)) })}
                  />
                </span>
                <textarea
                  rows={5}
                  maxLength={1200}
                  value={text}
                  onChange={(e) => setEditing({ ...editing, messages: editing.messages.map((t, j) => (j === i ? e.target.value : t)) })}
                />
              </label>
            ))}
            <small>
              Use {"{business_nitche}"} for the business type (for example "med spa"), {"{business}"} for its name and {"{city}"}. Start with "Hello, good morning!" and the greeting adjusts to the time it is sent. Saving updates every business that has not had that message yet, and never changes a message already sent.
            </small>
            <div className="ob-row">
              <button className="button" type="submit" disabled={busy === "save"}>Save for all campaigns</button>
              <button className="button secondary" type="button" onClick={() => setEditing(null)}>Cancel</button>
            </div>
          </form>
        )}

        <ul className="fu-rules">
          {RULES.map((rule) => (
            <li key={rule}>{rule}</li>
          ))}
        </ul>
      </section>

      <div className="stat-grid ob-stats">
        {stat("Scheduled", counts.scheduled, "waiting for their day")}
        {stat("Due now", counts.due, "going out in turn")}
        {stat("Follow-ups sent", data.sentTotal, "so far")}
        {stat("Replied, stopped", counts.replied + counts.opted_out, `${counts.opted_out} opted out`)}
        {stat("Finished all 3", counts.complete, "sequence complete")}
        {stat("Not messaged yet", counts.not_started, "first message pending")}
      </div>

      <section className="panel ob-pad">
        <h3>The next two weeks</h3>
        <small>
          A follow-up day is a day with follow-ups to send. On those days only follow-ups go out and no new businesses are messaged. Every other sending day is a new-business day.
          {paused ? " This applies once follow-ups are on." : ""}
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
        <small>Based on the businesses already messaged. Each new batch adds its own follow-up days later.</small>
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
          <select value={campaign} onChange={(e) => { setCampaign(e.target.value); setOffset(0); }} aria-label="Campaign">
            <option value="">All campaigns</option>
            {data.campaigns.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
          <input placeholder="Search business, city or number" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        </div>
        {data.items.length === 0 ? (
          <div className="ob-empty">Nothing here yet.</div>
        ) : (
          <div className="table-scroll">
            <table className="ob-table fu-table">
              <thead>
                <tr>
                  <th>Business</th>
                  <th>First message</th>
                  <th>Follow-up 1</th>
                  <th>Follow-up 2</th>
                  <th>Follow-up 3</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => {
                  const [label, tone] = STATES[item.state] || [item.state, "neutral"];
                  const onHold = paused && (item.state === "scheduled" || item.state === "due");
                  return (
                    <Fragment key={item.id}>
                      <tr className="fu-row" onClick={() => setOpen(open === item.id ? null : item.id)}>
                        <td>
                          <strong>{item.name}</strong>
                          <small>{item.campaign}</small>
                        </td>
                        <td>
                          {item.firstContactedAt ? (
                            <div className="fu-step sent"><strong>Sent</strong><small>{dayLabel(item.firstContactedAt)} {timeLabel(item.firstContactedAt)}</small></div>
                          ) : (
                            <div className="fu-step muted"><small>queued</small></div>
                          )}
                        </td>
                        {item.steps.map((step) => (
                          <td key={step.n}>
                            <StepCell step={step} paused={paused} state={item.state} windowStart={windowOf(item.campaignId)} />
                          </td>
                        ))}
                        <td><Badge tone={onHold ? "neutral" : tone}>{onHold ? "On hold" : label}</Badge></td>
                      </tr>
                      {open === item.id && (
                        <tr className="fu-open">
                          <td colSpan={6}><Detail id={item.id} /></td>
                        </tr>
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

export default function FollowUps({ notify }) {
  const [channel, setChannel] = useState("whatsapp");
  return (
    <div className="fu-channels">
      <div className="tabs ob-tabs" role="tablist" aria-label="Channel">
        {[["whatsapp", "WhatsApp"], ["email", "Email"]].map(([value, text]) => (
          <button key={value} role="tab" aria-selected={channel === value} className={channel === value ? "active" : ""} onClick={() => setChannel(value)}>
            {text}
          </button>
        ))}
      </div>
      {channel === "whatsapp" ? <WhatsAppFollowUps notify={notify} /> : <EmailFollowUps notify={notify} />}
    </div>
  );
}
