"""Tell a person's reply from an automated one (out-of-office, auto-acknowledgement, WhatsApp Business greeting, menu bot, AI assistant).

Only a human reply stops follow-ups. An automated answer is recorded but ignored, so the sequence carries on until a person answers.
The same rules exist in outreach/src/replies.js for WhatsApp: keep the two in step.
"""
import re

I = re.I
STRONG = [re.compile(p, I) for p in (
    r"\bout of (the )?office\b",
    r"\bauto[- ]?(matic(ally)?)?[- ]?(reply|response|responder|generated|message)\b",
    r"\bautomated (message|response|reply|assistant|system|email)\b",
    r"\bthis is an? (automated|auto)\b",
    r"\b(virtual|digital|ai) (assistant|agent|receptionist)\b",
    r"\b(i'?m|i am|this is) (an? )?(ai|bot|chatbot|virtual assistant|digital assistant)\b",
    r"\bchat ?bot\b",
    r"\b(do not|don'?t) reply to this (message|email)\b",
    r"\bno[- ]?reply\b",
    r"\b(select|choose) (an )?option\b",
    r"\b(reply|press|type|send) (with )?(the )?(number )?[1-9]\b (for|to)\b",
    r"\b(i am|i'?m|we are|we'?re) (currently )?(away|on (leave|vacation|holiday)|unavailable)\b",
    r"^\W*(hello|hi|hey|good (morning|afternoon|evening|day)|dear \w+)?\W*(and )?welcome\b",  # greeting template, whenever it arrives
    r"\b(is|are) (so |very )?(excited|delighted|thrilled|happy|pleased) to (serve|assist|help|have) you\b",
    r"\bundeliverable\b|\bdelivery (status )?notification\b",
)]
WEAK = [re.compile(p, I) for p in (
    r"\bthank(s| you) for (contacting|reaching out|messaging|your (message|inquiry|enquiry)|getting in touch)\b",
    r"\bwe (have )?(received|got) your (message|inquiry|enquiry|email)\b",
    r"\bwe('ll| will) (get back|respond|reply|revert|be in touch|contact you)\b",
    r"\b(our|business|working|opening|office) hours\b",
    r"\b(we are|we'?re) (currently )?(closed|offline)\b",
    r"\b(a|one) (member|representative|agent) (of our team )?will\b",
    r"\bhow (can|may) (we|i) (help|assist) you\b",
    r"\bwelcome to\b",
    r"\bplease (leave|drop) (a|your) (message|details)\b",
)]
HUMAN = re.compile(r"\b(yes|yeah|sure|ok(ay)?|interested|tell me more|send (me )?(the |a )?(demo|details|info|link|video)|how much|price|cost|call me|let'?s (talk|chat)|"
                   r"schedule|book|not interested|no thanks|stop|unsubscribe|who (is|are) you|what (is|do) (this|you))\b", I)
INSTANT_SECONDS = 10
MAX_TEXT = 1500


def classify_reply(text='', seconds_after_send=None, header_auto=False):
    """('human' | 'auto', reason). `header_auto` is an Auto-Submitted / Precedence style signal from an email header."""
    if header_auto:
        return 'auto', 'automatic-reply header'
    body = (text or '')[:MAX_TEXT]
    for pattern in STRONG:
        if pattern.search(body):
            return 'auto', 'automated wording'
    if seconds_after_send is not None and 0 <= seconds_after_send < INSTANT_SECONDS:
        return 'auto', 'replied within seconds'
    if not HUMAN.search(body):
        for pattern in WEAK:
            if pattern.search(body):
                return 'auto', 'standard auto-response wording'
    return 'human', ''
