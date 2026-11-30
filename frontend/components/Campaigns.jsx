"use client";
import { useCallback, useEffect, useState } from "react";
import {
  Loader2,
  Mail,
  MessageCircle,
  Pause,
  Play,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { api } from "../lib/api";
import { outreachApi } from "../lib/outreach";
import { safeWebUrl } from "../lib/crm-display";
import { Badge } from "./ui";
import CampaignForm from "./CampaignForm";

const TONE = { running: "green", paused: "neutral", draft: "neutral" };
const WA_LABEL = {
  none: "—",
  syncing: "Queued",
  new: "Queued",
  contacting: "Sending",
  contacted: "Messaged",
  replied: "Replied",
  opted_out: "Opted out",
  send_failed: "Failed",
  closed: "Closed",
};
const MAIL_LABEL = {
  none: "—",
  new: "Queued",
  emailed: "Emailed",
  replied: "Replied",
  bounced: "Bounced",
  bad: "Refused",
  skip: "Skipped",
};

function Funnel({ stats }) {
  const steps = [
    ["Found", stats.found],
    ["Reachable", stats.reachable],
    ["Messaged", stats.messaged],
    ["Replied", stats.replies],
  ];
  return (
    <div className="cp-funnel">
      {steps.map(([label, value]) => (
        <div key={label}>
          <strong>{value}</strong>
          <span>{label}</span>
        </div>
      ))}
    </div>
  );
}

function Readiness({ readiness, onNavigate, onResume, resuming }) {
  if (!readiness) return null;
  const wa = readiness.whatsapp;
  const items = [];
  if (!wa.linked)
    items.push({
      key: "link",
      text: "WhatsApp sending is not linked yet. Add OUTREACH_TOKEN to backend/.env (the outreach service DASHBOARD_TOKEN) and restart the backend.",
    });
  else if (wa.error) items.push({ key: "wa", text: wa.error });
  else if (wa.connected === 0)
    items.push({
      key: "wa",
      text: "No WhatsApp number is connected. Scan a QR code on the Outreach page.",
      go: "Outreach",
    });
  else if (wa.paused)
    items.push({
      key: "paused",
      text: "WhatsApp sending is switched off at the master level. Nothing sends until you resume it.",
      action: "Resume sending",
    });
  if (readiness.email.mailboxes === 0)
    items.push({
      key: "mail",
      text: "No mailbox is connected, so email campaigns cannot send yet.",
      go: "Mailboxes",
    });
  if (!readiness.sources.google_maps)
    items.push({
      key: "maps",
      text: "Lead coverage is limited to free sources (OpenStreetMap and web search). Add GOOGLE_MAPS_API_KEY to backend/.env for many more businesses with phone numbers.",
    });
  if (!items.length) return null;
  return (
    <section className="cp-notice" aria-label="Setup needed">
      {items.map((item) => (
        <div key={item.key}>
          <span>{item.text}</span>
          {item.go && (
            <button className="cp-link" onClick={() => onNavigate?.(item.go)}>
              Open {item.go}
            </button>
          )}
          {item.action && (
            <button className="button" onClick={onResume} disabled={resuming}>
              {item.action}
            </button>
          )}
        </div>
      ))}
    </section>
  );
}

function Detail({ id, readiness, notify, onChanged }) {
  const [data, setData] = useState(null);
  const [leads, setLeads] = useState({ total: 0, leads: [] });
  const [tab, setTab] = useState("leads");
  const [q, setQ] = useState("");
  const [channel, setChannel] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams({ q, limit: "100" });
      if (channel) params.set("channel", channel);
      const [detail, rows] = await Promise.all([
        api(`campaigns/${id}`),
        api(`campaigns/${id}/leads?${params}`),
      ]);
      setData(detail);
      setLeads(rows);
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, [id, q, channel]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 10000);
    return () => clearInterval(timer);
  }, [load]);

  if (!data) return <p className="cp-muted">{error || "Loading campaign…"}</p>;

  async function save(changes) {
    await api(`campaigns/${id}`, {
      method: "PUT",
      body: JSON.stringify(changes),
    });
    notify?.("Campaign saved. New messages use the updated copy.");
    await load();
    onChanged?.();
  }

  const preview = data.preview;
  return (
    <div className="cp-detail">
      <div className="cp-tabs" role="tablist">
        {[
          ["leads", `Leads (${leads.total})`],
          ["messages", "Messages"],
          ["settings", "Edit campaign"],
        ].map(([key, label]) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            className={tab === key ? "on" : ""}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>
      {error && <p className="cp-error">{error}</p>}

      {tab === "leads" && (
        <div>
          <div className="cp-toolbar">
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search name, phone, email or website"
              aria-label="Search leads"
            />
            <select
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
              aria-label="Filter by channel"
            >
              <option value="">All channels</option>
              <option value="whatsapp">WhatsApp only</option>
              <option value="email">Email only</option>
            </select>
          </div>
          {leads.leads.length === 0 ? (
            <p className="cp-muted">
              {data.searching
                ? "Searching for businesses now. Results appear here as they are found."
                : "No reachable businesses yet. Use “Find more leads” to search again."}
            </p>
          ) : (
            <div className="table-scroll">
              <table className="cp-table">
                <thead>
                  <tr>
                    <th>Business</th>
                    <th>Contact</th>
                    <th>WhatsApp</th>
                    <th>Email</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {leads.leads.map((l) => (
                    <tr key={l.id}>
                      <td>
                        <strong>{l.name}</strong>
                        <small>{l.address || l.city}</small>
                      </td>
                      <td>
                        <small>
                          {l.wa_number
                            ? `+${l.wa_number}`
                            : l.phone
                              ? `+${l.phone}`
                              : ""}
                        </small>
                        <small>{l.email}</small>
                      </td>
                      <td>
                        {l.wa_number ? (
                          <Badge
                            tone={
                              l.whatsapp === "replied"
                                ? "green"
                                : l.whatsapp === "send_failed"
                                  ? "red"
                                  : "neutral"
                            }
                          >
                            {WA_LABEL[l.whatsapp] || l.whatsapp}
                          </Badge>
                        ) : (
                          "—"
                        )}
                        {l.wa_number && l.whatsapp_followups > 0 && (
                          <small>
                            {l.whatsapp_followups}/3 follow-ups sent
                          </small>
                        )}
                        {l.wa_number && l.whatsapp_auto_at && (
                          <small>Automated reply (ignored)</small>
                        )}
                      </td>
                      <td>
                        {l.email ? (
                          <Badge
                            tone={
                              l.email_status === "replied"
                                ? "green"
                                : ["bounced", "bad"].includes(l.email_status)
                                  ? "red"
                                  : "neutral"
                            }
                          >
                            {MAIL_LABEL[l.email_status] || l.email_status}
                          </Badge>
                        ) : (
                          "—"
                        )}
                        {l.email_followups_sent > 0 && (
                          <small>
                            {l.email_followups_sent}/3 follow-ups sent
                          </small>
                        )}
                        {l.email_auto_at && (
                          <small>Automated reply (ignored)</small>
                        )}
                        {l.reply_snippet && <small>“{l.reply_snippet}”</small>}
                      </td>
                      <td>
                        {safeWebUrl(l.website) ? (
                          <a
                            href={safeWebUrl(l.website)}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {l.source || "website"} ↗
                          </a>
                        ) : (
                          <small>{l.source}</small>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === "messages" && preview && (
        <div className="cp-copy">
          {data.channels.includes("whatsapp") && (
            <div>
              <h4>WhatsApp sequence for “{preview.business}”</h4>
              {preview.whatsapp.map((text, i) => (
                <div className="cp-preview" key={i}>
                  <small>
                    {i === 0
                      ? "First message"
                      : `Follow-up ${i} · day ${data.followup_days[i - 1] ?? "?"}`}
                  </small>
                  <p>{text}</p>
                </div>
              ))}
            </div>
          )}
          {data.channels.includes("email") && (
            <div>
              <h4>Email</h4>
              <div className="cp-preview">
                <small>Subject: {preview.email.subject}</small>
                <p>{preview.email.body}</p>
              </div>
              {(preview.email.followups || []).map((text, i) => (
                <div className="cp-preview" key={i}>
                  <small>
                    Follow-up {i + 1} · day {data.followup_days[i] ?? "?"} ·
                    same thread
                  </small>
                  <p>{text}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {tab === "settings" && (
        <CampaignForm
          initial={data}
          readiness={readiness}
          editing
          notify={notify}
          submitLabel="Save changes"
          onSubmit={save}
        />
      )}
    </div>
  );
}

export default function Campaigns({ notify, onNavigate }) {
  const [campaigns, setCampaigns] = useState(null);
  const [readiness, setReadiness] = useState(null);
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState(null);
  const [message, setMessage] = useState("");
  const [busyId, setBusyId] = useState("");

  const load = useCallback(async () => {
    try {
      const list = await api("campaigns");
      setCampaigns(list.campaigns);
      setMessage("");
    } catch (e) {
      setMessage(e.message);
      setCampaigns((c) => c ?? []);
    }
  }, []);

  const loadReadiness = useCallback(async () => {
    try {
      const r = await api("campaigns/readiness");
      try {
        const o = await outreachApi("overview?range=today");
        r.whatsapp.paused = Boolean(o?.sending?.paused);
      } catch {
        /* the outreach service may be off; readiness already says so */
      }
      setReadiness(r);
    } catch (e) {
      setMessage(e.message);
    }
  }, []);

  useEffect(() => {
    load();
    loadReadiness();
    const a = setInterval(load, 10000);
    const b = setInterval(loadReadiness, 30000);
    return () => {
      clearInterval(a);
      clearInterval(b);
    };
  }, [load, loadReadiness]);

  useEffect(() => {
    if (campaigns && campaigns.length === 0) setCreating(true);
  }, [campaigns]);

  async function create(form) {
    const campaign = await api("campaigns", {
      method: "POST",
      body: JSON.stringify(form),
    });
    notify?.(
      `Campaign launched. Searching for ${campaign.niche} in ${campaign.location} now.`,
    );
    setCreating(false);
    setOpen(campaign.id);
    await load();
  }

  async function act(campaign, fn, success) {
    setBusyId(campaign.id);
    try {
      await fn();
      if (success) notify?.(success);
      await load();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setBusyId("");
    }
  }

  const toggleStatus = (c) =>
    act(c, () =>
      api(`campaigns/${c.id}/status`, {
        method: "POST",
        body: JSON.stringify({
          status: c.status === "running" ? "paused" : "running",
        }),
      }),
    );
  const discover = (c) =>
    act(
      c,
      () => api(`campaigns/${c.id}/discover`, { method: "POST" }),
      "Searching for more businesses…",
    );
  const remove = (c) => {
    if (
      !window.confirm(
        `Delete “${c.name}” and all of its leads? Messages already sent stay sent.`,
      )
    )
      return;
    act(
      c,
      () => api(`campaigns/${c.id}`, { method: "DELETE" }),
      "Campaign deleted.",
    );
    if (open === c.id) setOpen(null);
  };
  const resume = async () => {
    try {
      await outreachApi("control", {
        method: "POST",
        body: JSON.stringify({ action: "resume_all" }),
      });
      notify?.("WhatsApp sending resumed.");
      loadReadiness();
    } catch (e) {
      notify?.(e.message);
    }
  };

  return (
    <div className="social-leads cp-page">
      <section className="social-hero">
        <div>
          <h2>Pick a niche and a place. We do the rest.</h2>
          <p>
            Choose who you want to reach and where. We find the businesses, read
            their public contact details, then message them on WhatsApp and by
            email at a safe pace, with follow-ups, opt-outs and a reply tracker.
          </p>
        </div>
        {!creating && (
          <button className="button" onClick={() => setCreating(true)}>
            <Plus size={16} /> New campaign
          </button>
        )}
      </section>

      <Readiness
        readiness={readiness}
        onNavigate={onNavigate}
        onResume={resume}
      />

      {creating && (
        <section className="panel">
          <div className="panel-heading">
            <h2>New campaign</h2>
          </div>
          <CampaignForm
            readiness={readiness}
            notify={notify}
            submitLabel="Launch campaign"
            onSubmit={create}
          />
          {campaigns?.length > 0 && (
            <button className="cp-link" onClick={() => setCreating(false)}>
              Cancel
            </button>
          )}
        </section>
      )}

      {message && <p className="cp-error">{message}</p>}
      {campaigns === null && <p className="cp-muted">Loading campaigns…</p>}

      {campaigns?.map((c) => (
        <section className="panel cp-card" key={c.id}>
          <div className="cp-card-head">
            <div>
              <h3>{c.name}</h3>
              <small>
                {c.niche} · {c.location}, {c.country}
                {c.account ? ` · WhatsApp ${c.account.toUpperCase()}` : ""}
                {c.pitch === "support"
                  ? " · AI customer support"
                  : c.pitch === "booking"
                    ? " · Appointment booking"
                    : ""}
              </small>
            </div>
            <div className="cp-badges">
              {c.channels.includes("whatsapp") && (
                <Badge tone="purple">
                  <MessageCircle size={10} /> WhatsApp
                </Badge>
              )}
              {c.channels.includes("email") && (
                <Badge tone="purple">
                  <Mail size={10} /> Email
                </Badge>
              )}
              <Badge tone={TONE[c.status]}>{c.status}</Badge>
              {c.searching && (
                <Badge>
                  <Loader2 className="spin" size={10} /> Searching
                </Badge>
              )}
            </div>
          </div>

          <Funnel stats={c.stats} />

          <div className="cp-channel-stats">
            {c.channels.includes("whatsapp") && (
              <div>
                <strong>WhatsApp</strong>
                <span>
                  {c.stats.whatsapp.contacted} messaged ·{" "}
                  {c.stats.whatsapp.followups_sent} follow-ups ·{" "}
                  {c.stats.whatsapp.sent_today}/{c.daily_limit} today ·{" "}
                  {c.stats.whatsapp.queued} queued · {c.stats.whatsapp.replied}{" "}
                  replied
                  {c.stats.whatsapp.auto_replies
                    ? ` · ${c.stats.whatsapp.auto_replies} automated replies ignored`
                    : ""}
                  {c.stats.whatsapp.opted_out
                    ? ` · ${c.stats.whatsapp.opted_out} opted out`
                    : ""}
                </span>
                {c.stats.whatsapp.follow_up_day && (
                  <Badge tone="purple">Follow-up day: no new messages</Badge>
                )}
              </div>
            )}
            {c.channels.includes("email") && (
              <div>
                <strong>Email</strong>
                <span>
                  {c.stats.email.sent} sent · {c.stats.email.followups_sent}{" "}
                  follow-ups · {c.stats.email.sent_today}/{c.daily_limit} today
                  · {c.stats.email.queued} queued · {c.stats.email.replied}{" "}
                  replied
                  {c.stats.email.auto_replies
                    ? ` · ${c.stats.email.auto_replies} automated replies ignored`
                    : ""}
                  {c.stats.email.bounced
                    ? ` · ${c.stats.email.bounced} bounced`
                    : ""}
                </span>
                {c.stats.email.follow_up_day && (
                  <Badge tone="purple">Follow-up day: no new emails</Badge>
                )}
              </div>
            )}
          </div>

          {c.problems?.length > 0 && c.status !== "running" && (
            <p className="cp-error">{c.problems[0]}</p>
          )}
          {c.error && <p className="cp-error">{c.error}</p>}
          {!c.error &&
            c.stats.whatsapp.error &&
            c.channels.includes("whatsapp") && (
              <p className="cp-error">{c.stats.whatsapp.error}</p>
            )}

          <div className="cp-actions">
            <button
              className={c.status === "running" ? "button secondary" : "button"}
              onClick={() => toggleStatus(c)}
              disabled={busyId === c.id}
            >
              {c.status === "running" ? (
                <Pause size={16} />
              ) : (
                <Play size={16} />
              )}{" "}
              {c.status === "running" ? "Pause" : "Start"}
            </button>
            <button
              className="button secondary"
              onClick={() => discover(c)}
              disabled={busyId === c.id || c.searching}
            >
              <Search size={16} /> Find more leads
            </button>
            <button
              className="button secondary"
              onClick={() => setOpen(open === c.id ? null : c.id)}
            >
              {open === c.id ? "Hide details" : "Leads & messages"}
            </button>
            <button
              className="button secondary cp-danger"
              onClick={() => remove(c)}
              disabled={busyId === c.id}
              aria-label={`Delete ${c.name}`}
            >
              <Trash2 size={16} />
            </button>
          </div>
          {open === c.id && (
            <Detail
              id={c.id}
              readiness={readiness}
              notify={notify}
              onChanged={load}
            />
          )}
        </section>
      ))}
    </div>
  );
}
