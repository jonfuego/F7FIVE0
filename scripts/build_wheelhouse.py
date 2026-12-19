#!/usr/bin/env python3
"""Build the offline Python wheelhouse that Setup ships (installer\\dist\\wheels).

Downloads every package pinned in backend/requirements.lock as a Windows x64,
CPython 3.12 wheel, checking each against the lock's SHA-256 (pip's
--require-hashes), then checks the folder holds exactly the packages the lock
needs on that platform. install.ps1 installs from it with --no-index, so a
fresh install needs no PyPI access for the backend and is not at the mercy of
a slow or blocked connection.

    python scripts/build_wheelhouse.py --lock backend/requirements.lock --out installer/dist/wheels

Exit code 0 only when the download succeeded and the folder matches the lock.
Run on any host with pip; the target is fixed by the flags below, not by the host.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# The Python Setup installs (installer/downloads.manifest.psd1) on 64-bit Windows.
TARGET_PLATFORM = "win_amd64"
TARGET_PYTHON = "3.12"
TARGET_ABI = "cp312"
TARGET_ENV = {
    "sys_platform": "win32",
    "platform_system": "Windows",
    "os_name": "nt",
    "platform_machine": "AMD64",
    "platform_python_implementation": "CPython",
    "implementation_name": "cpython",
    "python_version": TARGET_PYTHON,
    "python_full_version": "3.12.10",
}

_REQ_LINE = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;\\]+)\s*(?:;\s*(?P<marker>[^\\]*?))?\s*\\?\s*$")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _marker_applies(marker: str | None) -> bool:
    if not marker or not marker.strip():
        return True
    try:
        from packaging.markers import Marker
    except ImportError:  # pip carries its own copy
        from pip._vendor.packaging.markers import Marker  # type: ignore
    return bool(Marker(marker.strip()).evaluate(TARGET_ENV))


def locked_requirements(lock_text: str) -> dict[str, str]:
    """{normalized name: version} for every pin that applies to the target."""
    pins: dict[str, str] = {}
    for line in lock_text.splitlines():
        if not line or line[0] in " #\t-":
            continue
        m = _REQ_LINE.match(line)
        if not m:
            continue
        if _marker_applies(m.group("marker")):
            pins[normalize(m.group("name"))] = m.group("version")
    return pins


def wheel_pins(folder: Path) -> dict[str, str]:
    """{normalized name: version} for the wheels in `folder`."""
    found: dict[str, str] = {}
    for f in folder.glob("*.whl"):
        parts = f.name[: -len(".whl")].split("-")
        if len(parts) < 5:
            continue
        found[normalize(parts[0])] = parts[1]
    return found


def compare(lock_text: str, folder: Path) -> tuple[list[str], list[str]]:
    """(missing, unexpected) as `name==version` strings; both empty is a match."""
    want, have = locked_requirements(lock_text), wheel_pins(folder)
    missing = [f"{n}=={v}" for n, v in sorted(want.items()) if have.get(n) != v]
    extra = [f"{n}=={v}" for n, v in sorted(have.items()) if want.get(n) != v]
    return missing, extra


def pip_download_args(lock: Path, out: Path) -> list[str]:
    return [
        sys.executable, "-m", "pip", "download",
        "--disable-pip-version-check", "--no-input", "--progress-bar", "off",
        "--only-binary=:all:", "--no-deps", "--require-hashes",
        "--platform", TARGET_PLATFORM, "--python-version", TARGET_PYTHON,
        "--implementation", "cp", "--abi", TARGET_ABI,
        "--timeout", "60", "--retries", "5",
        "-r", str(lock), "-d", str(out),
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lock", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--check-only", action="store_true",
                    help="skip the download; only compare the folder with the lock")
    args = ap.parse_args(argv)

    lock_text = args.lock.read_text(encoding="utf-8")
    args.out.mkdir(parents=True, exist_ok=True)
    if not args.check_only:
        rc = subprocess.call(pip_download_args(args.lock, args.out))
        if rc != 0:
            print(f"pip download failed ({rc})", file=sys.stderr)
            return rc
    missing, extra = compare(lock_text, args.out)
    if missing or extra:
        for item in missing:
            print(f"missing from the wheelhouse: {item}", file=sys.stderr)
        for item in extra:
            print(f"not in the lock: {item}", file=sys.stderr)
        return 2
    total = sum(f.stat().st_size for f in args.out.glob("*.whl"))
    print(f"wheelhouse ok: {len(wheel_pins(args.out))} wheels, {total / 1024 / 1024:.1f} MB in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
