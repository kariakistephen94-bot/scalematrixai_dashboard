import random
from datetime import datetime, timedelta, timezone

import pytest

from app.services import email_engine as ee
from app.services import email_followups as fu
from app.services.mailboxes import MailError
from test_email_engine import PROFILE, FakeBoxes, engine, run

UTC = timezone.utc
MON = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)  # Monday: 12:00 in the UK and 13:00 in Italy (open), 15:00 in Qatar (open), 06:00 in the US (closed)
DAY = timedelta(days=1)


def biz(id_, country='uk', **extra):
    return {'id': id_, 'name': f'Biz {id_}', 'city': 'York', 'country': country, 'niche': 'hvac', 'email': f'{id_}@biz.com', 'status': 'new', 'score': 5, **extra}


async def ready(e, followups=True, **plan):
    await e.update_settings(auto_send=True, profile={**PROFILE, 'sender_name': 'Stephen Kariaki'})
    if plan:
        await e.update_plan(**plan)
    if followups:
        await e.update_followups(on=True)


def add(e, *leads):
    for lead in leads:
        e.store.rows[f"email_lead:{lead['id']}"] = lead


def recipients(boxes):
    return [m[0] for m in boxes.sent]


# ---------------- country hours and the daily plan ----------------
def test_first_emails_only_go_out_inside_each_countrys_own_hours():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1', 'uk'), biz('q1', 'qa'), biz('a1', 'us'))

    async def go():
        await ready(e, followups=False)
        assert {await e.send_tick(MON), await e.send_tick(MON)} == {'sent'}
        assert await e.send_tick(MON) == 'idle', 'the US lead waits: it is 06:00 in Chicago'
        assert sorted(recipients(boxes)) == ['q1@biz.com', 'u1@biz.com']
        assert await e.send_tick(MON.replace(hour=17)) == 'sent'  # 11:00 in Chicago
        assert recipients(boxes)[-1] == 'a1@biz.com'
    run(go())


def test_qatar_is_emailed_on_sunday_and_not_on_friday():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('q1', 'qa'))

    async def go():
        await ready(e, followups=False)
        assert await e.send_tick(datetime(2026, 11, 6, 8, 0, tzinfo=UTC)) == 'idle'  # Friday
        assert await e.send_tick(datetime(2026, 11, 8, 8, 0, tzinfo=UTC)) == 'sent'  # Sunday
    run(go())


def test_daily_total_and_the_cap_on_the_day_session():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, *[biz(f'u{i}', 'uk') for i in range(3)], *[biz(f'a{i}', 'us') for i in range(3)])

    async def go():
        await ready(e, followups=False, daily_limit=3, day_limit=1)
        assert await e.send_tick(MON) == 'sent'
        assert await e.send_tick(MON + timedelta(minutes=20)) == 'idle', 'the day session is used up and the US is still closed'
        night = MON.replace(hour=17)
        assert await e.send_tick(night) == 'sent' and await e.send_tick(night + timedelta(minutes=5)) == 'sent'
        assert await e.send_tick(night + timedelta(minutes=10)) == 'full', 'three in the day is the daily total'
        assert len(boxes.sent) == 3
        view = e.plan_view(await e.config(), await e.load(), night + timedelta(minutes=10))
        assert view['daily_limit'] == 3 and view['used'] == {'total': 3, 'day': 1, 'night': 2}
    run(go())


def test_unused_day_budget_is_still_available_at_night():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, *[biz(f'a{i}', 'us') for i in range(4)])

    async def go():
        await ready(e, followups=False, daily_limit=4, day_limit=2)
        night = MON.replace(hour=17)
        assert [await e.send_tick(night + timedelta(minutes=5 * i)) for i in range(5)] == ['sent'] * 4 + ['full']
    run(go())


def test_a_country_that_is_switched_off_is_never_emailed():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('d1', 'it'))

    async def go():
        await ready(e, followups=False)
        await e.update_plan(countries={'it': False})
        assert await e.send_tick(MON) == 'idle'
        await e.update_plan(countries={'it': True})
        assert await e.send_tick(MON) == 'sent'
        with pytest.raises(MailError):
            await e.update_plan(countries={'de': True})  # Germany was removed: it is not a country this system knows
        with pytest.raises(MailError):
            await e.update_plan(daily_limit=10, day_limit=20)
    run(go())


