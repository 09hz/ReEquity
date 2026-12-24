# News feed verification — bd ReEquity-liz.4

Every FeedSpec in this repo must be verified against live bytes before it is registered. A
registered feed that nobody ever fetched is the `bars_adapter.py` failure mode: shipped, correct
looking, and inert.

Measured 2026-12-24 with:

    curl -sS -L --max-time 25 -A "ReEquity/1.0 (research tool)" -o out.xml \
         -w "%{http_code} %{content_type} %{size_download}" <URL>

followed by an `xml.etree` parse and an item/date count. The orchestrator ran these; the
implementing agent had no network access (`curl` and WebFetch were both refused by its permission
layer) and correctly declined to register anything it could not measure.

## Registered

| Publisher | Feed URL | HTTP | Content-Type | Items | Newest item |
|---|---|---|---|---|---|
| BEA | `https://apps.bea.gov/rss/rss.xml` | 200 | `text/xml` | 52 | Wed, 23 Dec 2026 — "Personal Income and Outlays, November 2026" |

Channel title is `U.S. Bureau of Economic Analysis`; the items are the real news-release series
(Personal Income and Outlays, GDP third estimate, International Transactions). Registered on the
existing `bea` descriptor as feed key `bea_news`.

**The URL the bead proposed was wrong.** `https://www.bea.gov/rss.xml` returns 404 as an HTML
page, as do `/news/rss.xml`, `/rss/news.xml` and `/news/blog/rss.xml`. The live feed is on the
`apps.bea.gov` host. This is exactly why the verification step is mandatory: registering the
bead's suggested URL unverified would have shipped a permanently failing feed with a plausible
name.

## Verified as absent — not registered, and not registrable

| Candidate | Result |
|---|---|
| U.S. Treasury press releases | `/news/press-releases/feed`, `/feed.xml`, `/rss/press-releases.xml` and `/news/press-releases/rss` all return **404** HTML. The press-release page itself (200) advertises **no** `application/rss+xml` link at all. Treasury appears to publish no RSS feed; there is nothing to register. |
| Reuters | `feeds.reuters.com` **does not resolve** (DNS). Reuters retired its public RSS. |
| AP | `https://apnews.com/hub/ap-top-news.rss` returns **403** HTML — a bot wall, not a feed. Not usable without an agreement. |

A caution recorded for whoever repeats this: when `curl` fails, it leaves the previous probe's
file in place. The first run of this check appeared to show Reuters returning 10 items dated
today — those were MarketWatch's bytes from the prior iteration. Probes must write to a unique
file per candidate, which the final run did.

## AWAITING OWNER DECISION — verified, deliberately not registered

These answered with real, current feeds. They are commercial/editorial publishers rather than
primary sources, and ReEquity is a primary/official-source design, so whether they belong in the
catalog is the owner's editorial call, not an implementation detail. Registering one would also
require a new descriptor and a new authority tier decision.

| Candidate | Feed URL | HTTP | Items | Newest item |
|---|---|---|---|---|
| ECB press releases | `https://www.ecb.europa.eu/rss/press.html` | 200 `application/rss+xml` | 15 | Thu, 24 Dec 2026 08:00 +0100 |
| CNBC economy | `https://www.cnbc.com/id/20910258/device/rss/rss.html` | 200 `application/xml` | 30 | Thu, 24 Dec 2026 06:41 GMT |
| NPR economy | `https://feeds.npr.org/1017/rss.xml` | 200 `text/xml` | 10 | Thu, 24 Dec 2026 04:46 -0500 |
| MarketWatch top stories | `https://feeds.content.dowjones.io/public/rss/mw_topstories` | 200 `application/xml` | 10 | Thu, 24 Dec 2026 20:30 GMT |

ECB is the odd one out and arguably not an editorial source at all: it is a central bank
publishing its own press releases, the same class as the Federal Reserve feed already registered.
It is held back only because it has no descriptor yet, so adding it means adding catalog
vocabulary — a decision worth making explicitly rather than smuggling into this bead.

## Re-running

    cd /tmp && curl -sS -L --max-time 25 -A "ReEquity/1.0 (research tool)" \
      -o probe.xml -w "%{http_code} %{content_type}\n" <URL>

Then confirm the body parses and carries dated items. Update the tables above with the date of
the run. Do not register a feed on the strength of a table in this file alone — it records what
was true on a given day, not a guarantee.
