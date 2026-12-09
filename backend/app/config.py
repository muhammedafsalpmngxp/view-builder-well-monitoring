"""Settings (config/settings.yaml), the allowlist (config/allowlist.yaml) and the local secrets (.env).

The project folder is the one holding config/settings.yaml: SVB_HOME, else backend/ (the folder above app/).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


def home() -> Path:
    env = os.environ.get("SVB_HOME")
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[1]


# ── settings.yaml ────────────────────────────────────────────────────────────────────────────────────────────────

class AgentLlm(BaseModel):
    json_: bool = Field(False, alias="json")
    reasoning_effort: str = ""


class LlmSettings(BaseModel):
    timeout_seconds: int = 300
    retries: int = 2
    temperature: float | None = 0
    max_output_tokens: int = 0
    agents: dict[str, AgentLlm] = {}


class Router(BaseModel):
    use_llm: bool = True               # no keyword (or a tie): one small model call picks the subject
    reformat: int = 1                  # retries after an unreadable reply or a subject that does not exist


class Budget(BaseModel):
    max_author_calls: int = 4          # the first attempt plus repairs after failed code checks
    max_verifier_repairs: int = 2      # extra author calls kept for the verifier's "fix"
    planner_retries: int = 1
    verifier_reformat: int = 1

    @property
    def total_author_calls(self) -> int:
        """The most author calls one run can make."""
        return self.max_author_calls + self.max_verifier_repairs


class Limits(BaseModel):
    max_sql_chars: int = 100000
    max_statements: int = 40
    connect_timeout_seconds: int = 20
    run_timeout_seconds: int = 120
    run_max_rows: int = 50000
    slow_seconds: int = 60
    amount_tolerance: float = 0.001
    transient_db_errors: list[str] = []   # database errors after which the same SQL may run again


class Review(BaseModel):
    chart_rows: int = 40
    drilldown_rows: int = 30


class CacheSettings(BaseModel):
    dir: str = "cache"
    max_age_hours: int = 24
    max_values: int = 30
    max_distinct_for_values: int = 200
    sample_rows: int = 200000
    small_table_rows: int = 50
    profile_timeout_seconds: int = 120
    prompt_values: int = 15
    prompt_value_chars: int = 60
    prompt_budget_chars: int = 40000


class Periods(BaseModel):
    function: str = "dbo.fn_GetPeriods"
    modes: list[str] = ["weekly", "monthly", "quarterly", "yearly", "total"]
    partial_modes: list[str] = ["weekly"]
    mode_parameter: str = "mode"            # the trend parameter that picks the period mode
    label_column: str = "period_label"      # the periods function's label column (R05 reads it)
    order_column: str = "seq"               # ... and the column that orders the periods
    total_mode: str = "total"               # the mode that gives one period ...
    total_label: str = "Total"              # ... with this label


class Columns(BaseModel):
    category: str = "Category"
    value: str = "Value"
    parameter: str = "Parameter"
    period: str = "Period"
    company_type: str = "Company Type"


class TestRun(BaseModel):
    name: str
    for_: list[str] = Field(alias="for")
    set: dict[str, str] = {}


class Logging(BaseModel):
    prompts: str = "summary"
    rows: int = 8
    file: str = ""                  # the rotating log file, relative to the project folder; blank = none
    file_max_bytes: int = 5_000_000
    file_backups: int = 5
    file_line_chars: int = 4000


class Ui(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8090
    frontend_dir: str = "../frontend"   # relative to the project folder (backend/)
    cors_origins: list[str] = []          # other sites allowed to call the API from a browser; [] = none
    max_parallel_runs: int = 2            # runs at the same time; more are refused (429) to spare the model and database


class Settings(BaseModel):
    llm: LlmSettings = LlmSettings()
    budget: Budget = Budget()
    limits: Limits = Limits()
    review: Review = Review()
    cache: CacheSettings = CacheSettings()
    periods: Periods = Periods()
    columns: Columns = Columns()
    company_types: list[str] = ["Subcontractor", "ATNM"]
    test_runs: list[TestRun] = []
    output: dict[str, str] = {"dir": "out"}
    logging: Logging = Logging()
    ui: Ui = Ui()
    router: Router = Router()


# ── allowlist.yaml ───────────────────────────────────────────────────────────────────────────────────────────────

class Allowlist(BaseModel):
    database: str = "AlTasnimBI"
    declare_types: list[str] = []
    functions: list[str] = []
    anonymous_functions: list[str] = []
    table_functions: list[str] = []
    system_variables: list[str] = []
    secret_markers: list[str] = []
    hidden_columns: list[str] = []
    table_hints: list[str] = []
    refused_words: list[str] = []


# ── .env ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class DbEnv(BaseModel):
    driver: str = "ODBC Driver 18 for SQL Server"
    server: str = ""
    port: int = 1433
    name: str = "AlTasnimBI"
    user: str = ""
    password: str = ""
    encrypt: str = "yes"
    trust_server_certificate: str = "yes"

    @property
    def ready(self) -> bool:
        return bool(self.server and self.user and self.password)


class LlmEnv(BaseModel):
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = ""
    provider: str = "openai"

    @property
    def ready(self) -> bool:
        return bool(self.api_key and self.model)


class Env(BaseModel):
    db: DbEnv
    llm: LlmEnv
    log_prompts: str = "summary"
    log_file: str | None = None     # SVB_LOG_FILE: replaces settings logging.file when set (blank = no file)
    api_key: str = ""               # SVB_API_KEY: when set, the API needs it (X-API-Key header); blank = open
    max_author_calls: int | None = None       # SVB_MAX_AUTHOR_CALLS: replaces settings budget when set
    max_verifier_repairs: int | None = None   # SVB_MAX_VERIFIER_REPAIRS: replaces settings budget when set


class Config(BaseModel):
    home: Path
    settings: Settings
    allowlist: Allowlist
    env: Env

    def path(self, *parts: str) -> Path:
        return self.home.joinpath(*parts)


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"missing {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a mapping")
    return data


def _env_int(name: str, minimum: int) -> int | None:
    """A whole number from the environment; blank or unset = None (use settings.yaml)."""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number (got {raw!r})") from None
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum} (got {value})")
    return value


def _env() -> Env:
    g = os.environ.get
    db = DbEnv(
        driver=g("SVB_DB_DRIVER") or "ODBC Driver 18 for SQL Server",
        server=g("SVB_DB_SERVER", ""),
        port=int(g("SVB_DB_PORT") or 1433),
        name=g("SVB_DB_NAME") or "AlTasnimBI",
        user=g("SVB_DB_USER", ""),
        password=g("SVB_DB_PASSWORD", ""),
        encrypt=g("SVB_DB_ENCRYPT") or "yes",
        trust_server_certificate=g("SVB_DB_TRUST_SERVER_CERTIFICATE") or "yes",
    )
    llm = LlmEnv(
        base_url=g("SVB_LLM_BASE_URL") or "https://api.openai.com/v1",
        api_key=g("SVB_LLM_API_KEY", ""),
        model=g("SVB_LLM_MODEL", ""),
        provider=(g("SVB_LLM_PROVIDER") or "openai").lower(),
    )
    return Env(db=db, llm=llm, log_prompts=(g("SVB_LOG_PROMPTS") or "").lower(), log_file=g("SVB_LOG_FILE"),
               api_key=g("SVB_API_KEY", ""),
               max_author_calls=_env_int("SVB_MAX_AUTHOR_CALLS", 1),
               max_verifier_repairs=_env_int("SVB_MAX_VERIFIER_REPAIRS", 0))


@lru_cache(maxsize=1)
def get_config() -> Config:
    root = home()
    load_dotenv(root / ".env", override=False)
    settings = Settings.model_validate(_yaml(root / "config" / "settings.yaml"))
    allow = Allowlist.model_validate(_yaml(root / "config" / "allowlist.yaml"))
    env = _env()
    if env.log_prompts:
        settings.logging.prompts = env.log_prompts
    if env.log_file is not None:
        settings.logging.file = env.log_file.strip()
    if env.max_author_calls is not None:
        settings.budget.max_author_calls = env.max_author_calls
    if env.max_verifier_repairs is not None:
        settings.budget.max_verifier_repairs = env.max_verifier_repairs
    return Config(home=root, settings=settings, allowlist=allow, env=env)


def reset_config() -> None:
    """For tests: read the files again."""
    get_config.cache_clear()