def test_day_and_night_run_at_their_own_pace():
    e = engine()
    e.rng = random.Random(1)
    plan = {'daily_limit': 75, 'day_limit': 45, 'countries': {c: True for c in ee.regions.REGIONS}}
    day = [e._gap(plan, {}, MON, 'uk') for _ in range(20)]
    night = [e._gap(plan, {}, MON.replace(hour=17), 'us') for _ in range(20)]
    # day: 4.5 hours left of the UK window / 45 emails = 360s; night: 4.5 hours left of the US window / 75 emails = 216s (each +/-30%)
    assert all(0.7 * 360 <= g <= 1.3 * 360 for g in day) and all(0.7 * 216 <= g <= 1.3 * 216 for g in night)
    assert e._gap(plan, {}, MON.replace(hour=22), 'us') is None, 'nothing left to send in a closed session'


# ---------------- follow-up schedule rules (pure) ----------------
def test_follow_up_days_are_counted_from_the_first_email_with_a_minimum_gap():
    plan = [3, 7, 12]
    first = MON
    lead = {'status': 'emailed', 'emailed_at': first.isoformat(), 'email': 'a@b.com', 'fu_sent': 0, 'fu_log': []}
    box = {'enabled': True, 'status': 'connected', 'reply_tracking': True}
    s = fu.state_of(lead, plan, first + DAY, box=box)
    assert s['state'] == 'scheduled' and s['next_n'] == 1 and s['due_at'] == first + 3 * DAY
    assert fu.state_of(lead, plan, first + 3 * DAY, box=box)['state'] == 'due'
    late = {**lead, 'fu_sent': 1, 'fu_log': [{'n': 1, 'at': (first + 20 * DAY).isoformat()}]}  # follow-up 1 went out very late
    assert fu.state_of(late, plan, first + 20 * DAY, box=box)['due_at'] == first + 23 * DAY, 'never closer than 3 days after the previous one'
    on_time = {**lead, 'fu_sent': 1, 'fu_log': [{'n': 1, 'at': (first + 3 * DAY).isoformat()}]}
    assert fu.state_of(on_time, plan, first + 4 * DAY, box=box)['due_at'] == first + 7 * DAY


def test_who_is_stopped_and_why():
    plan = [3, 7, 12]
    box = {'enabled': True, 'status': 'connected', 'reply_tracking': True}
    base = {'status': 'emailed', 'emailed_at': MON.isoformat(), 'email': 'a@b.com', 'fu_sent': 0}
    at = MON + 4 * DAY
    assert fu.state_of({**base, 'replied_at': 'x'}, plan, at, box=box)['state'] == 'replied'
    assert fu.state_of({**base, 'bounced_at': 'x'}, plan, at, box=box)['state'] == 'bounced'
    assert fu.state_of(base, plan, at, suppressed={'a@b.com'}, box=box)['state'] == 'opted_out'
    assert fu.state_of({**base, 'fu_sent': 3}, plan, at, box=box)['state'] == 'complete'
    assert fu.state_of(base, plan, MON + 40 * DAY, box=box)['state'] == 'expired'
    assert fu.state_of({**base, 'status': 'new'}, plan, at, box=box)['state'] == 'not_started'
    assert fu.state_of({**base, 'test': True}, plan, at, box=box)['state'] == 'excluded'
    assert fu.state_of(base, plan, at, box={**box, 'reply_tracking': False}) ['state'] == 'blocked'
    assert fu.state_of(base, plan, at, box=None)['state'] == 'blocked'


