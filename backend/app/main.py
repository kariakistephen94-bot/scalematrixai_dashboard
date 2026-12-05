import asyncio
import base64
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi import Path as FastPath
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .config import get_settings
from .models import MapsLeadUpdate, QuickSearch
from .services import lead_categories
from .services.ai import AIService
from .services.campaigns import Campaigns, CampaignError
from .services.email_engine import EmailEngine
from .services.generation import execute_run
from .services.google_maps import GoogleMapsService, MapsError
from .services.maps_listing import contact_page
from .services.mailboxes import Mailboxes, MailError
from .services.students import Students, StudentError
from .services.training import MAX_WEEK, Training
from .services.facebook import FacebookEngine  # its errors are TikTokError, handled above
from .services.linkedin import LinkedInTracker  # its errors are TikTokError too
from .services.tiktok import TikTokEngine, TikTokError
from .services.tiktok_account import AccountError, TikTokAccount
from .services.workspace import load_workspace
from .storage import Store, StorageError

settings = get_settings()
store = Store(settings)
ai = AIService(settings)
maps = GoogleMapsService(settings)
tasks = set()


def launch(coroutine):
    task = asyncio.create_task(coroutine)
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


mailboxes = Mailboxes(settings)
engine = EmailEngine(store, settings, mailboxes)
campaigns = Campaigns(settings, mailboxes, ai)
tiktok = TikTokEngine(campaigns, settings)
campaigns.tiktok = tiktok  # a campaign with TikTok as a source feeds off this engine
facebook = FacebookEngine(campaigns, settings)
campaigns.facebook = facebook  # a campaign with Facebook as a source feeds off this engine
linkedin = LinkedInTracker(campaigns)
students = Students(campaigns, settings.scalematrix_site_dir)
training = Training(students)
tiktok_account = TikTokAccount(settings)


@asynccontextmanager
async def lifespan(app):
    launch(engine.discovery_loop())
    launch(engine.send_loop())
    launch(engine.reply_loop())
    launch(campaigns.discovery_loop())
    launch(campaigns.whatsapp_loop())
    launch(campaigns.email_loop())
    launch(campaigns.reply_loop())
    yield
    for task in list(tasks):
        task.cancel()
    await asyncio.gather(*list(tasks), return_exceptions=True)
    await ai.client.close()


app = FastAPI(title='ScaleMatrix AI Workspace API', lifespan=lifespan, docs_url=None, redoc_url=None)


async def authorize(x_dashboard_token: str = Header(default='')):
    if not settings.dashboard_api_token or not secrets.compare_digest(x_dashboard_token, settings.dashboard_api_token):
        raise HTTPException(status_code=401, detail='Dashboard authorization required.')


def get_store():
    return store


@app.exception_handler(StorageError)
async def storage_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={'detail': str(exc)})


# ---- Students: registrations from the ScaleMatrix AI website, with a resend button for the confirmation email ----
@app.exception_handler(StudentError)
async def student_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status, content={'detail': str(exc)})


@app.get('/students', dependencies=[Depends(authorize)])
async def students_list(view: Literal['all', 'needs', 'resent'] = 'all', q: str = Query(default='', max_length=80),
                        offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100)):
    return await students.list(view, q, offset, limit)


@app.post('/students/{student_id}/resend', dependencies=[Depends(authorize)])
async def students_resend(student_id: UUID):
    return await students.resend(student_id)


# ---- Training: the weekly class pages on the website (recording, notes, assignment) and what students submitted ----
class TrainingVideo(BaseModel):
    url: str = Field(default='', max_length=300)
    title: str = Field(default='', max_length=120)


class TrainingQuestion(BaseModel):
    id: str = Field(default='', max_length=16)
    type: str = Field(max_length=20)
    label: str = Field(default='', max_length=300)
    help: str = Field(default='', max_length=500)
    image: str = Field(default='', max_length=500)
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=40)


