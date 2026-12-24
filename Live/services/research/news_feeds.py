from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import json
import os
import re
import sys
import time
from typing import Any, Callable
from xml.etree import ElementTree as ET

from services.net import http_client
from services.research.dedupe import collapse_duplicate_items
from services.research.http_identity import research_headers
from services.research.sources import all_sources, get as get_source


@dataclass
class NewsItem:
    title: str
    source: str
    url: str = ""
    published: str = ""
    summary: str = ""
    #: Every publisher that carried this story, oldest-seen first. One entry for
    #: an item as fetched; several once duplicates across feeds are collapsed
    #: into it. Typed, so a reader can count corroboration instead of parsing
    #: prose. See services.research.dedupe.
    carried_by: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FeedError:
    """A feed that could not be fetched.

    Kept OUT of the news list deliberately. An outage is not evidence.
    """

    source: str
    url: str
    error: str
    failed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FeedResult:
    """News items and feed failures on separate channels.

    ``fetch_default_news`` used to append a synthetic NewsItem titled
    "Feed unavailable: <source>" to its RESULTS list when a feed raised, with
    ``published`` set to ``datetime.now()``. A DNS failure or timeout therefore
    entered the research pipeline as a news item — and because it was stamped
    with the current time it sorted as the FRESHEST item in the set, so
    anything that counted items, scored coverage or gated evidence quality
    treated an outage as the most recent evidence available.

    See bd ReEquity-liz.1.
    """

    items: list[NewsItem]
    errors: list[FeedError]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def stories(self) -> list[NewsItem]:
        """``items`` with syndicated repeats collapsed — one entry per story.

        ``items`` stays the raw per-feed fetch, because "how many items did the
        feeds return" is a real question about the feeds. ``stories`` is what
        anyone counting *evidence* wants: a press release carried by the issuer,
        a wire and an aggregator is one story, and the surviving item's
        ``carried_by`` names all three. See bd ReEquity-liz.5.
        """
        return collapse_duplicate_items(self.items)

    def to_dict(self) -> dict[str, Any]:
        stories = self.stories
        return {
            "items": [i.to_dict() for i in self.items],
            "stories": [i.to_dict() for i in stories],
            "errors": [e.to_dict() for e in self.errors],
            "feeds_attempted": len(self.items) + len(self.errors),
            "item_count": len(self.items),
            "story_count": len(stories),
            "ok": self.ok,
        }


#: Items taken from each feed when the caller does not say. It was 3 in
#: fetch_default_news and 5 in fetch_rss_feed; 3 is kept because it is what the
#: app's news path used, and no production code relied on the 5.
DEFAULT_ITEMS_PER_FEED = 3


class _CatalogFeeds(Sequence):
    """The feeds declared on source descriptors, read from the catalog on use."""

    def _rows(self) -> list[dict[str, Any]]:
        return [
            {**asdict(feed), "publisher": source.key}
            for source in all_sources()
            for feed in source.feeds
        ]

    def __getitem__(self, index):
        return self._rows()[index]

    def __len__(self) -> int:
        return len(self._rows())


DEFAULT_FEEDS: Sequence[dict[str, Any]] = _CatalogFeeds()

#: The user's feed changes: a JSON list, set in .env or the environment like
#: the rest of the app's configuration. See README.md.
FEEDS_ENV_VAR = "REEQUITY_NEWS_FEEDS"

_TEXT_FIELDS = ("key", "source", "url", "publisher", "category")
_FIELDS = (*_TEXT_FIELDS, "poll_minutes", "enabled")


class FeedConfigError(ValueError):
    """The user's feed configuration cannot be used as written."""


def _config_error(message: str) -> FeedConfigError:
    return FeedConfigError(f"{FEEDS_ENV_VAR}: {message}")


def _check_entry(entry: Any, position: int) -> dict[str, Any]:
    where = f"entry {position}"
    if not isinstance(entry, dict):
        raise _config_error(f"{where} must be a JSON object")
    unknown = sorted(set(entry) - set(_FIELDS))
    if unknown:
        raise _config_error(f"{where} has unknown field(s) {unknown}; allowed: {list(_FIELDS)}")
    if "key" not in entry:
        raise _config_error(f'{where} needs a "key"')
    for name in _TEXT_FIELDS:
        if name in entry and not (isinstance(entry[name], str) and entry[name].strip()):
            raise _config_error(f'{where}: "{name}" must be a non-empty string')
    if "enabled" in entry and not isinstance(entry["enabled"], bool):
        raise _config_error(f'{where}: "enabled" must be true or false')
    minutes = entry.get("poll_minutes", 0)
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 0 <= minutes < float("inf"):
        raise _config_error(f'{where}: "poll_minutes" must be a number of minutes, 0 or more')
    if "url" in entry and not entry["url"].startswith(("http://", "https://")):
        raise _config_error(f'{where}: "url" must start with http:// or https://')
    if "publisher" in entry and get_source(entry["publisher"]) is None:
        known = ", ".join(source.key for source in all_sources())
        raise _config_error(f"{where}: unknown publisher {entry['publisher']!r}; use one of: {known}")
    return entry


