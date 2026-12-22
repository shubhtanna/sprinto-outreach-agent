"""Settings, read once from the environment (.env is loaded if present). No secrets live in code."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = re.split(r"(?:^|\s)#", v.strip(), maxsplit=1)[0].strip().strip('"').strip("'")   # drop "# comment" after a value
        if v:
            os.environ.setdefault(k.strip(), v)


_load_dotenv()


def _s(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _i(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _b(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _ints(name: str, default: str) -> list[int]:
    return [int(x) for x in _s(name, default).split(",") if x.strip()]


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: _s("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'app.db'}"))
    # LLM
    llm_provider: str = field(default_factory=lambda: _s("LLM_PROVIDER", "gemini"))   # gemini | openai | fake
    gemini_api_key: str = field(default_factory=lambda: _s("GEMINI_API_KEY"))
    llm_model: str = field(default_factory=lambda: _s("LLM_MODEL", "gemini-2.5-flash"))
    judge_model: str = field(default_factory=lambda: _s("JUDGE_MODEL", "gemini-2.5-flash-lite"))
    draft_model: str = field(default_factory=lambda: _s("DRAFT_MODEL"))   # first emails: slower, better writing
    reply_model: str = field(default_factory=lambda: _s("REPLY_MODEL"))
    openai_base_url: str = field(default_factory=lambda: _s("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    openai_api_key: str = field(default_factory=lambda: _s("OPENAI_API_KEY"))
    llm_timeout: int = field(default_factory=lambda: _i("LLM_TIMEOUT", 40))
    llm_max_calls_per_hour: int = field(default_factory=lambda: _i("LLM_MAX_CALLS_PER_HOUR", 600))
    usd_per_m_in: float = field(default_factory=lambda: _f("LLM_USD_PER_M_IN", 0.30))
    usd_per_m_out: float = field(default_factory=lambda: _f("LLM_USD_PER_M_OUT", 2.50))
    usd_inr: float = field(default_factory=lambda: _f("USD_INR", 85.0))
    # data sources
    hunter_api_key: str = field(default_factory=lambda: _s("HUNTER_API_KEY"))
    serper_api_key: str = field(default_factory=lambda: _s("SERPER_API_KEY"))
    # email (Gmail API with a refresh token)
    email_provider: str = field(default_factory=lambda: _s("EMAIL_PROVIDER", "gmail"))  # gmail | fake
    google_client_id: str = field(default_factory=lambda: _s("GOOGLE_CLIENT_ID"))
    google_client_secret: str = field(default_factory=lambda: _s("GOOGLE_CLIENT_SECRET"))
    google_refresh_token: str = field(default_factory=lambda: _s("GOOGLE_REFRESH_TOKEN"))
    sender_email: str = field(default_factory=lambda: _s("SENDER_EMAIL"))
    sender_name: str = field(default_factory=lambda: _s("SENDER_NAME", "Growth Team"))
    sender_title: str = field(default_factory=lambda: _s("SENDER_TITLE", "Growth, Sprinto"))
    # calendar
    calendar_provider: str = field(default_factory=lambda: _s("CALENDAR_PROVIDER", "google"))  # google | fake
    calendar_id: str = field(default_factory=lambda: _s("CALENDAR_ID", "primary"))
    # behaviour
    shortlist_size: int = field(default_factory=lambda: _i("SHORTLIST_SIZE", 10))
    min_icp_fit: int = field(default_factory=lambda: _i("MIN_ICP_FIT", 3))
    max_requal_passes: int = field(default_factory=lambda: _i("MAX_REQUAL_PASSES", 2))
    news_lookback_days: int = field(default_factory=lambda: _i("NEWS_LOOKBACK_DAYS", 14))
    poll_seconds: int = field(default_factory=lambda: _i("POLL_SECONDS", 3))
    schedule_enabled: bool = field(default_factory=lambda: _b("SCHEDULE_ENABLED", True))
    schedule_hour: int = field(default_factory=lambda: _i("SCHEDULE_HOUR", 8))
    worker_enabled: bool = field(default_factory=lambda: _b("WORKER_ENABLED", True))
    followup_delays_min: list[int] = field(default_factory=lambda: _ints("FOLLOWUP_DELAYS_MIN", "4320,7200,10080"))
    slot_nudge_delays_min: list[int] = field(default_factory=lambda: _ints("SLOT_NUDGE_DELAYS_MIN", "2880,2880"))
    min_notice_minutes: int = field(default_factory=lambda: _i("MIN_NOTICE_MINUTES", 120))
    # MM-DD days we never offer (a prospect who asks for one can still book it)
    holidays: list[str] = field(default_factory=lambda: [d.strip() for d in _s("HOLIDAYS", "12-25,01-01,01-26,08-15,10-02").split(",") if d.strip()])
    max_ahead_days: int = field(default_factory=lambda: _i("MAX_AHEAD_DAYS", 10))
    max_agent_replies: int = field(default_factory=lambda: _i("MAX_AGENT_REPLIES", 8))
    max_pages_extra: int = field(default_factory=lambda: _i("MAX_PAGES_EXTRA", 4))
    fetch_timeout: int = field(default_factory=lambda: _i("FETCH_TIMEOUT", 20))
    company_budget_seconds: int = field(default_factory=lambda: _i("COMPANY_BUDGET_SECONDS", 90))
    use_playwright: bool = field(default_factory=lambda: _b("USE_PLAYWRIGHT", False))
    student_name: str = field(default_factory=lambda: _s("STUDENT_NAME", ""))

    def __post_init__(self) -> None:
        # only an OpenAI key present: use it, with OpenAI model names, unless models were chosen explicitly
        if self.llm_provider == "gemini" and self.openai_api_key and not self.gemini_api_key:
            self.llm_provider = "openai"
        if self.llm_provider == "openai":
            if self.llm_model.startswith("gemini"):
                self.llm_model = "gpt-5.4-mini"
            if self.judge_model.startswith("gemini"):
                self.judge_model = "gpt-4.1"
            self.draft_model = self.draft_model or "gpt-6.3-astra"
            self.reply_model = self.reply_model or "gpt-6.3-astra"
        self.draft_model = self.draft_model or self.llm_model
        self.reply_model = self.reply_model or self.llm_model

    @property
    def llm_enabled(self) -> bool:
        if self.llm_provider == "fake":
            return True
        if self.llm_provider == "openai":
            return bool(self.openai_api_key)
        return bool(self.gemini_api_key)


settings = Settings()


def reload_settings() -> Settings:
    """Tests use this after changing os.environ."""
    global settings
    settings = Settings()
    import app.config as c
    c.settings = settings
    return settings