class TrainingAssignment(BaseModel):
    """Assignment 2 onwards of a week. Assignment 1 is the week's own assignment, questions and max_score."""
    title: str = Field(default='', max_length=120)
    assignment: str = Field(default='', max_length=20000)
    questions: list[TrainingQuestion] = Field(default_factory=list, max_length=60)
    max_score: int = Field(default=100, ge=1, le=1000)


class TrainingWeek(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    videos: list[TrainingVideo] = Field(default_factory=list, max_length=12)
    questions: list[TrainingQuestion] = Field(default_factory=list, max_length=60)
    max_score: int = Field(default=100, ge=1, le=1000)
    notes: str = Field(default='', max_length=100000)
    assignment: str = Field(default='', max_length=20000)
    extra_assignments: list[TrainingAssignment] = Field(default_factory=list, max_length=10)
    published: bool = False


class TrainingImage(BaseModel):
    week: int = Field(ge=1, le=MAX_WEEK)
    data: str = Field(min_length=1, max_length=7_200_000)  # base64 of a file up to 5 MB


class TrainingReview(BaseModel):
    reviewed: bool


class TrainingMark(BaseModel):
    score: float = Field(ge=0, le=1000)
    feedback: str = Field(default='', max_length=5000)
    send: bool = False


@app.get('/training', dependencies=[Depends(authorize)])
async def training_weeks():
    return await training.weeks()


@app.put('/training/weeks/{week}', dependencies=[Depends(authorize)])
async def training_save_week(body: TrainingWeek, week: int = FastPath(ge=1, le=MAX_WEEK)):
    return await training.save_week(week, body.title, [video.model_dump() for video in body.videos], body.notes, body.assignment, body.published,
                                    [question.model_dump() for question in body.questions], body.max_score,
                                    [extra.model_dump() for extra in body.extra_assignments])


@app.post('/training/images', dependencies=[Depends(authorize)])
async def training_image(body: TrainingImage):
    return await training.upload_image(body.week, body.data)


@app.get('/training/submissions', dependencies=[Depends(authorize)])
async def training_submissions(week: int | None = Query(default=None, ge=1, le=MAX_WEEK), view: Literal['all', 'unreviewed', 'reviewed'] = 'all',
                               q: str = Query(default='', max_length=80), offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100)):
    return await training.submissions(week, view, q, offset, limit)


@app.put('/training/submissions/{submission_id}', dependencies=[Depends(authorize)])
async def training_review(submission_id: UUID, body: TrainingReview):
    return await training.review(submission_id, body.reviewed)


@app.post('/training/submissions/{submission_id}/mark', dependencies=[Depends(authorize)])
async def training_mark(submission_id: UUID, body: TrainingMark):
    return await training.mark(submission_id, body.score, body.feedback, body.send)


@app.get('/health')
async def health():
    return {'status': 'ok'}


# ---- Google Maps scraper: the lead source the WhatsApp outreach service (outreach/) uses for its own discovery ----
@app.exception_handler(MapsError)
async def maps_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={'detail': str(exc)})


@app.get('/dashboard', dependencies=[Depends(authorize)])
async def dashboard(db=Depends(get_store)):
    """Only what outreach needs: the status of its search runs."""
    runs = await db.list('sm_runs', limit=40) if settings.storage_ready else []
    return {'runs': runs}


@app.get('/maps/leads', dependencies=[Depends(authorize)])
async def maps_leads(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=5, ge=1, le=10),
    niche: Literal['Commercial cleaning', 'Solar businesses', 'Facility management'] | None = None,
    country: Literal['United States', 'United Kingdom', 'Nigeria', 'China'] | None = None,
    stage: Literal['new', 'shortlisted', 'contacted', 'qualified', 'archived'] | None = None,
    website: Literal['all', 'with_website', 'no_website'] = 'all',
    db=Depends(get_store),
):
    filters = {'stage': f'eq.{stage}' if stage else 'neq.archived'}
    if niche:
        filters['niche'] = f'eq.{niche}'
    if country:
        filters['country'] = f'eq.{country}'
    if not settings.google_maps_api_key:
        raise HTTPException(503, 'Add GOOGLE_MAPS_API_KEY to load live business details.')
    return await contact_page(db, maps, filters=filters, offset=offset, limit=limit, website=website)


