// Campaign support: leads and settings pushed by the dashboard backend (niche + location campaigns).
// The backend owns discovery and copy; this service owns the WhatsApp accounts, pacing, follow-ups, opt-outs and replies.
// Each campaign lead carries its fully rendered message steps ("script"), so nothing here knows what niche it is selling to.
import { all, get, getSetting, run, tx } from './db.js';
import { parseDays, parseWindow, lagosDay, DAY } from './time.js';

export const CAMPAIGN_ID = /^[a-z0-9]{6,32}$/;
const STATUSES = ['running', 'paused', 'archived'];
const MAX_STEP_LENGTH = 1200;

export class CampaignError extends Error {
  constructor(code, status = 400) {
    super(code);
    this.code = code;
    this.status = status;
  }
}

export function validTimezone(tz) {
  try { new Intl.DateTimeFormat('en-US', { timeZone: tz }); return typeof tz === 'string' && tz.length > 0; } catch { return false; }
}

/** Local clock parts for a timezone: weekday (0=Sun), minutes since midnight, seconds, and the local date. */
export function localParts(ms, tz) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {
    timeZone: tz, hourCycle: 'h23', weekday: 'short', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).formatToParts(new Date(ms)).map((p) => [p.type, p.value]));
  const dow = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(parts.weekday);
  const hour = Number(parts.hour) % 24;
  return { dow, minutes: hour * 60 + Number(parts.minute), seconds: Number(parts.second), day: `${parts.year}-${parts.month}-${parts.day}` };
}

/** Whether `ms` is inside a campaign's local sending window, and how many seconds of it remain. */
export function campaignWindow(ms, campaign) {
  const p = localParts(ms, campaign.tz);
  const window = parseWindow(campaign.send_window);
  const open = parseDays(campaign.send_days).has(p.dow) && p.minutes >= window.start && p.minutes < window.end;
  return { open, secondsLeft: open ? (window.end - p.minutes) * 60 - p.seconds : 0 };
}

export function campaignDayStart(ms, campaign) {
  const p = localParts(ms, campaign.tz);
  return ms - (p.minutes * 60 + p.seconds) * 1000 - (ms % 1000);
}

export function sentTodayForCampaign(db, campaign, ms) {
  return get(db, `SELECT COUNT(*) AS n FROM messages m JOIN leads l ON l.id = m.lead_id
    WHERE l.campaign_id = ? AND m.created_at >= ? AND m.status != 'failed'`, campaign.id, campaignDayStart(ms, campaign)).n;
}

export const followupDaysOf = (campaign) => { try { return JSON.parse(campaign?.followup_days || '[]'); } catch { return []; } };

/**
 * Is today a follow-up day? It is when any running campaign has a follow-up that is due today (or overdue) and unanswered, or when a follow-up has
 * already gone out today. On a follow-up day ONLY follow-ups are sent: no new business is messaged, in any campaign, for the whole day (not just
 * until the follow-ups are done). With follow-ups switched off there are no follow-up days. `campaign` only sets the day boundaries (its timezone).
 */
export function followUpDay(db, campaign, ms) {
  if (getSetting(db, 'followups_paused', '1') === '1') return false;
  const start = campaignDayStart(ms, campaign);
  const dueToday = get(db, `SELECT 1 AS x FROM leads l JOIN campaigns c ON c.id = l.campaign_id AND c.status = 'running'
    WHERE l.stage = 'contacted' AND l.next_followup_at IS NOT NULL AND l.next_followup_at < ? AND l.replied_at IS NULL AND l.opted_out_at IS NULL
    AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.lead_id = l.id AND COALESCE(r.kind, 'human') != 'auto') LIMIT 1`, start + DAY);
  if (dueToday) return true;
  return Boolean(get(db, `SELECT 1 AS x FROM messages m JOIN leads l ON l.id = m.lead_id
    WHERE l.campaign_id IS NOT NULL AND m.step >= 1 AND m.status != 'failed' AND m.created_at >= ? LIMIT 1`, start));
}

/** A person answered somewhere else (email): stop WhatsApp follow-ups for these numbers. */
export function markRepliedByPhone(ctx, id, phones) {
  const { db } = ctx;
  if (!Array.isArray(phones) || phones.length > 500) throw new CampaignError('invalid_phones');
  let stopped = 0;
  for (const raw of phones) {
    const phone = String(raw ?? '').replace(/\D/g, '');
    stopped += run(db, `UPDATE leads SET stage = 'replied', replied_at = COALESCE(replied_at, ?), next_followup_at = NULL
      WHERE campaign_id = ? AND phone = ? AND stage IN ('new', 'contacted', 'contacting')`, ctx.now(), id, phone).changes;
  }
  return { stopped };
}

