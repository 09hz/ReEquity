# ReEquity

ReEquity is a local-first equity and macro research platform built in Python and
Dash. It runs on one machine, from one command, against local caches and public
official-source APIs. It is a tool for analysis: screening market history,
pulling evidence from official economic and filing sources, building structured
research briefs, scripting and backtesting strategy ideas in simulation, and
persisting the results as searchable experiments.

**ReEquity is not a brokerage and not an execution system.** It cannot place
orders. Broker connectivity exists only as a market-data source. Two mechanisms
in the code enforce this: `Live/services/safety/ai_policy.py`, whose
`can_place_order()` returns a denial on every path, and a regex in
`Live/services/ai/strategy_language_reference.py` that rejects `place_order`,
`submit_order`, `market_order`, `limit_order` and `bracket_order` in generated
strategy code. Strategy, paper-trading and Auto Lab results are simulations.

This project is not financial advice.

## Requirements

- Python 3.13. The dependency pins in `Live/docs/requirements.txt` were captured
  from a working Python 3.13 environment; no other version is tested.
- No database server. SQLite is the default and needs no setup.
- Interactive Brokers TWS or IB Gateway only if you want IBKR market data. A CSV
  cache provider works without it.

## Install

```bash
git clone https://github.com/09hz/ReEquity.git
cd ReEquity
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r Live/docs/requirements.txt
python -m pip install -r requirements-dev.txt   # only needed to run the tests
```

There is deliberately no `[project]` table in `pyproject.toml`: the repository is
not installed as a package, and dependencies live in the two requirements files
above.

`pyarrow` and `fastparquet` are required, not optional — the replay cache depends
on them, and both are installed by `Live/docs/requirements.txt`.

### Symbol files

The symbol dropdowns are populated from two local files under `Live/data/`:

- `nasdaq_tickers_simple.txt` — one symbol per line, no header
- `nasdaq_symbol_names_filled.csv` — header `symbol,name`, then one row per symbol

