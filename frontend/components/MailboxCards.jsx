"use client";
import { Mail, Trash2 } from "lucide-react";

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}:${String(s % 60).padStart(2, "0")}`;
}

function nextSend(box, plan, autoSend, now) {
  if (!autoSend) return "auto send off";
  const state = plan?.state;
  if (state === "reconnect") return "needs reconnecting";
  if (state === "paused") return "sending paused";
  if (state === "capped") return "daily cap reached";
  if (state === "scheduled") {
    const seconds = (new Date(plan.at).getTime() - now) / 1000;
    return seconds > 0 ? `in ${clock(seconds)}` : "now";
  }
  return "waiting for leads";
}

// One card per sending mailbox: status, sent today vs cap with a bar, live "next send" countdown and controls.
export default function MailboxCards({ boxes, schedule = {}, autoSend, now, onPatch, onReconnect, onRemove }) {
  return (
    <div className="mailbox-grid">
      {boxes.map((b) => {
        const pct = Math.min(100, Math.round((b.sent_today / Math.max(1, b.daily_cap)) * 100));
        const badge = b.status !== "connected" ? ["Needs reconnect", "red"] : !b.enabled ? ["Paused", ""] : ["Connected", "green"];
        return (
          <article key={b.id} className="mailbox-card" style={{ opacity: b.enabled ? 1 : 0.7 }}>
            <header>
              <strong>{b.label || (b.provider === "gmail" ? "Gmail" : "Zoho Mail")}</strong>
              <span className={`badge ${badge[1]}`}>{badge[0]}</span>
            </header>
            <small className="mailbox-address"><Mail size={13} /> {b.email}</small>
            <div className="mailbox-row"><span>Sent today</span><strong>{b.sent_today} / {b.daily_cap}</strong></div>
            <div className="mailbox-bar"><i style={{ width: `${pct}%` }} /></div>
            <div className="mailbox-row"><span>Next send</span><strong>{nextSend(b, schedule[b.id], autoSend, now)}</strong></div>
            <div className="mailbox-row"><span>Total sent</span><strong>{b.sent_total}</strong></div>
            <div className="mailbox-row"><span>Reply tracking</span><strong>{b.reply_tracking ? "On" : "Off"}</strong></div>
            {b.reply_tracking_error && <small className="mailbox-error">{b.reply_tracking_error}</small>}
            {b.last_error && <small className="mailbox-error">{b.last_error}</small>}
            {onPatch && (
              <>
                <div className="mailbox-actions">
                  {b.status !== "connected" ? (
                    <button className="button" onClick={() => onReconnect(b)}>Reconnect</button>
                  ) : (
                    <>
                      <button className="button secondary" onClick={() => onPatch(b, { enabled: !b.enabled })}>{b.enabled ? "Pause this account" : "Resume"}</button>
                      {b.provider === "gmail" && !b.reply_tracking && <button className="button" onClick={() => onReconnect(b)}>Track replies</button>}
                    </>
                  )}
                  <button className="button secondary" onClick={() => onRemove(b)} title="Disconnect"><Trash2 size={14} /></button>
                </div>
                <label className="mailbox-cap">
                  Daily cap{" "}
                  <input type="number" min={1} max={500} defaultValue={b.daily_cap} onBlur={(e) => Number(e.target.value) !== b.daily_cap && onPatch(b, { daily_cap: Number(e.target.value) })} />
                </label>
              </>
            )}
          </article>
        );
      })}
    </div>
  );
}
