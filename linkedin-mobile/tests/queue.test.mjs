import assert from "node:assert/strict";
import test from "node:test";

import { CACHE_KEY, QUEUE_KEY, bodyFor, classify, createStore, discard, enqueue, readCache, readQueue, replay, writeCache } from "../lib/queue.mjs";

function memoryStorage() {
  const data = new Map();
  return {
    data,
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key),
  };
}

const brokenStorage = {
  getItem() {
    throw new Error("blocked");
  },
  setItem() {
    throw new Error("quota");
  },
  removeItem() {
    throw new Error("blocked");
  },
};

function filled(count = 3) {
  const storage = memoryStorage();
  const store = createStore(storage);
  for (let i = 1; i <= count; i += 1) enqueue(store, { prospectId: i, name: `P${i}`, change: { stage: "requested" }, at: `2026-11-26T10:0${i}:00.000Z` });
  return { storage, store };
}

test("a change is saved with the person, the change and the time, in order", () => {
  const { storage, store } = filled(2);
  enqueue(store, { prospectId: 1, name: "P1", change: { note: "call Thursday" }, at: "2026-11-26T11:00:00.000Z" });
  const queue = readQueue(store);
  assert.deepEqual(queue.map((item) => [item.prospectId, item.change]), [[1, { stage: "requested" }], [2, { stage: "requested" }], [1, { note: "call Thursday" }]]);
  assert.equal(new Set(queue.map((item) => item.id)).size, 3);
  assert.equal(queue[0].at, "2026-11-26T10:01:00.000Z");
  assert.equal(JSON.parse(storage.data.get(QUEUE_KEY)).length, 3);
  // a second store over the same storage (a page reload) sees the same queue
  assert.equal(readQueue(createStore(storage)).length, 3);
});

test("storage that throws never breaks the page, and the queue lives on in memory", () => {
  const store = createStore(brokenStorage);
  assert.deepEqual(readQueue(store), []);
  enqueue(store, { prospectId: 7, change: { stage: "accepted" } });
  assert.equal(store.persistent, false);
  assert.equal(readQueue(store).length, 1);
  assert.equal(readCache(store), null);
  writeCache(store, { state: { people: 1 }, prospects: [{ id: 7 }] });
  assert.equal(readCache(store).prospects.length, 1);
  discard(store, [readQueue(store)[0].id]);
  assert.deepEqual(readQueue(store), []);
});

test("damaged saved data is ignored instead of crashing", () => {
  const storage = memoryStorage();
  storage.setItem(QUEUE_KEY, "{not json");
  storage.setItem(CACHE_KEY, JSON.stringify({ prospects: "nope" }));
  const store = createStore(storage);
  assert.deepEqual(readQueue(store), []);
  assert.equal(readCache(store), null);
  storage.setItem(QUEUE_KEY, JSON.stringify([{ id: "a", prospectId: 1, change: { stage: "requested" }, at: "2026-11-26T10:00:00Z" }, { junk: true }, null]));
  assert.equal(readQueue(store).length, 1);
});

test("replay sends everything in order, removes each change once confirmed and empties the queue", async () => {
  const { storage, store } = filled(3);
  const sent = [];
  const leftAtEachSend = [];
  const result = await replay({
    store,
    ping: async () => true,
    send: async (item) => {
      leftAtEachSend.push(readQueue(store).length);
      sent.push(item.prospectId);
      return { kind: "ok" };
    },
  });
  assert.deepEqual(sent, [1, 2, 3]);
  assert.deepEqual(leftAtEachSend, [3, 2, 1]); // the one before was already gone from storage when the next was sent
  assert.deepEqual({ sent: result.sent, failed: result.failed.length, stopped: result.stopped, remaining: result.remaining }, { sent: 3, failed: 0, stopped: null, remaining: 0 });
  assert.equal(storage.data.has(QUEUE_KEY), false);
});

test("nothing is sent when the server does not answer the check", async () => {
  const { store } = filled(2);
  let sends = 0;
  for (const ping of [async () => false, async () => { throw new Error("down"); }]) {
    const result = await replay({ store, ping, send: async () => { sends += 1; return { kind: "ok" }; } });
    assert.equal(result.stopped, "offline");
    assert.equal(result.remaining, 2);
  }
  assert.equal(sends, 0);
});

