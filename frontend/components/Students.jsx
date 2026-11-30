"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCw, Send } from "lucide-react";
import { api } from "../lib/api";
import { Badge } from "./ui";

const when = (iso) =>
  iso
    ? new Date(iso).toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Africa/Lagos",
      })
    : "";

const TABS = [
  ["all", "All students"],
  ["needs", "Needs a retry"],
  ["resent", "Resent from here"],
];

const STATE = {
  sent: ["green", "Sent"],
  missing: ["red", "Not sent"],
  outdated: ["red", "Not sent since last sign-up"],
};

export default function Students({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [view, setView] = useState("all");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState("");
  const limit = 25;

  const load = useCallback(async () => {
    const params = new URLSearchParams({
      view,
      limit: String(limit),
      offset: String(offset),
    });
    if (q.trim()) params.set("q", q.trim());
    setLoading(true);
    try {
      setData(await api(`students?${params}`));
      setError("");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [view, q, offset]);

  useEffect(() => {
    const timer = setTimeout(load, q ? 300 : 0);
    return () => clearTimeout(timer);
  }, [load, q]);

  async function resend(student) {
    if (
      !window.confirm(
        `Send the confirmation email to ${student.name} at ${student.email} again?`,
      )
    )
      return;
    setSending(student.id);
    try {
      const out = await api(`students/${student.id}/resend`, {
        method: "POST",
      });
      notify?.(
        out.database_updated
          ? `Email sent to ${out.email}.`
          : `Email sent to ${out.email}, but the database could not be updated.`,
      );
    } catch (e) {
      notify?.(e.message);
    } finally {
      setSending("");
      load();
    }
  }

  if (!data && !error)
    return <div className="panel ob-loading">Loading students…</div>;
  if (!data) {
    return (
      <div className="ob">
        <div className="error-box">{error}</div>
        <button className="button secondary" onClick={load}>
          Try again
        </button>
      </div>
    );
  }
  const pages = Math.max(1, Math.ceil(data.total / limit));

  return (
    <div className="ob fu">
      {error && <div className="error-box">{error}</div>}
      {!data.can_send && (
        <div className="error-box">
          No Resend key was found in the website project, so emails cannot be
          sent from here.
        </div>
      )}
      {!data.schedule_attached && (
        <div className="error-box">
          The class schedule PDF was not found. Emails will go out without it.
        </div>
      )}

      <section className="panel ob-pad">
        <div className="fu-head">
          <div>
            <h3>Registered students</h3>
            <small>
              Sent means Resend accepted the email, not that it reached the
              inbox. If a student cannot find it, ask them to check spam,
              confirm the address is spelled correctly, then resend. Emails go
              from {data.sender}.
            </small>
          </div>
          <button
            className="button secondary"
            onClick={load}
            disabled={loading}
          >
            <RefreshCw size={15} /> Refresh
          </button>
        </div>
        <div className="tabs ob-tabs" role="tablist">
          {TABS.map(([value, text]) => (
            <button
              key={value}
              role="tab"
              aria-selected={view === value}
              className={view === value ? "active" : ""}
              onClick={() => {
                setView(value);
                setOffset(0);
              }}
            >
              {text} <span>{data.counts[value]}</span>
            </button>
          ))}
        </div>
        <div className="ob-row ob-toolbar">
          <input
            placeholder="Search name, email, phone or country"
            aria-label="Search students"
            value={q}
            maxLength={80}
            onChange={(e) => {
              setQ(e.target.value);
              setOffset(0);
            }}
          />
        </div>
        {data.students.length === 0 ? (
          <div className="ob-empty">
            {q
              ? "No student matches that search."
              : view === "needs"
                ? "Every student has a confirmation on record."
                : "Nobody here yet."}
          </div>
        ) : (
          <div className="table-scroll">
            <table className="ob-table fu-table">
              <thead>
                <tr>
                  <th>Student</th>
                  <th>Phone and country</th>
                  <th>Registered</th>
                  <th>Confirmation email</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {data.students.map((s) => {
                  const [tone, label] = STATE[s.email_state];
                  return (
                    <tr key={s.id}>
                      <td>
                        <strong>{s.name}</strong>
                        <small>{s.email}</small>
                      </td>
                      <td>
                        {s.phone}
                        <small>{s.country}</small>
                      </td>
                      <td>{when(s.created_at)}</td>
                      <td>
                        <Badge tone={tone}>{label}</Badge>
                        {s.confirmation_sent_at && (
                          <small>{when(s.confirmation_sent_at)}</small>
                        )}
                        {s.resend?.count > 0 && (
                          <small>
                            Resent{" "}
                            {s.resend.count === 1
                              ? "once"
                              : `${s.resend.count} times`}
                          </small>
                        )}
                        {s.resend && !s.resend.last_ok && (
                          <small className="li-due">
                            Last retry failed: {s.resend.last_detail}
                          </small>
                        )}
                      </td>
                      <td>
                        <button
                          className="button secondary"
                          disabled={!data.can_send || sending !== ""}
                          onClick={() => resend(s)}
                        >
                          <Send size={14} />{" "}
                          {sending === s.id ? "Sending…" : "Resend email"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="ob-row fu-pager">
          <small>{data.total} students</small>
          <button
            className="button secondary"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - limit))}
          >
            Previous
          </button>
          <small>
            Page {Math.floor(offset / limit) + 1} of {pages}
          </small>
          <button
            className="button secondary"
            disabled={offset + limit >= data.total}
            onClick={() => setOffset(offset + limit)}
          >
            Next
          </button>
        </div>
      </section>
    </div>
  );
}
