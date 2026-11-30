// Tell a person's reply from an automated one (WhatsApp Business greeting, away message, menu bot, AI assistant).
// Only a human reply stops follow-ups; an automated answer is recorded and ignored. Mirrors backend/app/services/reply_kind.py.
const STRONG = [
  /\bout of (the )?office\b/i,
  /\bauto[- ]?(matic(ally)?)?[- ]?(reply|response|responder|generated|message)\b/i,
  /\bautomated (message|response|reply|assistant|system|email)\b/i,
  /\bthis is an? (automated|auto)\b/i,
  /\b(virtual|digital|ai) (assistant|agent|receptionist)\b/i,
  /\b(i'?m|i am|this is) (an? )?(ai|bot|chatbot|virtual assistant|digital assistant)\b/i,
  /\bchat ?bot\b/i,
  /\b(do not|don'?t) reply to this (message|email)\b/i,
  /\bno[- ]?reply\b/i,
  /\b(select|choose) (an )?option\b/i,
  /\b(reply|press|type|send) (with )?(the )?(number )?[1-9]\b (for|to)\b/i,
  /\b(i am|i'?m|we are|we'?re) (currently )?(away|on (leave|vacation|holiday)|unavailable)\b/i,
  // A greeting template ("HELLO 👋 Welcome, <Business> is excited to serve you..."). WhatsApp Business sends these whenever a chat reopens, even hours later.
  /^\W*(hello|hi|hey|good (morning|afternoon|evening|day)|dear \w+)?\W*(and )?welcome\b/i,
  /\b(is|are) (so |very )?(excited|delighted|thrilled|happy|pleased) to (serve|assist|help|have) you\b/i,
];
const WEAK = [
  /\bthank(s| you) for (contacting|reaching out|messaging|your (message|inquiry|enquiry)|getting in touch)\b/i,
  /\bwe (have )?(received|got) your (message|inquiry|enquiry|email)\b/i,
  /\bwe('ll| will) (get back|respond|reply|revert|be in touch|contact you)\b/i,
  /\b(our|business|working|opening|office) hours\b/i,
  /\b(we are|we'?re) (currently )?(closed|offline)\b/i,
  /\b(a|one) (member|representative|agent) (of our team )?will\b/i,
  /\bhow (can|may) (we|i) (help|assist) you\b/i,
  /\bwelcome to\b/i,
  /\bplease (leave|drop) (a|your) (message|details)\b/i,
];
const HUMAN = /\b(yes|yeah|sure|ok(ay)?|interested|tell me more|send (me )?(the |a )?(demo|details|info|link|video)|how much|price|cost|call me|let'?s (talk|chat)|schedule|book|not interested|no thanks|stop|unsubscribe|who (is|are) you|what (is|do) (this|you))\b/i;
export const INSTANT_MS = 10_000;

/** { kind: 'human' | 'auto', reason }. `sinceSendMs` is how long after our last message the answer arrived (null when unknown). */
export function classifyReply(text, sinceSendMs = null) {
  const body = String(text ?? '').slice(0, 1500);
  if (STRONG.some((p) => p.test(body))) return { kind: 'auto', reason: 'automated wording' };
  if (sinceSendMs !== null && sinceSendMs >= 0 && sinceSendMs < INSTANT_MS) return { kind: 'auto', reason: 'replied within seconds' };
  if (!HUMAN.test(body) && WEAK.some((p) => p.test(body))) return { kind: 'auto', reason: 'standard auto-response wording' };
  return { kind: 'human', reason: '' };
}
