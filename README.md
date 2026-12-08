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
load_context ─► planner ─► sql_author ─► validator ─► sqlcheck ─► executor ─► rowcheck ─► verifier ─► finalize
   (code)        (LLM)        (LLM)        (code)       (code)       (code)      (code)      (LLM)       (code)
                                ▲                                                                        │
                                └──── any FAIL, database error or verifier "fix": up to 4 author calls ──┘
```

| Node | What it does |
|---|---|
| `load_context` | Picks the subject from the request, loads its rules file and the cached table structure and values |
| `planner` | Turns the request into a spec: kind (trend / status / tile), measures, period mode, outputs, assumptions |
| `sql_author` | Writes the queries from the rules, the schema and the spec |
| `validator` | **Safety:** two independent checks (statement shapes on tokens, and the sqlglot syntax tree). Only `SET NOCOUNT ON`, `DECLARE` and one final `SELECT` / `WITH … SELECT` on the subject's tables |
| `sqlcheck` | Business-rule checks S01–S14 (parameters, `@as_of`, `TRY_CAST` dates, cluster/plant filter, names, …) |
| `executor` | Runs each query read-only under the test filter sets (default, total, last year, one cluster). The exact text sent is validated again first |
| `rowcheck` | Checks R01–R15 on the real rows (periods, series names, drilldown counts equal chart values, …) |
| `verifier` | Judges the SQL and the rows against the rules and the request |
| `finalize` | Picks the best attempt and writes `out/<run-id>/` |

The database connection is opened read-only (`ApplicationIntent=ReadOnly`, `autocommit=False`) and is always rolled
back and closed.

---

## Requirements

- Windows (tested), Python **3.11** or newer
- **Microsoft ODBC Driver 18 for SQL Server**
- Read access to the `AlTasnimBI` database (a read-only login is recommended)
- An OpenAI-compatible LLM endpoint and key

## Install

```powershell
git clone -b dev-1.0 https://github.com/muhammedafsalpmngxp/view-builder-well-monitoring.git
cd view-builder-well-monitoring

# with an existing Python (example: the mycuda conda env)
$py = "C:\Users\<you>\anaconda3\envs\mycuda\python.exe"
& $py -m pip install -e ".[dev]"
```

Or in a fresh virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
$py = "python"
```

> Without installing, set `$env:PYTHONPATH = "src"` in the shell before each command instead.

## Configure `.env`

```powershell
copy .env.example .env
notepad .env
```

| Variable | Meaning |
|---|---|
| `SVB_DB_DRIVER` | `ODBC Driver 18 for SQL Server` |
| `SVB_DB_SERVER`, `SVB_DB_PORT`, `SVB_DB_NAME` | the SQL Server and database (`AlTasnimBI`) |
| `SVB_DB_USER`, `SVB_DB_PASSWORD` | the login (read-only recommended) |
| `SVB_DB_ENCRYPT`, `SVB_DB_TRUST_SERVER_CERTIFICATE` | TLS settings (`yes` / `yes`) |
| `SVB_LLM_BASE_URL`, `SVB_LLM_API_KEY`, `SVB_LLM_MODEL` | the model endpoint, key and name |
| `SVB_LLM_PROVIDER` | `azure` sends the key as an `api-key` header; anything else as a Bearer token |
| `SVB_LOG_PROMPTS` | `summary` (default) or `full`: whole prompts in the console |

`.env` is ignored by git: **never commit it.**

---

## Run

```powershell
# 1. check everything is ready: settings present, prompts and rules match, the database answers SELECT 1
& $py -m sqlviewbuilder doctor

# 2. read the tables' structure and values into cache/ (rebuilt automatically when older than 24 h)
& $py -m sqlviewbuilder cache build

# 3a. build from the command line
& $py -m sqlviewbuilder build "FLAF pending past their deadline by month, with plan and actual"

# 3b. or use the web page
& $py -m sqlviewbuilder ui
#     then open http://127.0.0.1:8090
```

When installed with `pip install -e .`, the short form `sqlviewbuilder <command>` works too.

### All commands

