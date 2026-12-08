# SQL View Builder: design

Date: 2026-12-08. Status: **draft, waiting for the owner's approval**. No code exists yet.

---

## 1. Intent

A user describes a dashboard chart in plain words. The tool writes the SQL Server queries for it, in the same
format as the business charts in TWise:

- **Chart query** (always). The numbers the chart draws.
- **Drilldown query** (always). The records behind each number.
- **Latest ATNM vs SC drilldown query** (only when the subject's rules have a company-type split). The second-level
  drilldown that splits a clicked value into Subcontractor and ATNM.

**Why.** The agents must write these queries correctly from written business rules, not by copying old charts.
Today's "Create views with AI" has no place for business rules: its `viewbuild.context` prompt only reads 7 named
notes, and Ask Data's business rules never reach it. This tool is built around the rules.

**Structure.** It copies the structure of Ask Data: a LangGraph state machine with LLM agents and code nodes, a
cache of the database structure, a strict validator, an executor, and a verifier that sends failures back to the
SQL author. It is a separate pipeline with its own job, not Ask Data.

---

## 2. Goals, non-goals, anti-goals

### Goals

1. From one request, produce the chart, drilldown and (when it applies) ATNM vs SC queries, in the house format.
2. The SQL author works from three inputs: the subject's rules file (for example `flaf.md`), the cached table
   structure and column values, and the spec the planner wrote.
3. Nothing but read-only SQL in the agreed format ever reaches the database.
4. Every query is checked by code (format, business rules, results) and then by an LLM verifier against real
   results. Failures go back to the SQL author with the exact problems.
5. The output says plainly whether the queries are **VERIFIED** or **NOT VERIFIED**, and why.
6. A benchmark measures accuracy against known correct numbers, so rule and prompt changes can be judged.

### Non-goals (first version)

- No web API or UI. A command line only. (An API can wrap `runner.build()` later.)
- No saving into TWise or any database. The output is files.
- No chat history and no follow-up questions. One request, one run.
- Only the subjects that have a rules file. FLAF first.

### Anti-goals (a failure even if it "works")

- SQL that writes, executes procedures, or reaches another database or server.
- Queries presented as correct when a check failed.
- SQL written for a subject with no rules file. The tool stops instead of guessing.
- Credentials, hidden columns or secret-looking columns in prompts, files, logs or output.
- Prompts, thresholds, table names or rules written in the Python code. They live in files.

---

## 3. Constraints

- **Database:** SQL Server, database `AlTasnimBI`, read only. ODBC Driver 18, `pyodbc`.
- **Python:** 3.12 (the `mycuda` conda environment).
- **Libraries:** the same versions as `agent_runtime`, so code ideas move between them:
  `langgraph==1.2.14`, `langchain-openai==1.6.7`, `langchain-core==1.6.10`, `pyodbc==5.3.0`,
  `sqlglot==30.22.0`, `pydantic==2.13.4`, `pytest==8.3.3`. Plus `pyyaml` and `python-dotenv`.
- **LLM:** an OpenAI-compatible chat endpoint, as Ask Data uses (`ChatOpenAI` with `base_url`). The endpoint,
  model names and key come from `.env`.
- **Secrets:** only in `.env` (gitignored). `.env.example` lists the names with no values.
- **Honesty about accuracy:** no LLM pipeline can promise 100% correct SQL. The tool promises that nothing is
  marked VERIFIED unless every check passes, and that the benchmark numbers match where the truth is known.

---

## 4. Approaches

| | Approach | Trade-off |
|---|---|---|
| **A (picked)** | A standalone project in `D:\Afsal\projects\test\sql-viewbuilder`, with its own copy of the ideas it needs (validator, checks, cache builder) | Fast to change, can't disturb the uncommitted work on `dev-3.1`, and testable on its own. It must be moved into `agent_runtime` later if it proves itself. |
| B | A new feature inside `agent_runtime` | Reuses code directly and ships with TWise, but touches a branch with much uncommitted work and needs prompt seed, .NET and frontend changes before the first try. |
| C | Extend today's viewbuild feature | Smallest change, but keeps its analyst/writer/reviewer shape, which has no place for rules files, and its gate is looser than wanted. |

The owner picked A on 2026-12-08.

---

## 5. The graph

```
            START
              |
        [load_context]  code: rules files + cache slice for the subject
              |
          [planner]     LLM: request -> spec (measures, shape, outputs, assumptions)
              |
        [sql_author] <---------------------------------------------+
              |                                                    |
         [validator]    code: strict allowlist        -- FAIL -----+
              |                                                    |
          [sqlcheck]    code: business-rule checks    -- FAIL -----+
              |                                                    |
          [executor]    code: read-only runs, 4 filter sets -- ERROR ---+
              |                                                    |
          [rowcheck]    code: checks on the results   -- FAIL -----+
              |                                                    |
          [verifier]    LLM: judges against rules, spec and rows -- FIX --+
              |
          [finalize]    code: best attempt -> out/<run-id>/
              |
             END
```

Every arrow back to `sql_author` uses one budget (§8.10). When the budget is spent, or the author repeats SQL it
already wrote, the run goes to `finalize` with the best attempt, marked NOT VERIFIED.

**Agents (LLM):** 3. `planner`, `sql_author`, `verifier`.
**Code nodes:** 6. `load_context`, `validator`, `sqlcheck`, `executor`, `rowcheck`, `finalize`.

Compared with Ask Data:
- Its orchestrator, clarify and chitchat are not needed: every request is a chart request, and the tool never asks
  questions (the planner writes `ASSUMED:` lines instead).
- Its analysis and synthesize nodes are not needed: the output is SQL, not prose.
- Its `sqlcheck` (fast graph only) becomes a full node that always runs.
- `rowcheck` is new: it holds the checks that compare the drilldown with the chart.

---

## 6. Input and output

### Input

```
python -m sqlviewbuilder build "FLAF pending past their deadline by month, with plan and actual"
    [--area flaf] [--outputs chart,drilldown] [--no-run]
```

- `--area`: skip the subject guess.
- `--outputs`: limit what is produced. The planner can't add an output the subject's rules don't allow.
- `--no-run`: stop after `sqlcheck`. Nothing touches the database; the output is marked NOT VERIFIED.

### Output: `out/<run-id>/`

`<run-id>` is `YYYYMMDD-HHMMSS-<area>-<short-hash>`.

| File | Contents |
|---|---|
| `chart.sql` | The chart query |
| `drilldown.sql` | The drilldown query |
| `sc_drilldown.sql` | The ATNM vs SC drilldown, only when the spec asks for it |
| `meta.json` | `verified`, `area`, `spec`, the author's META (`xField`, `yFields`, `chartType`, `notes`), the check results, the verifier's verdict, the attempt number chosen, the LLM token usage |
| `report.md` | For a person: the request, the assumptions, every attempt's checks, previews of the results per filter set, the verifier's issues, and VERIFIED or NOT VERIFIED with the reasons |
| `trace.jsonl` | One line per node run: node, time taken, and a summary of what it wrote. No credentials and no full prompts |

---

## 7. State (`state.py`)

```python
class BuildState(TypedDict, total=False):
    # input
    request: str
    run_id: str
    area_hint: str                 # --area, or ""
    outputs_limit: list[str]       # --outputs, or []
    no_run: bool

    # load_context
    area: str                      # "flaf"
    rules_text: str                # the area's rules files, joined
    schema_block: str              # the cache slice for the area's tables (schema + values)
    known_corpus: str              # lower-cased text the known-values check searches
    test_runs: list[dict]          # the filter sets, with real values filled in from the cache

    # planner
    spec: dict                     # see 8.2
    planner_error: str

    # sql_author
    reply_raw: str
    queries: dict[str, str]        # {"chart": ..., "drilldown": ..., "sc_drilldown": ...}
    meta: dict                     # the author's META block
    author_calls: int
    tried: list[str]               # normalized SQL of earlier attempts, to catch repeats

    # checks (each a list of Check dicts: id, query, status PASS|WARN|FAIL, detail)
    validation: list[dict]
    static_checks: list[dict]
    runs: dict                     # {query: {test_run: {columns, rows, total_rows, error, ms}}}
    row_checks: list[dict]
    review: dict                   # {"verdict": "pass|fix", "issues": [...]}

    # loop
    feedback: str                  # the problems sent back to the author
    attempts: list[dict]           # every attempt: queries, meta, checks, review
    stop_reason: str               # "verified" | "budget" | "repeated" | "planner_failed" | "no_rules"

    # finalize
    best: int                      # index into attempts
    verified: bool
    out_dir: str
```

Rows are kept only in `runs` and in the `attempts` copies. The verifier and the report get previews capped by
settings.

---

## 8. Nodes

### 8.1 `load_context` (code): `nodes/load_context.py`

1. **Pick the area.**
   - With `--area`, use it.
   - Otherwise score each area in `rules/index.yaml` by its `keywords` against the request words
     (whole words, case-insensitive).
   - Exactly one area with the top score wins. No match, or a tie, ends the run with `stop_reason = "no_rules"`
     and a message naming the areas that exist.
2. **Load the rules:** the area's `files` from `rules/index.yaml`, in order, joined with a separator line naming each
   file.
3. **Load the cache** (§11):
   - Build it if it is missing or older than `cache.max_age_hours`.
   - Rebuild it if the cheap structure fingerprint differs.
4. **Slice the cache:** only the area's `tables`, as the schema block (§11.4).
5. **Known-values corpus**, lower-cased: the rules files, the request, and the cached values of the area's tables.
6. **Test runs:** fill the filter sets from `config/settings.yaml` (§13.3). The one-cluster run takes the first
   `cluster_name` from the cached values of `ref.cluster`.

### 8.2 `planner` (LLM): `nodes/planner.py`, prompt `prompts/planner.md`

**System prompt:** `planner.md`, then the rules text.

**User message:**
- the request;
- the area's allowed outputs and parameters (from `index.yaml`);
- the schema block (table and column names only, no values, to keep it short).

**Reply: one JSON object.**

```json
{
  "title": "FLAF pending past deadline",
  "kind": "trend",
  "chartType": "combo",
  "periodMode": "monthly",
  "cumulative": false,
  "window": null,
  "population": "wells with a valid Scheduled Rig On, not issued as of @as_of",
  "measures": [
    {"name": "Plan - ...", "rule": "0: the business measure has no plan", "placingDate": "", "aggregate": "zero"},
    {"name": "Actual - ...", "rule": "not issued and Planned FLAF Date <= @as_of",
     "placingDate": "Planned FLAF Date", "aggregate": "count_distinct"}
  ],
  "categories": [],
  "values": {"lead_days": 90},
  "outputs": ["chart", "drilldown"],
  "drilldownColumns": ["Scheduled Rig On Date", "Planned FLAF Date", "Actual FLAF Date", "Lead Time (Days)"],
  "tables": ["well.well_master", "ref.cluster", "core.plant_description", "well.well_type"],
  "assumptions": ["ASSUMED: ..."]
}
```

**Code checks on the spec** (`spec.py`):
- `kind` is one of trend, status, tile.
- `periodMode` is one of the settings' modes. It is empty unless the kind is trend.
- The measure names are unique and not empty.
- `tables` must be a subset of the area's tables.
- `outputs` must be allowed by the area. `sc_drilldown` only when the area has `sc: true`, and cut down to
  `--outputs`.
- `aggregate` is one of `count_distinct`, `avg`, `pct`, `difference`, `zero`.

A reply that is not JSON, or a spec that fails these checks, gets **one** retry with the errors
(`messages.yaml: planner_retry`). A second failure ends the run (`stop_reason = "planner_failed"`).

### 8.3 `sql_author` (LLM): `nodes/sql_author.py`, prompt `prompts/sql_author.md`

**System prompt** (stable, so the provider can cache its prefix): `sql_author.md`, then the rules text.

**User message,** in this order:
1. the schema block with values;
2. the spec (JSON);
3. which outputs to write;
4. the test filter sets (so the author knows what the dashboards will change);
5. on a retry: the previous queries and the problems (`feedback`, §8.10), from `messages.yaml: retry`;
6. the closing line (`messages.yaml: author_final`).

**Reply layout** (the same markers as TWise's viewbuild, plus one):

```
=====CHART_SQL=====
...
=====DRILLDOWN_SQL=====
...
=====SC_DRILLDOWN_SQL=====      (only when the spec's outputs include sc_drilldown)
...
=====META=====
{"xField": "...", "yFields": [...], "chartType": "...", "changes": [...], "notes": "..."}
```

**Parsing** (`output/parse.py`):
- strip `<think>` blocks and code fences;
- split on the markers;
- every requested query must be present and non-empty, and no unrequested one may appear;
- META must be JSON.

A parse failure counts as an attempt. The feedback is the parse error, from `messages.yaml: reformat`.

**Writes:** `queries`, `meta`, `author_calls + 1`, and `tried` (the queries joined, whitespace and case
normalized).

### 8.4 `validator` (code): `nodes/validator.py`, using `safety/`

This is the strict safety gate. **Every** query must pass **both** independent checks below. Either one refusing
means FAIL. Failing to parse also means FAIL (fail closed).

**Check 1: statement shapes** (`safety/gate.py`, on the tokenizer in `safety/tokens.py`; the tokenizer is a port
of viewbuild's `sqlscript.tokenize`).

The script is split into statements. Each must be exactly one of:

| Statement | Allowed form |
|---|---|
| Session option | `SET NOCOUNT ON` only. No other option, no `OFF`. |
| Variable | `DECLARE @name TYPE` or `DECLARE @name TYPE = expression`. One variable per statement. No table variables (`TABLE`), no cursors. The type must be in `allowlist.yaml: declare_types`. |
| Query | `SELECT ...` or `WITH ... SELECT ...` (`;WITH` is fine), with an optional final `OPTION (MAXRECURSION n)`. |

- **Exactly one Query statement,** and it is the last statement.
- **Refused anywhere** (as words outside strings, comments and bracketed names):
  - `INTO`, `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DROP`, `CREATE`, `ALTER`, `TRUNCATE`;
  - `EXEC`, `EXECUTE`, `SP_EXECUTESQL`, any word starting `SP_` or `XP_`;
  - `GRANT`, `REVOKE`, `DENY`, `USE`, `GO`;
  - `BEGIN`, `COMMIT`, `ROLLBACK`, `TRAN`, `TRANSACTION`, `SAVE`;
  - `WAITFOR`, `KILL`, `DBCC`, `BACKUP`, `RESTORE`, `RECONFIGURE`, `SHUTDOWN`;
  - `OPENROWSET`, `OPENQUERY`, `OPENDATASOURCE`, `OPENXML`, `BULK`;
  - `IF`, `WHILE`, `GOTO`, `RETURN`, `PRINT`, `RAISERROR`, `THROW`;
  - `SET` other than the session option.
- **Refused text:** `#` temp names, `##` global temp names, and `@@` system variables except those in
  `allowlist.yaml: system_variables` (empty by default).
- **Size limits:** the script is at most `limits.max_sql_chars`, with at most `limits.max_statements` statements.

**Check 2: syntax tree** (`safety/ast_check.py`, `sqlglot.parse(sql, read="tsql")`).

The script must parse with no error. The statements must be `Set` and `Declare` nodes followed by exactly one
`Select` (or a `Union` of selects). This is what sqlglot 30.22 gives for every FLAF template, measured on
2026-12-08. Every node is walked:

- **Tables:**
  - Every `Table` that is not a CTE name of the same statement must be written in three parts:
    `[AlTasnimBI].[schema].[table]`.
  - The database must be `allowlist.yaml: database`.
  - `schema.table` must be one of the **area's tables**, and must exist in the cache.
  - No four-part names (no linked servers).
  - **Table functions:** sqlglot shows `[AlTasnimBI].[dbo].[fn_GetPeriods](...)` as a `Table` with an empty name
    wrapping an `Anonymous` function `fn_GetPeriods`, and `STRING_SPLIT(...)` as a `Table` with no name at all.
    The check reads the function name from inside these nodes. It allows them only if they are in
    `allowlist.yaml: table_functions`.
- **Functions:**
  - The allowlist is written in sqlglot's own terms. It lists the `Func` class names, such as `DateAdd`,
    `TryCast`, `Nullif`, `RowNumber` and `Case`, and the names of `Anonymous` functions, such as `STRING_SPLIT`.
  - sqlglot maps T-SQL names to its own classes; for example, a string cast to a date shows up as
    `TimeStrToTime`. So the list is built from the good fixtures in build step 2 and then reviewed by the owner,
    not written by hand.
  - Any function not on the list is refused, including any user-defined function except the allowed table
    functions.
- **Columns:**
  - No `SELECT *` or `alias.*` that reads a real table (a `*` over a CTE is allowed).
  - No column whose name matches a secret marker or a hidden column (`allowlist.yaml: secret_markers`,
    `hidden_columns`).
- **Write nodes:** no `Into`, `Insert`, `Update`, `Delete`, `Merge`, `Create`, `Drop`, `Alter`, `Command`,
  `Transaction` anywhere.
- **Query hints:** `OPTION` may hold only `MAXRECURSION`. No table hints at all.

**Writes:** `validation`. Any FAIL routes back to the author **without touching the database**.

**Test-first:** `tests/fixtures/sql_good/` holds the assembled FLAF template queries (they must pass).
`tests/fixtures/sql_attack/` holds 60 or more attack scripts (they must fail), for example:
- `EXEC` hidden in comments versus in code;
- `;DROP` after a string;
- `INTO` inside a subquery;
- three- and four-part names;
- `OPENROWSET`;
- `WAITFOR` in a CTE;
- `SET ROWCOUNT`;
- a `DECLARE ... TABLE`;
- dynamic SQL through `sp_executesql`;
- Unicode look-alike words;
- unclosed strings or brackets;
- `GO` on its own line.

### 8.5 `sqlcheck` (code): `nodes/sqlcheck.py`, using `checks/static.py`

These are the rules a program can check before running anything. **FAIL** goes back to the author; **WARN** goes on
to the verifier.

| Id | Check | Status |
|---|---|---|
| S01 | **Parameters.** Trend: `@start_date`, `@end_date`, `@mode`, `@cluster`, `@plant`, each declared as `DECLARE @x TYPE = default;` on one line. Status and tile: the same without `@mode`, and no `fn_GetPeriods`. ATNM vs SC: also `@selected_period`. The parameter names and types come from `index.yaml`. | FAIL |
| S02 | No parameter default is a fixed date | FAIL |
| S03 | `@as_of` is declared with the exact expression of the rules (when the area's `as_of: true`) | FAIL |
| S04 | Each business value the area defines (`index.yaml: values`) and the SQL uses is declared once, before use | FAIL |
| S05 | The kind of each query (`kind_of`: trend when it reads `fn_GetPeriods` or declares `@mode`) equals the spec's kind | FAIL |
| S06 | The statement that reads `fn_GetPeriods` ends with `OPTION (MAXRECURSION 0)` | FAIL |
| S07 | Well ids are never cast to a number. Any `CAST`/`CONVERT`/`TRY_CAST` of a column named in `index.yaml: text_ids` to a number type fails. | FAIL |
| S08 | The cluster and plant filter (normalized text match against `index.yaml: filter_block`) appears at least once, and in every CTE that joins `[ref].[cluster]`. Whether every population passes through a filtered CTE is left to the verifier and to R13, because a rule that reads a table without the filter and filters it in a later CTE is correct. | FAIL |
| S09 | Every date column in `index.yaml: date_columns` is read through `TRY_CAST` | WARN |
| S10 | The drilldown repeats the chart's CTEs: a CTE with the same name in both has the same text (whitespace and case normalized). The same holds between the drilldown and the ATNM vs SC query. | FAIL |
| S11 | **Known values.** Every text literal of 2 or more characters that is not a number or a date must be accounted for, in one of two ways:<br>- A **label literal** (the measure, category or figure names the result shows) may be any of the spec's measure and category names, or a value in the known-values corpus (§8.1). These are the literals that become the value of `[Parameter]`, `[Category]` or `[Company Type]`: a literal in the final SELECT list, in a `VALUES` row, or in a `THEN`/`ELSE` branch of a CASE that produces those columns.<br>- **Every other literal** must be in the corpus, without exception. That covers anything in `WHERE`, `ON`, `HAVING`, a `CASE WHEN` condition or a function argument.<br>This lets new measure names through, but no invented filter value. | FAIL |
| S12 | **Names.** Trend and tile: the final SELECT's aliases (after `[Parameter]` for a trend) equal the spec's measure names exactly. Status: when the spec lists categories, each appears in the SQL as a text value. Categories read from the data, such as one per cluster, are not listed and are not checked. | FAIL |
| S13 | **Leading drilldown columns,** read from the final SELECT's aliases. Trend: `[Period]`, `[Parameter]`. Status and tile: `[Parameter]`. ATNM vs SC: `[Period]`, `[Parameter]`, `[Company Type]`. | FAIL |
| S14 | The chart's final SELECT returns `Category` and `Value` only (status), or starts with `[Parameter]` (trend) | FAIL |

Each check is a small pure function: `(queries, spec, area, settings) -> list[Check]`.

### 8.6 `executor` (code): `nodes/executor.py`, using `db/connection.py` and `safety/params.py`

1. **Re-check first.** Run the validator again on the exact text about to be sent, after the parameter overrides.
   Anything that fails here is a bug and stops the run.
2. **Connection:**
   - pyodbc with `ApplicationIntent=ReadOnly` and `readonly=True`;
   - `autocommit=False`;
   - query timeout `limits.run_timeout_seconds`;
   - `rollback()` and `close()` in `finally`, always.
3. **Run** each query under each test filter set (§13.3), with the defaults replaced by `params.override`.
   - Keep the first result set's columns and up to `limits.run_max_rows` rows.
   - Count all rows and all result sets.
4. **Order and stops:**
   - The chart runs first under the default set. If it errors, nothing else runs.
   - The drilldown and ATNM vs SC queries run only under the sets where the chart ran.
5. **Errors:** the SQL Server message, with any server or user names removed. It goes back to the author.

**Writes:** `runs`. An error under the default set routes back to the author. Errors under the other sets become
row-check FAILs.

### 8.7 `rowcheck` (code): `nodes/rowcheck.py`, using `checks/rows.py`

Run per test filter set. FAIL goes back to the author; WARN goes on.

| Id | Check | Status |
|---|---|---|
| R01 | Runs without error. Slower than `limits.slow_seconds` is WARN. | FAIL / WARN |
| R02 | Exactly one result set | FAIL |
| R03 | **Chart columns:** status is exactly `Category`, `Value`; trend starts with `Parameter`; tile is exactly 1 row | FAIL |
| R04 | The chart's series (trend), figures (tile) or listed categories (status) equal the spec's, in the spec's order. Categories read from the data are not compared. | FAIL |
| R05 | **Periods.** Trend: the `Parameter` labels equal the labels `fn_GetPeriods` gives for that filter set. The code runs its own read-only `SELECT period_label FROM fn_GetPeriods(...)`. `total` mode gives one row, `Total`. | FAIL |
| R06 | The chart has rows and not every value is 0 | WARN |
| R07 | **Drilldown `[Parameter]` values.** Each value is a chart series name (trend), a chart category (status) or a figure name (tile), exactly | FAIL |
| R08 | Each drilldown `[Period]` is a chart label, exactly (trend) | FAIL |
| R09 | **Drilldown rows equal the chart value** for each (period, series), category or figure. Measures with aggregate `avg`, `pct`, `difference` or `zero` are skipped. | FAIL |
| R10 | No drilldown row repeats another exactly | WARN |
| R11 | **ATNM vs SC layout.** Two rows per period and series, `Subcontractor` first, then `ATNM`, zero rows included | FAIL |
| R12 | `Subcontractor + ATNM` equals the chart value per period and series (amounts within `limits.amount_tolerance`) | FAIL |
| R13 | **Filter sanity.** For count measures, a one-cluster run is never above the unfiltered run in any period. Also, when the cache shows more than one cluster, a one-cluster run that equals the unfiltered run in every period means the filter seems to have no effect. | WARN |
| R14 | **Total sanity.** For count measures, the `total` run is not above the sum of the monthly run | WARN |
| R15 | The drilldown hit `run_max_rows`. Counts were not compared. | WARN |

### 8.8 `verifier` (LLM): `nodes/verifier.py`, prompt `prompts/verifier.md`

It runs only when the attempt has no FAIL. Like Ask Data's verifier, it starts from a fresh context with no
history.

**System prompt:** `verifier.md`, then the rules text.

**User message:**
- the request and the spec;
- each query's SQL;
- every check with its status and detail;
- per filter set: the chart rows (up to `review.chart_rows`) and the first drilldown rows (up to
  `review.drilldown_rows`), with the total counts;
- the author's META `notes` (TWise's viewbuild drops them; here they are used).

**Reply: one JSON object.**

```json
{"verdict": "pass", "issues": [{"severity": "high|medium|low", "query": "chart|drilldown|sc_drilldown",
  "rule": "the rules section it breaks, e.g. 7. Composition rules", "text": "what is wrong and how to fix it"}]}
```

- `pass` counts only when there is no high or medium issue.
- An unreadable reply gets one retry (`messages.yaml: reformat_json`). So does a `fix` that names no high or
  medium issue (`messages.yaml: verifier_unclear`): there is nothing the author must change. If the retry still
  gives no usable verdict, the run stops NOT VERIFIED (`stop_reason` `verifier_unreadable` or `verifier_unclear`)
  without spending an author call. (Changed 2026-12-08; before, an unreadable reply was sent to the author as a
  high issue.)

### 8.9 `finalize` (code): `nodes/finalize.py`, using `output/writer.py`

1. **Pick the best attempt:**
   - an attempt with queries over one without, SQL the validator accepted over SQL it refused;
   - then the one that got furthest: judged by the verifier, then ran on the database, then code checks only;
   - then the fewest distinct FAILs (one per check id and query: the same row check failing under every filter
     set is one problem);
   - then verifier pass over not pass;
   - then the fewest high and medium issues;
   - then the latest.
   SQL the validator refused is never written to a file, listed in `meta.json` `files` or returned as the answer;
   `report.md` says it was refused.
2. **`verified`** means that attempt has 0 FAIL checks, the verifier ran and said pass, and the run was not
   `--no-run`.
3. **Write** `out/<run-id>/` (§6).
4. **Print** a summary: the files, VERIFIED or NOT VERIFIED, and the top reasons.

### 8.10 Routing, the feedback and the budget (`graph.py`)

| After | Goes to | When |
|---|---|---|
| `load_context` | `planner` | an area was found |
| `load_context` | `finalize` | `stop_reason = "no_rules"` |
| `planner` | `sql_author` | the spec is valid |
| `planner` | `finalize` | `stop_reason = "planner_failed"` |
| `sql_author` | `finalize` | the author repeated earlier SQL (`stop_reason = "repeated"`) |
| `sql_author` | `validator` | otherwise (a parse failure goes to the retry decision below) |
| `validator`, `sqlcheck`, `executor`, `rowcheck` | `sql_author` | a FAIL or an error, and `author_calls < budget.max_author_calls` |
| the same | `finalize` | a FAIL, and the budget is spent (`stop_reason = "budget"`) |
| `sqlcheck` | `finalize` | `--no-run` |
| `verifier` | `sql_author` | `fix`, and the budget allows |
| `verifier` | `finalize` | `pass` (`stop_reason = "verified"`), or the budget is spent |

- **`budget.max_author_calls`** is 4 by default: the first attempt plus 3 repairs, for any reason. Ask Data uses
  two counters; one is simpler here, because every failure means "rewrite the SQL".
- **Every attempt is saved** in `attempts` before it is sent back.
- **The feedback** (`messages.yaml: retry`) lists:
  - every FAIL, as `[id] query: detail`;
  - then the verifier's high and medium issues;
  - then, separately, the WARNs "to fix if you can".
  It also includes the previous queries, so the author knows exactly which SQL the problems refer to (the lesson
  from Ask Data's `sql_retry_verifier_previous`).

---

## 9. Agents and prompts

All prompt text lives in `prompts/`. The code only fills placeholders, written `{NAME}`. `prompts.py` checks at
start-up that every placeholder in every file is one the code fills, and the reverse; a mismatch stops the program.

### 9.1 `prompts/planner.md`

1. **Role:** you turn one chart request into a spec. You never write SQL and never ask questions.
2. **How to read a request.** Records, condition, placing date, shape, aggregate, values, names. This mirrors §1
   of `flaf.md`, so the planner and the author decompose the same way.
3. **Kinds:**
   - trend: one row per period;
   - status: one row per category;
   - tile: one row of figures.
4. **Outputs:**
   - chart and drilldown always;
   - `sc_drilldown` only if the rules define a company-type split and the request or the rules ask for it.
5. **Names:**
   - use the measure names the rules define, character for character;
   - a new measure gets a name in the house style (`Plan - ...`, `Actual - ...`, the unit in brackets).
6. **Values:** a number in the request overrides the rules' default. Put it in `values` and in the names.
7. **Assumptions:** every open point is decided and written as an `ASSUMED:` line.
8. **Reply:** the JSON object of §8.2 and nothing else, with the meaning of every key.

### 9.2 `prompts/sql_author.md`

1. **Role:** you write T-SQL for SQL Server. Every query runs on `AlTasnimBI` through a strict validator.
2. **What you may write.** The allowed statement shapes, word for word from §8.4, and the refused words. A query
   that breaks them never runs.
3. **The house format:**
   - parameters first, then `@as_of` and the business values;
   - CTEs and one final SELECT;
   - three-part names;
   - `OPTION (MAXRECURSION 0)` on the statement that reads `fn_GetPeriods`.
4. **Where the business logic is:** the rules text that follows. For business logic it wins over anything else you
   know. For which statements may be written, this prompt's rules (item 2) win over the rules text. Use only the
   tables, columns and text values in the rules, the schema block and the request.
5. **The three queries:**
   - the drilldown repeats the chart's CTEs word for word;
   - the ATNM vs SC query repeats the drilldown's;
   - the counts must agree (the checks compare them).
6. **The checks that will run:** the S and R ids, each in one line, so the author knows what will be tested.
7. **Reply layout:** the markers of §8.3, nothing outside them, no code fences.
8. **On a retry:** fix every FAIL and every high or medium issue. Change only what the problems need. Never
   return the same SQL.

### 9.3 `prompts/verifier.md`

1. **Role:** you check generated chart SQL against the business rules, the spec and the real results. You never
   rewrite SQL.
2. **What to check:**
   - every measure's condition and placing date against the rules;
   - the population and filters;
   - the names;
   - whether the numbers are plausible (zeros, totals, a cluster above all clusters, future periods);
   - whether the drilldown lists the right records;
   - that the warnings are explained;
   - that the assumptions are reasonable.
3. **Severity:**
   - high: wrong numbers or wrong records;
   - medium: a rule broken that could change numbers under some filter;
   - low: style.
4. **Each issue** names the query, the rules section and the fix.
5. **Reply:** the JSON object of §8.8 and nothing else.

### 9.4 `prompts/messages.yaml`

Short templates with placeholders:
- `planner_request`, `planner_retry`;
- `author_request`, `author_final`, `retry`, `reformat`;
- `verifier_request`, `reformat_json`;
- `no_rules`.

### 9.5 Model settings (`config/settings.yaml: llm`)

Every agent uses the one model in `.env` (`SVB_LLM_MODEL`).

| Agent | Temperature | JSON mode | Notes |
|---|---|---|---|
| planner | 0 | yes | |
| sql_author | 0 | no | reasoning effort `high` where the model supports it, as in Ask Data |
| verifier | 0 | yes | reasoning effort `high` |

`llm.py` is a small version of Ask Data's:
- `ChatOpenAI` with `base_url`, model and key from `.env`;
- timeout 120 s and 2 retries;
- a parameter the model rejects (temperature, reasoning effort, JSON mode) is dropped and the call is retried,
  remembered per model;
- usage per agent is recorded into `meta.json`.

---

## 10. Rules (the business logic)

### 10.1 Files

```
rules/
  index.yaml
  general-rules.md          (shared rules; holds the ATNM vs SC split rules)
  areas/
    flaf.md                 (copied from smartops/docs/viewbuild-glossary/flaf.md)
```

`flaf.md` is copied with three changes. The glossary folder stays the master copy, because it also feeds TWise's
Create views with AI, whose gate allows `#temp` tables.

1. **§8.1 "What the platform runs"** is replaced by this tool's statement rules (§8.4). The master allows
   `SELECT ... INTO #temp` and `DROP TABLE IF EXISTS #temp`, which this validator refuses.
2. **§18 "Reply format"** is removed: the reply layout belongs to `prompts/sql_author.md`.
3. **The pointer in §1** ("reply in the layout of §18") becomes "reply in the layout of the prompt".

`rules/index.yaml` lists each replaced section with the text that replaces it (`replace_sections`). The copy is
made by a small script, `python -m sqlviewbuilder rules sync`, not by hand. A test (§15) fails when the copy
differs from the master anywhere other than those sections.

`general-rules.md` has the same conflicts:
- §3 allows `SET @mode = LOWER(...)`;
- §13 allows table variables and `#temp`.

It gets the same `replace_sections` treatment when an area first loads it.

**`prompts/sql_author.md` says the same thing plainly:** its statement rules override anything a rules file says
about which statements may be written. The rules files decide the business logic, the prompt decides the SQL
shape.

### 10.2 `rules/index.yaml`

```yaml
database: AlTasnimBI
areas:
  flaf:
    title: FLAF (flowline document) charts
    keywords: [flaf, flafs, flowline approval, flaf issue, flaf pending]
    files: [areas/flaf.md]              # FLAF's file is self-contained
    tables: [well.well_master, ref.cluster, core.plant_description, well.well_type,
             dsq.drilling_sequence, dbo.activity_taskplan_job_progress, core.engineering_task_plan]
    table_functions: [dbo.fn_GetPeriods]
    sc: false                           # FLAF is a client document: no crews, so no ATNM vs SC split
    as_of: true
    parameters:
      common:  {start_date: DATE, end_date: DATE, cluster: NVARCHAR(500), plant: NVARCHAR(500)}
      trend:   {mode: VARCHAR(10)}
      sc:      {selected_period: NVARCHAR(50)}
    values: [lead_days, flowline_lead_days, critical_window_days, action_days, lookahead_months]
    text_ids: [well_id]
    date_columns: [ex_rig_on_date, flaf_issue_date, earl_start_date, earl_end_date, target_start_date,
                   actual_start, actual_end]
    filter_block: |
      (the cluster and plant filter text, exactly as in flaf.md section 8)
```

**A new subject** means adding a rules file and an `index.yaml` entry. No code changes.

---

## 11. Cache (table structure and values)

### 11.1 Why its own cache

Ask Data's cache (`agent_runtime/.cache/askdata/<hash>/`) covers only Ask Data's ticked tables. On 2026-12-08 it
holds 63 tables, but **not** `dsq.drilling_sequence`, `dbo.activity_taskplan_job_progress` or
`core.engineering_task_plan`, which FLAF needs. This tool builds its own cache, for exactly the tables the rules
use, in the **same file format** as Ask Data, so the files read the same way.

### 11.2 Files: `cache/<db>-<sha256[:16]>/`

| File | Format | Contents |
|---|---|---|
| `schema.txt` | text, Ask Data's layout | `TABLE schema.table`, then `  - col type(len) NOT NULL PK` lines, then `  FK: col -> schema.table.col` |
| `profiles.json` | JSON, Ask Data's layout | `{"built_at", "sample_rows", "tables": {"schema.table": {"column": {kind, rows, empty, sampled, table_rows, distinct, min, max, values: [[value, count], ...]}}}}` |
| `value_hints.txt` | text, Ask Data's layout | the distinct values of the small lookup tables (for example `ref.cluster` and `core.plant_description`) |
| `functions.txt` | text (new) | each allowed table function, with its parameters and returned columns, read from `sys.parameters` and `sys.columns` (`fn_GetPeriods(@start DATE, @end DATE, @mode ...) -> seq, period_start, period_end, period_label`) |
| `schema.fingerprint` | SHA-256 hex | a hash of the tables' columns, types, keys and the function signatures. Row counts are left out, so it changes only when the structure does. |
| `meta.json` | JSON | the build time, the table list, and the version of the builder |

The folder key covers:
- the server, port and database;
- the sorted table list;
- the sorted hidden columns;
- the secret markers;
- the builder version.

### 11.3 Builder (`cache/builder.py`)

- **Read-only connection.** It uses only catalog queries (`INFORMATION_SCHEMA`, `sys.*`) and profile queries that
  the code itself writes. Those also pass the validator's shape check.
- **Secret and hidden columns** are left out **at build time**. They never reach the files.
- **Profiles:**
  - one aggregate query per table: row count, blanks, distinct count, min and max;
  - for text columns, up to `cache.max_values` common values.
  - Tables over `cache.sample_rows` rows are profiled on `TOP (sample_rows)`, as Ask Data does.
- **Writes are atomic:** write a `.tmp` file, then `os.replace`.
- **CLI:**
  - `python -m sqlviewbuilder cache build [--area flaf]`
  - `python -m sqlviewbuilder cache show <table>`

### 11.4 Slice for the prompts (`cache/context.py`)

- **What goes in:** only the area's tables. For each table:
  - its column lines;
  - the `[values: ...]` of the text columns, cut to `cache.prompt_values` values and `cache.prompt_value_chars`
    characters each;
  - `[low ... high]` of the date and number columns.
- **Size:** it must stay under `cache.prompt_budget_chars`. Values are trimmed first, never columns.
- **Why:** the whole `profiles.json` (about 400 KB for 63 tables today) is too big and would mostly be noise for
  the agents.

---

## 12. Safety: the layers

No single layer is trusted alone.

1. **Database login.** The owner's DBA gives this tool a login that can only read: `SELECT` on the area tables and
   on `dbo.fn_GetPeriods`, nothing else. This is the real guarantee; the layers below are the second line.
2. **Connection:**
   - `ApplicationIntent=ReadOnly`, pyodbc `readonly=True`, `autocommit=False`;
   - rollback and close always;
   - a timeout and a row cap.
3. **Validator** (§8.4): two independent checks, a token-level statement allowlist and a sqlglot tree walk. Both
   must accept, and failure to parse means refuse.
4. **Same check at execution:** the executor validates the exact text it sends, after the parameter overrides.
5. **Allowlists from files:**
   - the tables come from the area;
   - the functions from `allowlist.yaml`;
   - hidden columns and secret markers from `allowlist.yaml`.
6. **No secrets leave the machine:**
   - the LLM sees the rules, the cache slice (no secret or hidden columns) and results from allowed tables only;
   - `.env` is never printed;
   - error texts are cleaned of server and user names;
   - `trace.jsonl` holds summaries, not prompts.

---

## 13. Configuration

### 13.1 `.env` (gitignored; `.env.example` lists the names)

```
SVB_DB_SERVER=            SVB_DB_PORT=1433        SVB_DB_NAME=AlTasnimBI
SVB_DB_USER=              SVB_DB_PASSWORD=        SVB_DB_ENCRYPT=yes
SVB_LLM_BASE_URL=         SVB_LLM_API_KEY=        SVB_LLM_MODEL=          SVB_LLM_PROVIDER=openai
```

### 13.2 `config/settings.yaml` (no secrets)

```yaml
llm:      {timeout_seconds: 120, retries: 2, tiers: {main: env}}
budget:   {max_author_calls: 4, planner_retries: 1, verifier_reformat: 1}
limits:   {max_sql_chars: 100000, max_statements: 40, run_timeout_seconds: 120, run_max_rows: 50000,
           slow_seconds: 60, amount_tolerance: 0.001}
review:   {chart_rows: 40, drilldown_rows: 30}
cache:    {max_age_hours: 24, max_values: 30, sample_rows: 200000, prompt_values: 15,
           prompt_value_chars: 60, prompt_budget_chars: 40000}
periods:  {modes: [weekly, monthly, quarterly, yearly, total], partial_modes: [weekly]}
columns:  {category: Category, value: Value, parameter: Parameter, period: Period, company_type: Company Type}
```

### 13.3 Test filter sets (`config/settings.yaml: test_runs`)

| Name | Overrides | For |
|---|---|---|
| `default` | none (the SQL's own defaults: year to date, monthly) | all |
| `total` | `@mode = 'total'` | trend |
| `last_year` | `@start_date` = 1 Jan last year, `@end_date` = 31 Dec last year | all |
| `one_cluster` | `@cluster` = the cluster the most records use (ranked when the cache is built, from the area's `cluster_key` and `cluster_used_in`), else the most frequent cached `cluster_name` | all |

### 13.4 `config/allowlist.yaml`

```yaml
database: AlTasnimBI
declare_types: [DATE, DATETIME, INT, BIGINT, BIT, DECIMAL, NUMERIC, FLOAT, VARCHAR, NVARCHAR]
# sqlglot Func class names, generated from tests/fixtures/sql_good in build step 2, then reviewed.
# Seen in the FLAF templates on 2026-12-08: And, Or, Case, If, Cast, TryCast, Nullif, Coalesce, DateAdd,
# DateDiff, TimeStrToTime, Lower, Trim, Count, Max, Sum, RowNumber, Exists.
functions: [...]
anonymous_functions: [STRING_SPLIT]          # functions sqlglot does not know by class
table_functions: [STRING_SPLIT, dbo.fn_GetPeriods]
system_variables: []
secret_markers: [password, secret, token, pwd, apikey, api_key, credential, private_key]
hidden_columns: []
table_hints: []                  # none: NOLOCK reads uncommitted rows (only 3 of 176 business queries use it)
```

---

## 14. File structure

```
sql-viewbuilder/
├── README.md                     how to set up, build the cache, run, test, benchmark
├── pyproject.toml                package, pinned dependencies, pytest settings, console script
├── .gitignore                    .env, cache/, out/, *.local.*, __pycache__/
├── .env.example                  the variable names, no values
├── config/
│   ├── settings.yaml             limits, budgets, model settings, test filter sets, column names
│   └── allowlist.yaml            database, statement types, functions, secret markers, hidden columns
├── rules/
│   ├── index.yaml                one entry per subject: files, tables, parameters, values, outputs
│   ├── general-rules.md
│   └── areas/flaf.md
├── prompts/
│   ├── planner.md
│   ├── sql_author.md
│   ├── verifier.md
│   └── messages.yaml
├── src/sqlviewbuilder/
│   ├── __init__.py
│   ├── __main__.py               CLI: build | cache build | cache show | validate <file> | rules sync | bench
│   ├── config.py                 loads settings.yaml, allowlist.yaml and .env into pydantic models
│   ├── state.py                  BuildState
│   ├── graph.py                  StateGraph wiring and the routers of 8.10
│   ├── runner.py                 build(request, options) -> RunResult: context, graph, output
│   ├── llm.py                    chat(agent, system, user, json_mode) on the OpenAI-compatible endpoint
│   ├── prompts.py                loads the prompt files, fills placeholders, checks them at start-up
│   ├── rules.py                  reads index.yaml, picks the area, joins the rules files
│   ├── spec.py                   the spec model and its checks (8.2)
│   ├── trace.py                  trace.jsonl writer
│   ├── db/
│   │   └── connection.py         read-only pyodbc connection, timeout, rollback
│   ├── cache/
│   │   ├── store.py              folder key, fingerprint, age, atomic writes
│   │   ├── builder.py            catalog and profile reads -> the cache files
│   │   └── context.py            the slice of the cache for one area (11.4)
│   ├── safety/
│   │   ├── tokens.py             tokenizer and statement splitter
│   │   ├── gate.py               statement-shape allowlist and refused words (8.4, check 1)
│   │   ├── ast_check.py          sqlglot tree walk: tables, functions, columns, write nodes (8.4, check 2)
│   │   └── params.py             can_bind, default_of, is_fixed_date, override, kind_of
│   ├── checks/
│   │   ├── model.py              Check (id, query, status, detail) and helpers
│   │   ├── static.py             S01-S14
│   │   └── rows.py               R01-R15
│   ├── nodes/
│   │   ├── load_context.py
│   │   ├── planner.py
│   │   ├── sql_author.py
│   │   ├── validator.py
│   │   ├── sqlcheck.py
│   │   ├── executor.py
│   │   ├── rowcheck.py
│   │   ├── verifier.py
│   │   └── finalize.py
│   └── output/
│       ├── parse.py              the author's markers, the planner's and verifier's JSON
│       └── writer.py             out/<run-id>/ files and report.md
├── bench/
│   ├── README.md                 how a case is written and where its truth comes from
│   └── flaf/                     one YAML per case: request, filters, expected numbers
├── tests/
│   ├── conftest.py               fake LLM (scripted replies), fake DB (scripted results), temp dirs
│   ├── fixtures/
│   │   ├── sql_good/             the assembled FLAF template queries
│   │   ├── sql_attack/           60+ scripts the validator must refuse
│   │   ├── cache/                a small cache folder for the slice and context tests
│   │   └── replies/              recorded planner, author and verifier replies
│   ├── test_tokens.py  test_gate.py  test_ast_check.py  test_params.py
│   ├── test_static_checks.py  test_row_checks.py
│   ├── test_rules.py  test_spec.py  test_prompts.py  test_parse.py
│   ├── test_cache_store.py  test_cache_context.py
│   ├── test_graph_routing.py     every arrow of 8.10, on the fake LLM and DB
│   ├── test_runner_fake.py       one full run end to end, on the fakes
│   └── live/                     marked "live", skipped unless .env is set: cache build, one FLAF run
├── docs/
│   ├── specs/2026-12-08-sql-viewbuilder-design.md   this document
│   └── reference/                the 17 assembled FLAF queries and the script that builds them
├── cache/                        built, gitignored
└── out/                          runs, gitignored
```

---

## 15. Testing

- **Unit tests first,** for every pure module: tokens, gate, AST check, params, static checks, row checks, spec,
  parse, rules, prompts, cache store, cache slice.
- **Validator corpus:**
  - `sql_good/` starts from the 17 assembled FLAF queries in `docs/reference/flaf-assembled/`, copied there on
    2026-12-08 from a temporary folder. Each passed TWise's gate and checks then (`_report.txt`). The script that
    assembles them from `flaf.md` is `docs/reference/check_flaf_md.py`.
  - every file in `sql_good/` passes;
  - every file in `sql_attack/` fails, with the expected reason.
  - A new attack idea is a new fixture file.
- **Graph tests** run on a fake LLM that replays scripted replies and a fake DB that returns scripted results.
  Each routing arrow, the budget, the repeat stop and the best-attempt choice has a test.
- **Rules copy test:** `rules/areas/flaf.md` equals the glossary copy, apart from the removed "Reply format"
  section.
- **Prompt test:** the placeholders in every prompt file match the ones the code fills.
- **Live tests** (`pytest -m live`) are skipped unless `.env` is set: cache build, then one real FLAF request.
- All tests run with `python -m pytest -q`.

---

## 16. Benchmark

- **Cases:** `bench/flaf/<case>.yaml` holds the request, the filter overrides, and the expected chart values
  (per period and series, or per category).
- **Command:** `python -m sqlviewbuilder bench flaf` runs every case and reports:
  - verified or not;
  - the numbers that match and those that differ;
  - the time taken and the tokens used.
- **Truth.** The expected numbers must come from a source the owner approves: the published chart results where
  they follow the rules, or hand counts. Some published FLAF charts disagree with the rules (the conflicts in
  `viewbuild-glossary/review-notes.md`). Those cases wait for the owner's ruling.

---

## 17. Build order (each step test-first)

1. Project skeleton: `pyproject.toml`, `.gitignore`, `.env.example`, `config.py`, the CLI stub.
2. `safety/`: tokens, gate, AST check, params, with the good and attack fixtures.
3. `rules.py` (with `rules sync` and its copy test), `spec.py`, `prompts.py`, with the prompt files.
4. `cache/`: store, context slice (on fixtures), builder (live test).
5. `checks/`: static, then rows, on fixtures.
6. `llm.py` and `output/parse.py`, on the fake LLM.
7. `nodes/` and `graph.py`, with every routing test, on the fakes.
8. `db/connection.py` and the executor (live test).
9. `output/writer.py`, `runner.py` and the `build` command.
10. Prompt texts, reviewed against this document.
11. Benchmark runner and the first FLAF cases.
12. First live runs on FLAF requests. Tune the prompts and the rules, not the code.

---

## 18. Open questions for the owner

1. **LLM:** which provider and model (OpenAI, Azure OpenAI or another OpenAI-compatible endpoint)?
   - It needs a context window of at least 128k tokens. `flaf.md` alone is about 73 KB, roughly 20k tokens, so one
     author or verifier call is about 30-40k tokens before retries.
   - The build also needs to know whether the model supports JSON mode, and whether it writes `<think>` blocks.
2. **Database login:** can the DBA create a read-only login for this tool (`SELECT` on the FLAF tables and
   `fn_GetPeriods` only)? Until then, which existing read-only login may it use?
3. **ATNM vs SC in the first version.** No area has it yet: FLAF has none, and no rules file with crew tables is
   loaded. Either:
   - build only the plumbing now (the third marker, `@selected_period`, the leading-column check S13), and design
     the split checks R11 and R12 with the first crew-based area and a real example; or
   - build and test all of it now on made-up data.
4. **Benchmark truth.** The sibling TWise benchmark design runs a reference query next to the generated one. Here
   that would mean running the business's own SQL, which this validator refuses (30 of 176 queries use `#temp`).
   Either:
   - cases use fixed past date ranges with stored expected numbers, taken once from reference queries the owner
     runs or approves, and re-baselined by hand when old data is reloaded. This tool then runs nothing but its own
     strict SQL. Or:
   - a second, separately reviewed run path for owner-approved reference SQL, read-only, allowing `#temp`.
   - Either way, the FLAF conflicts in `review-notes.md` need the owner's rulings first.

## 19. Calls I made (please check)

- A command line only for the first version; no API or UI.
- One budget of 4 author calls for every kind of failure, instead of Ask Data's two counters.
- The verifier runs only when no code check failed.
- No `#temp` tables, `SET @var`, `IF`/`BEGIN` or table variables in generated SQL, although 30 of the 176 saved
  business queries use `#temp` tables. CTEs are enough for FLAF. `#temp` can be allowed later as a reviewed
  change to the validator.
- A parameter default that is a fixed date is a FAIL here (a WARN in TWise).
- The cache fingerprint leaves out row counts, so data changes don't force a rebuild; the 24-hour age limit
  refreshes the values.
- `flaf.md` is copied into `rules/areas/` by `rules sync`, with §8.1, §18 and the §1 pointer replaced (§10.1). The
  glossary folder stays the master copy. The author prompt's statement rules beat the rules files on SQL shape.
- A subject with no rules file stops the run.
- Known values (S11): new measure and category names are allowed only as result labels. Every literal used in a
  condition must come from the rules, the request or the data.
- No table hints, `NOLOCK` included: it reads uncommitted rows, and only 3 of 176 business queries use it.
- The 17 assembled FLAF queries are kept in `docs/reference/flaf-assembled/`, so the good fixtures don't depend on
  a temporary folder.
