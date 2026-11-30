// Stage names, next-step buttons and the "what is due" rules.
// These mirror frontend/components/LinkedIn.jsx and backend/app/services/linkedin.py so the phone shows the same thing while the server is away.

export const STAGES = [
  ["new", "To contact"],
  ["requested", "Request sent"],
  ["accepted", "Accepted"],
  ["messaged", "Message sent"],
  ["followup1", "Follow-up 1 sent"],
  ["followup2", "Follow-up 2 sent"],
  ["replied", "Replied"],
  ["call_booked", "Call booked"],
  ["pilot", "Pilot"],
  ["client", "Client"],
  ["not_interested", "Not interested"],
];
export const STAGE_LABEL = Object.fromEntries(STAGES);
export const STAGE_TONE = {
  replied: "green",
  call_booked: "green",
  pilot: "green",
  client: "green",
  not_interested: "red",
  accepted: "purple",
  messaged: "purple",
  followup1: "purple",
  followup2: "purple",
};

const COLUMN = {
  new: null,
  requested: "requested_at",
  accepted: "accepted_at",
  messaged: "messaged_at",
  followup1: "followup1_at",
  followup2: "followup2_at",
  replied: "replied_at",
  call_booked: "call_at",
  pilot: "pilot_at",
  client: "client_at",
  not_interested: "closed_at",
};
const ORDER = Object.keys(COLUMN);

// What you are waiting to do for someone, and the stage that doing it moves them to.
export const DUE = {
  first_message: { text: "Send the first message", button: "Message sent", stage: "messaged" },
  followup1: { text: "Follow-up 1 is due", button: "Follow-up 1 sent", stage: "followup1" },
  followup2: { text: "Follow-up 2 is due", button: "Follow-up 2 sent", stage: "followup2" },
  book_call: { text: "Reply now and offer a day and time", button: "Call booked", stage: "call_booked" },
  withdraw: { text: "No answer in 3 weeks. Withdraw the request", button: "Close", stage: "not_interested" },
};

const STALE_REQUEST_DAYS = 21;
const DAY = 86400000;
const LAGOS_OFFSET = 3600000; // the backend counts "today" on Africa/Lagos time, which is UTC+1 all year

/** The one thing this person is waiting on from you, or null. Same rules as LinkedInTracker.due. */
export function dueFor(p, now = Date.now(), followupDays = [3, 7]) {
  const days = (column) => (p[column] ? Math.floor((now - Date.parse(p[column])) / DAY) : 0);
  if (p.stage === "accepted") return "first_message";
  if (p.stage === "messaged" && days("messaged_at") >= followupDays[0]) return "followup1";
  if (p.stage === "followup1" && days("messaged_at") >= followupDays[1]) return "followup2";
  if (p.stage === "replied") return "book_call";
  if (p.stage === "requested" && days("requested_at") >= STALE_REQUEST_DAYS) return "withdraw";
  return null;
}

/** The row's main button: the overdue step if there is one, otherwise the usual next step. */
export function nextStep(p) {
  if (p.due && DUE[p.due]) return DUE[p.due];
  if (p.stage === "new") return p.channel === "open" ? { button: "Message sent", stage: "messaged" } : { button: "Request sent", stage: "requested" };
  if (p.stage === "requested") return { button: "Accepted", stage: "accepted" };
  if (p.stage === "call_booked") return { button: "Pilot started", stage: "pilot" };
  if (p.stage === "pilot") return { button: "Became a client", stage: "client" };
  return null;
}

export const canReply = (p) => ["requested", "accepted", "messaged", "followup1", "followup2"].includes(p.stage);

/** A copy of the person moved to a stage at a given time. Same rules as LinkedInTracker.stage_changes. */
export function withStage(p, stage, at) {
  if (!(stage in COLUMN) || stage === p.stage) return p;
  const next = { ...p, stage, updated_at: at };
  if (stage === "not_interested") {
    next.closed_at = at;
    return next;
  }
  next.closed_at = null;
  const position = ORDER.indexOf(stage);
  for (const later of ORDER.slice(position + 1, -1)) next[COLUMN[later]] = null;
  const column = COLUMN[stage];
  if (column && !p[column]) next[column] = at;
  if (p.channel === "connect" && position > ORDER.indexOf("accepted") && p.requested_at && !p.accepted_at) next.accepted_at = at;
  return next;
}

/** The list as it will look once the changes saved on this device reach the server. Changes the server refused are left out. */
export function applyQueue(prospects, queue) {
  if (!queue.length) return prospects;
  const byId = new Map(prospects.map((p) => [p.id, p]));
  for (const item of queue) {
    const p = byId.get(item.prospectId);
    if (!p || item.error) continue;
    let next = p;
    if (item.change.stage) next = withStage(next, item.change.stage, item.at);
    if (typeof item.change.note === "string") next = { ...next, note: item.change.note, updated_at: item.at };
    byId.set(p.id, next);
  }
  return prospects.map((p) => byId.get(p.id));
}

/** Today's sending counts worked out from the list, used while changes are still waiting on this device. Same rules as LinkedInTracker.state. */
export function localLimits(prospects, serverLimits, now = Date.now()) {
  const today = Math.floor((now + LAGOS_OFFSET) / DAY) * DAY - LAGOS_OFFSET;
  const week = now - 7 * DAY;
  const since = (p, column, start) => p[column] && Date.parse(p[column]) >= start;
  return {
    ...serverLimits,
    requests_today: prospects.filter((p) => p.channel === "connect" && since(p, "requested_at", today)).length,
    requests_week: prospects.filter((p) => p.channel === "connect" && since(p, "requested_at", week)).length,
    open_today: prospects.filter((p) => p.channel === "open" && since(p, "messaged_at", today)).length,
  };
}

export const FILTERS = [
  ["new", "To contact"],
  ["due", "Do next"],
  ["requested", "Waiting"],
  ["all", "Everyone"],
];

export function matchesFilter(p, filter) {
  if (filter === "all") return true;
  if (filter === "due") return Boolean(p.due);
  return p.stage === filter;
}

export function matchesSearch(p, q) {
  const text = q.trim().toLowerCase();
  if (!text) return true;
  return [p.name, p.company, p.title, p.niche, p.location].join(" ").toLowerCase().includes(text);
}