@app.patch('/maps/leads/{item_id}', dependencies=[Depends(authorize)])
async def update_maps_lead(item_id: UUID, body: MapsLeadUpdate, db=Depends(get_store)):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, 'No changes supplied.')
    rows = await db.patch('sm_maps_leads', str(item_id), changes)
    if not rows:
        raise HTTPException(404, 'Maps lead not found.')
    return rows[0]


@app.post('/search/quick', status_code=202, dependencies=[Depends(authorize)])
async def quick_search(body: QuickSearch, db=Depends(get_store)):
    workspace = body.workspace or await load_workspace(db, settings)
    if workspace.prospect_source == 'google_maps' and not settings.google_maps_api_key:
        raise HTTPException(503, 'Add GOOGLE_MAPS_API_KEY to start Maps discovery.')
    if workspace.prospect_source == 'web_research' and not settings.openai_api_key:
        raise HTTPException(503, 'Add OPENAI_API_KEY to start web research.')
    day = datetime.now(ZoneInfo(workspace.timezone)).date().isoformat()
    run_key = f'quick:{body.request_id}'
    run = await db.claim_run(run_key, 'prospects', day)
    if not run:
        rows = await db.list('sm_runs', filters={'run_key': f'eq.{run_key}'}, limit=1)
        return {'already_exists': True, 'run': rows[0] if rows else None}
    launch(execute_run(db, ai, workspace, run, maps))
    return {'already_exists': False, 'run': run}

@app.get('/leads/by-niche', dependencies=[Depends(authorize)])
async def leads_by_niche():
    return lead_categories.summarize(await lead_categories.collect(campaigns, engine, store))


@app.get('/leads/by-niche/{category}', dependencies=[Depends(authorize)])
async def leads_in_niche(category: str, q: str = Query(default='', max_length=120), source: str = Query(default='', max_length=20),
                         offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200)):
    rows = [l for l in await lead_categories.collect(campaigns, engine, store) if l['category'] == category and (not source or l['source'] == source)
            and (not q or q.lower() in ' '.join(str(l.get(k) or '') for k in ('name', 'city', 'email', 'website')).lower())]
    rows.sort(key=lambda l: str(l.get('found_at') or ''), reverse=True)
    return {'total': len(rows), 'leads': rows[offset:offset + limit]}



class ZohoIn(BaseModel):
    email: str = Field(max_length=254)
    app_password: str = Field(min_length=4, max_length=200)
    region: Literal['com', 'eu', 'in', 'au', 'jp'] = 'com'
    label: str = Field(default='', max_length=60)
    from_name: str = Field(default='', max_length=80)


class MailboxUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    from_name: str | None = Field(default=None, max_length=80)
    daily_cap: int | None = Field(default=None, ge=1, le=500)
    enabled: bool | None = None


class MailSend(BaseModel):
    to: str = Field(max_length=254)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    mailbox_id: str | None = Field(default=None, max_length=40)
    reply_to: str = Field(default='', max_length=254)


@app.exception_handler(MailError)
async def mail_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status, content={'detail': str(exc)})


@app.get('/mail/mailboxes', dependencies=[Depends(authorize)])
async def mail_list():
    return {'mailboxes': mailboxes.list(), 'google_ready': mailboxes.google_ready, 'redirect_uri': mailboxes.redirect_uri,
            'zoho_ready': mailboxes.zoho_ready, 'zoho_redirect_uri': mailboxes.zoho_redirect_uri}


@app.post('/mail/google/start', dependencies=[Depends(authorize)])
async def mail_google_start():
    return {'url': mailboxes.google_auth_url()}