`Live/data/` is gitignored, so a clean clone does not contain them. They are read
by `Live/core/RealTime.py` and `Live/services/market_data/csv_provider.py`. Build
them from the [Nasdaq Trader symbol directory](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)
and the [Nasdaq Screener](https://www.nasdaq.com/market-activity/stocks/screener).

## Run

```bash
python Live/app.py
```

Then open `http://127.0.0.1:8050/`.

**Read the startup output.** Every subsystem registers inside a guard and the Dash
app sets `suppress_callback_exceptions=True`, so a partially broken app still
boots and still looks healthy. `Live/app.py` prints a subsystem health report
(`services/platform_health`) immediately before starting the server, and the same
report is shown in the Settings tab under "Subsystem Health". A line saying a
subsystem was skipped is a failure, not a notice.

## Surfaces

`Live/app.py` declares seven top-level tabs:

| Tab | What it does |
| --- | --- |
| Dashboard | Symbol/timeframe charting with quote metrics and session statistics. |
| Watch | Live and replay charting, single-day and range loading, playback controls, plus sub-tabs for **Strategy Lab** (script editor, backtest, AI advisor, help), **Paper Trading** and **Trade Analytics**. |
| Newsroom | Research search across official sources, source routing and relevance checks, evidence hydration and quality gates, structured research briefs exportable as JSON or Markdown. |
| AI Auto Lab | Symbol discovery, multi-symbol universe runs, strategy mutation and ranking, walk-forward settings, capital assumptions, run limits, run reports, a Theme run mode and a manual Paper Review step. |
| Experiments | One read-only surface for research output. **Runs**: a master list over the persisted research schema (experiment, strategy, backtest, walk-forward and universe runs, Auto Lab Theme runs included) filterable by kind, symbol, strategy, status and date, with a detail pane showing the selected run's artifacts and their Markdown/JSON/CSV previews. **All artifacts**: the catalog of every indexed file with type/extension/run/search filters and the catalog rescan. Results only; runs are launched from AI Auto Lab. |
| Settings | Read-only configuration and safety diagnostics: subsystem health, market-data provider, LLM/AI settings and the AI safety locks. Values are changed in the environment and read at startup. |

## Research sources

The Newsroom offers **ten selectable sources**. The checklist is defined in
`Live/ui/newsroom_ui.py:51-62`; each id is routed and turned into links by
`Live/services/research/search_links.py`, and names/aliases live in
`Live/services/research/source_relevance.py:28-46`. Six are selected by default:
`fred`, `sec`, `bls`, `bea`, `fed`, `news`.

| Source | id | Provides | API key |
| --- | --- | --- | --- |
| FRED (St. Louis Fed) | `fred` | Macro time series — CPI, core CPI, PCE, fed funds, unemployment, payrolls, real GDP — as direct series cards plus a series search. Live series values are fetched by `fred_newsroom_adapter.py` / `fred_connector.py`. | `FRED_API_KEY` required for live values; without it only curated official series links are returned. |
| SEC EDGAR | `sec` | Company filing search, and live XBRL company facts fetched via `sec_newsroom_adapter.py` / `sec_companyfacts_parser.py`. | No key, but a **contact email is required**: SEC answers HTTP 403 without one. Set it in Settings > Setup (it is saved as `REEQUITY_USER_AGENT`); SEC then receives `ReEquity <your address>`. With none set, SEC lookups stop with that instruction instead of being sent. |
| BLS | `bls` | CPI, core CPI, PPI, unemployment and nonfarm payroll series fetched live from the BLS v2 timeseries API by `bls_newsroom_adapter.py`, plus CPI/CPS topic pages and site search. | Optional `BLS_API_KEY` (the public API works without one). |
| BEA | `bea` | GDP, PCE price index, personal consumption and corporate profits — topic pages and site search; NIPA tables are fetched by `series/bea_series.py`. | `BEA_API_KEY` needed for live API retrieval; link building works without it. |
| Federal Reserve | `fed` | Board search, plus specific FOMC calendar, H.15 rates and G.17 industrial production pages. | None. |
| U.S. Treasury Fiscal Data | `treasury` | Debt to the Penny and Monthly Treasury Statement datasets; average interest rate and debt API endpoints. | None. |
| IMF | `imf` | Search over IMF global macro and financial stability publications. | None. |
| World Bank | `worldbank` | Search over World Bank indicators and country/macro data. | None. |
| World Economic Forum | `wef` | Search over WEF thematic and policy reports. Treated as context, not primary data. | None. |
| General Economic News | `news` | Nothing on its own. It is the publisher bucket for a feed you add in `REEQUITY_NEWS_FEEDS` whose publisher is not in the catalog, and it is marked `aggregator` because such an item is unattributed. It has no search link and is neither routed nor preselected — the Google News route was removed in bd ReEquity-liz.4. | None. |

News itself arrives through the publishers' own feeds, declared as `FeedSpec`
rows on their descriptors and fetched by `news_feeds.py`: Federal Reserve press
releases (`fed`), SEC press releases (`sec`) and BLS Latest Numbers (`bls`). An
item therefore carries the authority of the publisher that issued it rather
than `aggregator`. Candidate publisher feeds measured but not yet registered are
recorded in [docs/news-feed-verification.md](docs/news-feed-verification.md).

Two further details worth knowing:

- Three of the ten retrieve **structured data**, not just links: FRED, BLS and
  SEC company facts. The other seven produce resolved official URLs and search
  entry points that the researcher opens and selects into a brief.
- A separate trusted-source registry,
  `Live/services/research/source_registry.py`, holds **nine** entries with
  category, description, intended AI use and a `requires_key` flag. It is the
  registry rendered as source cards in the Newsroom. It does not include the
  general-news entry, and its keys (`federal_reserve`, `sec_edgar`,
  `world_bank`) are normalised to the UI ids above. There is therefore one
  registry of 9 and one selectable list of 10; they are not two different source
  sets.

Feed failures are kept out of the evidence stream deliberately: `news_feeds.py`
returns items and errors on separate channels, so an outage cannot enter a brief
as the freshest "news".

The three feeds are declared on their publishers' descriptors in
`Live/services/research/sources/catalog.py`. To change them or add your own, set
`REEQUITY_NEWS_FEEDS` in `.env` to a JSON list, **on one line**:

```text
REEQUITY_NEWS_FEEDS=[{"key":"bls_latest","poll_minutes":60},{"key":"sec_press","enabled":false},{"key":"my_blog","source":"My Blog","url":"https://example.com/rss","publisher":"news"}]
```

- A built-in `key` (`federal_reserve_press`, `sec_press`, `bls_latest`) changes
  only the fields you name. Any other `key` adds a feed, which needs `source`
  (display name), `url` and `publisher`.
- `publisher` is a source id from the table above, or `openalex`. It sets how
  authoritative the feed is; use `news` for anything else.
- `poll_minutes` is the minimum time between fetches. Unset or `0` fetches on
  every refresh. Until a feed is due, its last result (items or failure) is
  shown again.
- `enabled: false` means the feed is not requested at all. `category` overrides
  the publisher's category.

A mistake in the list raises an error naming the problem; the app does not fall
back to the built-in feeds.

Adding a feed that republishes someone else's stories does not inflate your
evidence. Items are matched on canonical URL (tracking parameters, fragments,
trailing slashes, host case and redirect wrappers are ignored) and then on
headline similarity, and duplicates are **collapsed, not dropped**: the
surviving item lists every publisher that carried it in `carried_by`, so "one
story, carried by four publishers" stays readable as exactly that. Evidence
coverage reports item count and story count as separate numbers.

## Research and backtest

One capability, several surfaces.

- **Replay.** Single-session and multi-day replay with play, pause, step, rewind,
  seek and speed control. Background range jobs report progress
  (`Live/services/replay/range_job_manager.py`), with range safety and
  timeframe routing policies alongside. `Live/services/replay_service.py`
  refuses to save or replay incomplete sessions and tolerates short
  weekend/holiday gaps while rejecting large truncation
  (`Live/core/ReplayModule.py` is the engine).
- **Strategy scripting.** A restricted, Pine-inspired language implemented by
  `Live/core/StrategyEngine.py`. Supported value functions are `sma`, `ema`,
  `rsi`, `highest`, `lowest` and `atr`; supported condition functions are
  `crossover` and `crossunder` (`StrategyEngine.py:181-184`). The moving
  averages, RSI and high/low windows come from `Live/core/IndicatorEngine.py`.
  Reference: `Live/docs/STRATEGY_LANGUAGE.md`.

  ```text
  fast = ta.ema(close, 9)
  slow = ta.ema(close, 21)

  plot fast
  plot slow

  buy when ta.crossover(fast, slow)
  sell when ta.crossunder(fast, slow)
  ```

- **Backtesting.** `Live/core/BackTestEngine.py` produces PnL, return, win rate,
  drawdown, trade count, fee and slippage analytics, with overlays and trade
  markers on the Watch charts.
- **Paper simulation.** `Live/core/PaperBroker.py` and `Live/core/RiskGuard.py`
  drive a local simulated book. No broker order path exists.
- **Auto Lab.** `Live/services/ai/auto_lab_orchestrator/` runs symbol discovery,
  universe evaluation across symbols, mutation and scorecard ranking, and
  walk-forward validation that separates training, unseen test, rolling windows,
  fee/slippage stress and a final holdout. Promoted candidates require an
  explicit manual Paper Review before they become a visual simulation.
- **Theme run.** An Auto Lab run mode
  (`Live/services/ai/auto_lab_orchestrator/theme_runner.py`) that turns a theme
  and a symbol list into candidates from five strategy families, backtests each
  on Auto Lab's StrategyEngine/BackTestEngine path over cached bars, gates them
  on drawdown relative to each symbol's buy-and-hold (0.75x), persists the run
  to the Experiments tab and writes a memory-feedback note. It never downloads:
  a symbol without cached bars blocks the run (`NO_REAL_BARS`), and a candidate
  the engine could not run is `NOT_BACKTESTABLE` or `UNTESTED`, never scored
  and never a survivor. It replaced the separate Research Loop (bd
  ReEquity-3d0.7).

## Market data

`Live/services/market_data/provider_factory.py` supports two providers, selected
with `MARKET_DATA_PROVIDER`:

- `ibkr` — live snapshots and historical bars through `ib_async`
  (`Live/core/RealTime.py`). Market data only; this adapter has no order methods.
- `csv` — local cached bars, rooted at `CSV_MARKET_DATA_ROOT` (default
  `cache/replay`).

A `tradier` name is recognised and deliberately raises; it is not available.

`yfinance` (pinned in `Live/docs/requirements.txt`) is **not** a
`MARKET_DATA_PROVIDER` and the quote/chart tabs never use it. It is the last
fallback for the Auto Lab backtest runners in
`Live/services/ai/auto_lab_orchestrator/` (`bootstrap_bars_and_run.py`,
`universe_runner.py`, `walk_forward_runner.py`), which load bars for each
symbol in this order (`runner_bars.load_runner_bars` ->
`bars_bootstrapper.bootstrap_bars_csv`):

1. local CSV bars, when they cover the requested window;
2. IBKR historical bars;
3. `yfinance`, when IBKR does not have them.

The runners are subprocesses, so they cannot share the app's IBKR connection.
Each opens its own historical-bars-only connection to `IBKR_HOST:IBKR_PORT`
with a client id distinct from the app's, only when a symbol is missing
locally, with a 5-second connect timeout, and disconnects when the run ends.
An unreachable TWS/IB Gateway, an error, no bars, or bars that do not cover the
window all count as "IBKR does not have it": `yfinance` takes over, and the
reason IBKR was skipped is recorded in the bars' warnings. Fetched bars are
cached under `Live/data/market_bars/`, and the bootstrap result's `source`
says which source supplied them (`provider:ibkr` or `yfinance`). With
`MARKET_DATA_PROVIDER=csv` the runners never contact IBKR.

The Auto Lab tab follows this order with no toggle. From the command line,
`--local-only` uses local bars only (no IBKR, no `yfinance`), and
`--yfinance-first` goes straight to `yfinance`, skipping the local cache and
IBKR. `yfinance` is an unofficial scraper, so treat bars it produces as
convenience data, not a reference source.

IBKR connection parameters are read from `IBKR_HOST`, `IBKR_PORT` and
`IBKR_CLIENT_ID`. The defaults are `127.0.0.1:4001` (IB Gateway paper), which
is what a stock install connects to when none of the three is set. Common
alternatives are `4002` (Gateway live), `7497` (TWS paper) and `7496` (TWS
live). `IBKR_CLIENT_ID` is optional — when unset, a random client id is chosen
per session so the app does not collide with another API client. A malformed
`IBKR_PORT` or `IBKR_CLIENT_ID` fails loudly rather than falling back to the
default, so a typo cannot silently connect you to a different gateway; the
Settings tab shows the effective values and surfaces such an error inline.

Enable socket API clients in TWS/IB Gateway and confirm your account's
market-data permissions.

IBKR references: [market-data subscriptions](https://www.interactivebrokers.com/campus/ibkr-api-page/market-data-subscriptions/),
[market-data pricing](https://www.interactivebrokers.com/en/pricing/market-data-pricing.php).

## Persistence

- **SQLite is the database and requires no server.** Default path
  `Live/data/catalog/data_catalog.sqlite` (`Live/services/database/config.py:51-53`),
  overridable with `ALGOTRADER_SQLITE_DB_PATH`.
- **SQLite is the only database backend.** PostgreSQL support was removed by
  owner decision 2026-12-26 (bd ReEquity-vn8).
- Schema migrations live in `Live/services/database/` and
  `Live/services/quant_schema/`. Catalog artifacts can be ingested into the
  research database from the command line:
  `python -m services.data_catalog.ingest_to_database --repo-root <repo-root>`
  (run from `Live/`).
- The research schema (`Live/services/quant_schema/`) owns seven tables, listed
  once in `migrations.py` as `QUANT_TABLES`: `symbols`, `experiment_runs`,
  `strategy_runs`, `backtest_runs`, `walk_forward_runs`, `universe_runs` and
  `data_quality_events`. (`feature_snapshots`, `risk_snapshots` and
  `model_candidates` were dropped — they had no writers.)
- The artifact catalog (`Live/services/artifacts/`,
  `Live/services/data_catalog/`) registers generated JSON, CSV, Markdown and
  report files and exposes them through the Experiments tab. A catalog scan
  attaches a file to the run that declares it (its own JSON payload, a
  same-stem JSON sidecar, or a run directory named by a declared run id).

The `ALGOTRADER_` environment prefix is a leftover from an earlier name. It is
what the code reads today; it is not the product name.

## Configuration

Read at startup; restart the app after changing anything.

| Variable | Effect |
| --- | --- |
| `MARKET_DATA_PROVIDER` | `ibkr` (default) or `csv`. |
| `CSV_MARKET_DATA_ROOT` | CSV bar cache root, default `cache/replay`. |
| `FRED_API_KEY` | Enables live FRED series values. |
| `BLS_API_KEY` | Optional BLS API registration key. |
| `BEA_API_KEY` | Enables live BEA API retrieval. |
| `REEQUITY_NEWS_FEEDS` | JSON list that changes or adds news feeds; see [Research sources](#research-sources). |
| `REEQUITY_USER_AGENT` | The contact for outbound research requests, written by Settings > Setup. BLS, FRED and RSS get the URL-only `ReEquity/1.0 (+https://github.com/09hz/ReEquity)` unless this is set; sec.gov always gets the contact form `ReEquity <address>` built from it, and no SEC request is sent when it holds no address. Defined once in `Live/services/research/http_identity.py`. |
| `SEC_USER_AGENT` | Legacy alias for `REEQUITY_USER_AGENT`, still honoured. Prefer the new name. |
| `ALGOTRADER_DB_BACKEND`, `ALGOTRADER_SQLITE_DB_PATH`, `ALGOTRADER_DATABASE_URL`, `ALGOTRADER_DB_*` | Database selection and connection. |
| `AI_FEATURES_ENABLED`, `AI_ADVISORY_ONLY`, `AI_ALLOW_ORDER_PLACEMENT`, `AI_ALLOW_BROKER_ACCESS`, `AI_ALLOW_EXTERNAL_TOOLS`, `AI_REQUIRE_HUMAN_CONFIRMATION` | AI safety locks in `Live/services/safety/ai_policy.py`. Defaults: AI off, advisory-only on, order placement off, broker access off, external tools off, human confirmation required. |
| `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `OPENAI_API_KEY` | Optional LLM provider for advisory features. |

`AI_ALLOW_ORDER_PLACEMENT=true` does not create an order path — there is none.
`can_place_order()` still denies, and the policy validator reports the setting as
a configuration conflict.

Never commit `.env`, `.env.local`, database passwords, broker credentials or API
keys.

## Repository layout

Generated data, caches, exports and local environments are omitted.

```text
ReEquity/
|-- pyproject.toml               # pytest/coverage/pyright config; no [project] table
|-- requirements-dev.txt         # Test dependencies
|-- README.md
|-- AGENTS.md                    # Contributor and agent rules
|-- scripts/                     # Lint ratchet and catalog maintenance scripts
|-- tests/                       # The pytest suite
|-- docs/                        # Design notes and the historical patch log
`-- Live/
    |-- app.py                   # Dash app; declares the seven tabs
    |-- callbacks.py             # Dashboard, Watch, replay, strategy, paper callbacks
    |-- config.py                # App title and symbol/timeframe defaults
    |-- assets/                  # CSS and browser-side assets
    |-- core/
    |   |-- RealTime.py          # IBKR market-data adapter (data only)
    |   |-- ReplayModule.py      # Replay engine
    |   |-- StrategyEngine.py    # Strategy parser and signal engine
    |   |-- StrategyFunctionRegistry.py
    |   |-- BackTestEngine.py    # Backtesting engine
    |   |-- IndicatorEngine.py   # Indicator calculations
    |   |-- PaperBroker.py       # Local simulated broker
    |   `-- RiskGuard.py         # Paper/research risk controls
    |-- renderers/               # Chart and strategy overlay rendering
    |-- models/                  # Shared UI/domain models
    |-- ui/
    |   |-- tabs_ui.py           # Dashboard and Watch layouts
    |   |-- newsroom_ui.py       # Newsroom, including the source checklist
    |   |-- auto_lab_ui.py       # AI Auto Lab
    |   |-- settings_ui.py       # Settings
    |   |-- structured_evidence_preview_ui.py
    |   `-- research_autolab_ui.py
    |-- services/
    |   |-- ai/                  # AI providers, advisor, Auto Lab (incl. Theme runs)
    |   |-- research/            # Sources, routing, evidence, briefs
    |   |-- replay/              # Range jobs, safety policy, timeframe routing
    |   |-- market_data/         # Provider factory, IBKR and CSV providers
    |   |-- market_calendar/     # Trading-session helpers
    |   |-- data_catalog/        # Artifact scanning, catalog, preview, ingestion
    |   |-- database/            # SQLite connection and migrations
    |   |-- quant_schema/        # Typed experiment persistence
    |   |-- experiments/         # Experiments tab: runs, their artifacts, all artifacts
    |   |-- artifacts/           # Artifact registry and writers
    |   |-- platform_health/     # Startup subsystem health report
    |   |-- config/              # Provider and credential configuration
    |   |-- llm/                 # LLM provider abstractions
    |   |-- watch/               # Watch workspace services and guards
    |   `-- safety/              # AI safety policy
    |-- data/                    # Local/generated data (gitignored)
    |-- docs/
    |   |-- requirements.txt     # Application dependencies
    |   |-- STRATEGY_LANGUAGE.md
    |   |-- CHANGELOG_DEV.md
    |   |-- architecture/
    |   |-- patches/             # Historical log, not current design
    |   `-- strategy_examples/
    |-- scripts/                 # Local maintenance and diagnostic scripts
    `-- utils/                   # Shared chart and utility helpers
```

## Development

Run the suite from the repository root:

```bash
.venv/bin/python -m pytest
```

`pyproject.toml` puts `Live/` on `sys.path` because `Live/app.py` imports
`callbacks` and `config` as top-level modules. Markers in use: `smoke`
(boots the Dash app and checks wiring), `characterization` (locks in current
behaviour), `slow`.

`python -m py_compile Live/app.py Live/callbacks.py` only checks that the files
parse. It is not a test.

Two hand-run self-test scripts remain, both developer aids rather than the gate
(`tests/` is the gate): `Live/services/data_catalog/self_test.py` scans a
synthetic tree, and `Live/services/data_catalog/data_library_self_test.py`
builds the Experiments tab against the real catalog read-only. Run them with
`cd Live && ../.venv/bin/python -m services.data_catalog.self_test` (or
`.data_library_self_test`). `tests/test_data_catalog_self_tests_are_safe.py`
guarantees neither writes to the real catalog. Every other module-local
self-test was ported into `tests/` (bd ReEquity-37j.7); write new checks there,
not as scripts.

`AGENTS.md` carries the contribution rules for this repository, including why new
subsystems must expose `build_<name>_layout()` / `register_<name>_callbacks(app)`
and be imported declaratively by `Live/app.py` rather than appended to it.

## Limitations

- Market-data availability depends on IBKR permissions, session state and
  provider limits, or on what is already in the local CSV cache.
- Replay completeness depends on available historical bars and cache quality.
- Dense Plotly charts with many overlays are browser-intensive.
- Symbol discovery finds peers by SEC SIC code (cached under `Live/data/sec_industry/`,
  ranked by SEC's size-ordered ticker list), adds IBKR industry detail when
  connected, and falls back to a small curated catalog. Themes still match the
  curated catalog. SIC peers grow as the cache fills (at most 40 uncached SEC
  lookups per seed per click). Excluded symbols are never repeated, so paging
  ends when candidates run out.
- Auto Lab runtime grows with symbols, date range, candidate count, rolling
  windows and stress configurations.
- Rows stored by the retired Research Loop may be proxy-evaluated; the
  Experiments tab badges each row's `evaluation_source` as REAL or PROXY.
- The platform targets equities.

## Safety and disclaimer

This project is for education and research. It is not financial, investment or
trading advice. Historical and simulated performance does not guarantee future
results.

All strategy, backtest, paper-trading, walk-forward and Auto Lab
output is simulation. The application does not place orders and has no order
path. Do not connect research-generated signals to real-money execution without
an independent audit of broker integration, position sizing, risk controls,
failure recovery, monitoring, security and regulatory requirements.

Interactive Brokers, IBKR, TWS and IB Gateway are trademarks or services of
Interactive Brokers Group and/or its affiliates. This project is not affiliated
with or endorsed by Interactive Brokers.
