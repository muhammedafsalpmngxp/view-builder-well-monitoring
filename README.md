# SQL ViewBuilder

Type a chart request in plain English. LangGraph agents write the dashboard SQL in the TWise house format:

- **Chart SQL**
- **Drilldown SQL**
- **Latest ATNM vs SC Drilldown SQL** (only for subjects that have a company-type split)

Every query is checked as strictly read-only, checked against the business rules, run on the database under several
filter sets, and judged by a verifier against the real rows. The result is marked **VERIFIED** or **NOT VERIFIED**
with the reasons.

> First version (`dev-1.0`). Subjects with rules: **FLAF**.

---

## How it works

```
router ─► load_context ─► planner ─► sql_author ─► validator ─► sqlcheck ─► executor ─► rowcheck ─► verifier ─► finalize
(code,       (code)        (LLM)        (LLM)        (code)       (code)       (code)      (code)      (LLM)       (code)
 LLM only                                 ▲                                                                        │
 if needed)                               └──── any FAIL, database error or verifier "fix": back to the author ─────┘
```

**Two retry budgets** (settings `budget`): failed code checks, a database error and an unreadable reply share
`max_author_calls` (4: the first attempt plus 3 repairs); the verifier's "fix" has its own `max_verifier_repairs` (2),
so early check failures can never leave the verifier without a repair. `SVB_MAX_AUTHOR_CALLS` and
`SVB_MAX_VERIFIER_REPAIRS` in `.env` override them (blank = `settings.yaml`). Every retry message lists the problems, the
previous queries, and **the last verifier's issues until the verifier judges again** (they are not lost when the next
attempt fails an earlier check). Sending the same SQL again ends the run, **except after a temporary database error**
(timeout, deadlock, dropped connection: settings `limits.transient_db_errors`).