| Command | What it does |
|---|---|
| `build "<request>"` | Runs the agents and writes `out/<run-id>/`. Exit code 0 = VERIFIED, 1 = NOT VERIFIED |
| `build "<request>" --area flaf` | Names the subject instead of guessing it from the request |
| `build "<request>" --outputs chart,drilldown,sc_drilldown` | Chooses the queries (chart and drilldown are always written) |
| `build "<request>" --no-run` | Stops after the static checks: nothing is sent to the database |
| `cache build [--area flaf]` | Rebuilds the cache of table structure and values |
| `cache show <schema.table>` | Shows what the agents see for one table |
| `validate <file.sql> [--area flaf]` | Runs the two safety checks on a SQL file |
| `rules sync [--check]` | Updates `rules/areas/flaf.md` from its master copy (or only checks it) |
| `ui` | Starts the web page on `127.0.0.1:8090` |
| `doctor` | Checks the settings and the database connection (never prints secret values) |

### The web page

1. Type the chart request, for example *FLAF status of the wells*.
2. Choose the subject (or leave "guess from the request"); tick **no run** to skip the database.
3. Press **Run** (or Ctrl+Enter). The live log shows every node, route, LLM request and reply, check table and result
   preview as it happens.
4. At the end the badge says **VERIFIED** or **NOT VERIFIED**, and each final SQL has a **Copy** button.

---

## Output: `out/<run-id>/`

`<run-id>` is `YYYYMMDD-HHMMSS-<subject>-<hash>`.

| File | Contents |
|---|---|
| `chart.sql`, `drilldown.sql`, `sc_drilldown.sql` | The best attempt's queries |
| `meta.json` | verified, spec, the author's META (xField, yFields, chartType, notes), all checks, the verifier's verdict, attempts, token usage |
| `report.md` | For people: assumptions, every attempt's problems, result previews per filter set |
| `trace.jsonl` | One line per node, route and LLM call (summaries only) |
| `llm/NN-<agent>.md` | Every full prompt and reply (the key is never written) |

---

## Project layout

```
config/
  settings.yaml        model settings per agent, budget, limits, test filter sets, cache sizes, UI host/port
  allowlist.yaml       the database, allowed functions and table functions, secret column markers
prompts/
  planner.md, sql_author.md, verifier.md   system prompts (the rules file is appended)
  messages.yaml        user-message templates; the code only fills {PLACEHOLDERS}
rules/
  index.yaml           one entry per subject: keywords, rules files, tables, parameters, checks' inputs
  areas/flaf.md        the FLAF business rules
src/sqlviewbuilder/
  graph.py, state.py, nodes/       the LangGraph pipeline
  llm.py                           the model client (drops parameters a model rejects)
  safety/                          the validator (tokens + sqlglot tree)
  checks/static.py, checks/rows.py S01–S14 and R01–R15
  cache/                           the structure and values cache
  db/connection.py                 read-only SQL Server access
  output/                          reply parsing, out/<run-id>/ writer
  runner.py, __main__.py           build() and the command line
  ui/server.py, ui/static/         the web page (FastAPI + server-sent events)
docs/
  specs/2026-12-08-sql-viewbuilder-design.md   the design
  reference/flaf-assembled/                    the FLAF reference queries
tests/                 301 tests; fixtures/sql_good (must pass) and fixtures/sql_attack (91 scripts that must be refused)
```

### Adding a subject

No code change: add `rules/areas/<subject>.md` and an entry in `rules/index.yaml` (keywords, files, tables,
parameters, values, date and id columns, filter markers), then run `cache build --area <subject>`.

---

## Tests

```powershell
& $py -m pytest -q
```

No test reaches the real database or model: they run on a fake LLM and a fake database. Tests marked `live` run only
with `$env:SVB_LIVE_TESTS = "1"`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `doctor`: LLM or database settings FAIL | Fill `.env` (see above) |
| `Data source name not found` / driver error | Install ODBC Driver 18, or set `SVB_DB_DRIVER` to the installed one |
| Certificate error on connect | `SVB_DB_TRUST_SERVER_CERTIFICATE=yes` |
| `The request names no subject` | Use a subject keyword (e.g. *FLAF*) or `--area flaf` |
| A model rejects `temperature` / `reasoning_effort` | Nothing to do: the client drops it and retries automatically |
| NOT VERIFIED | Read `out/<run-id>/report.md`; fix prompts or rules first, code last |
