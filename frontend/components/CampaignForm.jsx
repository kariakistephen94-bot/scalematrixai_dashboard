"use client";
import { useState } from "react";
import { Loader2, Mail, MessageCircle, Sparkles } from "lucide-react";
import { api } from "../lib/api";
import CityPicker from "./CityPicker";

const SUGGESTIONS = [
  "Dentists",
  "Solar installers",
  "Restaurants",
  "Real estate agents",
  "Law firms",
  "Gyms",
  "Hair salons",
  "Plumbers",
  "Car repair shops",
  "Accountants",
  "Schools",
  "Hotels",
];

export const sample = (template, form) => {
  const niche = (form.niche || "").trim().toLowerCase();
  return String(template || "")
    .replaceAll("{business}", "Sunrise Dental")
    .replaceAll("{city}", form.location || "your city")
    .replaceAll("{niche}", form.niche || "your niche")
    .replaceAll("{business_niche}", niche ? (/s$/i.test(niche) ? niche : `${niche}s`) : "businesses")
    .replaceAll("{business_nitche}", niche || "business")
    .replaceAll("{sender}", form.sender_name || "Your name")
    .replaceAll("{company}", form.company || "Your company")
    .replaceAll("{offer}", form.offer || "")
    .replace(/\{\w+\}/g, "");
};

export function formFrom(campaign) {
  return {
    name: campaign?.name || "",
    niche: campaign?.niche || "",
    pitch: campaign?.pitch || "",
    account: campaign?.account || "",
    country: campaign?.country || "NG",
    location: campaign?.location || "",
    channels: campaign?.channels || ["whatsapp", "email"],
    sender_name: campaign?.sender_name || "",
    company: campaign?.company || "",
    offer: campaign?.offer || "",
    postal_address: campaign?.postal_address || "",
    daily_limit: campaign?.daily_limit || 40,
    lead_goal: campaign?.lead_goal || 300,
    wa_template: campaign?.wa_template || "",
    wa_followups: campaign?.wa_followups || [],
    email_followups: campaign?.email_followups || [],
    sources: campaign?.sources || ["facebook", "tiktok"],
    email_subject: campaign?.email_subject || "",
    email_body: campaign?.email_body || "",
  };
}