| Node | What it does |
|---|---|
| `router` | Picks the subject (`domain/index.yaml` area): `--area` / the API's `area` if given, else the request's keywords (no model call), else one small model call that may only answer a listed subject or `none` (settings `router`). Code checks the answer; `none` stops the run |
| `load_context` | Loads the chosen subject's rules file and the cached table structure and values |
| `planner` | Turns the request into a spec: kind (trend / status / tile), measures, period mode, outputs, assumptions |
| `sql_author` | Writes the queries from the rules, the schema and the spec |
| `validator` | **Safety:** two independent checks (statement shapes on tokens, and the sqlglot syntax tree). Only `SET NOCOUNT ON`, `DECLARE` and one final `SELECT` / `WITH … SELECT` on the subject's tables |
| `sqlcheck` | Business-rule checks S01–S15 (parameters and their defaults, `@as_of`, `TRY_CAST` dates, cluster/plant filter, names, the request's date window, …) |
| `executor` | Runs each query read-only under the test filter sets (default, total, last year, one cluster). The exact text sent is validated again first |
| `rowcheck` | Checks R01–R15 on the real rows (periods, series names, drilldown counts equal chart values, …) |
| `verifier` | Judges the SQL and the rows against the rules and the request |
| `finalize` | Picks the best attempt and writes `backend/out/<run-id>/` |

The database connection is opened read-only (`ApplicationIntent=ReadOnly`, `autocommit=False`) and is always rolled
back and closed. Columns of SQL Server's `datetimeoffset` type (for example `core.engineering_task_plan.actual_end`),
which pyodbc cannot read on its own, are decoded to text with their offset.

**Date ranges in a request.** The dashboard's `@start_date` / `@end_date` always keep the rules' defaults (the
dashboard replaces them with the user's filter). A range the request itself names becomes a **window** in the spec
and in the SQL (`@window_start` / `@window_end`, rules §7.11):

| Request says | Spec `window` | SQL |
|---|---|---|
| "last 6 months" | `{"type": "back", "months": 6}` | current month and the 5 whole months before it, to `@as_of` |
| "next 4 months", "past 30 days" | `ahead` / `back` with `months` or `days` | counted from `@as_of` |
| "from Feb 2026 to Oct 2026", "Q2 2026", "in 2025" | `{"type": "fixed", "start": "2026-02-01", "end": "2026-10-31"}` | the literal dates |
| "from March to June" (no year) | `fixed`, `"03-01"` to `"06-30"` | `DATEFROMPARTS(YEAR(@as_of), 3, 1)` … the year of `@as_of` |
| "since August 2026" | `fixed`, `"2026-08-01"` to `"as_of"` | `'2026-08-01'` to `@as_of` |

Code holds every step to it: the spec check refuses a window that cannot be built or a year the request does not
name; S02 fails a parameter default other than the rules' (`parameter_defaults` in `index.yaml`); S03 fails a "today"
read outside the defaults and `@as_of`; S15 checks the window variables (`window` in `index.yaml`) are declared, used,
and hold the spec's dates.

---

## Requirements

- Windows (tested), Python **3.11** or newer
- **Microsoft ODBC Driver 18 for SQL Server**
- Read access to the `AlTasnimBI` database (a read-only login is recommended)
- An OpenAI-compatible LLM endpoint and key

## Install

```powershell
git clone -b dev-1.0 https://github.com/muhammedafsalpmngxp/view-builder-well-monitoring.git
cd view-builder-well-monitoring\backend

# with an existing Python (example: the mycuda conda env)
$py = "C:\Users\<you>\anaconda3\envs\mycuda\python.exe"
& $py -m pip install -r requirements-dev.txt
```

Or in a fresh virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
$py = "python"
```

> All backend commands run from **`backend/`**. Nothing needs installing as a package: `python main.py` finds
> `app/` next to it. (`pip install -e .` still works and adds the short command `sqlviewbuilder`.)

> **Docker:** `docker compose build && docker compose up -d` runs the app without installing Python or the ODBC
> driver. See [docs/DOCKER.md](docs/DOCKER.md).

## Configure `backend/.env`

```powershell
copy .env.example .env      # in backend/
notepad .env
```

| Variable | Meaning |
|---|---|
| `SVB_DB_DRIVER` | `ODBC Driver 18 for SQL Server` |
| `SVB_DB_SERVER`, `SVB_DB_PORT`, `SVB_DB_NAME` | the SQL Server and database (`AlTasnimBI`) |
| `SVB_DB_USER`, `SVB_DB_PASSWORD` | the login (read-only recommended) |
| `SVB_DB_ENCRYPT`, `SVB_DB_TRUST_SERVER_CERTIFICATE` | TLS settings (`yes` / `yes`) |
| `SVB_LLM_BASE_URL`, `SVB_LLM_API_KEY`, `SVB_LLM_MODEL` | the model endpoint, key and name (one model for every agent) |
| `SVB_LLM_PROVIDER` | `azure` sends the key as an `api-key` header; anything else as a Bearer token |
| `SVB_LOG_PROMPTS` | `summary` (default) or `full`: whole prompts in the console |
| `SVB_MAX_AUTHOR_CALLS` | optional: replaces settings `budget.max_author_calls` (whole number, at least 1; blank = settings) |
| `SVB_MAX_VERIFIER_REPAIRS` | optional: replaces settings `budget.max_verifier_repairs` (whole number, 0 or more; blank = settings) |
| `SVB_LOG_FILE` | optional: replaces settings `logging.file` (blank = no log file) |
| `SVB_API_KEY` | optional: when set, every `/api` call needs it as the `X-API-Key` header; the page asks for it once per tab |

`.env` is ignored by git: **never commit it.**

---

## Run

```powershell
cd backend

# 1. check everything is ready: settings present, prompts and rules match, the database answers SELECT 1
& $py main.py doctor

# 2. read the tables' structure and values into backend/cache/ (rebuilt automatically when older than 24 h)
& $py main.py cache build

# 3a. build from the command line
& $py main.py build "FLAF pending past their deadline by month, with plan and actual"

# 3b. or use the web page (same as: main.py ui)
& $py serve.py
#     then open http://127.0.0.1:8090
```

`python -m app <command>` is the same as `python main.py <command>`. When installed with `pip install -e .`, the
short form `sqlviewbuilder <command>` works too.

### All commands

| Command | What it does |
|---|---|
| `build "<request>"` | Runs the agents and writes `backend/out/<run-id>/`. Exit code 0 = VERIFIED, 1 = NOT VERIFIED |
| `build "<request>" --area flaf` | Names the subject instead of letting the router pick it |
| `build "<request>" --outputs chart,drilldown,sc_drilldown` | Chooses the queries (chart and drilldown are always written) |
| `build "<request>" --no-run` | Stops after the static checks: nothing is sent to the database |
| `cache build [--area flaf]` | Rebuilds the cache of table structure and values |
| `cache show <schema.table>` | Shows what the agents see for one table |
| `validate <file.sql> [--area flaf]` | Runs the two safety checks on a SQL file |
| `rules sync [--check]` | Updates `backend/domain/areas/flaf.md` from its master copy (or only checks it) |
| `ui` | Starts the web page on `127.0.0.1:8090` (same as `python serve.py`) |
| `doctor` | Checks the settings and the database connection (never prints secret values) |

### Golden evaluation

`backend/eval/golden.jsonl` holds real FLAF requests (trend, status, tile) with what their spec must be. Run them all
through the real model and database after any prompt, rules or settings change:

```powershell
& $py -m eval.run_eval                                   # all requests
& $py -m eval.run_eval --only status-of-wells,issued-monthly
& $py -m eval.run_eval --no-run                          # the model only, no database
```

An item passes when its run is VERIFIED and the planner's spec matches (kind, period mode, categories). The readout
goes to `backend/out/eval-<time>/summary.md` and `results.json`. Exit code 0 = all passed.

### Service endpoints

| Endpoint | What it gives |
|---|---|
| `GET /api/health` | Always `{"status": "ok"}` while the server runs, and whether an API key is needed |
| `GET /api/ready` | 200 when prompts, rules, model and database settings are in place and the database answers `SELECT 1`; 503 with the failing checks otherwise |
| `GET /api/info` | Subjects, budgets, limits (never a secret or a model name) |

With `SVB_API_KEY` set, `/api/info`, `/api/areas` and `/api/runs…` need the key; the page, health and ready stay open.
Other sites can call the API from a browser only when settings `ui.cors_origins` lists them.

### The web page

1. Type the chart request, for example *FLAF status of the wells*.
2. Choose the subject (or leave "guess from the request"); tick **no run** to skip the database.
3. Press **Run** (or Ctrl+Enter). The live log shows every node, route, LLM request and reply, check table and result
   preview as it happens.
4. At the end the badge says **VERIFIED** or **NOT VERIFIED**, and each final SQL has a **Copy** button.

---

## Output: `backend/out/<run-id>/`

`<run-id>` is `YYYYMMDD-HHMMSS-<subject>-<hash>`.

| File | Contents |
|---|---|
| `chart.sql`, `drilldown.sql`, `sc_drilldown.sql` | The best attempt's queries |
| `meta.json` | verified, spec, the author's META (xField, yFields, chartType, notes), all checks, the verifier's verdict, attempts, token usage |
| `report.md` | For people: assumptions, every attempt's problems, result previews per filter set |
| `trace.jsonl` | One line per node, route and LLM call (summaries only) |
| `llm/NN-<agent>.md` | Every full prompt and reply (the key is never written) |

Every event of every run also goes to **`backend/logs/sqlviewbuilder.log`**, one line each with the run id
(rotating at 5 MB, 5 old files kept; settings `logging.file*`).

---

## Project layout

The layout follows the Al-Tasnim DB Assistant: a `backend/` (Python, LangGraph, FastAPI) and a `frontend/`.

```
backend/
  main.py              the command line:  python main.py <command>
  serve.py             the web UI:        python serve.py
  requirements.txt, requirements-dev.txt, pyproject.toml
  .env.example         copy to .env (secrets; never committed)
  config/
    settings.yaml      model settings per agent, budget, limits, test filter sets, cache sizes, UI host/port/page
    allowlist.yaml     the database, allowed functions and table functions, secret column markers
  domain/              the business rules
    index.yaml         one entry per subject: keywords, rules files, tables, parameters, checks' inputs
    areas/flaf.md      the FLAF business rules
  prompts/
    planner.md, sql_author.md, verifier.md   system prompts (the rules file is appended)
    messages.yaml      user-message templates; the code only fills {PLACEHOLDERS}
  app/
    cli.py, runner.py              the command line and build()
    config.py, llm.py              settings and .env; the model client (drops parameters a model rejects)
    observability.py, tracing.py   rich console logging; trace.jsonl
    rules.py                       picks the subject, reads domain/, rules sync
    graph/
      build.py, state.py           the LangGraph pipeline and its state
      prompts.py, spec.py          prompt loading; the planner's spec
      nodes/                       router, load_context, planner, sql_author, validator, sqlcheck, executor, rowcheck,
                                   verifier, finalize (shared helpers in _common.py)
    api/main.py                    the web server (FastAPI + server-sent events)
    safety/                        the validator (tokens + sqlglot tree)
    checks/static.py, checks/rows.py   S01-S15 and R01-R15
    cache/                         the structure and values cache
    db/connection.py               read-only SQL Server access
    output/                        reply parsing, out/<run-id>/ writer
  eval/                golden.jsonl (real FLAF requests) and run_eval.py (python -m eval.run_eval)
  tests/               350 tests; fixtures/sql_good (must pass) and fixtures/sql_attack (91 scripts that must be refused)
  cache/, out/, logs/  made at run time (ignored by git)
frontend/
  index.html           the web page (served by the backend; its folder is settings ui.frontend_dir)
docs/
  specs/2026-12-08-sql-viewbuilder-design.md   the design (written before this layout: its paths are the old ones)
  reference/flaf-assembled/                    the FLAF reference queries
```

### Adding a subject

No code change: add `backend/domain/areas/<subject>.md` and an entry in `backend/domain/index.yaml` (keywords, a one-line
`description` for the router, files, tables,
parameters, values, date and id columns, filter markers), then run `cache build --area <subject>`.

---

## Tests

```powershell
cd backend
& $py -m pytest -q
```

No test reaches the real database or model: they run on a fake LLM and a fake database. Tests marked `live` run only
with `$env:SVB_LIVE_TESTS = "1"`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `doctor`: LLM or database settings FAIL | Fill `backend/.env` (see above) |
| `Data source name not found` / driver error | Install ODBC Driver 18, or set `SVB_DB_DRIVER` to the installed one |
| Certificate error on connect | `SVB_DB_TRUST_SERVER_CERTIFICATE=yes` |
| `The request names no subject` | The router (keywords, then the model) found none: use a subject keyword (e.g. *FLAF*), `--area flaf`, or add a `description:` to the subject in `index.yaml` |
| A model rejects `temperature` / `reasoning_effort` | Nothing to do: the client drops it and retries automatically |
| NOT VERIFIED | Read `backend/out/<run-id>/report.md`; fix prompts or rules first, code last |
| `/api/...` answers 401 | `SVB_API_KEY` is set: send it as `X-API-Key` (the page asks for it) |
| `ODBC SQL type -155 is not yet supported` | Fixed: the connection decodes `datetimeoffset`. Update to this version |