@app.get('/mail/google/callback')
async def mail_google_callback(code: str = '', state: str = '', error: str = ''):
    # Opened by Google in the browser, so it cannot carry the dashboard token. It is protected by the one-time `state` instead.
    from urllib.parse import quote
    from fastapi.responses import RedirectResponse
    base = f'{settings.dashboard_url.rstrip("/")}/?mail='
    if error or not code:
        return RedirectResponse(base + 'error&reason=' + quote(error or 'cancelled'))
    try:
        box = await mailboxes.google_callback(code, state)
    except MailError as exc:
        return RedirectResponse(base + 'error&reason=' + quote(str(exc)))
    return RedirectResponse(base + 'connected&email=' + quote(box['email']))


class ZohoStart(BaseModel):
    region: Literal['com', 'eu', 'in', 'au', 'jp'] = 'com'


@app.post('/mail/zoho/start', dependencies=[Depends(authorize)])
async def mail_zoho_start(body: ZohoStart):
    return {'url': mailboxes.zoho_auth_url(body.region)}


@app.get('/mail/zoho/callback')
async def mail_zoho_callback(code: str = '', state: str = '', error: str = ''):
    from urllib.parse import quote
    from fastapi.responses import RedirectResponse
    base = f'{settings.dashboard_url.rstrip("/")}/?mail='
    if error or not code:
        return RedirectResponse(base + 'error&reason=' + quote(error or 'cancelled'))
    try:
        box = await mailboxes.zoho_callback(code, state)
    except MailError as exc:
        return RedirectResponse(base + 'error&reason=' + quote(str(exc)))
    return RedirectResponse(base + 'connected&email=' + quote(box['email']))


@app.post('/mail/zoho', status_code=201, dependencies=[Depends(authorize)])
async def mail_zoho(body: ZohoIn):
    return await mailboxes.add_zoho(body.email, body.app_password, body.region, body.label, body.from_name)


@app.put('/mail/mailboxes/{box_id}', dependencies=[Depends(authorize)])
async def mail_update(box_id: str, body: MailboxUpdate):
    return mailboxes.update(box_id, body.model_dump())


@app.delete('/mail/mailboxes/{box_id}', dependencies=[Depends(authorize)])
async def mail_delete(box_id: str):
    mailboxes.remove(box_id)
    return {'removed': True}


@app.post('/mail/send', dependencies=[Depends(authorize)])
async def mail_send(body: MailSend):
    return await mailboxes.send(body.to, body.subject, body.body, body.mailbox_id, body.reply_to)


# ---- Email engine: finds small businesses in US/UK/Canada cities and (optionally) emails them automatically ----
class EngineProfile(BaseModel):
    sender_name: str = Field(default='', max_length=80)
    company_name: str = Field(default='', max_length=80)
    postal_address: str = Field(default='', max_length=200)
    website: str = Field(default='', max_length=120)


class EngineSettings(BaseModel):
    auto_find: bool | None = None
    auto_send: bool | None = None
    profile: EngineProfile | None = None


class EnginePlan(BaseModel):
    daily_limit: int | None = Field(default=None, ge=1, le=500)
    day_limit: int | None = Field(default=None, ge=0, le=500)
    countries: dict[str, bool] | None = None


class EngineFollowups(BaseModel):
    on: bool | None = None
    days: list[int] | None = Field(default=None, min_length=3, max_length=3)
    messages: list[str] | None = Field(default=None, min_length=3, max_length=3)


class EngineSuppress(BaseModel):
    emails: list[str] = Field(max_length=500)


class EngineStatus(BaseModel):
    status: Literal['new', 'skip']


@app.get('/engine/state', dependencies=[Depends(authorize)])
async def engine_state():
    return await engine.state()


@app.put('/engine/settings', dependencies=[Depends(authorize)])
async def engine_settings(body: EngineSettings):
    await engine.update_settings(body.auto_find, body.auto_send, body.profile.model_dump() if body.profile else None)
    return await engine.state()


@app.post('/engine/run', status_code=202, dependencies=[Depends(authorize)])
async def engine_run(pairs: int = Query(default=2, ge=1, le=6)):
    if engine.discovering:
        raise HTTPException(409, 'A search is already running.')
    launch(engine.run_discovery(pairs))
    return {'started': True}


