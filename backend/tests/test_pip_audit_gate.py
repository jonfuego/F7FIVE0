"""Scope controls for scripts/pip_audit_gate.py (Checker BLOCKER on c5ce956).

An exception in backend/pip-audit-exceptions.txt is only valid for its own package, the exact
locked version, its advisory id (or alias) and until its expiry. Each test runs the gate's real
`main()` against the shipped exceptions file and the real lock, with a synthetic pip-audit
report, so drift in any one of the four fails here.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import subprocess
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "pip_audit_gate.py"
LOCK = ROOT / "backend" / "requirements.lock"
EXC = ROOT / "backend" / "pip-audit-exceptions.txt"

PILLOW_ID = "CVE-2026-137940"
PILLOW_ALIAS = "GHSA-rr9w-vmjp-9cg9"


def _load():
    spec = importlib.util.spec_from_file_location("pip_audit_gate_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _locked(name: str) -> str:
    m = re.search(rf"^{re.escape(name)}==([^\s\\]+)", LOCK.read_text(encoding="utf-8"), re.M | re.I)
    assert m, f"{name} is not in {LOCK}"
    return m.group(1)


def _run(monkeypatch, capsys, deps, today="2026-12-24"):
    """Run the gate with `deps` as pip-audit's `dependencies`. Returns (exit_code, output)."""
    gate = _load()

    class FakeDate(dt.date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(today)

    gate.dt = types.SimpleNamespace(date=FakeDate)
    report = json.dumps({"dependencies": deps})
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout=report, stderr=""),
    )
    try:
        gate.main()
        code = 0
    except SystemExit as exc:
        code = 0 if exc.code in (0, None) else 1
        if isinstance(exc.code, str):
            print(exc.code)
    out = capsys.readouterr()
    return code, out.out + out.err


def _pillow(version="13.0.0", vid=PILLOW_ID, aliases=(PILLOW_ALIAS,), name="pillow"):
    return [
        {
            "name": name,
            "version": version,
            "vulns": [{"id": vid, "aliases": list(aliases), "fix_versions": []}],
        }
    ]


def test_lock_pins_the_version_the_exception_is_for():
    assert _locked("pillow") == "13.0.0"


def test_control_pillow_at_the_locked_version_passes(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0"))
    assert code == 0, out


def test_control_pillow_matches_by_its_alias_too(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0", vid="PYSEC-2026-1", aliases=(PILLOW_ID,)))
    assert code == 0, out


@pytest.mark.parametrize("version", ["13.0.1", "13.1.0", "12.3.0", "14.0.0"])
def test_a_different_pillow_version_is_not_excepted(monkeypatch, capsys, version):
    code, out = _run(monkeypatch, capsys, _pillow(version))
    assert code == 1, out
    assert "pillow" in out.lower()


@pytest.mark.parametrize("name", ["some-other-lib", "pillow-simd", "Pillow-Extras"])
def test_the_pillow_id_on_another_package_is_not_excepted(monkeypatch, capsys, name):
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0", name=name))
    assert code == 1, out


def test_the_package_name_is_matched_case_and_separator_insensitively(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0", name="Pillow"))
    assert code == 0, out


def test_another_advisory_in_pillow_is_not_excepted(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0", vid="CVE-2026-999999", aliases=("GHSA-aaaa-bbbb-cccc",)))
    assert code == 1, out


def test_a_second_advisory_beside_the_excepted_one_still_fails(monkeypatch, capsys):
    deps = _pillow("13.0.0")
    deps[0]["vulns"].append({"id": "CVE-2026-999999", "aliases": [], "fix_versions": []})
    code, out = _run(monkeypatch, capsys, deps)
    assert code == 1, out
    assert "CVE-2026-999999" in out


def test_the_exception_covers_its_last_day_and_not_the_next(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0"), today="2027-01-06")
    assert code == 0, out
    code, out = _run(monkeypatch, capsys, _pillow("13.0.0"), today="2027-01-07")
    assert code == 1, out
    assert "EXPIRED" in out


def test_a_clean_report_passes(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, [{"name": "pillow", "version": "13.0.0", "vulns": []}])
    assert code == 0, out


def test_shipped_exceptions_record_package_exact_version_id_and_expiry():
    gate = _load()
    entries = gate.load_exceptions()
    assert entries, "the shipped file should list the Pillow exception"
    for e in entries:
        assert e.package == "pillow"
        assert e.version == "13.0.0"
        assert e.advisory == PILLOW_ID
        assert e.expires == dt.date(2027, 1, 6)


def _parse(line):
    gate = _load()
    return gate.parse_exceptions(line)


GOOD = "CVE-2026-1 | pillow==13.0.0 | reason | 2027-01-06"


def test_parse_accepts_the_four_field_line():
    (e,) = _parse(GOOD)
    assert (e.advisory, e.package, e.version, e.expires) == ("CVE-2026-1", "pillow", "13.0.0", dt.date(2027, 1, 6))


@pytest.mark.parametrize(
    "line",
    [
        "CVE-2026-1 | reason | 2027-01-06",  # the old three-field line has no package or version
        "CVE-2026-1 | pillow | reason | 2027-01-06",  # no version
        "CVE-2026-1 | pillow>=13.0.0 | reason | 2027-01-06",  # a range, not an exact pin
        "CVE-2026-1 | pillow==13.* | reason | 2027-01-06",
        "CVE-2026-1 | pillow~=13.0 | reason | 2027-01-06",
        "CVE-2026-1 | ==13.0.0 | reason | 2027-01-06",  # no package
        "CVE-2026-1 | pillow==13.0.0 | reason | 2027-01-07",  # after the hard cap
        "CVE-2026-1 | pillow==13.0.0 | reason | soon",
    ],
)
def test_parse_rejects_an_unscoped_or_malformed_line(line):
    with pytest.raises((ValueError, SystemExit)):
        _parse(line)
