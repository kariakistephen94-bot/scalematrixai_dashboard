import test from 'node:test';
import assert from 'node:assert/strict';
import { all, get, setSetting } from '../src/db.js';
import { ingestLeads, upsertCampaign } from '../src/campaigns.js';
import { followupDetail, followupOverview, nextOpenTime } from '../src/followups.js';
import { Sender } from '../src/sender.js';
import { applyInbound } from '../src/hooks.js';
import { fakeGateways, makeCtx, MONDAY_10AM } from './helpers.js';

const DAY = 86_400_000;
const FRIDAY_10AM = MONDAY_10AM + 4 * DAY; // Fri 6 Nov 2026, 10:00 Lagos

function setup() {
  const gw = fakeGateways();
  const t = makeCtx({ fetch: gw.handler, start: FRIDAY_10AM, env: { WARMUP_START: '75', ACCOUNT_COUNT: '1' } });
  t.sender = new Sender(t.ctx);
  setSetting(t.db, 'send_paused', '0');
  upsertCampaign(t.ctx, 'camp0001', { name: 'Med Spa in Lagos', niche: 'med spa', status: 'running', tz: 'Africa/Lagos', dailyLimit: 5, followupDays: [2, 5, 9] });
  const script = (n) => [`Hello, good morning!\n\nfirst ${n}`, 'Hello, good morning!\n\nfu1', 'Hello, good morning!\n\nfu2', 'Hello, good morning!\n\nfu3'];
  ingestLeads(t.ctx, 'camp0001', [1, 2, 3].map((n) => ({ ref: `r${n}`, name: `Spa ${n}`, phone: `23480100000${n}0`, city: 'Lagos', script: script(n) })));
  return t;
}

test('a follow-up due on a weekend is estimated for Monday morning, when the window opens', () => {
  const campaign = { tz: 'Africa/Lagos', send_window: '09:00-17:30', send_days: '1-5' };
  const sunday = FRIDAY_10AM + 2 * DAY; // Sun 8 Nov, 10:00
  assert.equal(nextOpenTime(campaign, sunday), MONDAY_10AM + 7 * DAY - 60 * 60_000); // Mon 9 Nov 09:00 Lagos = 08:00 UTC
  assert.equal(nextOpenTime(campaign, FRIDAY_10AM), FRIDAY_10AM, 'inside the window, it can go now');
  assert.equal(nextOpenTime(campaign, FRIDAY_10AM + 8 * 3600_000), MONDAY_10AM + 7 * DAY - 3600_000, 'after the window on Friday, it waits for Monday');
});

test('overview shows the plan for each business, what is on hold, and who stopped', async () => {
  const t = setup();
  await t.sender.tick(); // Spa 1 first message
  t.clock.t += 40 * 60_000;
  await t.sender.tick(); // Spa 2
  const [a, b] = all(t.db, `SELECT id, phone FROM leads WHERE stage = 'contacted' ORDER BY id`);
  applyInbound(t.ctx, 'a', { from: `${b.phone}@s.whatsapp.net`, text: 'tell me more', id: 'in1' });

  const view = followupOverview(t.ctx, {}, 50, 0);
  assert.equal(view.paused, true, 'off by default');
  assert.equal(view.counts.scheduled, 1);
  assert.equal(view.counts.replied, 1);
  assert.equal(view.counts.not_started, 1);
  const item = view.items.find((i) => i.id === a.id);
  assert.equal(item.state, 'scheduled');
  assert.deepEqual(item.steps.map((s) => s.days), [2, 5, 9]);
  assert.equal(item.steps[0].status, 'next');
  assert.equal(item.steps[0].dueAt - item.firstContactedAt, 2 * DAY);
  // first contacted Friday ~10:00, so follow-up 1 falls due Sunday and is sent from Monday 09:00 Lagos
  assert.equal(item.steps[0].sendFrom, nextOpenTime({ tz: 'Africa/Lagos', send_window: '09:00-17:30', send_days: '1-5' }, item.steps[0].dueAt));
  assert.equal(new Date(item.steps[0].sendFrom).toISOString().slice(0, 13), '2026-11-09T08');
  assert.ok(view.items.find((i) => i.id === b.id).steps.every((s) => s.status === 'cancelled'));
  assert.equal(view.upcoming.reduce((n, d) => n + d.count, 0), 3, 'three follow-ups still to go for the one active business');
  assert.equal(followupOverview(t.ctx, { status: 'active' }).items.length, 1);
  assert.equal(followupOverview(t.ctx, { q: 'spa 2' }).items.length, 1);
});

test('detail shows each message as it will read, greeting included, and the sent ones as they went out', async () => {
  const t = setup();
  await t.sender.tick();
  const lead = get(t.db, `SELECT id FROM leads WHERE stage = 'contacted'`);
  setSetting(t.db, 'followups_paused', '0');
  t.clock.t += 2 * DAY + 60_000;
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick(); // follow-up 1 goes out (Sunday: outside the window), so nothing is sent yet
  assert.equal(followupDetail(t.ctx, lead.id).steps[0].status, 'next');
  t.clock.t += 1 * DAY; // Monday 10:00
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick();
  const detail = followupDetail(t.ctx, lead.id);
  assert.equal(detail.steps[0].status, 'sent');
  assert.match(detail.steps[0].text, /fu1/);
  assert.equal(detail.steps[1].status, 'next');
  assert.match(detail.steps[1].text, /^Hello, good (morning|afternoon|evening)!/);
  assert.equal(followupDetail(t.ctx, 99999), null);
});

test('the calendar marks follow-up days (no new businesses), new-business days and closed days', async () => {
  const t = setup();
  await t.sender.tick(); // Friday 6 Nov 10:00: Spa 1 first message
  const view = followupOverview(t.ctx, {}, 1, 0);
  assert.equal(view.calendar.length, 14);
  assert.equal(view.followUpDayToday, false);
  const kinds = Object.fromEntries(view.calendar.map((d) => [d.day, d.kind]));
  assert.equal(kinds['2026-11-06'], 'new', 'Friday: nothing due, new businesses go out');
  assert.equal(kinds['2026-11-07'], 'closed', 'Saturday');
  assert.equal(kinds['2026-11-08'], 'closed', 'Sunday');
  assert.equal(kinds['2026-11-09'], 'followup', 'Monday: follow-up 1 (due Sunday) goes out');
  assert.equal(kinds['2026-11-11'], 'followup', 'Wednesday: follow-up 2, day 5');
  assert.equal(kinds['2026-11-10'], 'new', 'Tuesday has nothing due');
  assert.equal(view.calendar.find((d) => d.day === '2026-11-09').count, 1);

  setSetting(t.db, 'followups_paused', '0');
  t.clock.t = FRIDAY_10AM + 3 * DAY; // Monday 9 Nov 10:00
  assert.equal(followupOverview(t.ctx, {}, 1, 0).followUpDayToday, true, 'a follow-up is due today');
});