export default function CampaignForm({
  initial,
  readiness,
  onSubmit,
  submitLabel,
  editing = false,
  notify,
}) {
  const [form, setForm] = useState(() => formFrom(initial));
  const [busy, setBusy] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [error, setError] = useState("");
  const [showCopy, setShowCopy] = useState(editing);
  const [browse, setBrowse] = useState(false);
  const niches = readiness?.niches || [];
  const groups = [...new Set(niches.map((n) => n.group))];
  const set = (key, value) => setForm((f) => ({ ...f, [key]: value }));
  const has = (channel) => form.channels.includes(channel);
  const toggle = (channel) =>
    set(
      "channels",
      has(channel)
        ? form.channels.filter((c) => c !== channel)
        : [...form.channels, channel],
    );

  async function draft() {
    if (form.niche.trim().length < 2) {
      setError("Enter the niche first, then we can write the messages.");
      return;
    }
    setError("");
    setDrafting(true);
    try {
      const copy = await api("campaigns/draft", {
        method: "POST",
        body: JSON.stringify({
          niche: form.niche,
          location: form.location,
          offer: form.offer,
          sender_name: form.sender_name,
          company: form.company,
          pitch: form.pitch,
        }),
      });
      setForm((f) => ({
        ...f,
        offer: f.offer || copy.offer,
        wa_template: copy.wa_template,
        wa_followups: copy.wa_followups,
        email_followups: copy.email_followups || f.email_followups,
        email_subject: copy.email_subject,
        email_body: copy.email_body,
      }));
      setShowCopy(true);
      notify?.(
        copy.source === "ai"
          ? "Messages written for this niche. Edit anything you like."
          : "Messages drafted from the standard template. Add an OpenAI key for niche-specific copy.",
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setDrafting(false);
    }
  }

  async function submit(event) {
    event.preventDefault();
    setError("");
    if (form.location.trim().length < 2) {
      setError("Choose a city or area for this country.");
      return;
    }
    setBusy(true);
    try {
      await onSubmit({
        ...form,
        daily_limit: Number(form.daily_limit) || 40,
        lead_goal: Number(form.lead_goal) || 300,
        wa_template: form.wa_template || undefined,
        email_subject: form.email_subject || undefined,
        email_body: form.email_body || undefined,
        wa_followups: form.wa_followups.length ? form.wa_followups : undefined,
        email_followups: form.email_followups.length
          ? form.email_followups
          : undefined,
      });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const wa = readiness?.whatsapp;
  const channelNote = {
    whatsapp: !readiness
      ? ""
      : !wa?.linked
        ? "Not linked yet"
        : wa?.error
          ? "Service not running"
          : `${wa?.connected ?? 0} number${wa?.connected === 1 ? "" : "s"} connected`,
    email: !readiness
      ? ""
      : `${readiness.email.mailboxes} mailbox${readiness.email.mailboxes === 1 ? "" : "es"} connected`,
  };

  return (
    <form className="cp-form" onSubmit={submit}>
      <div className="cp-grid">
        <label className="field">
          Who do you want to reach?
          <input
            list="cp-niches"
            value={form.niche}
            onChange={(e) => set("niche", e.target.value)}
            placeholder="e.g. Dentists, Solar installers, Restaurants"
            maxLength={80}
            required
          />
          <datalist id="cp-niches">
            {(niches.length ? niches.map((n) => n.label) : SUGGESTIONS).map(
              (s) => (
                <option key={s} value={s} />
              ),
            )}
          </datalist>
          <small>Any type of business. Type your own.</small>
        </label>
        <label className="field">
          Country
          <select
            value={form.country}
            onChange={(e) => setForm((f) => ({ ...f, country: e.target.value, location: "" }))}
          >
            {(readiness?.countries || [{ code: "NG", name: "Nigeria" }]).map(
              (c) => (
                <option key={c.code} value={c.code}>
                  {c.name}
                </option>
              ),
            )}
          </select>
        </label>
        <div className="field">
          <label htmlFor="cp-city">City or area</label>
          <CityPicker
            country={form.country}
            value={form.location}
            onChange={(v) => set("location", v)}
          />
          <small>Pick from the list for the country, or type your own.</small>
        </div>
      </div>

      <div className="cp-grid cp-grid-2">
        <label className="field">
          What are you selling?
          <select
            value={form.pitch}
            onChange={(e) => set("pitch", e.target.value)}
          >
            <option value="">Automatic (best fit for this niche)</option>
            {(readiness?.pitches || []).map((p) => (
              <option key={p.key} value={p.key}>
                {p.label}
              </option>
            ))}
          </select>
          <small>
            Stores default to customer support, appointment businesses to
            booking. Pick one to override, then press “Write the messages for me”.
          </small>
        </label>
        <label className="field">
          WhatsApp number for this niche
          <select
            value={form.account}
            onChange={(e) => set("account", e.target.value)}
          >
            <option value="">Any connected number</option>
            {(readiness?.whatsapp?.accounts || []).map((a) => (
              <option key={a.id} value={a.id}>
                {a.label}
                {a.number ? ` (+${a.number})` : ""}
                {a.connected ? "" : " · not connected"}
              </option>
            ))}
          </select>
          <small>
            Only this number messages this campaign, so each number sticks to
            one niche.
          </small>
        </label>
      </div>

      {niches.length > 0 && (
        <div className="cp-niches">
          <button
            type="button"
            className="cp-link"
            aria-expanded={browse}
            onClick={() => setBrowse((v) => !v)}
          >
            {browse
              ? "Hide niches"
              : `Browse ${niches.length} ready-made niches`}
          </button>
          {browse &&
            groups.map((group) => (
              <div key={group} className="cp-niche-group">
                <strong>{group}</strong>
                <div>
                  {niches
                    .filter((n) => n.group === group)
                    .map((n) => (
                      <button
                        type="button"
                        key={n.key}
                        className={`cp-chip ${
                          form.niche.toLowerCase() === n.label.toLowerCase()
                            ? "on"
                            : ""
                        }`}
                        onClick={() => set("niche", n.label)}
                      >
                        {n.label}
                      </button>
                    ))}
                </div>
              </div>
            ))}
        </div>
      )}

      <div
        className="cp-channels"
        role="group"
        aria-label="Where to message them"
      >
        <button
          type="button"
          className={`cp-channel ${has("whatsapp") ? "on" : ""}`}
          aria-pressed={has("whatsapp")}
          onClick={() => toggle("whatsapp")}
        >
          <MessageCircle size={20} />
          <span>
            <strong>WhatsApp</strong>
            <small>{channelNote.whatsapp || "Paced, with follow-ups"}</small>
          </span>
        </button>
        <button
          type="button"
          className={`cp-channel ${has("email") ? "on" : ""}`}
          aria-pressed={has("email")}
          onClick={() => toggle("email")}
        >
          <Mail size={20} />
          <span>
            <strong>Email</strong>
            <small>{channelNote.email || "Business hours, with opt-out"}</small>
          </span>
        </button>
      </div>

      <div className="cp-sources" role="group" aria-label="Also search">
        <span>Also look for leads on</span>
        {[
          ["facebook", "Facebook pages"],
          ["tiktok", "TikTok profiles"],
        ].map(([key, label]) => (
          <label key={key}>
            <input
              type="checkbox"
              checked={form.sources.includes(key)}
              onChange={(e) =>
                set(
                  "sources",
                  e.target.checked
                    ? [...form.sources, key]
                    : form.sources.filter((x) => x !== key),
                )
              }
            />{" "}
            {label}
          </label>
        ))}
        <small>
          Public pages and bios only. Google Maps, OpenStreetMap and company
          websites are always searched.
        </small>
      </div>

      <div className="cp-grid">
        <label className="field">
          Your name
          <input
            value={form.sender_name}
            onChange={(e) => set("sender_name", e.target.value)}
            placeholder="Amaka"
            maxLength={80}
          />
        </label>
        <label className="field">
          Your company (optional)
          <input
            value={form.company}
            onChange={(e) => set("company", e.target.value)}
            placeholder="Optional"
            maxLength={80}
          />
        </label>
        <label className="field">
          Messages per day (each channel)
          <input
            type="number"
            min="1"
            max="300"
            value={form.daily_limit}
            onChange={(e) => set("daily_limit", e.target.value)}
          />
          <small>New numbers are warmed up slowly regardless.</small>
        </label>
      </div>

      <label className="field">
        What do you offer? One or two sentences.
        <textarea
          rows={2}
          value={form.offer}
          onChange={(e) => set("offer", e.target.value)}
          placeholder="I build AI assistants that reply to new enquiries within a minute and book appointments into your calendar."
          maxLength={600}
        />
      </label>

      {has("email") && (
        <label className="field">
          Business postal address (shown in the email footer)
          <input
            value={form.postal_address}
            onChange={(e) => set("postal_address", e.target.value)}
            placeholder="Required by anti-spam law in many countries"
            maxLength={300}
          />
        </label>
      )}

      <div className="cp-copy-head">
        <button
          type="button"
          className="button secondary"
          onClick={draft}
          disabled={drafting}
        >
          {drafting ? (
            <Loader2 className="spin" size={16} />
          ) : (
            <Sparkles size={16} />
          )}{" "}
          {drafting ? "Writing…" : "Write the messages for me"}
        </button>
        {!showCopy && (
          <button
            type="button"
            className="cp-link"
            onClick={() => setShowCopy(true)}
          >
            Edit messages
          </button>
        )}
        <small>
          Placeholders: {"{business}"} {"{city}"} {"{niche}"} {"{sender}"}{" "}
          {"{company}"} {"{offer}"}
        </small>
      </div>

      {showCopy && (
        <div className="cp-copy">
          {has("whatsapp") && (
            <div>
              <label className="field">
                WhatsApp first message
                <textarea
                  rows={7}
                  value={form.wa_template}
                  onChange={(e) => set("wa_template", e.target.value)}
                  placeholder="Leave empty to use the standard message"
                />
              </label>
              {form.wa_followups.map((text, i) => (
                <label className="field" key={i}>
                  WhatsApp follow-up {i + 1}
                  <textarea
                    rows={3}
                    value={text}
                    onChange={(e) =>
                      set(
                        "wa_followups",
                        form.wa_followups.map((t, j) =>
                          j === i ? e.target.value : t,
                        ),
                      )
                    }
                  />
                </label>
              ))}
              {form.wa_template && (
                <div className="cp-preview">
                  <small>Preview</small>
                  <p>{sample(form.wa_template, form)}</p>
                </div>
              )}
            </div>
          )}
          {has("email") && (
            <div>
              <label className="field">
                Email subject
                <input
                  value={form.email_subject}
                  onChange={(e) => set("email_subject", e.target.value)}
                  placeholder="Leave empty to use the standard email"
                />
              </label>
              <label className="field">
                Email body
                <textarea
                  rows={10}
                  value={form.email_body}
                  onChange={(e) => set("email_body", e.target.value)}
                />
              </label>
              {form.email_followups.map((text, i) => (
                <label className="field" key={i}>
                  Email follow-up {i + 1} (sent in the same thread)
                  <textarea
                    rows={5}
                    value={text}
                    onChange={(e) =>
                      set(
                        "email_followups",
                        form.email_followups.map((t, j) =>
                          j === i ? e.target.value : t,
                        ),
                      )
                    }
                  />
                </label>
              ))}
              {form.email_body && (
                <div className="cp-preview">
                  <small>Preview · {sample(form.email_subject, form)}</small>
                  <p>{sample(form.email_body, form)}</p>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
      <div className="cp-actions">
        <button className="button" disabled={busy || !form.channels.length}>
          {busy ? <Loader2 className="spin" size={16} /> : null} {submitLabel}
        </button>
        {!form.channels.length && (
          <small>Choose WhatsApp, email, or both.</small>
        )}
      </div>
    </form>
  );
}
