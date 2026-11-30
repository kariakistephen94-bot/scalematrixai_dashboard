"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  CalendarClock,
  Mail,
  MessageCircle,
  Reply,
  Rocket,
  Send,
  Target,
  UserMinus,
} from "lucide-react";
import { api } from "../lib/api";
import { outreachApi, pipelineLabels } from "../lib/outreach";
import { Badge, EmptyState } from "./ui";

const ranges = [
  ["today", "Today"],
  ["7d", "7 days"],
  ["all", "All time"],
];
const sum = (list, pick) =>
  list.reduce((total, item) => total + (Number(pick(item)) || 0), 0);

export default function Overview({ onNavigate }) {
  const [range, setRange] = useState("7d");
  const [wa, setWa] = useState(null);
  const [waError, setWaError] = useState("");
  const [campaigns, setCampaigns] = useState(null);
  const [campaignError, setCampaignError] = useState("");

  const load = useCallback(async () => {
    const [outreach, list] = await Promise.allSettled([
      outreachApi(`overview?range=${range}`),
      api("campaigns"),
    ]);
    if (outreach.status === "fulfilled") {
      setWa(outreach.value);
      setWaError("");
    } else setWaError(outreach.reason?.message || "Unavailable");
    if (list.status === "fulfilled") {
      setCampaigns(Array.isArray(list.value) ? list.value : list.value?.campaigns || []);
      setCampaignError("");
    } else setCampaignError(list.reason?.message || "Unavailable");
  }, [range]);

  useEffect(() => {
    load();
    const interval = setInterval(load, 15000);
    return () => clearInterval(interval);
  }, [load]);

  const list = campaigns || [];
  const live = list.filter((c) => c.status === "running").length;
  const found = sum(list, (c) => c.stats?.found);
  const messaged = sum(list, (c) => c.stats?.messaged);
  const replies = sum(list, (c) => c.stats?.replies);
  const followUps = sum(
    list,
    (c) =>
      (c.stats?.whatsapp?.followups_sent || 0) +
      (c.stats?.email?.followups_sent || 0),
  );
  const optedOut = sum(list, (c) => c.stats?.whatsapp?.opted_out);
  const autoReplies = sum(
    list,
    (c) =>
      (c.stats?.whatsapp?.auto_replies || 0) +
      (c.stats?.email?.auto_replies || 0),
  );
  const emailSentToday = sum(list, (c) => c.stats?.email?.sent_today);
  const emailSent = sum(list, (c) => c.stats?.email?.sent);
  const emailReplies = sum(list, (c) => c.stats?.email?.replied);
  const waSentCampaigns = sum(list, (c) => c.stats?.whatsapp?.contacted);
  const replyRate = messaged ? Math.round((replies / messaged) * 100) : 0;

  const tiles = [
    { label: "Active campaigns", value: live, detail: `${list.length} in total`, icon: Rocket, color: "purple" },
    { label: "Leads found", value: found, detail: "Reachable on WhatsApp or email", icon: Target, color: "blue" },
    { label: "Messages sent", value: messaged, detail: `${followUps} were follow-ups`, icon: Send, color: "orange" },
    { label: "Replies", value: replies, detail: `${replyRate}% reply rate · ${autoReplies} automated ignored`, icon: Reply, color: "green" },
  ];

  const accounts = wa?.accounts || [];
  const connected = accounts.filter((a) => a.connected).length;
  const problems = [];
  if (waError) problems.push("The WhatsApp outreach service isn't reachable. Start it with npm start in outreach/.");
  else if (wa) {
    if (accounts.length && !connected) problems.push("No WhatsApp number is linked. Open Outreach and scan a QR code to start sending on WhatsApp.");
    if (wa.sending?.paused) problems.push("WhatsApp sending is paused. Resume it from the Outreach page.");
  }
  if (campaignError) problems.push("The dashboard backend isn't reachable, so campaign numbers are missing.");
  for (const c of list) for (const p of c.problems || []) problems.push(`${c.name}: ${typeof p === "string" ? p : p.message || p.text || ""}`);
  const followUpDay = list.some((c) => c.stats?.whatsapp?.follow_up_day || c.stats?.email?.follow_up_day);
  const pipeline = wa?.pipeline;
  const funnel = pipeline
    ? ["ready", "contacted", "replied", "optedOut"].map((key) => ({
        key,
        label: pipelineLabels?.[key]?.[0] || key,
        value: pipeline[key] || 0,
      }))
    : [];

  return (
    <>
      <div className="ob-bar">
        {ranges.map(([key, text]) => (
          <button key={key} className={`button ${range === key ? "" : "secondary"}`} onClick={() => setRange(key)}>
            {text}
          </button>
        ))}
        <span className="ob-grow" />
        <button className="button" onClick={() => onNavigate("Campaigns")}>
          <Rocket size={14} /> New campaign
        </button>
      </div>

      {problems.length > 0 && (
        <div className="setup-banner" role="status">
          <span className="setup-icon"><Send size={17} /></span>
          <div>
            <strong>Needs your attention</strong>
            {problems.slice(0, 3).map((text) => <p key={text}>{text}</p>)}
          </div>
          <button className="text-button" onClick={() => onNavigate("Outreach")}>
            Open outreach <ArrowRight size={14} />
          </button>
        </div>
      )}
      {followUpDay && (
        <div className="running-banner" role="status">
          <CalendarClock size={16} />
          Follow-up day: only follow-ups are going out today. New first messages wait until the follow-ups are done.
        </div>
      )}

      <section className="stat-grid" aria-label="Outreach statistics">
        {tiles.map(({ label, value, detail, icon: Icon, color }) => (
          <article className="stat-card" key={label}>
            <div>
              <span>{label}</span>
              <div className={`stat-icon ${color}`}><Icon size={17} /></div>
            </div>
            <strong>{value.toString().padStart(2, "0")}</strong>
            <small>{detail}</small>
          </article>
        ))}
      </section>

      <div className="overview-columns">
        <section className="panel">
          <div className="panel-heading">
            <div>
              <span className="overline">CAMPAIGNS</span>
              <h2>What's running</h2>
            </div>
            <button className="text-button" onClick={() => onNavigate("Campaigns")}>
              All campaigns <ArrowRight size={14} />
            </button>
          </div>
          {list.length ? (
            <div className="mini-prospects">
              {list.slice(0, 6).map((c) => (
                <button key={c.id} onClick={() => onNavigate("Campaigns")}>
                  <span className="company-avatar"><Rocket size={15} /></span>
                  <span>
                    <strong>{c.name}</strong>
                    <small>
                      {c.stats?.found || 0} leads · {c.stats?.messaged || 0} messaged · {c.stats?.replies || 0} replies
                    </small>
                  </span>
                  <Badge tone={c.status === "running" ? "green" : "neutral"}>{c.status}</Badge>
                  <ArrowRight size={16} />
                </button>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={Rocket}
              title="No campaigns yet"
              description="Pick a niche and a location. Leads are found and messaged on WhatsApp and email, with three follow-ups."
            >
              <button className="button" onClick={() => onNavigate("Campaigns")}>
                <Rocket size={14} /> Start a campaign
              </button>
            </EmptyState>
          )}
        </section>

        <aside className="panel daily-plan">
          <div className="panel-heading">
            <h2>Channels</h2>
          </div>
          <ol className="rhythm">
            <li>
              <span><MessageCircle size={15} /></span>
              <div>
                <strong>WhatsApp · {connected}/{accounts.length || 0} numbers linked</strong>
                <small>
                  {wa
                    ? `${sum(accounts, (a) => a.sentToday)} sent today of ${sum(accounts, (a) => a.cap)} · ${wa.sending?.paused ? "paused" : "live"}`
                    : "Waiting for the outreach service"}
                </small>
              </div>
            </li>
            <li>
              <span><Mail size={15} /></span>
              <div>
                <strong>Email · {emailSent} sent, {emailReplies} replied</strong>
                <small>{emailSentToday} sent today across campaigns</small>
              </div>
            </li>
            <li>
              <span><CalendarClock size={15} /></span>
              <div>
                <strong>Follow-ups</strong>
                <small>
                  {followUps} sent
                  {pipeline ? ` · ${pipeline.followupsDue} due · ${pipeline.followupsScheduled} scheduled on WhatsApp` : ""}
                </small>
              </div>
            </li>
            <li>
              <span><UserMinus size={15} /></span>
              <div>
                <strong>Opted out</strong>
                <small>{optedOut} asked to stop. They are never contacted again.</small>
              </div>
            </li>
          </ol>
          <button className="text-button" onClick={() => onNavigate("Outreach")}>
            WhatsApp outreach details <ArrowRight size={14} />
          </button>
        </aside>
      </div>

      {wa && (
        <section className="panel prospect-preview">
          <div className="panel-heading">
            <div>
              <span className="overline">WHATSAPP · {ranges.find(([k]) => k === range)[1].toUpperCase()}</span>
              <h2>Sending and replies</h2>
            </div>
            <button className="text-button" onClick={() => onNavigate("Outreach")}>
              Open outreach <ArrowRight size={14} />
            </button>
          </div>
          <section className="stat-grid">
            {[
              ["Sent", wa.tiles.sent, `${wa.tiles.failed} failed`],
              ["Delivered", wa.tiles.delivered, `${wa.tiles.read} read`],
              ["Replied", wa.tiles.repliedLeads, `${wa.tiles.replyConversion}% of contacted`],
              ["Opted out", wa.tiles.optedOut, "Never contacted again"],
            ].map(([label, value, detail]) => (
              <article className="stat-card" key={label}>
                <div><span>{label}</span></div>
                <strong>{value}</strong>
                <small>{detail}</small>
              </article>
            ))}
          </section>
          {funnel.length > 0 && (
            <p className="timezone-label">
              Pipeline: {funnel.map((f) => `${f.value} ${f.label.toLowerCase()}`).join(" · ")}
              {waSentCampaigns ? ` · ${waSentCampaigns} campaign leads messaged` : ""}
            </p>
          )}
        </section>
      )}
    </>
  );
}