@app.put('/engine/plan', dependencies=[Depends(authorize)])
async def engine_plan(body: EnginePlan):
    await engine.update_plan(body.daily_limit, body.day_limit, body.countries)
    return await engine.state()


@app.get('/engine/followups', dependencies=[Depends(authorize)])
async def engine_followups(q: str = Query(default='', max_length=120), status: str = Query(default='', max_length=20), country: str = Query(default='', max_length=2),
                           offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=200)):
    return await engine.followup_overview(status, q, country, offset, limit)


@app.get('/engine/followups/{lead_id}', dependencies=[Depends(authorize)])
async def engine_followup_detail(lead_id: str):
    detail = await engine.followup_detail(lead_id)
    if not detail:
        raise HTTPException(404, 'Business not found.')
    return detail


@app.put('/engine/followups/settings', dependencies=[Depends(authorize)])
async def engine_followups_settings(body: EngineFollowups):
    await engine.update_followups(body.on, body.days, body.messages)
    return await engine.followup_overview()


@app.get('/engine/leads', dependencies=[Depends(authorize)])
async def engine_leads(q: str = Query(default='', max_length=120), status: str = Query(default='', max_length=20), country: str = Query(default='', max_length=2),
                       has_email: bool = False, offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200)):
    return await engine.list_leads(q, status, country, has_email, offset, limit)


@app.get('/engine/leads/{lead_id}/preview', dependencies=[Depends(authorize)])
async def engine_preview(lead_id: str):
    lead = (await engine.load()).get(lead_id)
    if not lead:
        raise HTTPException(404, 'Lead not found.')
    config = await engine.config()
    if engine.profile_problem(config['profile']):
        raise HTTPException(422, engine.profile_problem(config['profile']))
    subject, body = engine.preview(lead, config['profile'])
    return {'subject': subject, 'body': body, 'to': lead.get('email')}


@app.put('/engine/leads/{lead_id}/status', dependencies=[Depends(authorize)])
async def engine_lead_status(lead_id: str, body: EngineStatus):
    lead = await engine.set_status(lead_id, body.status)
    if not lead:
        raise HTTPException(404, 'Lead not found or already emailed.')
    return lead


@app.get('/engine/tracker', dependencies=[Depends(authorize)])
async def engine_tracker(limit: int = Query(default=150, ge=1, le=500)):
    return await engine.tracker(limit)


class EngineTest(BaseModel):
    to: str = Field(max_length=200)
    mailbox_id: str | None = Field(default=None, max_length=40)


@app.post('/engine/test', dependencies=[Depends(authorize)])
async def engine_test(body: EngineTest):
    try:
        return await engine.send_test(body.to, body.mailbox_id)
    except MailError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.post('/engine/check-replies', dependencies=[Depends(authorize)])
async def engine_check_replies():
    return {'replies': await engine.check_replies()}


PIXEL = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')


@app.get('/t/o/{token}.gif')
async def track_open(token: str):
    # Public on purpose: it is the image inside the email. The token is signed, so only real sends count, and it reveals nothing.
    try:
        await engine.record_open(token[:80])
    except Exception:
        pass
    return Response(PIXEL, media_type='image/gif', headers={'Cache-Control': 'no-store, max-age=0'})


@app.post('/engine/purge', dependencies=[Depends(authorize)])
async def engine_purge():
    return {'removed': await engine.purge_no_email()}


@app.post('/engine/suppress', dependencies=[Depends(authorize)])
async def engine_suppress(body: EngineSuppress):
    return {'added': await engine.suppress(body.emails)}

