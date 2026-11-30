// Follow-up schedule: for every business, which follow-ups are due and when each will really go out.
// A follow-up is "due" a set number of days after the first message (the campaign's plan, e.g. 2, 5 and 9). It goes out at the next moment the
// campaign's sending window is open (default Mon-Fri 09:00-17:30 Lagos), one at a time at the account's pace, so the estimate is "from" a time.
import { all, get, getSetting } from './db.js';
import { campaignDayStart, campaignWindow, followUpDay, followupDaysOf, localParts } from './campaigns.js';
import { buildMessage } from './messages.js';
import { areFollowupsPaused } from './sender.js';
import { DAY, lagosDay, parseDays, parseWindow } from './time.js';

const STOPPED_BY_REPLY = `(l.replied_at IS NOT NULL OR EXISTS (SELECT 1 FROM replies r WHERE r.lead_id = l.id AND COALESCE(r.kind, 'human') != 'auto'))`;

/** The first moment at or after `from` when this campaign is allowed to send. */
export function nextOpenTime(campaign, from) {
  if (campaignWindow(from, campaign).open) return from;
  const start = parseWindow(campaign.send_window).start * 60_000;
  const days = parseDays(campaign.send_days);
  for (let k = 0; k <= 9; k++) {
    const candidate = campaignDayStart(from + k * DAY, campaign) + start;
    if (candidate >= from && days.has(localParts(candidate, campaign.tz).dow)) return candidate;
  }
  return from;
}

function planOf(campaign) {
  const days = followupDaysOf(campaign);
  return days.length ? days : [2, 5, 9];
}

/** What state this business is in: not_started | scheduled | due | complete | replied | opted_out. */
function stateOf(lead, plan, now) {
  if (lead.stage === 'opted_out' || lead.opted_out_at) return 'opted_out';
  if (lead.stopped) return 'replied';
  if (lead.stage === 'new' || lead.stage === 'contacting' || !lead.first_contacted_at) return 'not_started';
  if (lead.followups_sent >= plan.length) return 'complete';
  const due = lead.first_contacted_at + plan[lead.followups_sent] * DAY;
  return due <= now ? 'due' : 'scheduled';
}

function stepsFor(lead, plan, sentAt, state, campaign, now) {
  return plan.map((days, i) => {
    const n = i + 1;
    const sent = sentAt.get(`${lead.id}:${n}`) ?? null;
    const dueAt = lead.first_contacted_at ? lead.first_contacted_at + days * DAY : null;
    let status = 'later';
    if (sent) status = 'sent';
    else if (state === 'replied' || state === 'opted_out') status = 'cancelled';
    else if (state === 'not_started') status = 'later';
    else if (n === lead.followups_sent + 1) status = 'next';
    // When it will start going out: the due time, pushed to the next open sending window. Unknown until the first message has gone out.
    const live = !sent && dueAt && state !== 'replied' && state !== 'opted_out' && state !== 'not_started';
    const sendFrom = live ? nextOpenTime(campaign, Math.max(dueAt, now)) : null;
    return { n, days, dueAt, sentAt: sent, status, sendFrom };
  });
}

