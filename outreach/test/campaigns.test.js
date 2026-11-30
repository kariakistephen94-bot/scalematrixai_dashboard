import test from 'node:test';
import assert from 'node:assert/strict';
import { all, get, setSetting } from '../src/db.js';
import { campaignView, ingestLeads, updateScripts, upsertCampaign, CampaignError } from '../src/campaigns.js';
import { Sender } from '../src/sender.js';
import { applyInbound } from '../src/hooks.js';
import { fakeGateways, makeCtx, MONDAY_10AM } from './helpers.js';

// Monday 10:00 Lagos = 09:00 UTC = 10:00 London (winter) = 04:00 Chicago
function setup({ tz = 'Europe/London', env = {} } = {}) {
  const gw = fakeGateways();
  const t = makeCtx({ fetch: gw.handler, env: { WARMUP_START: '75', ACCOUNT_COUNT: '1', ...env } });
  t.gw = gw;
  t.sender = new Sender(t.ctx);
  setSetting(t.db, 'send_paused', '0');
  setSetting(t.db, 'followups_paused', '0'); // follow-ups are off by default; most of these tests are about them
  upsertCampaign(t.ctx, 'camp0001', { name: 'Dentists in Leeds', niche: 'dentists', status: 'running', tz, dailyLimit: 3, followupDays: [2] });
  return t;
}
const lead = (n, extra = {}) => ({ ref: `r${n}`, name: `Dental ${n}`, phone: `4477001000${String(n).padStart(2, '0')}`, city: 'Leeds', script: [`Hi Dental ${n}, first`, `Hi Dental ${n}, follow-up`], ...extra });

test('ingest validates, de-duplicates by phone and ref, and rejects bad rows', () => {
  const t = setup();
  const r = ingestLeads(t.ctx, 'camp0001', [lead(1), lead(1), lead(2, { phone: '123' }), lead(3, { script: [] }), lead(4, { name: '' }), lead(5)]);
  assert.equal(r.added, 2);
  assert.equal(r.known, 1);
  assert.equal(r.rejected.length, 3);
  assert.throws(() => ingestLeads(t.ctx, 'nope0000', [lead(9)]), CampaignError);
});

test('sends the lead\'s own rendered script, never the solar copy', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  await t.sender.tick();
  const msg = get(t.db, 'SELECT body, template FROM messages');
  assert.equal(msg.body, 'Hi Dental 1, first');
  assert.equal(msg.template, 'campaign-s0');
  assert.ok(!/solar/i.test(msg.body));
});

test('campaign sends only inside its own timezone window', async () => {
  const t = setup({ tz: 'America/Chicago' }); // 04:00 local: closed, even though Lagos is open
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  const r = await t.sender.tick();
  assert.equal(r[0].result, 'idle');
  assert.equal(get(t.db, 'SELECT COUNT(*) AS n FROM messages').n, 0);
  t.clock.t += 6 * 3600_000; // 10:00 Chicago
  assert.equal((await t.sender.tick())[0].result, 'accepted');
});

test('a paused campaign does not send; resuming it does', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  upsertCampaign(t.ctx, 'camp0001', { status: 'paused' });
  assert.notEqual((await t.sender.tick())[0].result, 'accepted');
  upsertCampaign(t.ctx, 'camp0001', { status: 'running' });
  assert.equal((await t.sender.tick())[0].result, 'accepted');
});

test('the campaign daily limit caps sends', async () => {
  const t = setup();
  upsertCampaign(t.ctx, 'camp0001', { dailyLimit: 2 });
  ingestLeads(t.ctx, 'camp0001', [lead(1), lead(2), lead(3), lead(4)]);
  const sent = [];
  for (let i = 0; i < 6; i++) {
    sent.push((await t.sender.tick())[0].result);
    t.clock.t += 40 * 60_000;
  }
  assert.equal(get(t.db, 'SELECT COUNT(*) AS n FROM messages').n, 2);
});

test('follow-ups use the campaign schedule and script; replies stop them', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1), lead(2)]);
  await t.sender.tick();
  const first = get(t.db, `SELECT id, phone, next_followup_at FROM leads WHERE stage = 'contacted'`);
  assert.equal(first.next_followup_at - t.clock.t < 2 * 86_400_000 + 5000, true);
  t.clock.t += 40 * 60_000;
  await t.sender.tick(); // second lead's first message
  t.clock.t += 2 * 86_400_000; // two days later, still Wednesday 10:00
  setSetting(t.db, 'acct:a:next_send_at', 0);
  applyInbound(t.ctx, 'a', { from: `${first.phone}@s.whatsapp.net`, text: 'tell me more', id: 'in1' });
  await t.sender.tick();
  const bodies = all(t.db, 'SELECT body FROM messages ORDER BY id').map((m) => m.body);
  assert.ok(bodies.includes('Hi Dental 2, follow-up'), 'lead 2 gets the follow-up');
  assert.ok(!bodies.includes('Hi Dental 1, follow-up'), 'lead 1 replied, so no follow-up');
  const view = campaignView(t.ctx, 'camp0001');
  assert.equal(view.counts.replied, 1);
  assert.equal(view.leads.find((l) => l.phone === first.phone).stage, 'replied');
});

test('validation: bad timezone, window and follow-up days are refused', () => {
  const t = setup();
  assert.throws(() => upsertCampaign(t.ctx, 'camp0001', { tz: 'Mars/Base' }), /invalid_timezone/);
  assert.throws(() => upsertCampaign(t.ctx, 'camp0001', { window: '18:00-09:00' }), /invalid_window/);
  assert.throws(() => upsertCampaign(t.ctx, 'camp0001', { followupDays: [5, 2] }), /invalid_followup_days/);
  assert.throws(() => upsertCampaign(t.ctx, 'BAD ID', {}), /invalid_campaign_id/);
});