class CampaignIn(BaseModel):
    name: str = Field(default='', max_length=80)
    niche: str = Field(default='', max_length=80)
    country: str = Field(default='', max_length=2)
    location: str = Field(default='', max_length=80)
    channels: list[Literal['whatsapp', 'email']] = Field(default_factory=lambda: ['whatsapp', 'email'])
    daily_limit: int | None = Field(default=None, ge=1, le=300)
    lead_goal: int | None = Field(default=None, ge=10, le=5000)
    tz: str | None = Field(default=None, max_length=60)
    sender_name: str | None = Field(default=None, max_length=80)
    company: str | None = Field(default=None, max_length=80)
    offer: str | None = Field(default=None, max_length=600)
    postal_address: str | None = Field(default=None, max_length=300)
    wa_template: str | None = Field(default=None, max_length=1200)
    wa_followups: list[str] | None = Field(default=None, max_length=3)
    followup_days: list[int] | None = Field(default=None, max_length=3)
    email_followups: list[str] | None = Field(default=None, max_length=3)
    sources: list[Literal['facebook', 'tiktok']] | None = None
    email_subject: str | None = Field(default=None, max_length=200)
    email_body: str | None = Field(default=None, max_length=4000)
    pitch: str | None = Field(default=None, max_length=20)
    account: str | None = Field(default=None, max_length=1)
    start: bool = True


class CampaignPatch(CampaignIn):
    channels: list[Literal['whatsapp', 'email']] | None = None


class FollowupSequence(BaseModel):
    messages: list[str] = Field(min_length=3, max_length=3)
    days: list[int] = Field(min_length=3, max_length=3)


class CampaignStatus(BaseModel):
    status: Literal['running', 'paused']


class CampaignDraft(BaseModel):
    niche: str = Field(min_length=2, max_length=80)
    location: str = Field(default='', max_length=80)
    offer: str = Field(default='', max_length=600)
    sender_name: str = Field(default='', max_length=80)
    company: str = Field(default='', max_length=80)
    pitch: str = Field(default='', max_length=20)


@app.exception_handler(CampaignError)
async def campaign_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status, content={'detail': str(exc)})


@app.get('/campaigns/readiness', dependencies=[Depends(authorize)])
async def campaigns_readiness():
    return await campaigns.readiness()


@app.post('/campaigns/draft', dependencies=[Depends(authorize)])
async def campaigns_draft(body: CampaignDraft):
    return await campaigns.draft(body.niche, body.offer, body.sender_name, body.company, body.location, body.pitch)


@app.get('/campaigns', dependencies=[Depends(authorize)])
async def campaigns_list():
    for c in campaigns.list():
        if c['status'] == 'running' and 'whatsapp' in c['channels'] and c['id'] not in campaigns.cache:
            await campaigns.refresh_whatsapp(c['id'])
    return {'campaigns': campaigns.list()}


@app.post('/campaigns', status_code=201, dependencies=[Depends(authorize)])
async def campaigns_create(body: CampaignIn):
    data = body.model_dump()
    campaign = await campaigns.create({k: v for k, v in data.items() if k != 'start'}, start=body.start)
    if campaign['status'] == 'running':
        launch(campaigns.discover(campaign['id']))
    return campaigns.summary(campaign)


@app.get('/campaigns/{campaign_id}', dependencies=[Depends(authorize)])
async def campaigns_get(campaign_id: str):
    campaign = campaigns.need(campaign_id)
    if 'whatsapp' in campaign['channels']:
        await campaigns.refresh_whatsapp(campaign_id)
    return {**campaigns.summary(campaign), 'preview': campaigns.preview(campaign_id)}


@app.put('/campaigns/{campaign_id}', dependencies=[Depends(authorize)])
async def campaigns_update(campaign_id: str, body: CampaignPatch):
    changes = {k: v for k, v in body.model_dump().items() if k != 'start'}
    campaign = await campaigns.update(campaign_id, changes)
    return {**campaigns.summary(campaign), 'preview': campaigns.preview(campaign_id)}


@app.post('/campaigns/{campaign_id}/status', dependencies=[Depends(authorize)])
async def campaigns_status(campaign_id: str, body: CampaignStatus):
    campaign = await campaigns.set_status(campaign_id, body.status)
    if body.status == 'running':
        launch(campaigns.discover(campaign_id))
    return campaigns.summary(campaign)