export function upsertCampaign(ctx, id, body) {
  const { db } = ctx;
  if (!CAMPAIGN_ID.test(id)) throw new CampaignError('invalid_campaign_id');
  const now = ctx.now();
  const existing = get(db, 'SELECT * FROM campaigns WHERE id = ?', id);
  const next = {
    name: String(body.name ?? existing?.name ?? '').slice(0, 120),
    niche: String(body.niche ?? existing?.niche ?? '').slice(0, 120),
    status: body.status ?? existing?.status ?? 'paused',
    tz: body.tz ?? existing?.tz ?? 'UTC',
    send_window: body.window ?? existing?.send_window ?? '09:00-17:30',
    send_days: body.days ?? existing?.send_days ?? '1-5',
    daily_limit: body.dailyLimit ?? existing?.daily_limit ?? 40,
    followup_days: body.followupDays ? JSON.stringify(body.followupDays) : existing?.followup_days ?? '[2,5,9]',
    account_id: body.account === undefined ? existing?.account_id ?? null : (body.account || null),
  };
  if (next.account_id !== null && !ctx.cfg.accounts.some((a) => a.id === next.account_id)) throw new CampaignError('invalid_account');
  if (!STATUSES.includes(next.status)) throw new CampaignError('invalid_status');
  if (!validTimezone(next.tz)) throw new CampaignError('invalid_timezone');
  try { parseWindow(next.send_window); parseDays(next.send_days); } catch { throw new CampaignError('invalid_window'); }
  if (!Number.isInteger(next.daily_limit) || next.daily_limit < 1 || next.daily_limit > 500) throw new CampaignError('invalid_daily_limit');
  const days = followupDaysOf(next);
  if (!Array.isArray(days) || days.length > 3 || days.some((d, i) => !Number.isInteger(d) || d < 1 || d > 30 || (i && d <= days[i - 1]))) throw new CampaignError('invalid_followup_days');
  run(db, `INSERT INTO campaigns(id, name, niche, status, tz, send_window, send_days, daily_limit, followup_days, account_id, created_at, updated_at)
      VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(id) DO UPDATE SET name = excluded.name, niche = excluded.niche, status = excluded.status, tz = excluded.tz, send_window = excluded.send_window,
      send_days = excluded.send_days, daily_limit = excluded.daily_limit, followup_days = excluded.followup_days, account_id = excluded.account_id, updated_at = excluded.updated_at`,
  id, next.name, next.niche, next.status, next.tz, next.send_window, next.send_days, next.daily_limit, next.followup_days, next.account_id, now, now);
  if (existing && existing.followup_days !== next.followup_days) rescheduleFollowups(db, id, days);
  return get(db, 'SELECT * FROM campaigns WHERE id = ?', id);
}

/** The plan (days after the first message) changed: move every pending follow-up to its new due time. */
function rescheduleFollowups(db, id, days) {
  const leads = all(db, `SELECT id, first_contacted_at, followups_sent FROM leads WHERE campaign_id = ? AND stage = 'contacted' AND first_contacted_at IS NOT NULL AND replied_at IS NULL AND opted_out_at IS NULL`, id);
  tx(db, () => {
    for (const lead of leads) {
      const due = lead.followups_sent < days.length ? lead.first_contacted_at + days[lead.followups_sent] * DAY : null;
      run(db, 'UPDATE leads SET next_followup_at = ? WHERE id = ?', due, lead.id);
    }
  });
}

/**
 * New wording for the messages still to go out. Each entry is { ref, script: [first, follow-up 1, 2, 3] }. A message that was already sent is never
 * changed: a business that has had its first message keeps it, and only the follow-ups after it are replaced.
 */
export function updateScripts(ctx, id, leads) {
  const { db } = ctx;
  if (!get(db, 'SELECT id FROM campaigns WHERE id = ?', id)) throw new CampaignError('unknown_campaign', 404);
  if (!Array.isArray(leads) || leads.length > 500) throw new CampaignError('invalid_leads');
  let updated = 0;
  tx(db, () => {
    for (const lead of leads) {
      const ref = String(lead?.ref ?? '').slice(0, 64);
      const script = Array.isArray(lead?.script) ? lead.script.map((s) => String(s ?? '').trim().slice(0, MAX_STEP_LENGTH)).filter(Boolean).slice(0, 4) : [];
      if (!ref || !script.length) continue;
      const row = get(db, 'SELECT id, stage, followups_sent, script FROM leads WHERE place_id = ?', `camp:${id}:${ref}`);
      if (!row || !['new', 'contacting', 'contacted'].includes(row.stage)) continue;
      let next = script;
      if (row.stage !== 'new') {
        let old = [];
        try { old = JSON.parse(row.script || '[]'); } catch { /* keep nothing */ }
        const sent = row.followups_sent + 1; // the first message plus the follow-ups already sent
        next = [...old.slice(0, sent), ...script.slice(sent)];
      }
      run(db, 'UPDATE leads SET script = ? WHERE id = ?', JSON.stringify(next), row.id);
      updated++;
    }
  });
  return { updated };
}

