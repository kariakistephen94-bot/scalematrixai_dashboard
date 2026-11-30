import test from 'node:test';
import assert from 'node:assert/strict';
import { leadsFoundOn } from '../src/collector.js';
import { all } from '../src/db.js';
import { buildMessage } from '../src/messages.js';
import { insertLead, makeCfg, makeCtx } from './helpers.js';

test('archived leads do not count toward today and are never picked for sending', () => {
  const { db } = makeCtx();
  insertLead(db, { stage: 'archived' });
  insertLead(db, { stage: 'new' });
  assert.equal(leadsFoundOn(db, '2026-11-02').total, 1);
  assert.equal(all(db, `SELECT id FROM leads WHERE stage = 'new' AND phone_type = 'mobile'`).length, 1);
});

test('messages read like a person wrote them: city and business filled in, both variants stable, no marketing phrases', () => {
  const cfg = makeCfg({ SENDER_NAME: 'Stephen', COMPANY_NAME: 'ScaleMatrix AI' });
  const at = Date.parse('2026-11-02T09:00:00Z'); // 10:00 in Lagos
  const banned = /I hope this finds you well|reach out|streamline|leverage|seamless|cutting-edge|game-changer|automated system|Wishing you|generator|grid outage|NEPA|Reply STOP/i;
  const texts = new Set();
  for (const id of [2, 3]) {
    const lead = { id, name: 'Sunrise Solar Ltd', short_name: 'Sunrise Solar', city: 'Abuja' };
    for (let step = 0; step <= 3; step++) {
      const { text } = buildMessage(lead, step, cfg, at);
      assert.match(text, /^Hello, good morning!/);
      assert.doesNotMatch(text, /\{\{|undefined|null/);
      assert.doesNotMatch(text, banned);
      assert.equal(buildMessage(lead, step, cfg, at).text, text, 'same input, same text');
      texts.add(text);
    }
    assert.match(buildMessage(lead, 0, cfg, at).text, /Abuja/);
    assert.match(buildMessage(lead, 1, cfg, at).text, /Sunrise Solar/);
  }
  assert.equal(texts.size, 8, 'the two variants differ at every step');
  for (const city of ['Lagos', 'Port Harcourt', 'Uyo']) {
    assert.match(buildMessage({ id: 2, name: 'X Solar', city }, 0, cfg, at).text, new RegExp(city));
  }
});

test('campaign scripts greet by the time of day the message is sent (Lagos time)', () => {
  const cfg = makeCfg({});
  const lead = { id: 1, name: 'Glow Spa', city: 'Lagos', script: JSON.stringify(['Hello, good morning!\n\nI came across your business in Lagos.', 'Hello, good morning!\n\nJust following up.']) };
  const greet = (utc, step = 0) => buildMessage(lead, step, cfg, Date.parse(utc)).text.split('\n')[0];
  assert.equal(greet('2026-11-02T09:00:00Z'), 'Hello, good morning!'); // 10:00 Lagos
  assert.equal(greet('2026-11-02T11:30:00Z'), 'Hello, good afternoon!'); // 12:30 Lagos
  assert.equal(greet('2026-11-02T16:30:00Z'), 'Hello, good evening!'); // 17:30 Lagos
  assert.equal(greet('2026-11-02T16:30:00Z', 1), 'Hello, good evening!', 'follow-ups too');
  assert.match(buildMessage(lead, 0, cfg, Date.parse('2026-11-02T16:30:00Z')).text, /I came across your business in Lagos\./);
});