@app.post('/campaigns/{campaign_id}/discover', status_code=202, dependencies=[Depends(authorize)])
async def campaigns_discover(campaign_id: str):
    campaigns.need(campaign_id)
    if campaign_id in campaigns.busy:
        raise HTTPException(409, 'A search is already running for this campaign.')
    launch(campaigns.discover(campaign_id, force=True))
    return {'started': True}


@app.get('/campaigns/{campaign_id}/leads', dependencies=[Depends(authorize)])
async def campaigns_leads(campaign_id: str, q: str = Query(default='', max_length=120), channel: Literal['', 'whatsapp', 'email'] = '',
                          status: str = Query(default='', max_length=20), offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200)):
    return campaigns.list_leads(campaign_id, q, channel, status, offset, limit)


@app.delete('/campaigns/{campaign_id}', dependencies=[Depends(authorize)])
async def campaigns_delete(campaign_id: str):
    await campaigns.delete(campaign_id)
    return {'deleted': True}


@app.get('/followups/sequence', dependencies=[Depends(authorize)])
async def followups_sequence():
    return campaigns.sequence()


@app.put('/followups/sequence', dependencies=[Depends(authorize)])
async def followups_sequence_set(body: FollowupSequence):
    return await campaigns.apply_sequence(body.messages, body.days)


# ---- TikTok: find businesses on TikTok, and connect your own account ----
class TikTokSearch(BaseModel):
    niche: str = Field(min_length=2, max_length=80)
    location: str = Field(min_length=2, max_length=80)
    country: str = Field(default='NG', max_length=2)
    queries: int = Field(default=3, ge=1, le=6)


class TikTokProfileUpdate(BaseModel):
    status: Literal['new', 'pushed', 'contacted', 'skip'] | None = None
    note: str | None = Field(default=None, max_length=500)


@app.exception_handler(TikTokError)
async def tiktok_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status, content={'detail': str(exc)})


@app.exception_handler(AccountError)
async def tiktok_account_error(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status, content={'detail': str(exc)})


@app.get('/tiktok', dependencies=[Depends(authorize)])
async def tiktok_state():
    return {'engine': tiktok.state(), 'account': {**tiktok_account.status(), 'ready': tiktok_account.ready(), 'setup': tiktok_account.setup()},
            'countries': (await campaigns.readiness())['countries'], 'niches': (await campaigns.readiness())['niches']}


@app.post('/tiktok/search', dependencies=[Depends(authorize)])
async def tiktok_search(body: TikTokSearch):
    return await tiktok.search(body.niche, body.location, body.country.upper(), body.queries)


@app.get('/tiktok/profiles', dependencies=[Depends(authorize)])
async def tiktok_profiles(status: str = Query(default='', max_length=12), contact: str = Query(default='', max_length=8), q: str = Query(default='', max_length=80),
                          offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100)):
    return tiktok.list_profiles(status, contact, q, offset, limit)


@app.put('/tiktok/profiles/{handle}', dependencies=[Depends(authorize)])
async def tiktok_profile_update(handle: str, body: TikTokProfileUpdate):
    return tiktok.set_status(handle, body.status, body.note)


@app.post('/tiktok/connect/start', dependencies=[Depends(authorize)])
async def tiktok_connect_start():
    return {'url': tiktok_account.auth_url()}


@app.get('/tiktok/callback')
async def tiktok_callback(code: str = '', state: str = '', error: str = '', error_description: str = ''):
    # Opened by TikTok in the browser, so it cannot carry the dashboard token. It is protected by the one-time `state` instead.
    from urllib.parse import quote
    from fastapi.responses import RedirectResponse
    base = f'{settings.dashboard_url.rstrip("/")}/?tiktok='
    if error or not code:
        return RedirectResponse(base + 'error&reason=' + quote(error_description or error or 'cancelled'))
    try:
        account = await tiktok_account.callback(code, state)
    except AccountError as exc:
        return RedirectResponse(base + 'error&reason=' + quote(str(exc)))
    return RedirectResponse(base + 'connected&name=' + quote(account.get('display_name', '')))


