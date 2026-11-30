import test from 'node:test';
import assert from 'node:assert/strict';
import { all, get, run } from '../src/db.js';
import { recheckReplies } from '../src/hooks.js';
import { classifyReply } from '../src/replies.js';
import { insertLead, makeCtx } from './helpers.js';

const HOUR = 3_600_000;
const DAY = 86_400_000;

test('greeting templates are automated even when they arrive hours later; real replies are not', () => {
  const late = 3 * HOUR;
  // Real examples from WhatsApp Business greeting messages
  assert.equal(classifyReply('HELLO 👋👋👋  Welcome, THE AESTHETIC CLINIC (TAC) is excited to serve you with professional aesthetic services and treatments. We offer consultations, product recommendations and you can book.', late).kind, 'auto');
  assert.equal(classifyReply('Welcome To 1705Medspa, Thank you for contacting us.', late).kind, 'auto');
  assert.equal(classifyReply('Hello and Welcome to RJ4 MedSpa 🤍✨ We would be delighted to assist you with your reservation.', late).kind, 'auto');
  assert.equal(classifyReply('Hi, welcome! We are so happy to serve you today', late).kind, 'auto');
  // People answering
  for (const text of ['Yes', 'Ok', 'Good evening', 'Ok, you can send a proposal on our IG', "You're welcome. Kindly tell us how we may serve you", 'Yes please send the demo', 'not interested, thanks']) {
    assert.equal(classifyReply(text, late).kind, 'human', text);
  }
  assert.equal(classifyReply('Yes', 4_000).kind, 'auto', 'an instant answer is still treated as automated');
});

function setup() {
  const t = makeCtx();
  const first = t.clock.t - 3 * DAY;
  const base = { stage: 'replied', first_contacted_at: first, last_contacted_at: first };
  const mk = (name, over = {}) => insertLead(t.db, { name, ...base, ...over });
  const message = (lead) => run(t.db, `INSERT INTO messages(lead_id, account, step, body, status, gateway_message_id, created_at) VALUES(?, 'a', 0, 'first', 'delivered', ?, ?)`, lead.id, `M${lead.id}`, first);
  const reply = (lead, text, afterMs, extra = {}) => run(t.db, `INSERT INTO replies(lead_id, account, text, received_at, is_stop, kind) VALUES(?, 'a', ?, ?, ?, 'human')`, lead.id, text, first + afterMs, extra.stop ? 1 : 0);
  return { ...t, first, mk, message, reply };
}

test('a business that only sent a late greeting template goes back on the follow-up schedule; real replies stay stopped', () => {
  const { ctx, db, first, mk, message, reply } = setup();
  const tac = mk('The Aesthetic Clinic');
  const nectar = mk('Nectar Beauty Hub');
  const mixed = mk('Motec');
  const optedOut = mk('Opted out', { stage: 'opted_out', opted_out_at: first + HOUR });
  for (const l of [tac, nectar, mixed, optedOut]) message(l);
  reply(tac, 'HELLO 👋👋👋  Welcome, THE AESTHETIC CLINIC (TAC) is excited to serve you with professional aesthetic services and treatments.', 3 * HOUR);
  reply(nectar, 'Ok, you can send a proposal on our IG', 8 * 60_000);
  reply(mixed, 'Hello! Welcome to Motec Beauty', 2 * HOUR);
  reply(mixed, 'Yes', 3 * HOUR);
  reply(optedOut, 'stop', 5 * 60_000, { stop: true });

  const result = recheckReplies(ctx);
  assert.equal(result.reclassified, 2, 'the two greeting templates');
  assert.deepEqual(result.restored.map((r) => r.name), ['The Aesthetic Clinic']);

  const back = get(db, 'SELECT stage, replied_at, next_followup_at FROM leads WHERE id = ?', tac.id);
  assert.equal(back.stage, 'contacted');
  assert.equal(back.replied_at, null);
  assert.equal(back.next_followup_at, first + 1 * DAY, 'follow-up 1 is due on the plan\'s first day after the first message (day 1 for a business outside a campaign)');
  assert.equal(get(db, 'SELECT stage FROM leads WHERE id = ?', nectar.id).stage, 'replied');
  assert.equal(get(db, 'SELECT stage FROM leads WHERE id = ?', mixed.id).stage, 'replied', 'it also sent a real "Yes"');
  assert.equal(get(db, 'SELECT stage FROM leads WHERE id = ?', optedOut.id).stage, 'opted_out');
  assert.equal(all(db, `SELECT id FROM replies WHERE kind = 'auto'`).length, 2);
  assert.deepEqual(recheckReplies(ctx).restored, [], 'running it again changes nothing');
});
