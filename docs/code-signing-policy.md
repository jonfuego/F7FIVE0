# F7FIVE0 code signing policy

This page describes how the F7FIVE0 Windows installer is signed, who signs it,
what gets signed, and how anyone can reproduce the build. It is the policy page
that SignPath Foundation requires for an open source signing project.

Free code signing provided by [SignPath.io](https://about.signpath.io),
certificate by [SignPath Foundation](https://signpath.org).

Status: F7FIVE0 is applying to SignPath Foundation. Until signing is
switched on, releases ship an unsigned Setup.exe (see "How builds are produced"
below). The release notes say whether that release's Setup.exe is signed; the
workflow says "signed" only after it has checked that the file SignPath returned
carries a Valid Authenticode signature, and otherwise fails the release.

## Team roles

F7FIVE0 has one maintainer, who holds every role:

- Committers and reviewers: [Jon Fourneau (@jonfuego)](https://github.com/jonfuego).
  Changes from anyone else arrive as pull requests and are reviewed by the
  maintainer before they are merged.
- Approvers: [Jon Fourneau (@jonfuego)](https://github.com/jonfuego). Every
  signing request is approved by hand in SignPath, one release at a time.

The maintainer's GitHub and SignPath accounts use multi-factor authentication.

## Privacy

This program will not transfer any information to other networked systems
unless specifically requested by the user or the person installing or
operating it. [PRIVACY.md](../PRIVACY.md) lists each outside service F7FIVE0
can contact, what it sends, and how to turn it off. Setup shows the same
policy before it installs anything and asks whether to check GitHub for
updates.

## Project

- Project: F7FIVE0, a self-hosted media server for Windows.
- Source: https://github.com/jonfuego/F7FIVE0 (public, Unlicense / public domain).
- Maintainer and signer of record: Jon Fourneau (the sole maintainer).

## Who signs

Authenticode signing of the Windows installer is performed by SignPath
Foundation on behalf of the project. The maintainer does not hold the private
key. SignPath holds the certificate and performs the signing operation inside
its service. No signing private key, certificate, or key password is stored in
this repository or anywhere in the build environment.

The Android release key is a separate matter and is NOT covered by SignPath. The
Android APK is signed locally by the maintainer with a key that never leaves the
maintainer's machine and is never uploaded to GitHub or CI. See the release
notes in `scripts/release-apk.ps1` and `.github/workflows/release.yml`.

## What is signed

- `F7FIVE0-Setup-<version>.exe`, the Inno Setup installer produced by the
  release workflow. This is the only artifact submitted to SignPath.

The following are published but are NOT Authenticode signed:

- The release zip (`F7FIVE0-<version>.zip`), which is a plain archive of the
  same payload for operators who prefer a manual install.
- The Android APKs, which carry their own Android app signature (see above).

Every published release also ships integrity material so downloads can be
verified independently of any signature:

- `SHA256SUMS.txt`, SHA-256 checksums of the Setup.exe and the zip.
- CycloneDX software bills of materials: `sbom-backend.cdx.json` (from the
  hash-pinned backend lock), `sbom-web.cdx.json` (web app), and
  `sbom-mobile.cdx.json` (mobile app).
- The matching source of the ffmpeg that Setup carries (GPLv3):
  `ffmpeg-<version>.tar.xz`, the official FFmpeg release archive pinned in
  `installer/downloads.manifest.psd1`. The build checks that its own version is
  the version of the bundled `ffmpeg.exe` before anything is signed or
  published, and the release is not published without it.

## How builds are produced

Builds are produced by a GitHub Actions workflow, not on a developer machine,
so the path from public source to signed binary is auditable:

- Workflow: `.github/workflows/release.yml`, four jobs (`prepare`, `build`,
  `sign`, `publish`), all running on the GitHub-hosted `windows-latest` runner.
  Only the `sign` job can read the SignPath token, and it runs no build tool;
  the `build` job runs the build tools and cannot read the token or write to
  the repository.
- Trigger: pushing a `v*` tag (a real release) or a manual `workflow_dispatch`
  (a test build that is never published).
- Every `uses:` action in the workflow is pinned to a full 40-character commit
  SHA, so the toolchain is fixed.
- The backend is installed only from `backend/requirements.lock`, an exact,
  hash-pinned resolution, with `pip install --require-hashes`.
- Every file the installer downloads at install time is pinned to an exact
  version, an immutable URL, and a SHA-256 in
  `installer/downloads.manifest.psd1`.

Order of operations:

1. `prepare`: work out the version and copy the phone APK(s) out of the draft
   release.
2. `build`: build the web bundle and assemble the install payload
   (`installer/build-dist.ps1`), compile `F7FIVE0-Setup-<version>.exe` with
   Inno Setup, and upload that file as a workflow artifact before anything
   else runs. Then check the ffmpeg source archive against the bundled
   `ffmpeg.exe` (hash, the archive's own version, the version `ffmpeg.exe`
   prints), create the release zip, and upload Setup.exe, the zip, the source
   archive and the checksums as the release artifact. Only after that do the
   three CycloneDX SBOMs get made (their tools pull unpinned packages, so they
   run last) and go up as an artifact of their own. Inno Setup and the SBOM
   tools are pinned to exact versions.
3. `sign` (release tags, or a manual run with "sign" ticked): submit that
   artifact to SignPath with SignPath's own GitHub action, which proves to
   SignPath that this workflow built the file. The signing request is approved
   by hand in SignPath. The job then checks that the file that came back has a
   valid signature from the pinned signer (`SIGNPATH_EXPECTED_SUBJECT`); any
   failure stops the run and nothing is published.
4. `publish` (release tags only): check the signature again, check that the
   ffmpeg source archive is in the release set, put the signed Setup.exe in
   place, write `SHA256SUMS.txt` over the Setup.exe and the zip, and upload
   everything to the release.

When no `SIGNPATH_API_TOKEN` secret is configured, step 3 is skipped and the
release ships an unsigned installer, unless the repository variable
`SIGNING_REQUIRED` is `true`: then a tag build without the token stops instead.

## How to reproduce a build

Anyone can reproduce the unsigned installer locally from a clean checkout at the
release tag. Signing is the only step that cannot be reproduced outside
SignPath, by design, because it needs the private key SignPath holds.

Prerequisites: Windows, Node.js 20 or newer, Python 3.12, and Inno Setup 6
(`winget install JRSoftware.InnoSetup`).

```powershell
git clone https://github.com/jonfuego/F7FIVE0
cd F7FIVE0
git checkout v<version>
pwsh .\installer\build-dist.ps1 -Version <version> -Compile
```

This writes `installer\Output\F7FIVE0-Setup-<version>.exe` and a
`SHA256SUMS.txt` next to it, plus a `SHA256SUMS.txt` over the assembled payload
in `installer\dist\`.

The build is not bit-for-bit reproducible, so do not expect the SHA-256 of a
local Setup.exe to equal the published one. The published Setup.exe carries the
Authenticode signature, which changes the file and its hash, and the
installer records the time each payload file was built. What you can compare is
the source: the release tag, the pinned toolchain in the workflow, the
hash-pinned backend lock and the pinned downloads manifest. The payload sums in
`installer\dist\SHA256SUMS.txt` show which files went into a build.

## Switching signing on

When SignPath Foundation approves the project, the maintainer:

1. Creates the GitHub environment `signing` with a deployment rule that lets
   tags `v*` only, adds the `SIGNPATH_API_TOKEN` secret to that environment
   (not to the repository: a repository secret reaches a workflow edited on any
   branch; the token is that of a SignPath CI user that can only submit
   requests on this project), and adds the `SIGNPATH_ORGANIZATION_ID`,
   `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_SIGNING_POLICY_SLUG` and
   `SIGNPATH_EXPECTED_SUBJECT` variables to the repository. The subject is the
   certificate subject SignPath shows for the project; the release fails if a
   file comes back signed by anyone else, and signing does not start without it.
   Every release request waits for the maintainer's approval in SignPath: approve
   only a request whose origin shows this repository, the `refs/tags/v<version>`
   ref and the release commit; deny any request nobody started.
2. Sets the repository variable `SIGNING_REQUIRED` to `true`, so a release tag
   can never publish an unsigned installer if the secret is later removed.
3. Optionally, to watch the whole path before the first real tag: allow the
   branch for the `signing` environment and point the
   `SIGNPATH_SIGNING_POLICY_SLUG` variable at a test signing policy first, then
   run a manual build with "sign" ticked. The tag rule refuses that run, by
   design, until the branch is allowed.
4. Puts the subject where both update checks read it. The API reads
   `update_signer_subject` (`backend/app/config.py`), but `installer/update.ps1`
   reads only `UPDATE_SIGNER_SUBJECT` from the installed `.env`, and an existing
   `.env` never picks up a new `.env.example` line. So set the config default
   and `.env.example`, and in `install.ps1` add `UPDATE_SIGNER_SUBJECT` to
   `$want` and to the fill-when-blank keys passed to `Merge-EnvFile`, so new
   installs and upgrades get it in `.env` (a value an admin set is kept). Until then Admin > Updates accepts an uploaded Setup.exe only
   by the published checksum.
5. Removes the "not code-signed yet" notes from `README.md` and `INSTALL.md`.

## Reporting

Suspected misuse of the signing certificate, or a signed binary that does not
match a public tag, should be reported by opening an issue on the repository.