@app.post('/tiktok/disconnect', dependencies=[Depends(authorize)])
async def tiktok_disconnect():
    return await tiktok_account.disconnect()


# ---- Facebook: find businesses through their public Facebook pages ----
class FacebookSearch(BaseModel):
    niche: str = Field(min_length=2, max_length=80)
    location: str = Field(min_length=2, max_length=80)
    country: str = Field(default='NG', max_length=2)
    queries: int = Field(default=3, ge=1, le=6)


class FacebookPageUpdate(BaseModel):
    status: Literal['new', 'pushed', 'contacted', 'skip'] | None = None
    note: str | None = Field(default=None, max_length=500)


@app.get('/facebook', dependencies=[Depends(authorize)])
async def facebook_state():
    ready = await campaigns.readiness()
    return {'engine': facebook.state(), 'countries': ready['countries'], 'niches': ready['niches']}


@app.post('/facebook/search', dependencies=[Depends(authorize)])
async def facebook_search(body: FacebookSearch):
    return await facebook.search(body.niche, body.location, body.country.upper(), body.queries)


@app.get('/facebook/pages', dependencies=[Depends(authorize)])
async def facebook_pages(status: str = Query(default='', max_length=12), contact: str = Query(default='', max_length=8), q: str = Query(default='', max_length=80),
                         offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100)):
    return facebook.list_pages(status, contact, q, offset, limit)


@app.put('/facebook/pages/{slug}', dependencies=[Depends(authorize)])
async def facebook_page_update(slug: str, body: FacebookPageUpdate):
    return facebook.set_status(slug, body.status, body.note)


# ---- LinkedIn: a manual tracker for connection requests, messages and follow-ups. It never contacts LinkedIn. ----
LinkedInStage = Literal['new', 'requested', 'accepted', 'messaged', 'followup1', 'followup2', 'replied', 'call_booked', 'pilot', 'client', 'not_interested']


class LinkedInProspect(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    company: str = Field(default='', max_length=120)
    title: str = Field(default='', max_length=120)
    url: str = Field(default='', max_length=300)
    niche: str = Field(default='', max_length=80)
    location: str = Field(default='', max_length=80)
    channel: Literal['connect', 'open'] = 'connect'
    stage: LinkedInStage = 'new'
    note: str = Field(default='', max_length=500)


class LinkedInAdd(BaseModel):
    prospects: list[LinkedInProspect] = Field(min_length=1, max_length=200)


class LinkedInUpdate(BaseModel):
    stage: LinkedInStage | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    company: str | None = Field(default=None, max_length=120)
    title: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=300)
    niche: str | None = Field(default=None, max_length=80)
    location: str | None = Field(default=None, max_length=80)
    channel: Literal['connect', 'open'] | None = None
    note: str | None = Field(default=None, max_length=500)
    at: datetime | None = None  # when a stage change was really made, for changes saved offline and sent later


@app.get('/linkedin', dependencies=[Depends(authorize)])
async def linkedin_state():
    return linkedin.state()


@app.get('/linkedin/prospects', dependencies=[Depends(authorize)])
async def linkedin_prospects(stage: str = Query(default='', max_length=16), q: str = Query(default='', max_length=80),
                             offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100)):
    return linkedin.list(stage, q, offset, limit)


@app.post('/linkedin/prospects', status_code=201, dependencies=[Depends(authorize)])
async def linkedin_add(body: LinkedInAdd):
    return linkedin.add([p.model_dump() for p in body.prospects])


@app.put('/linkedin/prospects/{prospect_id}', dependencies=[Depends(authorize)])
async def linkedin_update(prospect_id: int, body: LinkedInUpdate):
    return linkedin.update(prospect_id, **body.model_dump())


@app.delete('/linkedin/prospects/{prospect_id}', dependencies=[Depends(authorize)])
async def linkedin_delete(prospect_id: int):
    return linkedin.delete(prospect_id)
