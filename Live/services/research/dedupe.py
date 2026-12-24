"""The one place a repeated story is recognised as one story.

A Federal Reserve press release that arrives via the Fed's own feed, a wire and
an aggregator used to count as three pieces of evidence. The counting happens in
:mod:`services.research.evidence_coverage`, and the only deduplication in the
tree ran *after* it, at the brief layer, on exact key equality
(``_dedupe_brief_items``). So the inflation reached the brief, and the brief
reaches the AI prompt.

This module is that deduplication, moved in front of the counting and made
strong enough to see the same story under a tracking parameter or a rewritten
headline. It is the only implementation: the feed path
(:mod:`services.research.news_feeds`) and the brief path
(:mod:`services.research.evidence_coverage`) both call
:func:`collapse_duplicate_items`. See bd ReEquity-liz.5.

Two rules, applied in this order:

1. **Canonical URL.** Tracking parameters, the fragment, a trailing slash, host
   case and a leading ``www.`` carry no identity. Redirect wrappers that carry
   the real target in a query parameter are unwrapped. Same canonical URL, same
   story.
2. **Title similarity.** The same story republished at a different URL under a
   rewritten headline. Jaccard overlap of normalised significant tokens against
   :data:`TITLE_SIMILARITY_THRESHOLD`.

Duplicates are **collapsed, never dropped**: the surviving item carries every
publisher that ran the story in its :data:`CARRIERS_FIELD` list, because "one
story, carried by four publishers" is more informative than either "four items"
or "one item".
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from copy import copy
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

#: Share of the two headlines' combined significant vocabulary that must be
#: identical before they are treated as one story.
#:
#: 0.8 lets a republished headline add or drop about one word in five. It is
#: deliberately strict: a missed duplicate only inflates a count, while a wrong
#: merge destroys evidence. The floor is set by measured near-misses rather than
#: taste — the evidence titles this repo already generates sit just under it
#: ("SEC / filings search - NVDA current-quarter guidance" against the AMD row
#: scores 0.75; "FRED DGS2 - 2-Year Treasury Yield" against DGS10 scores 0.57),
#: and both of those are genuinely different evidence that must not merge.
#: ``tests/test_news_items_are_deduplicated.py`` pins the threshold from both
#: sides.
TITLE_SIMILARITY_THRESHOLD = 0.8

#: Headlines shorter than this are never merged on similarity alone. Three
#: significant words ("Fed holds rates") carry too little to tell a republished
#: story from a different one about the same subject.
MIN_TITLE_TOKENS = 4

#: The typed field holding every publisher that carried the surviving story: a
#: ``list[str]``, in order of first appearance. Not a free-text note.
CARRIERS_FIELD = "carried_by"

_TRACKING_PREFIXES = ("utm_", "utm-", "pk_", "mtm_", "_hs", "guce_", "ns_")

_TRACKING_PARAMS = frozenset({
    "cmpid",
    "cid",
    "ef_id",
    "fbclid",
    "gclid",
    "guccounter",
    "icid",
    "igshid",
    "ito",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "ocid",
    "partner",
    "ref",
    "ref_src",
    "ref_url",
    "referrer",
    "s_cid",
    "sh",
    "smid",
    "src",
    "srnd",
    "taid",
    "yclid",
    "__twitter_impression",
})

#: Query parameters a redirect wrapper uses to carry the real target.
_REDIRECT_PARAMS = frozenset({
    "dest",
    "destination",
    "link",
    "q",
    "r",
    "redirect",
    "redirect_uri",
    "redirecturl",
    "target",
    "to",
    "u",
    "url",
})

_MAX_REDIRECT_HOPS = 3

_TOKEN = re.compile(r"[a-z0-9]+")

_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in into is it its of on onto or "
    "that the their to was were with".split()
)

_ABSOLUTE = ("http://", "https://")


def _is_tracking_param(name: str) -> bool:
    lowered = name.strip().lower()
    return lowered in _TRACKING_PARAMS or lowered.startswith(_TRACKING_PREFIXES)


def canonical_url(url: Any, *, _hops: int = 0) -> str:
    """Return the identity-bearing form of ``url``, or ``""`` if it has none."""
    text = str(url or "").strip()
    if not text:
        return ""

    try:
        parts = urlsplit(text)
    except ValueError:  # not parseable as a URL at all
        return text.lower()
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        # Not an absolute web URL — an id, a mailto, a relative path. Compare it
        # as plain text rather than inventing structure it does not have.
        return text.lower()

    pairs = parse_qsl(parts.query, keep_blank_values=True)

    if _hops < _MAX_REDIRECT_HOPS:
        for name, value in pairs:
            if name.strip().lower() not in _REDIRECT_PARAMS:
                continue
            for candidate in (value.strip(), unquote(value).strip()):
                if candidate.lower().startswith(_ABSOLUTE):
                    return canonical_url(candidate, _hops=_hops + 1)

    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    try:
        port = parts.port
    except ValueError:  # a malformed port is not identity either
        port = None
    if port and port not in (80, 443):
        host = f"{host}:{port}"

    path = re.sub(r"/{2,}", "/", parts.path)
    if len(path) > 1:
        path = path.rstrip("/")
    if path == "/":
        path = ""

    kept = sorted((name, value) for name, value in pairs if not _is_tracking_param(name))
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(kept), ""))


def title_fingerprint(title: Any) -> frozenset[str]:
    """The significant words of a headline, for comparison between headlines."""
    text = str(title or "").lower().replace("\u2019", "'")
    text = re.sub(r"'s\b", "", text)
    return frozenset(
        token
        for token in _TOKEN.findall(text)
        if len(token) > 1 and token not in _STOPWORDS
    )


def title_similarity(left: Any, right: Any) -> float:
    """Jaccard overlap of two headlines' significant words, 0.0 to 1.0."""
    first = title_fingerprint(left)
    second = title_fingerprint(right)
    if not first or not second:
        return 0.0
    return len(first & second) / len(first | second)


