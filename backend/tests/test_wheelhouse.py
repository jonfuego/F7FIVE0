"""The offline Python wheelhouse Setup ships (HQ f7-bundle-wheels, item 1).

scripts/build_wheelhouse.py fills installer/dist/wheels from requirements.lock;
install.ps1 installs from it with --no-index and falls back to the internet.
The PowerShell side cannot run here, so its contract is pinned by reading the
scripts; the Python side is exercised for real.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LOCK = REPO / "backend" / "requirements.lock"


def _load():
    spec = importlib.util.spec_from_file_location("build_wheelhouse", REPO / "scripts" / "build_wheelhouse.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wh = _load()


def _touch(folder: Path, *names: str) -> None:
    for n in names:
        (folder / n).write_bytes(b"")


def test_the_lock_resolves_to_the_windows_cpython_set():
    pins = wh.locked_requirements(LOCK.read_text(encoding="utf-8"))
    assert pins["fastapi"] and pins["psycopg-binary"] and pins["argon2-cffi"]
    # Windows-only pins are in, non-Windows ones are out.
    assert "colorama" in pins and "tzdata" in pins
    assert "uvloop" not in pins
    assert len(pins) > 40


def test_a_marker_line_and_a_plain_line_both_parse():
    text = (
        "alpha==1.0 \\\n    --hash=sha256:aa\n    # via x\n"
        "beta==2.0 ; sys_platform == 'win32' \\\n    --hash=sha256:bb\n"
        "gamma==3.0 ; sys_platform != 'win32' \\\n    --hash=sha256:cc\n"
        "Delta_Pkg==4.1 \\\n    --hash=sha256:dd\n"
    )
    assert wh.locked_requirements(text) == {"alpha": "1.0", "beta": "2.0", "delta-pkg": "4.1"}


def test_compare_reports_missing_wrong_version_and_extra(tmp_path):
    lock = "alpha==1.0 \\\n    --hash=sha256:aa\nbeta==2.0 \\\n    --hash=sha256:bb\n"
    _touch(tmp_path, "alpha-1.0-py3-none-any.whl", "gamma-9-py3-none-any.whl")
    missing, extra = wh.compare(lock, tmp_path)
    assert missing == ["beta==2.0"]
    assert extra == ["gamma==9"]
    _touch(tmp_path, "beta-1.0-py3-none-any.whl")  # right name, wrong version
    assert wh.compare(lock, tmp_path)[0] == ["beta==2.0"]


def test_compare_is_clean_for_a_complete_folder(tmp_path):
    lock = "alpha==1.0 \\\n    --hash=sha256:aa\nDelta_Pkg==4.1 \\\n    --hash=sha256:dd\n"
    _touch(tmp_path, "alpha-1.0-cp312-cp312-win_amd64.whl", "delta_pkg-4.1-py3-none-any.whl")
    assert wh.compare(lock, tmp_path) == ([], [])


def test_check_only_exit_codes(tmp_path):
    lock = tmp_path / "lock.txt"
    lock.write_text("alpha==1.0 \\\n    --hash=sha256:aa\n", encoding="utf-8")
    out = tmp_path / "wheels"
    assert wh.main(["--lock", str(lock), "--out", str(out), "--check-only"]) == 2
    _touch(out, "alpha-1.0-py3-none-any.whl")
    assert wh.main(["--lock", str(lock), "--out", str(out), "--check-only"]) == 0


def test_the_download_targets_windows_python_312_and_checks_hashes():
    args = wh.pip_download_args(LOCK, Path("out"))
    joined = " ".join(args)
    for flag in ("--require-hashes", "--only-binary=:all:", "--no-deps",
                 "--platform win_amd64", "--python-version 3.12", "--abi cp312"):
        assert flag in joined, flag


# --- the PowerShell side (read, not run) -----------------------------------
def _text(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_install_ps1_installs_from_the_bundled_wheels_with_no_index():
    s = _text("installer/install.ps1")
    assert '$wheelDir = Join-Path $SourceDir "wheels"' in s
    assert "--no-index --find-links" in s
    # Refuse even a hash-matching source archive in the offline folder.
    bundled_line = next(l for l in s.splitlines() if "--no-index --find-links" in l and "pipArgs" in l)
    assert "--only-binary=:all:" in bundled_line
    # Before either fallback path, say hash mismatch loudly instead of silently
    # exchanging a failed offline package for a downloaded one.
    fallback = s.index('if (-not $pipRes) { $pipRes = Invoke-PipLockInstall "online" }')
    failure = s.index('if ($pipRes.Rc -ne 0)', s.index('Invoke-PipLockInstall "bundled"'))
    assert failure < s.index('HASH MISMATCH POSSIBLE', failure) < fallback
    assert s.index('HASH MISMATCH cannot be ruled out', failure) < fallback
    # The hashed lock still governs the bundled install.
    assert s.count("--require-hashes -r") == 1
    # Online fallback when the folder is absent or the bundled install fails.
    assert 'Invoke-PipLockInstall "bundled"' in s and 'Invoke-PipLockInstall "online"' in s
    assert re.search(r"if \(-not \$pipRes\) \{ \$pipRes = Invoke-PipLockInstall \"online\" \}", s)


def test_the_online_install_keeps_its_timeouts_and_the_bundled_one_has_no_network_flags():
    s = _text("installer/install.ps1")
    bundled_line = next(l for l in s.splitlines() if "--no-index --find-links" in l and "pipArgs" in l)
    online_line = next(l for l in s.splitlines() if "--timeout 60 --retries 5" in l and "pipArgs" in l)
    assert "--timeout" not in bundled_line and "--no-index" not in online_line


def test_build_dist_builds_the_wheelhouse_and_setup_replaces_it_on_upgrade():
    b = _text("installer/build-dist.ps1")
    assert "build_wheelhouse.py" in b and '"wheels"' in b
    assert "[switch] $SkipWheels" in b and "if (-not $SkipWheels)" in b
    iss = _text("installer/F7FIVE0.iss")
    assert 'Name: "{app}\\wheels"' in iss
