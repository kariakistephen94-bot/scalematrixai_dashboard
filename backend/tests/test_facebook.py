import httpx
import pytest

from app.services import facebook as fb
from test_campaigns import INPUT, make, run
from test_tiktok import brave_response, no_sleep, settings

PAGE_HIT = {'url': 'https://www.facebook.com/GlowAesthetics', 'title': 'Glow Aesthetics - Home | Facebook',
            'snippet': 'Glow Aesthetics, Lagos. 5,432 likes · 12 talking about this. Med spa in Lagos. Book on WhatsApp wa.me/2348031234567 or glow@example.com www.glowaesthetics.com'}
MANUAL_HIT = {'url': 'https://www.facebook.com/lagosskinstudio/posts/123', 'title': 'Lagos Skin Studio | Facebook',
              'snippet': '900 likes · Facials and med spa treatments in Lagos. DM to book.'}


def engine(handler=None, **kw):
    campaigns, _, _ = make()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler or (lambda r: brave_response(PAGE_HIT, MANUAL_HIT))))
    return fb.FacebookEngine(campaigns, settings(**{'facebook_queries_per_day': 25, **kw}), http=http, sleep=no_sleep), campaigns


def test_slugs_only_for_business_pages():
    assert fb.slug_of('https://www.facebook.com/GlowAesthetics/posts/9') == 'glowaesthetics'
    assert fb.slug_of('https://m.facebook.com/profile.php?id=100012345') == 'id:100012345'
    assert fb.slug_of('https://www.facebook.com/pages/Glow-Spa/123456789') == 'id:123456789'
    for bad in ('https://www.facebook.com/groups/lagosspas', 'https://www.facebook.com/marketplace/item/1', 'https://www.facebook.com/', 'https://www.tiktok.com/@glowaesthetics'):
        assert fb.slug_of(bad) is None


def test_a_result_becomes_a_page_with_contacts():
    p = fb.page_from_hit(PAGE_HIT, 'med spa', 'Lagos', 'NG')
    assert p['slug'] == 'glowaesthetics' and p['name'] == 'Glow Aesthetics' and p['likes'] == 5432
    assert p['wa_number'] == '2348031234567' and p['email'] == 'glow@example.com' and p['contact'] == 'contact' and p['score'] >= 60
    assert 'likes' not in p['bio']
    m = fb.page_from_hit(MANUAL_HIT, 'med spa', 'Lagos', 'NG')
    assert m['contact'] == 'manual' and m['wa_number'] is None


def test_search_saves_pages_and_dedupes():
    e, _ = engine()
    r = run(e.search('med spa', 'Lagos', 'NG', 2))
    assert r['queries'] == 2 and r['new'] == 2 and r['with_contact'] == 2 and e.counts()['total'] == 2
    assert e.list_pages(contact='contact')['total'] == 1


def test_budget_and_missing_key():
    e, _ = engine(facebook_queries_per_day=1)
    e.settings.facebook_queries_per_day = 1
    r = run(e.search('med spa', 'Lagos', 'NG', 3))
    assert r['queries'] == 1 and 'budget' in r['error']
    e2, _ = engine(brave_search_api_key='')
    with pytest.raises(fb.FacebookError):
        run(e2.search('med spa', 'Lagos'))


def test_candidates_feed_a_campaign_once_and_status_updates():
    e, c = engine()
    run(e.search('med spa', 'Lagos', 'NG', 1))
    camp = {'id': 'c1', 'niche': 'med spa', 'location': 'Lagos', 'country': 'NG'}
    out = e.candidates(camp)
    assert [x['source'] for x in out] == ['facebook'] and out[0]['wa_links'] == ['2348031234567']
    assert e.candidates(camp) == []
    assert e.set_status('glowaesthetics', note='hi')['note'] == 'hi'
    with pytest.raises(fb.FacebookError):
        e.set_status('nope', 'skip')