def titles_describe_one_story(left: Any, right: Any) -> bool:
    """Whether two headlines are the same story, conservatively."""
    first = title_fingerprint(left)
    second = title_fingerprint(right)
    if min(len(first), len(second)) < MIN_TITLE_TOKENS:
        return False
    return len(first & second) / len(first | second) >= TITLE_SIMILARITY_THRESHOLD


def _field(item: Any, name: str) -> Any:
    if isinstance(item, Mapping):
        return item.get(name)
    return getattr(item, name, None)


def carriers_of(item: Any) -> list[str]:
    """Publishers already recorded on ``item``, else its own source."""
    raw = _field(item, CARRIERS_FIELD)
    if isinstance(raw, (list, tuple)):
        names = [str(name).strip() for name in raw if str(name).strip()]
        if names:
            return list(dict.fromkeys(names))
    source = str(_field(item, "source") or "").strip()
    return [source] if source else []


def _with_carriers(item: Any, carriers: list[str]) -> Any:
    if isinstance(item, Mapping):
        row = dict(item)
        row[CARRIERS_FIELD] = list(carriers)
        return row
    row = copy(item)
    setattr(row, CARRIERS_FIELD, list(carriers))
    return row


def collapse_duplicate_items(items: Iterable[Any] | None) -> list[Any]:
    """One entry per story, each carrying every publisher that ran it.

    Input order is preserved and the first item seen for a story survives.
    Items are copied, never mutated. Accepts mappings (brief rows) or objects
    with ``url``/``title``/``source`` attributes (:class:`~services.research.news_feeds.NewsItem`).
    """
    survivors: list[Any] = []
    carriers: list[list[str]] = []
    titles: list[str] = []
    by_url: dict[str, int] = {}

    for item in items or []:
        if item is None:
            continue

        url = canonical_url(_field(item, "url"))
        title = str(_field(item, "title") or "")

        index = by_url.get(url) if url else None
        if index is None:
            for position, kept_title in enumerate(titles):
                if titles_describe_one_story(title, kept_title):
                    index = position
                    break

        if index is None:
            survivors.append(item)
            carriers.append(carriers_of(item))
            titles.append(title)
            if url:
                by_url.setdefault(url, len(survivors) - 1)
            continue

        for name in carriers_of(item):
            if name not in carriers[index]:
                carriers[index].append(name)
        if url:
            by_url.setdefault(url, index)

    return [_with_carriers(item, names) for item, names in zip(survivors, carriers)]


def story_count(items: Iterable[Any] | None) -> int:
    """How many distinct stories a set of items actually contains."""
    return len(collapse_duplicate_items(items))
