import assert from "node:assert/strict";
import test from "node:test";

import { applyQueue, canReply, dueFor, localLimits, matchesFilter, matchesSearch, nextStep, withStage } from "../lib/steps.mjs";

const NOW = Date.parse("2026-11-26T12:00:00Z");
const ago = (days, hours = 0) => new Date(NOW - days * 86400000 - hours * 3600000).toISOString();
const person = (extra = {}) => ({
  id: 1, name: "Ada Obi", company: "Talent Co", title: "Founder", niche: "Recruitment", location: "Lagos", channel: "connect", stage: "new", note: "",
  requested_at: null, accepted_at: null, messaged_at: null, followup1_at: null, followup2_at: null, replied_at: null, call_at: null, pilot_at: null, client_at: null, closed_at: null,
  ...extra,
});

test("what is due follows the same rules as the server", () => {
  assert.equal(dueFor(person(), NOW), null);
  assert.equal(dueFor(person({ stage: "accepted" }), NOW), "first_message");
  assert.equal(dueFor(person({ stage: "messaged", messaged_at: ago(2, 23) }), NOW), null);
  assert.equal(dueFor(person({ stage: "messaged", messaged_at: ago(3) }), NOW), "followup1");
  assert.equal(dueFor(person({ stage: "followup1", messaged_at: ago(6) }), NOW), null);
  assert.equal(dueFor(person({ stage: "followup1", messaged_at: ago(7) }), NOW), "followup2");
  assert.equal(dueFor(person({ stage: "replied" }), NOW), "book_call");
  assert.equal(dueFor(person({ stage: "requested", requested_at: ago(20) }), NOW), null);
  assert.equal(dueFor(person({ stage: "requested", requested_at: ago(21) }), NOW), "withdraw");
});

test("the main button uses the dashboard's wording", () => {
  assert.deepEqual(nextStep(person()), { button: "Request sent", stage: "requested" });
  assert.deepEqual(nextStep(person({ channel: "open" })), { button: "Message sent", stage: "messaged" });
  assert.deepEqual(nextStep(person({ stage: "requested" })), { button: "Accepted", stage: "accepted" });
  assert.equal(nextStep(person({ stage: "accepted", due: "first_message" })).button, "Message sent");
  assert.equal(nextStep(person({ stage: "messaged", due: "followup1" })).button, "Follow-up 1 sent");
  assert.equal(nextStep(person({ stage: "followup1", due: "followup2" })).button, "Follow-up 2 sent");
  assert.equal(nextStep(person({ stage: "replied", due: "book_call" })).button, "Call booked");
  assert.equal(nextStep(person({ stage: "call_booked" })).button, "Pilot started");
  assert.equal(nextStep(person({ stage: "pilot" })).button, "Became a client");
  assert.equal(nextStep(person({ stage: "messaged" })), null);
  assert.equal(canReply(person({ stage: "messaged" })), true);
  assert.equal(canReply(person()), false);
});

test("moving a stage records dates the way the server does", () => {
  const at = "2026-11-26T09:00:00.000Z";
  const requested = withStage(person(), "requested", at);
  assert.equal(requested.requested_at, at);
  const replied = withStage(requested, "replied", "2026-11-26T10:00:00.000Z"); // skipping ahead counts as accepted
  assert.equal(replied.accepted_at, "2026-11-26T10:00:00.000Z");
  assert.equal(replied.replied_at, "2026-11-26T10:00:00.000Z");
  assert.equal(replied.messaged_at, null);
  const back = withStage(replied, "requested", "2026-11-26T11:00:00.000Z"); // a correction clears later dates and keeps the first one
  assert.equal(back.requested_at, at);
  assert.equal(back.replied_at, null);
  assert.equal(back.accepted_at, null);
  const closed = withStage(back, "not_interested", "2026-11-26T11:30:00.000Z");
  assert.equal(closed.closed_at, "2026-11-26T11:30:00.000Z");
  assert.equal(closed.requested_at, at);
  assert.equal(withStage(closed, "requested", at).closed_at, null);
  assert.equal(withStage(person(), "nonsense", at).stage, "new");
});

test("saved changes are shown on top of the last list, except the ones the server refused", () => {
  const list = [person(), person({ id: 2, name: "Ben" }), person({ id: 3, name: "Cy" })];
  const queue = [
    { id: "a", prospectId: 1, change: { stage: "requested" }, at: "2026-11-26T09:00:00.000Z" },
    { id: "b", prospectId: 1, change: { note: "met at the summit" }, at: "2026-11-26T09:05:00.000Z" },
    { id: "c", prospectId: 2, change: { stage: "requested" }, at: "2026-11-26T09:10:00.000Z", error: { status: 404, message: "gone" } },
    { id: "d", prospectId: 99, change: { stage: "requested" }, at: "2026-11-26T09:15:00.000Z" },
  ];
  const view = applyQueue(list, queue);
  assert.equal(view[0].stage, "requested");
  assert.equal(view[0].requested_at, "2026-11-26T09:00:00.000Z");
  assert.equal(view[0].note, "met at the summit");
  assert.equal(view[1].stage, "new");
  assert.equal(view[2], list[2]);
  assert.equal(list[0].stage, "new"); // the saved list itself is not changed
});

test("today's counts include changes still on this device and use the dashboard's day", () => {
  const list = [
    person({ id: 1, requested_at: "2026-11-26T08:00:00Z" }),
    person({ id: 2, requested_at: "2026-11-25T23:30:00Z" }), // already the 26th in Lagos
    person({ id: 3, requested_at: "2026-11-25T22:30:00Z" }), // still the 25th in Lagos
    person({ id: 4, requested_at: "2026-11-18T08:00:00Z" }), // more than 7 days ago
    person({ id: 5, channel: "open", messaged_at: "2026-11-26T09:00:00Z", requested_at: "2026-11-26T09:00:00Z" }),
  ];
  const limits = localLimits(list, { requests_per_day: 20, requests_per_week: 100, open_per_day: 20, requests_today: 0 }, NOW);
  assert.deepEqual(limits, { requests_per_day: 20, requests_per_week: 100, open_per_day: 20, requests_today: 2, requests_week: 3, open_today: 1 });
});

test("filters and search", () => {
  assert.equal(matchesFilter(person(), "new"), true);
  assert.equal(matchesFilter(person({ stage: "requested" }), "requested"), true);
  assert.equal(matchesFilter(person({ stage: "accepted", due: "first_message" }), "due"), true);
  assert.equal(matchesFilter(person(), "due"), false);
  assert.equal(matchesFilter(person({ stage: "client" }), "all"), true);
  assert.equal(matchesSearch(person(), " talent "), true);
  assert.equal(matchesSearch(person(), "LAGOS"), true);
  assert.equal(matchesSearch(person(), "berlin"), false);
});