/** Save leads for a campaign. Returns { added, known, rejected: [{ref, reason}] }. A phone number already known anywhere is never added twice. */
export function ingestLeads(ctx, id, leads) {
  const { db } = ctx;
  const campaign = get(db, 'SELECT id FROM campaigns WHERE id = ?', id);
  if (!campaign) throw new CampaignError('unknown_campaign', 404);
  if (!Array.isArray(leads) || leads.length > 500) throw new CampaignError('invalid_leads');
  const out = { added: 0, known: 0, rejected: [] };
  const day = lagosDay(ctx.now());
  tx(db, () => {
    for (const lead of leads) {
      const ref = String(lead?.ref ?? '').slice(0, 64);
      const phone = String(lead?.phone ?? '').replace(/\D/g, '');
      const name = String(lead?.name ?? '').trim().slice(0, 300);
      const script = Array.isArray(lead?.script) ? lead.script.map((s) => String(s ?? '').trim().slice(0, MAX_STEP_LENGTH)).filter(Boolean).slice(0, 4) : [];
      if (!ref || !name || !/^[1-9]\d{7,14}$/.test(phone) || !script.length) { out.rejected.push({ ref, reason: 'invalid' }); continue; }
      const placeId = `camp:${id}:${ref}`;
      if (get(db, 'SELECT id FROM leads WHERE phone = ? OR place_id = ?', phone, placeId)) { out.known++; continue; }
      run(db, `INSERT INTO leads(place_id, name, short_name, address, city, area, category, phone, phone_type, website, stage, discovery_day, discovered_at, campaign_id, script)
        VALUES(?, ?, ?, ?, ?, ?, 'campaign', ?, 'mobile', ?, 'new', ?, ?, ?, ?)`,
      placeId, name, lead.shortName ? String(lead.shortName).slice(0, 80) : null, String(lead.address ?? '').slice(0, 600), String(lead.city ?? 'n/a').slice(0, 120) || 'n/a',
      String(lead.city ?? '').slice(0, 120), phone, /^https?:\/\//.test(lead.website ?? '') ? String(lead.website).slice(0, 2000) : '', day, ctx.now(), id, JSON.stringify(script));
      out.added++;
    }
  });
  return out;
}

export function campaignView(ctx, id) {
  const { db } = ctx;
  const campaign = get(db, 'SELECT * FROM campaigns WHERE id = ?', id);
  if (!campaign) throw new CampaignError('unknown_campaign', 404);
  const counts = Object.fromEntries(all(db, 'SELECT stage, COUNT(*) AS n FROM leads WHERE campaign_id = ? GROUP BY stage', id).map((r) => [r.stage, r.n]));
  const leads = all(db, `SELECT phone, stage, followups_sent AS followupsSent, first_contacted_at AS contactedAt, replied_at AS repliedAt, next_followup_at AS nextFollowupAt,
      (SELECT MAX(received_at) FROM replies r WHERE r.lead_id = leads.id AND r.kind = 'auto') AS autoReplyAt
    FROM leads WHERE campaign_id = ? ORDER BY id DESC LIMIT 3000`, id);
  const autoReplies = get(db, `SELECT COUNT(*) AS n FROM replies r JOIN leads l ON l.id = r.lead_id WHERE l.campaign_id = ? AND r.kind = 'auto'`, id).n;
  const followUpsSent = get(db, 'SELECT COALESCE(SUM(followups_sent), 0) AS n FROM leads WHERE campaign_id = ?', id).n;
  return {
    campaign: { id: campaign.id, name: campaign.name, niche: campaign.niche, status: campaign.status, tz: campaign.tz, window: campaign.send_window, days: campaign.send_days, dailyLimit: campaign.daily_limit, account: campaign.account_id, followupDays: followupDaysOf(campaign) },
    counts, sentToday: sentTodayForCampaign(db, campaign, ctx.now()), windowOpen: campaignWindow(ctx.now(), campaign).open, leads, autoReplies, followUpsSent,
    followUpDay: followUpDay(db, campaign, ctx.now()),
  };
}
