"""Read Live/assets/style.workstation.css as rules, for layout tests.

Not a CSS engine: it splits the sheet into (media, selectors, declarations)
so a test can ask what a selector declares. Comments are dropped and @media
blocks are entered; other at-rules are skipped.
"""

from __future__ import annotations

import re
from pathlib import Path

STYLESHEET = Path(__file__).resolve().parents[1] / "Live" / "assets" / "style.workstation.css"

Rule = tuple[str, list[str], dict[str, str]]


def css_rules(text: str | None = None) -> list[Rule]:
    """Every rule in ``text`` (default: the app stylesheet), in source order."""
    if text is None:
        text = STYLESHEET.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    rules: list[Rule] = []

    def parse(block: str, media: str) -> None:
        pos = 0
        while True:
            open_at = block.find("{", pos)
            if open_at < 0:
                return
            head = block[pos:open_at].strip()
            depth, i = 1, open_at + 1
            while depth:
                depth += {"{": 1, "}": -1}.get(block[i], 0)
                i += 1
            body = block[open_at + 1 : i - 1]
            if head.startswith("@media"):
                parse(body, head)
            elif not head.startswith("@"):
                decls = {}
                for part in body.split(";"):
                    if ":" in part:
                        key, value = part.split(":", 1)
                        decls[key.strip()] = value.strip()
                rules.append((media, [s.strip() for s in head.split(",")], decls))
            pos = i

    parse(text, "")
    return rules


def declarations(rules: list[Rule], selector: str, media: str = "") -> dict[str, str]:
    """What ``selector`` (exactly, as one item of a selector list) declares."""
    merged: dict[str, str] = {}
    for rule_media, selectors, decls in rules:
        if rule_media == media and selector in selectors:
            merged.update(decls)
    return merged


def root_tokens(rules: list[Rule]) -> dict[str, str]:
    tokens: dict[str, str] = {}
    for media, selectors, decls in rules:
        if not media and selectors == [":root"]:
            tokens.update({k: v for k, v in decls.items() if k.startswith("--")})
    return tokens


def resolve(value: str, tokens: dict[str, str]) -> str:
    """Substitute var(--x) from :root, a few levels deep."""
    for _ in range(5):
        value = re.sub(r"var\((--[\w-]+)\)", lambda m: tokens.get(m.group(1), m.group(0)), value)
    return value
