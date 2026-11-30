"use client";
import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { Badge, EmptyState } from "./ui";
import { Layers } from "lucide-react";

const SOURCES = {
  campaign: "Campaign",
  email: "Email engine",
  social: "Social",
  maps: "Google Maps",
};

export default function LeadsByNiche() {
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState("");
  const [active, setActive] = useState("");
  const [rows, setRows] = useState(null);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [offset, setOffset] = useState(0);
  const limit = 50;

  const loadSummary = useCallback(async () => {
    try {
      const data = await api("leads/by-niche");
      setSummary(data);
      setError("");
      setActive((a) => a || data.categories.find((c) => c.total)?.key || data.categories[0]?.key || "");
    } catch (e) {
      setError(e.message);
    }
  }, []);
  useEffect(() => {
    loadSummary();
    const t = setInterval(loadSummary, 30000);
    return () => clearInterval(t);
  }, [loadSummary]);

  useEffect(() => {
    if (!active) return;
    let stop = false;
    const params = new URLSearchParams({ offset, limit });
    if (query) params.set("q", query);
    if (source) params.set("source", source);
    api(`leads/by-niche/${active}?${params}`)
      .then((d) => !stop && setRows(d))
      .catch((e) => !stop && setError(e.message));
    return () => {
      stop = true;
    };
  }, [active, query, source, offset]);

  if (!summary)
    return error ? <p className="cp-error">{error}</p> : <p className="cp-muted">Sorting your leads…</p>;
  const current = summary.categories.find((c) => c.key === active);
  const target = summary.categories.filter((c) => c.target);
  const others = summary.categories.filter((c) => !c.target);
  const pick = (key) => {
    setActive(key);
    setOffset(0);
    setSource("");
    setQuery("");
    setRows(null);
  };
  const tile = (c) => (
    <button key={c.key} className={`lbn-tile ${c.key === active ? "on" : ""}`} onClick={() => pick(c.key)}>
      <strong>{c.total}</strong>
      <span>{c.label}</span>
      <small>
        {Object.entries(c.by_source)
          .map(([k, v]) => `${v} ${SOURCES[k] || k}`)
          .join(" · ") || "No leads yet"}
      </small>
    </button>
  );

  return (
    <div className="lbn">
      {error && <p className="cp-error">{error}</p>}
      <section className="panel">
        <div className="panel-heading">
          <div>
            <span className="overline">YOUR TARGET NICHES</span>
            <h2>{summary.total} leads, sorted by niche</h2>
          </div>
        </div>
        <div className="lbn-tiles">{target.map(tile)}</div>
      </section>
      {others.length > 0 && (
        <section className="panel">
          <div className="panel-heading">
            <h2>Other niches</h2>
          </div>
          <div className="lbn-tiles">{others.map(tile)}</div>
        </section>
      )}
      {current && (
        <section className="panel">
          <div className="panel-heading">
            <h2>
              {current.label} <Badge>{rows?.total ?? current.total}</Badge>
            </h2>
          </div>
          <div className="social-filters">
            <input
              type="search"
              aria-label="Search leads"
              placeholder="Search name, city, email, website"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setOffset(0);
              }}
            />
            <select aria-label="Source" value={source} onChange={(e) => { setSource(e.target.value); setOffset(0); }}>
              <option value="">All sources</option>
              {Object.keys(current.by_source).map((k) => (
                <option key={k} value={k}>{SOURCES[k] || k}</option>
              ))}
            </select>
          </div>
          {rows && rows.leads.length === 0 && (
            <EmptyState icon={Layers} title="No leads in this niche yet" description="Run a campaign for it and the leads will appear here." />
          )}
          {rows && rows.leads.length > 0 && (
            <div className="lbn-table-wrap">
              <table className="lbn-table">
                <thead>
                  <tr><th>Business</th><th>City</th><th>Contact</th><th>Source</th></tr>
                </thead>
                <tbody>
                  {rows.leads.map((l, i) => (
                    <tr key={`${l.source}-${l.id}-${i}`}>
                      <td>
                        <strong>{l.name || "Listing"}</strong>
                        {l.website && <small><a href={l.website} target="_blank" rel="noopener noreferrer">{l.website.replace(/^https?:\/\/(www\.)?/, "").slice(0, 40)}</a></small>}
                      </td>
                      <td>{[l.city, l.country].filter(Boolean).join(", ") || "—"}</td>
                      <td>{[l.email, l.phone && `+${String(l.phone).replace(/^\+/, "")}`].filter(Boolean).join(" · ") || "—"}</td>
                      <td>{SOURCES[l.source] || l.source}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {rows && rows.total > limit && (
            <div className="lbn-pager">
              <button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
              <span>{offset + 1}–{Math.min(offset + limit, rows.total)} of {rows.total}</span>
              <button className="button secondary" disabled={offset + limit >= rows.total} onClick={() => setOffset(offset + limit)}>Next</button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
