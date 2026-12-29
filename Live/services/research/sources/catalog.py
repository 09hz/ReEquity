from __future__ import annotations

from services.research.openalex_adapter import fetch_openalex_works
from services.research.series import (
    fetch_bea_series,
    fetch_bls_series,
    fetch_fred_series,
    fetch_treasury_series,
    fetch_worldbank_series,
    worldbank_series_id,
)
from services.research.source_health import (
    BEA_HEALTH,
    BLS_HEALTH,
    FRED_HEALTH,
    SEC_HEALTH,
)

from .descriptor import (
    ChartableSeries,
    CountrySeries,
    DiagnosticsSpec,
    FeedSpec,
    PlanRule,
    SourceAuthority,
    SourceDescriptor,
)


def _topics(planned: object) -> set[str]:
    from services.research.source_relevance import classify_query

    return set(classify_query(planned.normalized).topics)


def _fred_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q, _series_link

    topics = _topics(planned)
    text = planned.as_search_text() or planned.normalized
    query = _q(text)
    links: list[ResearchLink] = []
    if topics & {"inflation"}:
        links += [
            _series_link("CPIAUCSL", "Consumer Price Index", "CPI is a common inflation reference."),
            _series_link("CPILFESL", "Core CPI", "Core CPI excludes food and energy and is often used for trend inflation."),
            _series_link("PCEPI", "PCE Price Index", "PCE is a major inflation measure watched by policymakers."),
        ]
    if topics & {"rates"}:
        links.append(_series_link("FEDFUNDS", "Effective Federal Funds Rate", "Policy-rate context for rate-sensitive strategies."))
    if topics & {"labor"}:
        links += [
            _series_link("UNRATE", "Unemployment Rate", "Labor-market context."),
            _series_link("PAYEMS", "Nonfarm Payrolls", "Employment trend context."),
        ]
    if topics & {"growth"}:
        links.append(_series_link("GDPC1", "Real Gross Domestic Product", "Growth/recession context."))
    links.append(ResearchLink(
        f"FRED series search: {planned.normalized}",
        "FRED",
        f"https://fred.stlouisfed.org/searchresults/?search_type=series&search={query}",
        "official-search",
        "FRED topic-specific series search. Prefer the direct series cards above when available.",
        "medium",
        metadata={"relevance": relevance, "reason": reason, "selectable": True},
    ))
    return links


def _bls_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q

    topics = _topics(planned)
    query = _q(planned.as_search_text() or planned.normalized)
    if topics & {"inflation"}:
        return [
            ResearchLink("BLS CPI topic page", "BLS", "https://www.bls.gov/cpi/", "official-topic-page", "Official BLS CPI page. Use for inflation/CPI context.", "high", metadata={"selectable": True}),
            ResearchLink(f"BLS CPI/search: {planned.normalized}", "BLS", f"https://www.bls.gov/search/query/results?cx=013738036195919377644%3A6ih0hfrgl50&q={query}", "official-search", "BLS search for CPI/inflation materials.", "medium", True, {"selectable": True}),
        ]
    if topics & {"labor"}:
        return [
            ResearchLink("BLS unemployment topic page", "BLS", "https://www.bls.gov/cps/", "official-topic-page", "BLS labor force and unemployment data.", "high", metadata={"selectable": True}),
            ResearchLink(f"BLS labor search: {planned.normalized}", "BLS", f"https://www.bls.gov/search/query/results?cx=013738036195919377644%3A6ih0hfrgl50&q={query}", "official-search", "BLS search for labor/employment materials.", "medium", True, {"selectable": True}),
        ]
    return [ResearchLink(f"BLS search: {planned.normalized}", "BLS", f"https://www.bls.gov/search/query/results?cx=013738036195919377644%3A6ih0hfrgl50&q={query}", "official-search", reason, "manual-search", True, {"selectable": True})]