test("the server dropping out halfway keeps the unsent changes and a second run sends only those", async () => {
  const { store } = filled(4);
  const sent = [];
  let calls = 0;
  const first = await replay({
    store,
    ping: async () => true,
    send: async (item) => {
      calls += 1;
      if (calls === 3) return { kind: "offline", message: "timeout" };
      sent.push(item.prospectId);
      return { kind: "ok" };
    },
  });
  assert.deepEqual({ sent: first.sent, stopped: first.stopped, remaining: first.remaining }, { sent: 2, stopped: "offline", remaining: 2 });
  assert.deepEqual(readQueue(store).map((item) => item.prospectId), [3, 4]);
  const second = await replay({ store, ping: async () => true, send: async (item) => { sent.push(item.prospectId); return { kind: "ok" }; } });
  assert.equal(second.sent, 2);
  assert.deepEqual(sent, [1, 2, 3, 4]); // each exactly once
  assert.deepEqual(readQueue(store), []);
});

test("a send that throws is treated as offline and loses nothing", async () => {
  const { store } = filled(2);
  const result = await replay({ store, ping: async () => true, send: async () => { throw new Error("network"); } });
  assert.equal(result.stopped, "offline");
  assert.equal(readQueue(store).length, 2);
  assert.equal(readQueue(store)[0].error, undefined);
});

test("a change the server refuses is kept with the reason, the rest still go, and it can be discarded", async () => {
  const { store } = filled(3);
  const result = await replay({
    store,
    ping: async () => true,
    send: async (item) => (item.prospectId === 2 ? { kind: "rejected", status: 404, message: "That person is not in the tracker." } : { kind: "ok" }),
  });
  assert.deepEqual({ sent: result.sent, stopped: result.stopped, remaining: result.remaining }, { sent: 2, stopped: null, remaining: 1 });
  assert.equal(result.failed.length, 1);
  const [kept] = readQueue(store);
  assert.equal(kept.prospectId, 2);
  assert.equal(kept.error.status, 404);
  assert.equal(kept.error.message, "That person is not in the tracker.");
  // pressing the button again retries it rather than dropping it
  const again = await replay({ store, ping: async () => true, send: async () => ({ kind: "rejected", status: 404, message: "Still gone." }) });
  assert.equal(again.remaining, 1);
  assert.equal(readQueue(store)[0].error.message, "Still gone.");
  assert.deepEqual(discard(store, [kept.id]), []);
});

test("an expired passcode stops the run without marking anything as failed", async () => {
  const { store } = filled(2);
  const result = await replay({ store, ping: async () => true, send: async () => ({ kind: "auth", message: "Enter the passcode to continue." }) });
  assert.equal(result.stopped, "auth");
  assert.equal(readQueue(store).length, 2);
  assert.ok(readQueue(store).every((item) => !item.error));
});

test("a change added while a run is in progress is picked up and sent once", async () => {
  const { store } = filled(1);
  const sent = [];
  await replay({
    store,
    ping: async () => true,
    send: async (item) => {
      if (item.prospectId === 1) enqueue(store, { prospectId: 9, change: { note: "late" } });
      sent.push(item.prospectId);
      return { kind: "ok" };
    },
  });
  assert.deepEqual(sent, [1, 9]);
  assert.deepEqual(readQueue(store), []);
});

test("an empty queue does not even check the server", async () => {
  const store = createStore(memoryStorage());
  let pinged = false;
  const result = await replay({ store, ping: async () => { pinged = true; return true; }, send: async () => ({ kind: "ok" }) });
  assert.equal(pinged, false);
  assert.equal(result.sent, 0);
});

test("a stage change carries the time it was tapped, unless that is too old or in the future", () => {
  const now = Date.parse("2026-11-26T12:00:00Z");
  const item = { change: { stage: "requested" }, at: "2026-11-26T10:00:00.000Z" };
  assert.deepEqual(bodyFor(item, now), { stage: "requested", at: "2026-11-26T10:00:00.000Z" });
  assert.deepEqual(bodyFor({ ...item, at: "2026-10-20T10:00:00.000Z" }, now), { stage: "requested" });
  assert.deepEqual(bodyFor({ ...item, at: "2026-11-27T10:00:00.000Z" }, now), { stage: "requested" });
  assert.deepEqual(bodyFor({ change: { note: "hi" }, at: item.at }, now), { note: "hi" });
});

test("responses are sorted into sent, offline, sign in again, or refused", () => {
  assert.equal(classify(200), "ok");
  for (const status of [0, 408, 429, 500, 502, 503, 504]) assert.equal(classify(status), "offline");
  assert.equal(classify(401, "passcode"), "auth");
  assert.equal(classify(403, "locked"), "auth");
  for (const status of [400, 403, 404, 409, 422]) assert.equal(classify(status), "rejected");
});

test("a queue emptied by another tab is seen as empty here too", () => {
  const storage = memoryStorage();
  const here = createStore(storage);
  enqueue(here, { prospectId: 1, change: { stage: "requested" } });
  const other = createStore(storage);
  discard(other, [readQueue(other)[0].id]);
  assert.deepEqual(readQueue(here), []);
});
