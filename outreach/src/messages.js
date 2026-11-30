// Message copy for solar companies. Rules-based, no model calls. Wording follows ../solar_outreach_scripts.md
// (AI assistants that answer solar leads fast and book site surveys); no invented facts about the recipient.
import { greetingPeriod } from './time.js';

const GREETING = /^Hello, good (?:morning|afternoon|evening)!/;
const MAX_BRAND = 40;
const LEGAL_SUFFIX = /(?:,?\s+)(?:limited|ltd\.?|plc\.?|llc\.?|inc\.?|incorporated|corporation|corp\.?)\s*$/i;
const BRANCH = /\s+(?:\||[–—]|-)\s+[^\n]*(?:branch|outlet|location)\s*$/i;

function clean(value) {
  return String(value ?? '').normalize('NFKC').replace(/\p{C}/gu, ' ').split(/\s+/).filter(Boolean).join(' ');
}

/** "Sunrise Hotels Ltd - Wuse Branch" -> "Sunrise Hotels". name is null when it cannot be shortened safely. */
export function shortenBusinessName(value) {
  let candidate = clean(value).replace(BRANCH, '').trim();
  for (;;) {
    const next = candidate.replace(LEGAL_SUFFIX, '').trim().replace(/^,+|,+$/g, '');
    if (next === candidate) break;
    candidate = next;
  }
  candidate = candidate.replace(/\s*\([^()]*\b(?:branch|outlet|location)\)\s*$/i, '').trim();
  if (!candidate || candidate.length > MAX_BRAND) return { name: null };
  return { name: candidate };
}

// Written the way a person types on WhatsApp: short, plain, one question. No pitch-deck words, no invented facts about the recipient.
// Two variants per step (picked from the lead id) so a batch of owners does not all receive identical text.
const FIRST = [
  (c) => `${c.greeting}\n\nI'm looking at solar installers in ${c.city}. When someone enquires about solar and your team is out on a job, how quickly do you usually get back to them? I ask because those enquiries tend to go to whoever replies first.\n\nI set up a system that replies to them straight away and books the serious ones into your calendar. Happy to show you a quick example if you're curious.`,
  (c) => `${c.greeting}\n\nQuick question for ${c.biz}. When a new solar enquiry comes in and nobody's free to answer, what happens to it? Does it wait till someone's back?\n\nI help solar companies in ${c.city} reply to those people at once and get a site visit booked. Can I send you a short video of how it works?`,
];

// Follow-up 1 (day 1): a light nudge. Follow-up 2 (day 3): a different angle. Follow-up 3 (day 5): a polite last note.
const FOLLOW_UP_1 = [
  (c) => `${c.greeting}\n\nMy earlier message probably got buried. Would a 1-minute video of how it would work for ${c.biz} be useful?`,
  (c) => `${c.greeting}\n\nJust following up on my message about ${c.biz}. Should I send the short video, or is this not a priority right now?`,
];

const FOLLOW_UP_2 = [
  (c) => `${c.greeting}\n\nOne more thought. Most people looking for solar message a few companies and go with the first one that answers properly. That's the gap I help ${c.biz} close. Want to see it?`,
  (c) => `${c.greeting}\n\nWhen your team is busy on site, do solar enquiries in ${c.city} just wait until later? That's the only thing I help with, and I can show you what it looks like for ${c.biz}.`,
];

const FOLLOW_UP_3 = [
  (c) => `${c.greeting}\n\nI won't keep messaging after this. If getting back to solar enquiries faster is ever something ${c.biz} wants help with, just reply "demo" and I'll send it over. All the best.`,
  (c) => `${c.greeting}\n\nOk, I'll leave it here so I'm not a bother. If it becomes useful for ${c.biz} later, reply "demo" and I'll send the video. Take care.`,
];

const TEMPLATES = [FIRST, FOLLOW_UP_1, FOLLOW_UP_2, FOLLOW_UP_3];

/**
 * Build the text for a step: 0 = first message, 1.. = follow-ups.
 * The variant is picked from the lead id, so a lead always gets the same wording for the same step.
 */
export function buildMessage(lead, step, cfg, now = Date.now()) {
  if (lead.script) { // campaign lead: the dashboard backend already rendered every step for this business
    try {
      const steps = JSON.parse(lead.script);
      if (Array.isArray(steps) && steps.length) {
        // The script was saved with a fixed greeting; make it match the time of day the message actually goes out.
        const text = String(steps[Math.min(step, steps.length - 1)]).replace(GREETING, `Hello, good ${greetingPeriod(now)}!`);
        return { text, template: `campaign-s${step}` };
      }
    } catch { /* fall through to the default copy */ }
  }
  const family = TEMPLATES[Math.min(step, TEMPLATES.length - 1)];
  const variant = lead.id % family.length;
  const ctx = {
    greeting: `Hello, good ${greetingPeriod(now)}!`,
    biz: lead.short_name || shortenBusinessName(lead.name).name || 'your business',
    city: lead.city,
  };
  return { text: family[variant](ctx), template: `solar-s${step}-v${variant + 1}` };
}

// An opt-out phrase at the start of a short message ("Stop", "please stop messaging me", "don't contact me").
// Phrases in the middle of a sentence ("bus stop", "do not stop the offer") are not opt-outs.
const STOP_PATTERN = /^(?:(?:please|pls|kindly)\s+)?(?:stop|unsubscribe|opt[\s-]?out|remove me|no more|(?:do not|don'?t|dont)\s+(?:contact|message|text|disturb|send|call))\b/i;

/** True when a reply is an opt-out request. */
export function isStopMessage(text) {
  if (typeof text !== 'string') return false;
  const t = text.trim();
  return t.split(/\s+/).length <= 8 && STOP_PATTERN.test(t);
}