def _bea_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q

    topics = _topics(planned)
    short_query = _q(planned.normalized)
    links = [ResearchLink(f"BEA site search: {planned.normalized}", "BEA", f"https://www.bea.gov/search?search_api_fulltext={short_query}", "official-search", "BEA site search. BEA results often require choosing a dataset/table.", "manual-search", True, {"selectable": True})]
    if topics & {"growth"}:
        links.insert(0, ResearchLink("BEA GDP data page", "BEA", "https://www.bea.gov/data/gdp/gross-domestic-product", "official-topic-page", "Official BEA GDP page for growth context.", "high", metadata={"selectable": True}))
    if topics & {"inflation"}:
        links.insert(0, ResearchLink("BEA PCE price index data page", "BEA", "https://www.bea.gov/data/personal-consumption-expenditures-price-index", "official-topic-page", "Official BEA PCE price index page for inflation context.", "medium", metadata={"selectable": True}))
    return links


def _fed_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q

    short_query = _q(planned.normalized)
    return [ResearchLink(f"Federal Reserve search: {planned.normalized}", "Federal Reserve", f"https://www.fedsearch.org/board_public/search?text={short_query}", "official-search", "Federal Reserve Board search result. Good for FOMC, speeches, policy, rates, and inflation materials.", "medium", metadata={"selectable": True})]


def _treasury_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink

    if not _topics(planned) & {"fiscal", "treasury"}:
        return []
    return [
        ResearchLink("Fiscal Data: Debt to the Penny", "Treasury Fiscal Data", "https://fiscaldata.treasury.gov/datasets/debt-to-the-penny/", "official-dataset", "Daily total public debt dataset.", "high", metadata={"selectable": True}),
        ResearchLink("Fiscal Data: Monthly Treasury Statement", "Treasury Fiscal Data", "https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/", "official-dataset", "Monthly receipts, outlays, deficit/surplus dataset.", "high", metadata={"selectable": True}),
    ]


def _sec_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _first_ticker, _q

    short_query = _q(planned.normalized)
    ticker = _first_ticker(planned)
    if ticker:
        return [ResearchLink(f"SEC EDGAR company search: {ticker}", "SEC EDGAR", f"https://www.sec.gov/edgar/search/#/q={_q(ticker)}&category=custom&entityName={_q(ticker)}", "official-search", "SEC EDGAR company filing search.", "high", metadata={"ticker": ticker, "selectable": True})]
    return [ResearchLink(f"SEC EDGAR search: {planned.normalized}", "SEC EDGAR", f"https://www.sec.gov/edgar/search/#/q={short_query}", "official-search", "SEC EDGAR filing search. Best when the query includes a company/ticker/filing topic.", "manual-search", True, {"selectable": True})]


def _imf_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q

    short_query = _q(planned.normalized)
    return [ResearchLink(f"IMF search: {planned.normalized}", "IMF", f"https://www.imf.org/en/Search#q={short_query}&sort=relevancy", "institution-search", "IMF search for global macro reports and financial stability context.", "manual-search", True, {"selectable": True})]


def _worldbank_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q

    short_query = _q(planned.normalized)
    return [ResearchLink(f"World Bank search: {planned.normalized}", "World Bank", f"https://www.worldbank.org/en/search?q={short_query}", "institution-search", "World Bank search for indicators, country data, and macro context.", "manual-search", True, {"selectable": True})]


def _wef_links(planned, relevance: str, reason: str):
    from services.research.search_links import ResearchLink, _q

    short_query = _q(planned.normalized)
    return [ResearchLink(f"World Economic Forum search: {planned.normalized}", "World Economic Forum", f"https://www.weforum.org/search/?query={short_query}", "institution-search", "WEF search for broad economic themes and reports. Treat as context, not primary data.", "manual-search", True, {"selectable": True})]