# ---------------- the engine sends follow-ups ----------------
def test_three_follow_ups_in_the_same_thread_in_order_then_the_sequence_ends():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'))

    async def go():
        await ready(e)
        assert await e.send_tick(MON) == 'sent'  # the first email
        first_subject = boxes.sent[0][1]
        assert await e.send_tick(MON + 2 * DAY) == 'idle', 'day 2: nothing is due yet'
        assert await e.send_tick(MON + 3 * DAY) == 'sent'  # Thursday: follow-up 1
        to, subject, body = boxes.sent[1]
        assert to == 'u1@biz.com' and subject == f'Re: {first_subject}'
        assert body.startswith('Hi there,\n\nI\'m following up on my previous email.') and '\n\n- Stephen Kariaki\n\nP.S. If this isn\'t relevant' in body
        assert body.rstrip().endswith('I won\'t follow up.') and 'ScaleMatrix' not in body
        assert boxes.threads[1] == {'to': 'u1@biz.com', 'in_reply_to': '<1>', 'references': '<1>', 'thread_id': 't1', 'box_id': 'a'}
        assert await e.send_tick(MON + 4 * DAY) == 'idle'
        assert await e.send_tick(MON + 7 * DAY) == 'sent'  # Monday 16th: follow-up 2, replying to follow-up 1
        assert boxes.threads[2]['in_reply_to'] == '<2>' and boxes.threads[2]['references'] == '<1> <2>'
        assert 'quick example' not in boxes.sent[2][2].split('\n\n- ')[0] or 'check in once more' in boxes.sent[2][2]
        assert await e.send_tick(MON + 12 * DAY) == 'idle', 'day 12 is a Saturday: the UK is closed'
        assert await e.send_tick(MON + 14 * DAY) == 'sent'  # Monday 23rd: follow-up 3
        assert 'last email' in boxes.sent[3][2]
        assert await e.send_tick(MON + 15 * DAY) == 'idle' and len(boxes.sent) == 4, 'the sequence is over'
        lead = (await e.load())['u1']
        assert lead['fu_sent'] == 3 and [x['n'] for x in lead['fu_log']] == [1, 2, 3]
        assert (await e.followup_overview(status='complete', at=MON + 15 * DAY))['counts']['complete'] == 1
    run(go())


def test_a_business_that_replies_is_never_followed_up_and_an_automatic_reply_does_not_count():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'), biz('u2'))

    async def go():
        await ready(e)
        await e.send_tick(MON)
        await e.send_tick(MON + timedelta(minutes=10))
        boxes.replies['u1'] = {'kind': 'reply', 'from': 'Ann <u1@biz.com>', 'at': (MON + DAY).isoformat(), 'snippet': 'Yes please'}
        boxes.replies['u2'] = {'kind': 'auto', 'from': 'u2@biz.com', 'at': (MON + DAY).isoformat(), 'snippet': 'Out of office'}
        sent_before = len(boxes.sent)
        thursday = MON + 3 * DAY + timedelta(minutes=15)
        assert await e.send_tick(thursday) == 'sent'  # one email per tick: the business that did not answer
        assert await e.send_tick(thursday + timedelta(minutes=5)) == 'idle'  # the other tick finds the reply and sends nothing
        assert recipients(boxes)[sent_before:] == ['u2@biz.com'], 'only the business that did not answer is followed up'
        loaded = await e.load()
        assert loaded['u1']['replied_at'] and 'u1@biz.com' in e._suppress and not loaded['u1'].get('fu_log')
        assert loaded['u2']['auto_reply_at'] and loaded['u2']['fu_sent'] == 1
        assert await e.send_tick(thursday + timedelta(minutes=30)) == 'idle'
    run(go())


def test_if_replies_cannot_be_checked_nobody_is_emailed_again():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'))

    async def go():
        await ready(e)
        await e.send_tick(MON)

        async def broken(box_id, pending):
            raise MailError('Reconnect this Gmail account to allow reply tracking.', 403)
        boxes.find_replies = broken
        assert await e.send_tick(MON + 3 * DAY) == 'idle' and len(boxes.sent) == 1
    run(go())


def test_follow_ups_off_means_none_are_sent_and_new_businesses_go_out_as_normal():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'))

    async def go():
        await ready(e, followups=False)
        await e.send_tick(MON)
        add(e, biz('u2'))
        e._leads['u2'] = biz('u2')
        assert await e.send_tick(MON + 3 * DAY) == 'sent' and recipients(boxes) == ['u1@biz.com', 'u2@biz.com']
        assert e.followup_day(await e.config(), await e.load(), MON + 3 * DAY) is False
    run(go())


def test_on_a_follow_up_day_no_new_business_is_emailed_all_day_and_the_next_day_is_free():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'))

    async def go():
        await ready(e)
        await e.send_tick(MON)
        e._leads['u2'] = biz('u2')  # a new business is waiting
        thursday = MON + 3 * DAY
        assert await e.send_tick(thursday) == 'sent' and boxes.sent[-1][1].startswith('Re: ')  # follow-up 1
        for i in range(1, 6):  # the rest of Thursday: no follow-ups are left, but it is still a follow-up day
            assert await e.send_tick(thursday + timedelta(minutes=30 * i)) == 'idle'
        assert 'u2@biz.com' not in recipients(boxes)
        assert await e.send_tick(MON + 4 * DAY) == 'sent' and recipients(boxes)[-1] == 'u2@biz.com', 'Friday has nothing due: new businesses resume'
    run(go())


