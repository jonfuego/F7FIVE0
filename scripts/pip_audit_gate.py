#!/usr/bin/env python3
"""CI gate: audit the hashed backend lock and fail on any advisory that is not
listed (and unexpired) in backend/pip-audit-exceptions.txt.

Runs pip-audit against backend/requirements.lock (the fully pinned, hashed
resolution the build and installer consume) and compares the findings to the
reviewed exception list. Exits non-zero on any finding that is not excepted,
or whose exception has expired.

An exception is bound to the advisory id, the package and the exact locked version
(`ID | package==version | reason | date`); a version bump or the same id on another
package is not excepted.

pip-audit is expected on PATH (CI installs it in an isolated step, e.g.
`pipx install pip-audit`); it is never added to the backend's runtime deps.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import shutil
import subprocess
import sys
import typing

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOCK = ROOT / "backend" / "requirements.lock"
EXC = ROOT / "backend" / "pip-audit-exceptions.txt"
# Spec cap: no exception may be dated later than this.
HARD_EXPIRY = dt.date(2027, 1, 6)


def _norm(name: str) -> str:
    """PEP 503 package name: case and runs of - _ . do not matter."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


class PipException(typing.NamedTuple):
    advisory: str
    package: str  # normalised
    version: str  # exact locked version
    expires: dt.date


_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\d+(?:\.\d+)*(?:(?:a|b|rc|\.post|\.dev)\d+)*)$")


def parse_exceptions(text: str) -> list[PipException]:
    """Parse the exceptions text into entries. Raises ValueError on a bad line.

    One per line: ADVISORY_ID | package==exact.version | reason | YYYY-MM-DD
    """
    out: list[PipException] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 4:
            raise ValueError(
                "pip-audit-exceptions.txt: expected 'ID | package==version | "
                f"reason | YYYY-MM-DD', got: {raw!r}"
            )
        advid, pin, reason, expiry = parts
        if not advid or not reason:
            raise ValueError(f"pip-audit-exceptions.txt: id and reason are required: {raw!r}")
        m = _PIN.match(pin)
        if not m:
            raise ValueError(
                f"pip-audit-exceptions.txt: {advid}: scope must be an exact "
                f"'package==version' pin, got {pin!r}"
            )
        try:
            when = dt.date.fromisoformat(expiry)
        except ValueError:
            raise ValueError(f"pip-audit-exceptions.txt: bad date for {advid}: {expiry!r}") from None
        if when > HARD_EXPIRY:
            raise ValueError(
                f"pip-audit-exceptions.txt: {advid} expiry {expiry} is after "
                f"the hard cap {HARD_EXPIRY.isoformat()}"
            )
        out.append(PipException(advid.upper(), _norm(m.group(1)), m.group(2), when))
    return out


def load_exceptions() -> list[PipException]:
    """Parse the shipped exceptions file."""
    if not EXC.exists():
        return []
    try:
        return parse_exceptions(EXC.read_text(encoding="utf-8"))
    except ValueError as exc:
        sys.exit(str(exc))


def audit_cmd() -> list[str]:
    exe = shutil.which("pip-audit")
    if exe:
        return [exe]
    return [sys.executable, "-m", "pip_audit"]


def evaluate(report: dict, exceptions: list[PipException], today: dt.date) -> list[str]:
    """Return the problems: a finding is excepted only when the advisory id (or an
    alias), the package, the exact version and the date all match an entry."""
    problems: list[str] = []
    for dep in report.get("dependencies", []):
        name = _norm(str(dep.get("name", "")))
        version = str(dep.get("version", ""))
        for vuln in dep.get("vulns", []):
            vid = str(vuln.get("id", "")).upper()
            ids = {vid} | {str(a).upper() for a in vuln.get("aliases", [])}
            named = [e for e in exceptions if e.advisory in ids]
            if not named:
                problems.append(f"{dep['name']} {version}: {vid} (not excepted)")
                continue
            scoped = [e for e in named if e.package == name and e.version == version]
            if not scoped:
                approved = ", ".join(f"{e.package}=={e.version}" for e in named)
                problems.append(
                    f"{dep['name']} {version}: {vid} (an exception names it, but only "
                    f"for {approved}; re-review)"
                )
                continue
            live = [e for e in scoped if e.expires >= today]
            if not live:
                problems.append(
                    f"{dep['name']} {version}: {vid} "
                    f"(exception {scoped[0].advisory} EXPIRED {scoped[0].expires.isoformat()})"
                )
    return problems


def main() -> None:
    if not LOCK.exists():
        sys.exit(f"lock not found: {LOCK}")
    proc = subprocess.run(
        [*audit_cmd(), "--no-deps", "-r", str(LOCK), "--format", "json"],
        capture_output=True,
        text=True,
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.stderr.write(proc.stdout + "\n" + proc.stderr + "\n")
        sys.exit("pip-audit produced no JSON (see output above)")

    problems = evaluate(report, load_exceptions(), dt.date.today())
    if problems:
        print("pip-audit gate FAILED:")
        for p in problems:
            print(f"  {p}")
        sys.exit(1)
    print("pip-audit gate OK: no findings outside the unexpired exception list.")


if __name__ == "__main__":
    main()