def _route_fred(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"inflation", "rates", "labor", "growth", "macro"}:
        return "high", "FRED is relevant for economic time series such as CPI, PCE, rates, labor, GDP, and yields.", True
    if topics & {"fiscal"}:
        return "medium", "FRED may have related fiscal or debt series, but Treasury Fiscal Data is usually more direct.", True
    return "medium", "FRED can be useful for broad macro context.", True


def _route_bls(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"inflation", "labor"}:
        return "high", "BLS is relevant for CPI, employment, wages, unemployment, and labor statistics.", True
    if topics & {"macro"}:
        return "medium", "BLS may have related macro/labor series.", True
    return "skip", "BLS is usually not useful unless the query relates to CPI, jobs, wages, or labor.", False


def _route_bea(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"inflation", "growth"}:
        return "high", "BEA is relevant for PCE inflation, GDP, income, spending, and national accounts.", True
    if topics & {"macro"}:
        return "medium", "BEA may be useful for macro context, especially national accounts.", True
    return "skip", "BEA is usually not useful unless the query relates to GDP, PCE, income, or spending.", False


def _route_fed(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"inflation", "rates", "macro"}:
        return "high", "Federal Reserve materials are relevant for inflation, rates, FOMC, and monetary policy.", True
    return "medium", "Federal Reserve search may provide policy context if the query is economic.", True


def _route_treasury(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"fiscal", "treasury"}:
        return "high", "Fiscal Data is relevant for debt, deficit, receipts, outlays, Treasury statements, and federal fiscal datasets.", True
    return "skip", "Fiscal Data is not a general macro search engine; skip unless the query is about debt, deficits, spending, receipts, or Treasury fiscal datasets.", False


def _route_sec(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"company", "filings"}:
        return "high", "SEC EDGAR is relevant because the query appears to include a company, ticker, filing, or earnings context.", True
    return "skip", "SEC EDGAR is not usually relevant for macro-only topics unless a company/ticker/filing is included.", False


def _route_openalex(topics: set[str], name: str) -> tuple[str, str, bool]:
    return "medium", f"{name} supplies peer-reviewed mechanism evidence on request; it never supplies current values.", True


def _route_global(topics: set[str], name: str) -> tuple[str, str, bool]:
    if topics & {"macro", "growth", "inflation", "rates", "labor", "fiscal"}:
        return "medium", f"{name} can provide broader economic context, but it may be less direct than primary U.S. data sources.", True
    return "low", f"{name} may be useful for broad context but is not a primary match for this query.", True


