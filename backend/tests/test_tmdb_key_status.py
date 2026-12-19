"""Setup's finish page asks the backend whether a TMDB key exists on a rerun
(HQ f7-tmdb-line-after-rerun): .env alone cannot tell once a key is saved in
Admin > Metadata. The PowerShell side is pinned by reading it; the CLI is run."""
from __future__ import annotations

from pathlib import Path

from app import cli
from app.config import settings
from app.services import tmdb_key

INSTALL = Path(__file__).resolve().parents[2] / "installer" / "install.ps1"


def _reset(monkeypatch, env_key: str, saved: str):
    monkeypatch.setattr(settings, "tmdb_api_key", env_key)
    monkeypatch.setattr(tmdb_key, "saved", lambda db=None: saved)


def test_status_none_when_neither_env_nor_admin_has_a_key(monkeypatch, capsys):
    _reset(monkeypatch, "", "")
    assert cli.main(["tmdb-key-status"]) == 0
    assert capsys.readouterr().out.strip() == "none"


def test_status_set_for_an_env_key_or_a_key_saved_in_admin(monkeypatch, capsys):
    _reset(monkeypatch, "abc123", "")
    assert cli.main(["tmdb-key-status"]) == 0
    assert capsys.readouterr().out.strip() == "set"
    _reset(monkeypatch, "", "saved-in-admin")
    assert cli.main(["tmdb-key-status"]) == 0
    assert capsys.readouterr().out.strip() == "set"


def test_status_never_prints_the_key(monkeypatch, capsys):
    _reset(monkeypatch, "SECRET-ENV-KEY", "SECRET-ADMIN-KEY")
    cli.main(["tmdb-key-status"])
    out = capsys.readouterr()
    assert "SECRET" not in out.out + out.err


def test_the_finish_page_no_longer_skips_the_tmdb_line_on_a_rerun():
    s = INSTALL.read_text(encoding="utf-8").replace("\r\n", "\n")
    # The old rule: only a fresh install could print the line.
    assert 'if (-not $IsUpgrade -and -not (Get-EnvValue "TMDB_API_KEY")) {' not in s
    # A rerun asks the backend; a fresh install still reads .env.
    assert "app.cli tmdb-key-status" in s
    assert "if ($tmdbMissing) {" in s
    assert "Next: add a free TMDB key for movie and show posters and descriptions." in s