def test_follow_ups_count_toward_the_daily_total():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'), biz('u2'))

    async def go():
        await ready(e)
        await e.send_tick(MON)
        await e.send_tick(MON + timedelta(minutes=2))
        await e.update_plan(daily_limit=1)  # one email a day from now on
        thursday = MON + 3 * DAY + timedelta(minutes=10)
        assert await e.send_tick(thursday) == 'sent' and boxes.sent[-1][1].startswith('Re: ')  # follow-up 1 for one business
        assert await e.send_tick(thursday + timedelta(minutes=5)) == 'full', 'the other follow-up waits: the day is used up'
        assert len(boxes.sent) == 3
        assert (await e.config())['plan']['day_limit'] == 1, 'lowering the total pulled the day session down with it'
    run(go())


def test_a_business_reached_late_gets_follow_ups_spaced_out_not_back_to_back():
    boxes = FakeBoxes()
    e = engine(boxes)
    old = biz('u1', status='emailed', emailed_at=(MON - 10 * DAY).isoformat(), mailbox_id='a', mailbox='me@gmail.com', message_id='<0>', thread_id='t0', subject='Quick idea', opens=0)
    add(e, old)

    async def go():
        await ready(e)
        assert await e.send_tick(MON) == 'sent'  # follow-up 1 goes out right away: it is long overdue
        assert await e.send_tick(MON + DAY) == 'idle' and await e.send_tick(MON + 2 * DAY) == 'idle'
        view = await e.followup_overview(status='active', at=MON + DAY)
        steps = view['items'][0]['steps']
        assert fu.parse(steps[1]['due_at']) == MON + 3 * DAY, 'follow-up 2 is at least 3 days after follow-up 1, even though day 7 has long passed'
        assert await e.send_tick(MON + 3 * DAY) == 'sent' and len(boxes.sent) == 2
    run(go())


def test_businesses_emailed_long_ago_are_left_alone():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1', status='emailed', emailed_at=(MON - 40 * DAY).isoformat(), mailbox_id='a', message_id='<0>', thread_id='t0', subject='x'))

    async def go():
        await ready(e)
        assert await e.send_tick(MON) == 'idle' and not boxes.sent
        assert (await e.followup_overview(status='expired', at=MON))['counts']['expired'] == 1
    run(go())


def test_blocked_follow_ups_are_explained_and_do_not_hold_back_new_businesses():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'))

    async def go():
        await ready(e)
        await e.send_tick(MON)
        e._leads['u2'] = biz('u2')
        original = boxes.list
        boxes.list = lambda: [{**original()[0], 'reply_tracking': False}]
        view = await e.followup_overview(status='active', at=MON + 3 * DAY)
        assert view['items'][0]['state'] == 'blocked' and 'replies cannot be tracked' in view['items'][0]['reason']
        assert await e.send_tick(MON + 3 * DAY) == 'sent' and recipients(boxes)[-1] == 'u2@biz.com', 'a business that cannot be followed up does not freeze new emails'
    run(go())


def test_overview_and_detail_show_the_schedule_and_each_email_as_it_will_read():
    boxes = FakeBoxes()
    e = engine(boxes)
    add(e, biz('u1'), biz('d1', 'it'))

    async def go():
        await ready(e)
        await e.send_tick(MON)
        await e.send_tick(MON + timedelta(minutes=5))
        view = await e.followup_overview(at=MON + timedelta(minutes=10))
        assert view['on'] is True and view['days'] == [3, 7, 12] and len(view['examples']) == 4 and view['counts']['scheduled'] == 2
        assert len(view['calendar']) == 14 and {d['kind'] for d in view['calendar']} <= {'followup', 'new', 'closed'}
        item = next(i for i in view['items'] if i['id'] == 'u1')
        assert [s['days'] for s in item['steps']] == [3, 7, 12] and item['steps'][0]['status'] == 'next'
        assert fu.parse(item['steps'][0]['send_from']) == fu.parse(item['first_email_at']) + 3 * DAY, 'day 3 at the same time of day, which is inside the UK hours'
        detail = await e.followup_detail('u1', at=MON + timedelta(minutes=10))
        u1_subject = boxes.sent[recipients(boxes).index('u1@biz.com')][1]
        assert detail['state'] == 'scheduled' and detail['first']['subject'] == u1_subject
        assert detail['steps'][0]['subject'] == f'Re: {u1_subject}' and '- Stephen' in detail['steps'][0]['body']
        assert (await e.followup_detail('nope')) is None
        assert (await e.followup_overview(q='biz d1', at=MON + timedelta(minutes=10)))['total'] == 1
    run(go())


