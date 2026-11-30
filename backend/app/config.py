from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / 'backend/.env', extra='ignore')

    google_maps_api_key: str = ''
    google_maps_max_requests: int = Field(default=12, ge=1, le=30)
    google_maps_max_pages: int = Field(default=2, ge=1, le=3)
    # Browser bot: first-world client countries only (";"-separated; empty uses the built-in list), polite page budget.
    # Mailboxes: Google OAuth client (Cloud Console > Credentials > OAuth client ID > Web application). Server-only.
    google_oauth_client_id: str = ''
    google_oauth_client_secret: str = ''
    google_oauth_redirect_uri: str = 'http://localhost:8001/mail/google/callback'
    # Zoho API Console > Server-based Applications client. Lets Zoho Mail connect without SMTP (works on the free plan).
    zoho_client_id: str = ''
    zoho_client_secret: str = ''
    zoho_redirect_uri: str = 'http://localhost:8001/mail/zoho/callback'
    # Email engine: finds at least this many emails a day (never below 50) within a polite search budget, then sends with random gaps (seconds).
    email_engine_daily_target: int = Field(default=60, ge=50, le=400)
    email_engine_lead_goal: int = Field(default=1000, ge=50, le=20000)
    email_engine_max_pairs_per_day: int = Field(default=150, ge=10, le=500)
    # Public https address that reaches this backend (for example an ngrok URL). Needed only for open tracking: the tiny image in each email loads from here.
    tracking_base_url: str = ''
    email_send_gap_min: float = Field(default=90, ge=20, le=3600)
    email_send_gap_max: float = Field(default=300, ge=30, le=7200)
    dashboard_url: str = 'http://localhost:3001'
    # The website project: the Students page reads its .env.local (database and Resend keys), class details and schedule PDF.
    scalematrix_site_dir: str = str(ROOT.parent / 'ScaleMatrix-AI')
    # TikTok. (1) Connect your own account: a Login Kit app from developers.tiktok.com (client key and secret) with the redirect address below registered on it.
    # (2) Find businesses on TikTok: a Serper.dev key (serper.dev) or a Brave Search API key (api-dashboard.search.brave.com). TikTok's own pages are only served to real browsers, so searches go
    # through that official search API. The daily query budget keeps the monthly free credit from running out.
    tiktok_client_key: str = ''
    tiktok_client_secret: str = ''
    tiktok_redirect_uri: str = 'http://localhost:8001/tiktok/callback'
    serper_api_key: str = ''  # Serper.dev: Google results through a simple API (preferred when set)
    brave_search_api_key: str = ''
    tiktok_queries_per_day: int = Field(default=25, ge=1, le=500)
    facebook_queries_per_day: int = Field(default=25, ge=1, le=500)  # Facebook page search uses the same search key
    # Campaigns: the WhatsApp outreach service (outreach/) this backend hands WhatsApp leads to, and the per-campaign daily search budget.
    outreach_url: str = 'http://127.0.0.1:3200'
    outreach_token: str = ''
    campaign_max_runs_per_day: int = Field(default=24, ge=1, le=200)
    openai_api_key: str = ''
    openai_model: str = 'gpt-5.4-mini'
    supabase_url: str = ''
    supabase_secret_key: str = ''
    dashboard_api_token: str = ''
    scheduler_enabled: bool = True
    timezone: str = 'America/Los_Angeles'
    generation_time: str = '08:00'
    target_industry: str = 'Commercial cleaning; Solar businesses; Facility management'
    target_location: str = 'United States; United Kingdom; Nigeria; China'
    daily_prospect_count: int = Field(default=5, ge=1, le=15)
    content_focus: str = 'AI engineering, agents, automation architecture, RAG, evaluations, tools, and practical building lessons'

    @field_validator('timezone')
    @classmethod
    def valid_timezone(cls, value):
        ZoneInfo(value)
        return value

    @property
    def storage_ready(self):
        return bool(self.supabase_url and self.supabase_secret_key)


@lru_cache
def get_settings():
    return Settings()