_SOURCES: dict[str, SourceDescriptor] = {
    "fred": SourceDescriptor(
        key="fred", display_name="FRED / Federal Reserve Bank of St. Louis", selector_label="FRED",
        policy_name="FRED", aliases=("federal_reserve_economic_data", "st_louis_fed"),
        diagnostics=DiagnosticsSpec(
            "FRED observations", auto_fetch_allowed=True,
            config_hint="Set FRED_API_KEY to enable higher-reliability FRED historical tools.",
            notes=("official macro time-series source",),
            evidence_shape="timeseries",
        ),
        newsroom_markers=("fred", "stlouisfed.org"),
        plan_rules=(
            PlanRule("inflation", "question includes inflation/price-level terms", "official macro time-series observations", 20),
            PlanRule("labor", "question includes labor/wage terms", "official macro/labor series mirrors", 32),
            PlanRule("growth", "question includes growth/recession terms", "official macro series and recession indicators", 35),
            PlanRule("rates", "question includes rate/yield/policy terms", "official rate/yield time series", 22),
            PlanRule("default", "default official macro source for broad economic questions", "official macro evidence", 50),
        ),
        # A Reserve Bank service that mostly redistributes other agencies' statistics.
        authority=SourceAuthority.OFFICIAL,
        category="macro_data", homepage_url="https://fred.stlouisfed.org/",
        description="Economic time series, rates, inflation, labor, credit and macro indicators.",
        ai_use="Use for macro backdrop, trend context, rate/inflation/labor series references.",
        requires_key=True, priority=10, link_builder=_fred_links,
        # The one economic-series fetch path (bd ReEquity-liz.11). Declared
        # here so a consumer asks the catalog "who can give me a series?"
        # rather than importing a module by name, which is how three
        # independent FRED fetchers grew in the first place. requires_key
        # above describes the richer API; the series path itself needs no key.
        fetch_series=fetch_fred_series,
        health_check=FRED_HEALTH,
        series_catalog=(
            ChartableSeries("CPIAUCSL", "Consumer Price Index", "Prices", "M"),
            ChartableSeries("CPILFESL", "Core CPI", "Prices", "M"),
            ChartableSeries("PCEPI", "PCE Price Index", "Prices", "M"),
            ChartableSeries("UNRATE", "Unemployment Rate", "Labor", "M"),
            ChartableSeries("PAYEMS", "Nonfarm Payrolls", "Labor", "M"),
            ChartableSeries("FEDFUNDS", "Effective Federal Funds Rate", "Rates", "M"),
            ChartableSeries("DGS10", "10-Year Treasury Yield", "Rates", "D"),
            ChartableSeries("DGS2", "2-Year Treasury Yield", "Rates", "D"),
            ChartableSeries("GDPC1", "Real GDP", "Growth", "Q"),
            ChartableSeries("INDPRO", "Industrial Production", "Growth", "M"),
            ChartableSeries("BAA10Y", "Baa Corporate Spread over 10-Year Treasury", "Credit", "D"),
            ChartableSeries("DRCCLACBS", "Credit Card Delinquency Rate", "Credit", "Q"),
        ),
        selected_by_default=True, route_priority=10,
        route_builder=_route_fred, hint_matcher=lambda query, ticker: any(word in query for word in ("inflation", "cpi", "pce", "rates", "fed", "jobs", "unemployment", "wages", "payroll", "gdp", "growth", "nipa")),
        hint_priority=10,
    ),
    "sec": SourceDescriptor(
        key="sec", display_name="SEC EDGAR", category="company_filings",
        authority=SourceAuthority.PRIMARY,
        homepage_url="https://www.sec.gov/edgar", description="Company filings, disclosures, 10-K, 10-Q, 8-K and ownership reports.",
        ai_use="Use for company-specific disclosure context, but do not assume live price impact.",
        aliases=("edgar", "sec_edgar", "sec_companyfacts", "sec_edgar_companyfacts"),
        priority=35, selector_label="SEC EDGAR", policy_name="SEC",
        # SEC companyfacts is a public API with no key.
        diagnostics=DiagnosticsSpec(
            "SEC companyfacts", auto_fetch_allowed=True,
            notes=("public official SEC data; no shared key embedded",),
            evidence_shape="company_facts",
        ),
        newsroom_markers=("sec", "edgar", "companyfacts"),
        plan_rules=(
            PlanRule("company", "question includes company fundamentals or filing terms", "official company financial facts", 10),
            PlanRule("default", "default official company source if a ticker appears later", "official company facts when applicable", 60),
        ),
        feeds=(FeedSpec("sec_press", "SEC Press Releases", "https://www.sec.gov/news/pressreleases.rss"),),
        link_builder=_sec_links, route_builder=_route_sec,
        health_check=SEC_HEALTH,
        selected_by_default=True, route_priority=60,
        hint_matcher=lambda query, ticker: ticker or any(word in query for word in ("filing", "10-k", "10-q", "earnings", "sec")),
        hint_priority=50,
    ),
    "bls": SourceDescriptor(
        key="bls", display_name="U.S. Bureau of Labor Statistics", selector_label="BLS",
        policy_name="BLS", aliases=("bureau_of_labor_statistics",),
        diagnostics=DiagnosticsSpec(
            "BLS public data", auto_fetch_allowed=True,
            config_hint="Set BLS_API_KEY to enable BLS API-key mode; public no-key mode can be supported separately.",
            notes=("official labor/inflation time-series source",),
            evidence_shape="timeseries",
        ),
        # "timeseries/" is the BLS data-viewer path in a row's url.
        newsroom_markers=("bls", "timeseries/"),
        plan_rules=(
            PlanRule("inflation", "question includes CPI/PPI/inflation terms", "official CPI/PPI/labor observations", 21),
            PlanRule("labor", "question includes labor/wage terms", "official labor market observations", 20),
        ),
        authority=SourceAuthority.PRIMARY,
        category="macro_data", homepage_url="https://www.bls.gov/",
        description="CPI, PPI, employment, unemployment, wages and labor statistics.",
        ai_use="Use for labor/inflation context and event risk around major releases.",
        priority=20, link_builder=_bls_links, route_builder=_route_bls,
        feeds=(FeedSpec("bls_latest", "BLS Latest Numbers", "https://www.bls.gov/feed/bls_latest.rss"),),
        # The one BLS timeseries fetch path (bd ReEquity-liz.11 slice B). The
        # keyless v2 endpoint serves observations, so this needs no key even
        # though a registration key raises the daily quota.
        fetch_series=fetch_bls_series,
        health_check=BLS_HEALTH,
        series_catalog=(
            ChartableSeries("CUSR0000SA0", "CPI-U, All Items", "Prices", "M"),
            ChartableSeries("CUSR0000SA0L1E", "CPI-U, Less Food and Energy", "Prices", "M"),
            ChartableSeries("WPUFD4", "PPI, Final Demand", "Prices", "M"),
            ChartableSeries("LNS14000000", "Unemployment Rate", "Labor", "M"),
            ChartableSeries("CES0000000001", "Total Nonfarm Employment", "Labor", "M"),
            ChartableSeries("CES0500000003", "Average Hourly Earnings", "Labor", "M"),
        ),
        selected_by_default=True, route_priority=20,
        hint_matcher=lambda query, ticker: any(word in query for word in ("inflation", "cpi", "pce", "rates", "fed", "jobs", "unemployment", "wages", "payroll")),
        hint_priority=20,
    ),
    "bea": SourceDescriptor(
        key="bea", display_name="U.S. Bureau of Economic Analysis", selector_label="BEA",
        policy_name="BEA", aliases=("bureau_of_economic_analysis", "bea.gov"),
        diagnostics=DiagnosticsSpec(
            "BEA data", auto_fetch_allowed=True,
            config_hint="Set BEA_API_KEY to enable BEA national accounts tools.",
            notes=("official GDP/PCE/income/spending source",),
        ),
        newsroom_markers=("bea",),
        plan_rules=(
            PlanRule("inflation", "question includes PCE/inflation terms", "official PCE and national accounts data", 30),
            PlanRule("growth", "question includes GDP/income/spending/growth terms", "official national accounts data", 20),
        ),
        authority=SourceAuthority.PRIMARY,
        category="macro_data", homepage_url="https://www.bea.gov/",
        description="GDP, income, spending, corporate profits and national accounts.",
        ai_use="Use for GDP/growth/income/spending context and longer-term economic framing.",
        requires_key=True, priority=15, link_builder=_bea_links, route_builder=_route_bea,
        # Verified against live bytes 2026-12-24 (bd ReEquity-liz.4): 200,
        # text/xml, 52 items, newest "Personal Income and Outlays, November
        # 2026". Note the apps.bea.gov host -- www.bea.gov/rss.xml, the URL the
        # bead proposed, is a 404 HTML page. The news feed is keyless even
        # though the series fetch below is not.
        feeds=(FeedSpec("bea_news", "BEA News Releases", "https://apps.bea.gov/rss/rss.xml"),),
        # BEA has no keyless path at all: with no key the series fetch raises
        # BeaSeriesError before sending anything, rather than returning an
        # empty series that charts as "BEA has no data" (slice B).
        fetch_series=fetch_bea_series,
        health_check=BEA_HEALTH,
        series_catalog=(
            ChartableSeries("NIPA/T10101/1", "Real GDP, Percent Change (needs BEA key)", "Growth"),
            ChartableSeries("NIPA/T10105/1", "GDP, Current Dollars (needs BEA key)", "Growth"),
        ),
        selected_by_default=True, route_priority=30,
        hint_matcher=lambda query, ticker: any(word in query for word in ("inflation", "cpi", "pce", "rates", "fed", "gdp", "growth", "nipa")),
        hint_priority=30,
    ),
    "fed": SourceDescriptor(
        key="fed", display_name="Federal Reserve", category="central_bank",
        authority=SourceAuthority.PRIMARY,
        homepage_url="https://www.federalreserve.gov/",
        description="FOMC, monetary policy releases, speeches, reports and data.",
        ai_use="Use for policy-rate backdrop, central-bank communications and risk framing.",
        aliases=("federalreserve", "frb", "federal_reserve"), priority=25,
        policy_name="Federal Reserve",
        newsroom_markers=("federal reserve",),
        plan_rules=(
            PlanRule("rates", "question includes monetary-policy terms", "official policy context", 40),
        ),
        feeds=(FeedSpec("federal_reserve_press", "Federal Reserve Press Releases", "https://www.federalreserve.gov/feeds/press_all.xml"),),
        link_builder=_fed_links, route_builder=_route_fed,
        selected_by_default=True, route_priority=40,
        hint_matcher=lambda query, ticker: any(word in query for word in ("inflation", "cpi", "pce", "rates", "fed")),
        hint_priority=40,
    ),
    "treasury": SourceDescriptor(
        key="treasury", display_name="U.S. Treasury Fiscal Data", selector_label="Treasury",
        authority=SourceAuthority.PRIMARY,
        route_name="Treasury Fiscal Data",
        category="macro_data", homepage_url="https://fiscaldata.treasury.gov/",
        description="Treasury fiscal datasets and public debt data.",
        ai_use="Use for rates/fiscal/debt context when discussing macro conditions.",
        aliases=("treasury_fiscal_data", "fiscal_data", "fiscaldata", "us_treasury"), priority=30,
        policy_name="Treasury",
        newsroom_markers=("treasury",),
        link_builder=_treasury_links, route_builder=_route_treasury, route_priority=50,
        # Fiscal Data only, never the yield-curve XML -- see treasury_series
        # for why one of the two was picked rather than both half-wired.
        fetch_series=fetch_treasury_series,
        series_catalog=(
            ChartableSeries("debt_to_penny", "Total Public Debt Outstanding", "Fiscal", "D"),
        ),
    ),
    "imf": SourceDescriptor(
        key="imf", display_name="International Monetary Fund", selector_label="IMF",
        policy_name="IMF",
        authority=SourceAuthority.OFFICIAL,
        category="global_macro", homepage_url="https://www.imf.org/",
        description="Global macro outlooks, financial stability, country data and reports.",
        ai_use="Use for global macro and cross-country economic context.",
        priority=40, link_builder=_imf_links, route_builder=_route_global,
        # fetch_series stays None deliberately (bd ReEquity-liz.11 slice B):
        # dataservices.imf.org did not answer at all when this was measured and
        # api.imf.org returned 404 for the documented SDMX path, so there is no
        # real response to write a parser against. A guessed parser would be
        # worse than no fetcher. Absence is None, never a stub.
        route_priority=80,
    ),
    "worldbank": SourceDescriptor(
        key="worldbank", display_name="World Bank", category="global_macro",
        authority=SourceAuthority.OFFICIAL,
        homepage_url="https://www.worldbank.org/",
        description="Global development, rates, country and economic datasets.",
        ai_use="Use for country/macro backdrop and long-term economic context.",
        aliases=("world_bank",), priority=45, link_builder=_worldbank_links,
        policy_name="World Bank",
        # Keyless, paginated, newest-first; sorted ascending at the boundary.
        fetch_series=fetch_worldbank_series,
        series_catalog=(
            ChartableSeries("USA/NY.GDP.MKTP.CD", "United States GDP (current US$)", "Growth", "A"),
            ChartableSeries("CHN/NY.GDP.MKTP.CD", "China GDP (current US$)", "Growth", "A"),
            ChartableSeries("USA/FP.CPI.TOTL.ZG", "United States Inflation, Annual %", "Prices", "A"),
            ChartableSeries("USA/SL.UEM.TOTL.ZS", "United States Unemployment, % of labor force", "Labor", "A"),
        ),
        # The only wired source whose series id is (country, indicator), so the
        # only one the trends screen can compare across countries (bd
        # ReEquity-liz.12.3). IMF would be the other, but it has no fetcher.
        country_series=CountrySeries(
            series_id=worldbank_series_id,
            indicators=(
                ChartableSeries("NY.GDP.MKTP.CD", "GDP (current US$)", "Growth", "A"),
                ChartableSeries("NY.GDP.MKTP.KD.ZG", "GDP growth (annual %)", "Growth", "A"),
                ChartableSeries("FP.CPI.TOTL.ZG", "Inflation, consumer prices (annual %)", "Prices", "A"),
                ChartableSeries("SL.UEM.TOTL.ZS", "Unemployment (% of labor force)", "Labor", "A"),
                ChartableSeries("BN.CAB.XOKA.GD.ZS", "Current account balance (% of GDP)", "External", "A"),
                ChartableSeries("GC.DOD.TOTL.GD.ZS", "Central government debt (% of GDP)", "Fiscal", "A"),
            ),
            countries=(
                ("USA", "United States"), ("CHN", "China"), ("JPN", "Japan"),
                ("DEU", "Germany"), ("GBR", "United Kingdom"), ("FRA", "France"),
                ("ITA", "Italy"), ("CAN", "Canada"), ("IND", "India"),
                ("BRA", "Brazil"), ("MEX", "Mexico"), ("KOR", "Korea, Rep."),
                ("AUS", "Australia"), ("EMU", "Euro area"), ("WLD", "World"),
            ),
        ),
        route_builder=_route_global, route_priority=90,
    ),
    "wef": SourceDescriptor(
        key="wef", display_name="World Economic Forum", selector_label="WEF",
        # A private foundation: not a regulator, statistics agency, newsroom or aggregator.
        authority=SourceAuthority.UNRATED,
        category="global_macro", homepage_url="https://www.weforum.org/",
        description="Global economic, geopolitical, technology and policy themes.",
        ai_use="Use only as high-level thematic context, not as primary market data.",
        priority=60, link_builder=_wef_links, route_builder=_route_global,
        route_priority=100,
    ),
    # NOT a publisher: a category. "General Economic News" has no masthead, so
    # nothing arriving through it can be identified as anything better than
    # AGGREGATOR -- it could never report "this came from the Federal Reserve".
    # Its Google News link builder, its route and its news.google.com homepage
    # are therefore gone (bd ReEquity-liz.4), and with no link_builder and no
    # fetch it can be neither routed nor preselected. News reaches the Newsroom
    # as FeedSpec rows on the PUBLISHERS' own descriptors (sec, bls, fed), where
    # an item carries that publisher's authority.
    #
    # The key itself stays because it is still load-bearing: it is the publisher
    # bucket a user names in REEQUITY_NEWS_FEEDS for a feed whose publisher the
    # catalog does not know, and AGGREGATOR is the honest tier for exactly that
    # -- "nobody has identified who published this". It also keeps the Google
    # aliases resolving, so an item stored under the old route still normalizes
    # to a key the catalog knows instead of falling through to the
    # unknown-source fallback in search_links.
    "news": SourceDescriptor(
        key="news", display_name="General Economic News", category="news",
        authority=SourceAuthority.AGGREGATOR,
        # No page of its own: a category has no homepage. Empty, not a
        # plausible-looking stand-in.
        homepage_url="",
        description="Publisher bucket for self-configured news feeds whose publisher is not in the catalog. Items arriving through it are unattributed.",
        ai_use="Treat anything under this bucket as unattributed context and confirm it against a primary or official source.",
        aliases=("google", "google_news", "general_news"), priority=70,
        selector_label="General Economic News",
        # Rows the Newsroom stamped "Google News" before liz.4 still name it.
        newsroom_markers=("google news",),
        enabled_by_default=False, selected_by_default=False,
        route_priority=70,
    ),
    # Fetch-only and explicit-request-only. A scholarly index supplies
    # mechanism evidence, never a current value, so it is policy-classified as
    # context only. It is offered in the selector (it has an adapter) but is
    # neither preselected nor routed by default, so it is only ever fetched
    # when the user picks it. It has no link page to offer: no link_builder.
    "openalex": SourceDescriptor(
        key="openalex", display_name="OpenAlex", category="scholarly_literature",
        policy_name="OpenAlex",
        # Keyless public API. Its polite pool wants a contact address, which
        # the shared identity deliberately omits, so the adapter sends
        # research_headers() rather than its own.
        diagnostics=DiagnosticsSpec(
            "OpenAlex works",
            config_hint=(
                "OpenAlex's polite pool asks for a contact email. Set "
                "REEQUITY_USER_AGENT to include 'mailto:<address>' to opt in; "
                "the default identity carries no email."
            ),
            notes=(
                "scholarly index; mechanism evidence only, never a current numeric value",
                "polite pool needs a contact email in REEQUITY_USER_AGENT; default identity has none",
            ),
        ),
        # An index of works published elsewhere.
        authority=SourceAuthority.AGGREGATOR,
        homepage_url="https://openalex.org/",
        description="Open index of scholarly works, authors, venues and citations.",
        ai_use="Use for published mechanism evidence; never as a source of current numeric values.",
        priority=80, enabled_by_default=False, selected_by_default=False,
        fetch=fetch_openalex_works,
        route_builder=_route_openalex, route_priority=110,
    ),
}