def configured_feeds() -> list[dict[str, Any]]:
    """Every feed, built-in and user-added, disabled ones included.

    A user entry whose key matches a built-in changes only the fields it names;
    any other key adds a feed. Raises :class:`FeedConfigError` rather than
    falling back to the built-ins.
    """
    feeds = {feed["key"]: dict(feed) for feed in DEFAULT_FEEDS}
    raw = os.getenv(FEEDS_ENV_VAR, "").strip()
    if raw:
        try:
            entries = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise _config_error(f"not valid JSON ({exc}). In .env the whole list must be on one line.") from exc
        if not isinstance(entries, list):
            raise _config_error("must be a JSON list of feed objects")
        seen: set[str] = set()
        for position, entry in enumerate(entries, start=1):
            key = _check_entry(entry, position)["key"]
            if key in seen:
                raise _config_error(f"duplicate key {key!r}")
            seen.add(key)
            if key not in feeds:
                missing = [name for name in ("source", "url", "publisher") if name not in entry]
                if missing:
                    raise _config_error(f"new feed {key!r} is missing {missing}")
            feeds[key] = {**feeds.get(key, {}), **entry}

    for feed in feeds.values():
        publisher = get_source(feed.get("publisher", ""))
        if publisher is not None:
            feed["publisher"] = publisher.key
            feed["category"] = feed.get("category") or publisher.category
    return list(feeds.values())


#: (key, url, source) -> (clock reading, items, error) of the last fetch.
_last_polls: dict[tuple[str, str, str], tuple[float, list[NewsItem], FeedError | None]] = {}


def strip_html(text: str) -> str:
    text = unescape(str(text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _node_text(node: ET.Element | None, default: str = "") -> str:
    if node is None or node.text is None:
        return default
    return strip_html(node.text)


def _parse_date(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        return parsedate_to_datetime(value).isoformat()
    except Exception:
        return value


def fetch_rss_feed(url: str, source: str = "", per_feed: int = DEFAULT_ITEMS_PER_FEED, timeout: float = 12) -> list[NewsItem]:
    response = http_client.get(
        url,
        headers=research_headers(
            accept="application/rss+xml, application/atom+xml, application/xml, text/xml"
        ),
        timeout=timeout,
    )

    root = ET.fromstring(response.content)
    items: list[NewsItem] = []

    for item in root.findall(".//item"):
        if len(items) >= per_feed:
            break
        title = _node_text(item.find("title"))
        link = _node_text(item.find("link"))
        published = _parse_date(_node_text(item.find("pubDate")) or _node_text(item.find("date")))
        summary = _node_text(item.find("description"))
        if title:
            items.append(NewsItem(title=title, source=source or "RSS", url=link, published=published, summary=summary))

    if not items:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns):
            if len(items) >= per_feed:
                break
            title = _node_text(entry.find("atom:title", ns))
            link_node = entry.find("atom:link", ns)
            link = link_node.attrib.get("href", "") if link_node is not None else ""
            published = _parse_date(_node_text(entry.find("atom:updated", ns)) or _node_text(entry.find("atom:published", ns)))
            summary = _node_text(entry.find("atom:summary", ns))
            if title:
                items.append(NewsItem(title=title, source=source or "Atom", url=link, published=published, summary=summary))

    return items


def _poll(feed: dict[str, Any], timeout: float, now: float) -> tuple[list[NewsItem], FeedError | None]:
    """One feed's items or failure, refetched only when its interval has passed.

    A failure is remembered for the interval like a success is, so a feed that
    is down stays reported as down and is not hammered.
    """
    key = (feed["key"], feed["url"], feed["source"])
    interval = feed.get("poll_minutes", 0) * 60
    last = _last_polls.get(key)
    if last is not None and now - last[0] < interval:
        return last[1], last[2]

    items: list[NewsItem] = []
    error: FeedError | None = None
    try:
        # Everything the feed holds: a later caller may ask for more items.
        items = fetch_rss_feed(feed["url"], source=feed["source"], per_feed=sys.maxsize, timeout=timeout)
    except Exception as exc:
        error = FeedError(
            source=feed["source"],
            url=feed["url"],
            error=f"{type(exc).__name__}: {exc}",
            # Timezone-aware, unlike the naive datetime.now() the old
            # pseudo-item used. This is the time of the FAILURE, and it
            # is deliberately not called "published".
            failed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    if interval:
        _last_polls[key] = (now, items, error)
    return items, error


def fetch_default_news(
    per_feed: int = DEFAULT_ITEMS_PER_FEED,
    timeout: float = 12,
    clock: Callable[[], float] = time.monotonic,
) -> FeedResult:
    """Fetch every enabled feed, separating items from failures.

    Returns a :class:`FeedResult`. Failures are reported in ``errors`` and are
    NEVER mixed into ``items``: a timestamped "Feed unavailable" pseudo-item
    used to be appended to the results list, which made an outage look like the
    freshest evidence in the set. See bd ReEquity-liz.1.

    ``items`` is the raw per-feed fetch. Callers that count evidence want
    :attr:`FeedResult.stories`, where one story syndicated across several feeds
    is one entry naming all of its publishers. See bd ReEquity-liz.5.
    """
    items: list[NewsItem] = []
    errors: list[FeedError] = []
    for feed in configured_feeds():
        if not feed.get("enabled", True):
            continue
        fetched, error = _poll(feed, timeout, clock())
        items.extend(fetched[:per_feed])
        if error is not None:
            errors.append(error)
    return FeedResult(items=items, errors=errors)
