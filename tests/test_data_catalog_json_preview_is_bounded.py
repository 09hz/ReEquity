"""The data catalog's JSON "preview" must actually be a preview.

bd ReEquity-2ii. The real catalog on the owner's machine reached 372 MB from
200 artifacts - 352 MB of it in artifact_json_payloads.preview_json across just
123 rows, averaging ~2.9 MB per "preview", with individual rows at 11 MB.

The cause is scanner.py's _json_preview: it capped the NUMBER OF TOP-LEVEL KEYS
at 20 but kept each value whole. An Auto Lab experiment_run.json whose single
"results" key holds an 11 MB array was therefore stored in its entirety, in a
column the storage layer stamps `payload_status = "preview_only"`. The intent
was explicit in the schema and simply not honoured by the writer.

These tests pin the size bound, and pin the parts of the preview that must
survive truncation - a bound that threw the data away would pass a naive size
assertion while making the Data Library useless.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

LIVE_ROOT = Path(__file__).resolve().parents[1] / "Live"
if str(LIVE_ROOT) not in sys.path:
    sys.path.insert(0, str(LIVE_ROOT))

from services.data_catalog.scanner import (
    _bounded_preview,
    _json_preview,
    JSON_PREVIEW_MAX_CHARS,
)


def _write(tmp_path: Path, name: str, obj) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(obj), encoding="utf-8")
    return p


def _serialized(preview) -> int:
    return len(json.dumps(preview))


class TestPreviewIsBounded:
    def test_fat_single_key_object_is_truncated(self, tmp_path):
        """The exact shape that bloated the real catalog: few keys, huge values."""
        fat = _write(
            tmp_path,
            "experiment_run.json",
            {
                "run_id": "autolab_2026-11-28T111232m0500_c36783da",
                "results": [
                    {"i": i, "symbol": "NVDA", "pnl": i * 1.5, "note": "x" * 200}
                    for i in range(8000)
                ],
            },
        )
        assert fat.stat().st_size > 1_000_000, "fixture is not actually large"

        kind, keys, preview, err = _json_preview(fat)

        assert err == ""
        assert kind == "object"
        assert _serialized(preview) <= JSON_PREVIEW_MAX_CHARS, (
            f"preview serialized to {_serialized(preview)} chars, over the "
            f"{JSON_PREVIEW_MAX_CHARS} bound - this is the catalog bloat bug"
        )

    def test_fat_array_is_truncated(self, tmp_path):
        fat = _write(
            tmp_path,
            "results.json",
            [{"i": i, "blob": "y" * 500} for i in range(8000)],
        )
        kind, keys, preview, err = _json_preview(fat)

        assert err == ""
        assert kind == "array"
        assert _serialized(preview) <= JSON_PREVIEW_MAX_CHARS

    def test_fat_scalar_is_truncated(self, tmp_path):
        fat = _write(tmp_path, "blob.json", "z" * 2_000_000)
        _kind, _keys, preview, err = _json_preview(fat)
        assert err == ""
        assert _serialized(preview) <= JSON_PREVIEW_MAX_CHARS


class TestPreviewStaysUseful:
    """A bound that discarded everything would satisfy the tests above."""

    def test_small_object_is_untouched(self, tmp_path):
        obj = {"run_id": "abc", "status": "PASS", "trades": 58, "sharpe": 0.4341}
        _kind, keys, preview, err = _json_preview(_write(tmp_path, "small.json", obj))

        assert err == ""
        assert preview == obj, "a small payload must be stored verbatim"
        assert set(keys) == set(obj.keys())

    def test_top_level_keys_survive_truncation(self, tmp_path):
        """data_library_queries.py:181 renders these keys; truncating the
        preview must not cost the user the shape of the file."""
        fat = _write(
            tmp_path,
            "experiment_run.json",
            {
                "run_id": "r1",
                "status": "PASS",
                "results": [{"i": i, "note": "x" * 300} for i in range(5000)],
            },
        )
        _kind, keys, _preview, err = _json_preview(fat)

        assert err == ""
        assert {"run_id", "status", "results"} <= set(keys), (
            f"top-level keys lost during truncation: {keys}"
        )

    def test_truncation_is_visible_to_the_reader(self, tmp_path):
        """A silently clipped preview is indistinguishable from real data, so
        the preview must say it was truncated."""
        fat = _write(
            tmp_path,
            "results.json",
            {"results": [{"i": i, "note": "x" * 300} for i in range(5000)]},
        )
        _kind, _keys, preview, err = _json_preview(fat)

        assert err == ""
        marker = json.dumps(preview).lower()
        assert "truncat" in marker, (
            f"preview gives no sign it was truncated: {marker[:300]}"
        )

    def test_scalar_and_small_array_round_trip(self, tmp_path):
        _k, _keys, preview, err = _json_preview(_write(tmp_path, "n.json", 42))
        assert err == "" and preview == 42

        _k2, _keys2, preview2, err2 = _json_preview(
            _write(tmp_path, "a.json", [1, 2, 3])
        )
        assert err2 == "" and preview2 == [1, 2, 3]

    def test_malformed_json_still_reports_the_error(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        kind, keys, preview, err = _json_preview(bad)
        assert err, "a parse failure must be reported, not swallowed"
        assert kind == "" and keys == [] and preview == {}

    def test_a_narrow_overshoot_does_not_discard_the_whole_structure(self):
        """_shrink can exceed its budget; that must not cost the shape.

        Both container branches in _shrink append an element and only then
        re-measure, and nested calls overshoot the same way, so the result can
        land slightly over the bound. _bounded_preview used to treat that single
        miss as fatal and substitute a ~49-character description.

        Measured on the owner's real catalog: 16 of the 65 oversized rows went
        that way, one of them an 11.8 MB payload whose shrink came to 65,677
        chars - 141 over, 0.2%. Those 16 previews lost every key and every
        nesting level, which is the whole value of a preview, to save 141 bytes.

        A list of fat dicts is used because that is the shape that actually
        triggered it (Auto Lab walk-forward runs), rather than a shape invented
        to fail.
        """
        payload = [
            {
                "fold": i,
                "metrics": {"sharpe": 1.0 + i, "trades": list(range(400))},
                "log": "y" * 4000,
            }
            for i in range(20)
        ]
        assert _serialized(payload) > JSON_PREVIEW_MAX_CHARS, (
            "fixture is not oversized; the test would prove nothing"
        )

        preview = _bounded_preview(payload)

        assert _serialized(preview) <= JSON_PREVIEW_MAX_CHARS, (
            f"preview is {_serialized(preview)} chars, over the "
            f"{JSON_PREVIEW_MAX_CHARS} bound"
        )
        assert isinstance(preview, list) and preview, (
            f"the list shape was discarded rather than shortened: {preview!r}"
        )
        assert any(isinstance(item, dict) for item in preview), (
            "no element survived as a dict, so the nesting is gone: "
            f"{json.dumps(preview)[:200]}"
        )
        assert "fold" in json.dumps(preview), (
            "element keys did not survive truncation: "
            f"{json.dumps(preview)[:200]}"
        )
        assert "truncat" in json.dumps(preview).lower(), (
            "a clipped preview must still say so"
        )