def all_sources() -> list[SourceDescriptor]:
    return list(_SOURCES.values())


def _fold(name: str) -> str:
    return str(name or "").strip().lower().replace("-", "_").replace(" ", "_")


def normalize(key: str) -> str:
    """Resolve any name a source goes by to its canonical key.

    A key, an alias, a display name, a selector label, a route name and a
    policy name all name the same source, compared without case. Anything the
    catalog does not know comes back folded but otherwise unchanged.
    """
    normalized = _fold(key)
    if normalized in _SOURCES:
        return normalized
    names: dict[str, str] = {}
    for source in all_sources():
        spellings = (
            source.display_name,
            source.selector_label,
            source.route_name,
            source.policy_name,
            *source.aliases,
        )
        for spelling in filter(None, spellings):
            names.setdefault(_fold(spelling), source.key)
    return names.get(normalized, normalized)


def named_in(text: str) -> list[SourceDescriptor]:
    """Sources whose ``newsroom_markers`` occur in ``text``, in catalog order."""
    lowered = str(text or "").lower()
    return [
        source
        for source in all_sources()
        if any(marker in lowered for marker in source.newsroom_markers)
    ]


def evidence_sources() -> list[SourceDescriptor]:
    """Registered sources that can supply evidence, not just links to it."""
    return [source for source in all_sources() if source.can_supply_evidence]


def get(key: str) -> SourceDescriptor | None:
    return _SOURCES.get(normalize(key))


def register(source: SourceDescriptor) -> None:
    _SOURCES[source.key] = source


def selector_options() -> list[dict[str, str]]:
    return [
        {"label": source.selector_label or source.display_name, "value": source.key}
        for source in all_sources()
        if source.has_adapter
    ]


def default_selected_sources() -> list[str]:
    return [source.key for source in all_sources() if source.selected_by_default]