def test_follow_up_settings_are_validated():
    e = engine()

    async def go():
        await e.update_settings(profile=PROFILE)
        for bad in ([3, 3, 9], [1, 2], [0, 5, 9], [3, 7, 31]):
            with pytest.raises(MailError):
                await e.update_followups(days=bad)
        with pytest.raises(MailError):
            await e.update_followups(messages=['one', '', 'three'])
        cfg = await e.update_followups(on=True, days=[2, 5, 9], messages=['{greeting}\n\nA', '{greeting}\n\nB', '{greeting}\n\nC'])
        assert cfg['followups'] == {'on': True, 'days': [2, 5, 9], 'messages': ['{greeting}\n\nA', '{greeting}\n\nB', '{greeting}\n\nC']}
        boxes = FakeBoxes()
        boxes.list = lambda: [{'id': 'a', 'email': 'x@y.com', 'enabled': True, 'status': 'connected', 'daily_cap': 20, 'sent_today': 0, 'reply_tracking': False}]
        no_tracking = engine(boxes)
        await no_tracking.update_settings(profile=PROFILE)
        with pytest.raises(MailError, match='reply tracking'):
            await no_tracking.update_followups(on=True)
    run(go())


def test_compose_followup_signs_and_always_keeps_the_opt_out_line():
    lead = {'id': 'x', 'name': 'Smith & Co Law', 'city': 'Dayton, Ohio', 'niche': 'legal', 'subject': 'Re: Quick idea for Smith & Co Law'}
    subject, body = ee.compose_followup(lead, 1, ee.DEFAULT_FOLLOWUPS[0], {'sender_name': 'Stephen Kariaki'})
    assert subject == 'Re: Quick idea for Smith & Co Law', 'one Re:, never two'
    assert 'your firm in Dayton, Ohio' in body and body.endswith('P.S. If this isn\'t relevant, just reply "no thanks" and I won\'t follow up.')
    assert '\n\n- Stephen Kariaki\n\n' in body
    _, edited = ee.compose_followup(lead, 2, 'Just this.', {'sender_name': 'Stephen Kariaki'})
    assert edited.endswith('I won\'t follow up.'), 'the opt-out line cannot be edited away'


def test_a_reconnected_gmail_account_is_still_recognised_by_its_address():
    boxes = FakeBoxes()
    e = engine(boxes)
    # sent from me@gmail.com back when that account had a different id
    add(e, biz('u1', status='emailed', emailed_at=(MON - 5 * DAY).isoformat(), mailbox_id='old-id', mailbox='me@gmail.com', message_id='<0>', thread_id='t0', subject='Quick idea', opens=0))
    add(e, biz('u2', status='emailed', emailed_at=(MON - 5 * DAY).isoformat(), mailbox_id='gone', mailbox='stephen@deaddomain.com', message_id='<0>', thread_id='t9', subject='Quick idea', opens=0))

    async def go():
        await ready(e)
        view = await e.followup_overview(at=MON)
        states = {i['id']: (i['state'], i['reason']) for i in view['items']}
        assert states['u1'][0] == 'due', 'same address, new id: it can be followed up'
        assert states['u2'] == ('blocked', 'its mailbox was removed'), 'a mailbox that no longer exists cannot continue the thread'
        assert await e.send_tick(MON) == 'sent' and boxes.threads[-1]['box_id'] == 'a' and boxes.threads[-1]['to'] == 'u1@biz.com'
        assert (await e.load())['u1']['mailbox_id'] == 'a'
        # and replies to the old emails are found again
        boxes.replies['u1'] = {'kind': 'reply', 'from': 'x', 'at': MON.isoformat(), 'snippet': 'hi'}
        (await e.load())['u1'].pop('reply_checked_at', None)
        assert await e.check_replies() == 1
    run(go())
