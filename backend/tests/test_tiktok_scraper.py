import asyncio
from types import SimpleNamespace

from app.services import tiktok_scraper as ts
from test_campaigns import make


def profile(handle, name, bio='', link=None, followers=500, videos=40, **kw):
    return {'handle': handle, 'status': 0, 'name': name, 'bio': bio, 'link': link, 'followers': followers, 'videos': videos, 'private': False, **kw}


CLINIC = profile('rawclassdentalclinic', 'Rawclass dental clinic ikeja', 'General dentistry\nLocation:67,Olu Akerele street, Ikeja Allen\n08080441422 WhatsApp or call')


def decide(p, **kw):
    return ts.decide(p, 'dental clinic', 'NG', **kw)


def test_a_local_clinic_is_accepted_and_placed_in_its_city():
    assert decide(CLINIC) == (True, 'accepted', 'Lagos')  # Ikeja is a district of Lagos


def test_each_rejection_rule_says_why():
    assert decide(profile('x', None, status=10221))[1] == 'profile could not be read'
    assert decide({**CLINIC, 'private': True})[1] == 'private account'
    assert decide({**CLINIC, 'videos': 2})[1] == 'fewer than 3 videos'
    assert decide(profile('sparkle_by_tola', 'TEETH WHITENING IN LAGOS', 'Your teeth whitening plug 09115996899'))[1] == 'niche word not in name, handle or bio'
    assert decide(profile('kano_dental_clinic', 'KANO DENTAL CLINIC', '65 Kwacha road Buchi, Kitwe | +260967057320'))[1] == 'phone number of another country'
    assert decide(profile('citydentalclinic', 'CityDentalClinic', 'Moderná zubná klinika v Bratislave'))[1].startswith('nothing ties it to Nigeria')
    assert decide(profile('dr_peejay', 'Dentist in Nigeria', 'Dental Surgeon. Content for fun'))[1].startswith('reads like a personal account')


def test_evidence_of_the_country_can_be_a_handle_a_whatsapp_link_or_a_local_website():
    assert decide(profile('dentalclinicbenincity', 'Sibyl dental clinic', 'Book an appointment today'))[2] == 'Benin City'
    assert decide(profile('siadental1', 'siadental', 'Scaling, braces. BOOK NOW!', link='https://wa.me/2349163575484'))[0]
    assert decide(profile('hiltondentalclinics', 'Hilton Dental Clinic', 'Family dentistry', link='www.hiltondental.com.ng/appointments'))[0]


def test_a_second_account_with_the_same_number_is_a_duplicate():
    seen = {}
    assert decide(CLINIC, seen_phones=seen)[0]
    assert decide({**CLINIC, 'handle': 'rawclass_backup'}, seen_phones=seen)[1] == 'same phone number as @rawclassdentalclinic'


def test_the_search_city_is_the_location_only_when_the_account_names_none():
    no_city = profile('toothcare_ng', 'Toothcare dental clinic', 'Zoo road. Wa. +2348186661546')
    assert decide(no_city, found_in='Kano')[2] == 'Kano'
    assert decide(no_city)[2] == 'Nigeria'
    assert decide(CLINIC, found_in='Kano')[2] == 'Lagos'


def test_row_carries_contacts_and_score():
    row = ts.to_row({**CLINIC, 'link': 'https://wa.me/message/ABC'}, 'dental clinic', 'NG', 'Lagos')
    assert (row['wa_number'], row['contact'], row['website']) == ('2348080441422', 'contact', None)
    assert row['score'] >= 60 and row['url'] == 'https://www.tiktok.com/@rawclassdentalclinic'


def test_run_saves_accepted_accounts_in_input_order_and_skips_known_ones():
    campaigns, _, _ = make()
    settings = SimpleNamespace(serper_api_key='', brave_search_api_key='', tiktok_queries_per_day=25)
    pages = {'rawclassdentalclinic': CLINIC, 'dr_peejay': profile('dr_peejay', 'Dentist in Nigeria', 'Content for fun')}

    async def reader(handles, log=print):
        return {h: pages.get(h, {'handle': h, 'status': None}) for h in handles}

    go = lambda: asyncio.run(ts.run('dental clinic', 'ng', handles=['@RawclassDentalClinic', 'dr_peejay', 'gone'], settings=settings, store=campaigns, reader=reader, log=lambda *_: None))
    first = go()
    assert [r['handle'] for r in first['accepted']] == ['rawclassdentalclinic'] and first['saved'] == 1
    assert [h for h, _ in first['rejected']] == ['dr_peejay', 'gone']
    saved = campaigns.q('SELECT niche, location, country, wa_number, note FROM tiktok_profiles')
    assert saved[0]['location'] == 'Lagos' and saved[0]['wa_number'] == '2348080441422' and 'videos' in saved[0]['note']
    second = go()
    assert second['already'] == ['rawclassdentalclinic'] and second['saved'] == 0