test('with follow-ups off, a due follow-up is not sent and does not hold back new first messages', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1), lead(2)]);
  await t.sender.tick(); // lead 1 first message
  setSetting(t.db, 'followups_paused', '1');
  t.clock.t += 2 * 86_400_000 + 60_000; // lead 1's follow-up is now due (Wednesday 10:01)
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick();
  const bodies = all(t.db, 'SELECT body FROM messages ORDER BY id').map((m) => m.body);
  assert.ok(!bodies.includes('Hi Dental 1, follow-up'), 'follow-up stays on hold');
  assert.ok(bodies.includes('Hi Dental 2, first'), 'the new lead still goes out');
  setSetting(t.db, 'followups_paused', '0');
  t.clock.t += 20 * 60_000;
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick();
  assert.ok(all(t.db, 'SELECT body FROM messages').map((m) => m.body).includes('Hi Dental 1, follow-up'), 'switched on, the held follow-up goes out');
});

test('new wording replaces only the messages not sent yet', async () => {
  const t = setup();
  upsertCampaign(t.ctx, 'camp0001', { followupDays: [2, 5] });
  ingestLeads(t.ctx, 'camp0001', [{ ...lead(1), script: ['first-old', 'fu1-old', 'fu2-old'] }, { ...lead(2), script: ['first-old', 'fu1-old', 'fu2-old'] }]);
  await t.sender.tick(); // lead 1 is contacted, lead 2 is still new
  const out = updateScripts(t.ctx, 'camp0001', [1, 2].map((n) => ({ ref: `r${n}`, script: ['first-new', 'fu1-new', 'fu2-new'] })));
  assert.equal(out.updated, 2);
  const scriptOf = (ref) => JSON.parse(get(t.db, 'SELECT script FROM leads WHERE place_id = ?', `camp:camp0001:${ref}`).script);
  assert.deepEqual(scriptOf('r1'), ['first-old', 'fu1-new', 'fu2-new'], 'the first message already went out, so it is kept');
  assert.deepEqual(scriptOf('r2'), ['first-new', 'fu1-new', 'fu2-new'], 'nothing sent yet, so everything is replaced');
  assert.throws(() => updateScripts(t.ctx, 'nope0001', []), CampaignError);
});

test('changing the follow-up days moves every pending follow-up', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  await t.sender.tick();
  const row = () => get(t.db, 'SELECT first_contacted_at AS f, next_followup_at AS n FROM leads WHERE phone = ?', lead(1).phone);
  assert.equal(row().n - row().f, 2 * 86_400_000);
  upsertCampaign(t.ctx, 'camp0001', { followupDays: [4, 8] });
  assert.equal(row().n - row().f, 4 * 86_400_000);
});

const WEDNESDAY_10AM = MONDAY_10AM + 2 * 86_400_000;
const firstOf = (t) => all(t.db, 'SELECT body FROM messages ORDER BY id').map((m) => m.body);

test('on a follow-up day no new business is messaged, even after that day\'s follow-ups have all gone out', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  await t.sender.tick(); // Monday: lead 1 first message
  t.clock.t = WEDNESDAY_10AM + 60_000; // Wednesday: lead 1's follow-up is due
  ingestLeads(t.ctx, 'camp0001', [lead(2), lead(3)]);
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick(); // the follow-up goes out
  assert.ok(firstOf(t).includes('Hi Dental 1, follow-up'));
  for (let i = 0; i < 4; i++) { // the rest of the day: nothing is left to follow up, but it is still a follow-up day
    t.clock.t += 40 * 60_000;
    setSetting(t.db, 'acct:a:next_send_at', 0);
    await t.sender.tick();
  }
  assert.ok(!firstOf(t).includes('Hi Dental 2, first') && !firstOf(t).includes('Hi Dental 3, first'), 'no new business on a follow-up day');
  t.clock.t = WEDNESDAY_10AM + 86_400_000; // Thursday: nothing due, new messages resume
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick();
  assert.ok(firstOf(t).includes('Hi Dental 2, first'), 'the next day is free again');
});

test('a follow-up day in one campaign holds back new businesses in every campaign', async () => {
  const t = setup();
  upsertCampaign(t.ctx, 'camp0002', { name: 'Salons in Leeds', niche: 'salons', status: 'running', tz: 'Europe/London', dailyLimit: 3, followupDays: [2] });
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  await t.sender.tick();
  t.clock.t = WEDNESDAY_10AM + 60_000; // camp0001 has a follow-up due
  ingestLeads(t.ctx, 'camp0002', [{ ...lead(9), ref: 'salon9', phone: '447700100099', script: ['Hi Salon 9, first', 'Hi Salon 9, follow-up'] }]);
  for (let i = 0; i < 3; i++) {
    setSetting(t.db, 'acct:a:next_send_at', 0);
    await t.sender.tick();
    t.clock.t += 40 * 60_000;
  }
  assert.ok(firstOf(t).includes('Hi Dental 1, follow-up'));
  assert.ok(!firstOf(t).includes('Hi Salon 9, first'), 'the other campaign waits too');
});

test('with follow-ups switched off there is no follow-up day: new businesses are messaged as normal', async () => {
  const t = setup();
  ingestLeads(t.ctx, 'camp0001', [lead(1)]);
  await t.sender.tick();
  setSetting(t.db, 'followups_paused', '1');
  t.clock.t = WEDNESDAY_10AM + 60_000;
  ingestLeads(t.ctx, 'camp0001', [lead(2)]);
  setSetting(t.db, 'acct:a:next_send_at', 0);
  await t.sender.tick();
  assert.ok(firstOf(t).includes('Hi Dental 2, first'));
});
