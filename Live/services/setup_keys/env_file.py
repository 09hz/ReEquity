"""Save setup keys to the app's .env, and track whether first-run setup is done.

bd ReEquity-bhp. The rules this module exists to keep:

* It writes the .env that ``services.config.env_loader`` already loads -- the
  LAST discovered file, because ``load_app_env(override=True)`` lets later files
  win -- or creates ``<repo>/.env`` when there is none. ``REEQUITY_ENV_FILE``
  names a different file (tests, throwaway runs).
* Comments, blank lines and every unrelated line are kept byte for byte; a
  changed key is rewritten in place, a new key is appended.
* The write is atomic (temp file in the same directory, then ``os.replace``)
  and the result is chmod 600. .env is gitignored (``.gitignore``).
* Values are never logged and never returned: results carry key NAMES only.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from services.config.env_loader import (
    _parse_env_line,
    discover_app_env_files,
    env_file_override,
)
from services.market_data.provider_factory import (
    IBKRSettingsError,
    get_ibkr_connection_settings,
)
from services.research.http_identity import USER_AGENT_VERSION

from .registry import KEYS_BY_NAME, SetupKey

#: Non-secret flag recorded in the same .env: "saved" or "skipped". While it is
#: neither, the first page load shows the setup prompt.
SETUP_STATUS_VAR = "REEQUITY_SETUP_STATUS"
STATUS_SAVED = "saved"
STATUS_SKIPPED = "skipped"
_DONE = {STATUS_SAVED, STATUS_SKIPPED}

_REPO_ROOT = Path(__file__).resolve().parents[3]


class EnvValueError(ValueError):
    """A value that cannot be written to a .env line safely."""


def target_env_file() -> Path:
    """The .env file a save writes to."""
    override = env_file_override()
    if override is not None:
        return override.resolve()
    discovered = discover_app_env_files()
    if discovered:
        return discovered[-1]
    return _REPO_ROOT / ".env"


def _quote(value: str) -> str:
    if any(ch in value for ch in "\r\n\0"):
        raise EnvValueError("must be a single line")
    if '"' not in value:
        return f'"{value}"'
    if "'" not in value:
        return f"'{value}'"
    raise EnvValueError("cannot contain both single and double quotes")


def write_env_values(path: str | Path, updates: Mapping[str, str]) -> None:
    """Set ``updates`` in the .env at ``path``, keeping every other line."""
    env_path = Path(path)
    rendered = {key: f"{key}={_quote(str(value))}" for key, value in updates.items()}

    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()

    written: set[str] = set()
    out: list[str] = []
    for line in lines:
        parsed = _parse_env_line(line)
        if parsed is not None and parsed[0] in rendered:
            key = parsed[0]
            prefix = "export " if line.strip().lstrip("\ufeff").startswith("export ") else ""
            out.append(prefix + rendered[key])
            written.add(key)
        else:
            out.append(line)
    for key, line in rendered.items():
        if key not in written:
            out.append(line)

    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=env_path.parent, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(out) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, env_path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    os.chmod(env_path, 0o600)


def normalize_value(key: SetupKey, raw: object) -> str:
    """The value to store for ``key``; raises EnvValueError when unusable."""
    value = str(raw).strip()
    if key.kind == "int":
        try:
            int(value)
        except ValueError:
            raise EnvValueError("must be a whole number") from None
    if key.choices and value not in key.choices:
        raise EnvValueError(f"must be one of {', '.join(key.choices)}")
    if key.name == "REEQUITY_USER_AGENT" and "@" in value and not any(c in value for c in " /()"):
        # A bare contact address becomes the conventional bot form SEC asks for.
        value = f"ReEquity/{USER_AGENT_VERSION} ({value})"
    _quote(value)
    return value


@dataclass
class SaveResult:
    """Key NAMES only -- never values."""

    path: str = ""
    saved: list[str] = field(default_factory=list)
    restart_required: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def save_setup_values(values: Mapping[str, object], path: str | Path | None = None) -> SaveResult:
    """Validate and save the non-blank ``values``; blank means "leave as is".

    Nothing is written when any value is invalid, so a typo in one field never
    half-applies the form. Saved keys are also set in ``os.environ`` so the
    consumers that read at call time see them without a restart.
    """
    env_path = Path(path) if path is not None else target_env_file()
    result = SaveResult(path=str(env_path))
    updates: dict[str, str] = {}
    for name, raw in values.items():
        key = KEYS_BY_NAME.get(name)
        if key is None:
            result.errors[name] = "is not a setup key"
            continue
        if raw is None or str(raw).strip() == "":
            continue
        try:
            updates[name] = normalize_value(key, raw)
        except EnvValueError as exc:
            result.errors[name] = str(exc)

    ibkr = {k: v for k, v in updates.items() if k.startswith("IBKR_")}
    if ibkr:
        try:
            get_ibkr_connection_settings({**os.environ, **ibkr})
        except IBKRSettingsError as exc:
            result.errors.setdefault("IBKR_PORT", str(exc))

    if result.errors or not updates:
        return result

    updates[SETUP_STATUS_VAR] = STATUS_SAVED
    write_env_values(env_path, updates)
    os.environ.update(updates)
    result.saved = [name for name in updates if name != SETUP_STATUS_VAR]
    result.restart_required = [name for name in result.saved if KEYS_BY_NAME[name].restart]
    return result


def first_run_pending() -> bool:
    """True until the setup form has been saved or skipped once."""
    return str(os.environ.get(SETUP_STATUS_VAR, "") or "").strip().lower() not in _DONE


def mark_setup_skipped(path: str | Path | None = None) -> None:
    """Record "Skip for now" so the prompt is not shown again."""
    if not first_run_pending():
        return
    env_path = Path(path) if path is not None else target_env_file()
    write_env_values(env_path, {SETUP_STATUS_VAR: STATUS_SKIPPED})
    os.environ[SETUP_STATUS_VAR] = STATUS_SKIPPED
