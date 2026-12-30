"""The suite never reads the owner's real .env.

A test that boots the app calls load_app_env(), which copies every key in the
discovered .env files into os.environ for the rest of the run. In the owner's
checkout that file holds real keys and the saved SEC contact, so one boot
turned every later "sends the default User-Agent" assertion red -- and only
there, because agent worktrees have no .env. tests/conftest.py points
REEQUITY_ENV_FILE at a file that does not exist; this pins that.
"""

from __future__ import annotations

from services.config.env_loader import discover_app_env_files, load_app_env


def test_no_real_env_file_is_discovered(repo_root):
    found = discover_app_env_files()
    assert found == [], f"the suite would load {found}"
    assert (repo_root / ".env").resolve() not in found
    assert (repo_root / "Live" / ".env").resolve() not in found


def test_loading_the_app_env_sets_nothing(monkeypatch):
    import os

    before = dict(os.environ)
    load_app_env(override=True)
    added = {k for k in os.environ if k not in before}
    changed = {k for k in before if os.environ.get(k) != before[k]}
    for key in added:
        monkeypatch.delenv(key, raising=False)
    assert not added and not changed, f"load_app_env changed {sorted(added | changed)}"
