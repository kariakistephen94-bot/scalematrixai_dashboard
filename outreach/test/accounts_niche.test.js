import test from 'node:test';
import assert from 'node:assert/strict';
import { get, run, setSetting } from '../src/db.js';
import { campaignView, ingestLeads, upsertCampaign, CampaignError } from '../src/campaigns.js';
import { Sender } from '../src/sender.js';
import { fakeGateways, makeCtx } from './helpers.js';

function setup() {
  const gw = fakeGateways();
  const t = makeCtx({ fetch: gw.handler, env: { WARMUP_START: '75', ACCOUNT_COUNT: '3' } });
  t.sender = new Sender(t.ctx);
  setSetting(t.db, 'send_paused', '0');
  return t;
}
const lead = (n, name) => ({ ref: `r${n}`, name, phone: `4477001000${String(n).padStart(2, '0')}`, city: 'Leeds', script: [`Hi ${name}, first`] });

test('a campaign with its own WhatsApp account is only sent by that account', async () => {
  const t = setup();
  upsertCampaign(t.ctx, 'spa00001', { name: 'Med spas', niche: 'med spa', status: 'running', tz: 'Europe/London', account: 'b' });
  upsertCampaign(t.ctx, 'hair0001', { name: 'Hair salons', niche: 'hair salon', status: 'running', tz: 'Europe/London', account: 'c' });
  ingestLeads(t.ctx, 'spa00001', [lead(1, 'Glow Spa'), lead(2, 'Aura Spa')]);
  ingestLeads(t.ctx, 'hair0001', [lead(3, 'Curl Salon')]);
  assert.equal(campaignView(t.ctx, 'spa00001').campaign.account, 'b');
  await t.sender.tick();
  const sent = t.db.prepare('SELECT m.account, l.campaign_id FROM messages m JOIN leads l ON l.id = m.lead_id').all();
  assert.ok(sent.length >= 2);
  for (const m of sent) assert.equal(m.account, m.campaign_id === 'spa00001' ? 'b' : 'c');
  assert.ok(!sent.some((m) => m.account === 'a'), 'account A has no campaign, so it sends nothing');
});

test('rejects an account that does not exist; null clears it', () => {
  const t = setup();
  assert.throws(() => upsertCampaign(t.ctx, 'spa00001', { name: 'x', account: 'f' }), CampaignError);
  upsertCampaign(t.ctx, 'spa00001', { name: 'x', account: 'a' });
  assert.equal(upsertCampaign(t.ctx, 'spa00001', { account: '' }).account_id, null);
});

test('the original solar leads are not sent unless switched on', async () => {
  const t = setup();
  setSetting(t.db, 'legacy_enabled', '0');
  run(t.db, `INSERT INTO leads(place_id, name, address, city, category, phone, phone_type, stage, discovery_day, discovered_at, review_count) VALUES('g1', 'Sun Co', '', 'Abuja', 'solar', '2348031234567', 'mobile', 'new', '2026-11-02', 1, 50)`);
  await t.sender.tick();
  assert.equal(get(t.db, 'SELECT COUNT(*) AS n FROM messages').n, 0);
});