export function followupOverview(ctx, filters = {}, limit = 50, offset = 0) {
  const { db } = ctx;
  const now = ctx.now();
  const paused = areFollowupsPaused(db);
  const campaigns = all(db, `SELECT * FROM campaigns WHERE status != 'archived' ORDER BY name`);
  const byId = new Map(campaigns.map((c) => [c.id, c]));
  const leads = all(db, `SELECT l.id, l.name, l.short_name, l.city, l.phone, l.stage, l.campaign_id, l.first_contacted_at, l.followups_sent, l.next_followup_at,
      l.replied_at, l.opted_out_at, ${STOPPED_BY_REPLY} AS stopped
    FROM leads l WHERE l.campaign_id IS NOT NULL AND l.campaign_id IN (${campaigns.map(() => '?').join(',') || "''"})`, ...campaigns.map((c) => c.id));

  const counts = { not_started: 0, scheduled: 0, due: 0, complete: 0, replied: 0, opted_out: 0 };
  const perDay = new Map();
  const rows = [];
  for (const lead of leads) {
    const campaign = byId.get(lead.campaign_id);
    const plan = planOf(campaign);
    const state = stateOf(lead, plan, now);
    counts[state]++;
    if (state === 'scheduled' || state === 'due') {
      // Every follow-up still to go out, bucketed by the day it will start going out.
      for (let n = lead.followups_sent + 1; n <= plan.length; n++) {
        const from = nextOpenTime(campaign, Math.max(lead.first_contacted_at + plan[n - 1] * DAY, now));
        const day = lagosDay(from);
        perDay.set(day, (perDay.get(day) || 0) + 1);
      }
    }
    rows.push({ lead, campaign, plan, state });
  }

  const wanted = filters.status && filters.status !== 'all' ? filters.status : null;
  const needle = String(filters.q || '').trim().toLowerCase();
  const picked = rows.filter(({ lead, state }) => {
    if (wanted === 'active' ? !(state === 'scheduled' || state === 'due') : wanted && state !== wanted) return false;
    if (filters.campaign && lead.campaign_id !== filters.campaign) return false;
    if (needle && !`${lead.name} ${lead.city} ${lead.phone}`.toLowerCase().includes(needle)) return false;
    return true;
  });
  const order = (r) => (r.state === 'scheduled' || r.state === 'due'
    ? r.lead.first_contacted_at + r.plan[r.lead.followups_sent] * DAY
    : Number.MAX_SAFE_INTEGER - (r.lead.first_contacted_at ? 0 : 1));
  picked.sort((a, b) => order(a) - order(b) || a.lead.id - b.lead.id);
  const page = picked.slice(offset, offset + limit);

  const ids = page.map((r) => r.lead.id);
  const sentAt = new Map();
  if (ids.length) {
    for (const m of all(db, `SELECT lead_id, step, MIN(created_at) AS at FROM messages WHERE step >= 1 AND status NOT IN ('failed') AND lead_id IN (${ids.map(() => '?').join(',')}) GROUP BY lead_id, step`, ...ids)) {
      sentAt.set(`${m.lead_id}:${m.step}`, m.at);
    }
  }
  const items = page.map(({ lead, campaign, plan, state }) => ({
    id: lead.id,
    name: lead.name,
    city: lead.city,
    phone: lead.phone,
    campaignId: campaign.id,
    campaign: campaign.name,
    niche: campaign.niche,
    state,
    firstContactedAt: lead.first_contacted_at,
    followupsSent: lead.followups_sent,
    steps: stepsFor(lead, plan, sentAt, state, campaign, now),
  }));

  // The next two weeks: on a follow-up day only follow-ups go out (no new businesses); on any other sending day new businesses are messaged.
  const running = campaigns.filter((c) => c.status === 'running');
  const ref = running[0] || campaigns[0] || { tz: 'Africa/Lagos', send_days: '1-5' };
  const sendDays = parseDays(ref.send_days);
  const holdNew = running.some((c) => followUpDay(db, c, now));
  const calendar = Array.from({ length: 14 }, (_, k) => {
    const ms = now + k * DAY;
    const day = lagosDay(ms);
    const count = perDay.get(day) || 0;
    const kind = !sendDays.has(localParts(ms, ref.tz).dow) ? 'closed' : count || (k === 0 && holdNew) ? 'followup' : 'new';
    return { day, today: k === 0, kind, count };
  });

  const today = lagosDay(now);
  const upcoming = [...perDay.entries()].sort(([a], [b]) => (a < b ? -1 : 1)).map(([day, count]) => ({ day, count, today: day === today }));
  const sentTotal = get(db, `SELECT COUNT(*) AS n FROM messages m JOIN leads l ON l.id = m.lead_id WHERE m.step >= 1 AND m.status NOT IN ('failed') AND l.campaign_id IS NOT NULL`).n;
  const legacy = get(db, `SELECT COUNT(*) AS n FROM leads WHERE campaign_id IS NULL AND stage = 'contacted' AND next_followup_at IS NOT NULL AND next_followup_at <= ? AND replied_at IS NULL AND opted_out_at IS NULL`, now).n;

  return {
    paused,
    now,
    followUpDayToday: holdNew,
    calendar,
    counts,
    sentTotal,
    upcoming,
    legacy: { overdue: legacy, enabled: getSetting(db, 'legacy_enabled', '0') === '1' },
    campaigns: campaigns.map((c) => ({ id: c.id, name: c.name, niche: c.niche, status: c.status, tz: c.tz, window: c.send_window, days: c.send_days, plan: planOf(c), dailyLimit: c.daily_limit })),
    total: picked.length,
    items,
  };
}

/** The three messages for one business, exactly as they will read (greeting included) when they go out. */
export function followupDetail(ctx, id) {
  const { db } = ctx;
  const now = ctx.now();
  const lead = get(db, `SELECT l.*, ${STOPPED_BY_REPLY} AS stopped FROM leads l WHERE l.id = ? AND l.campaign_id IS NOT NULL`, id);
  if (!lead) return null;
  const campaign = get(db, 'SELECT * FROM campaigns WHERE id = ?', lead.campaign_id);
  const plan = planOf(campaign);
  const state = stateOf(lead, plan, now);
  const sentMessages = new Map(all(db, `SELECT step, body, MIN(created_at) AS at FROM messages WHERE lead_id = ? AND step >= 1 AND status NOT IN ('failed') GROUP BY step`, id).map((m) => [m.step, m]));
  const steps = plan.map((days, i) => {
    const n = i + 1;
    const sent = sentMessages.get(n);
    const dueAt = lead.first_contacted_at ? lead.first_contacted_at + days * DAY : null;
    if (sent) return { n, days, dueAt, status: 'sent', sentAt: sent.at, text: sent.body };
    const cancelled = state === 'replied' || state === 'opted_out';
    const sendFrom = dueAt && !cancelled ? nextOpenTime(campaign, Math.max(dueAt, now)) : null;
    return { n, days, dueAt, status: cancelled ? 'cancelled' : n === lead.followups_sent + 1 && state !== 'not_started' ? 'next' : 'later', sendFrom, text: buildMessage(lead, n, ctx.cfg, sendFrom ?? now).text };
  });
  return { id: lead.id, name: lead.name, city: lead.city, campaign: campaign.name, state, firstContactedAt: lead.first_contacted_at, steps };
}
