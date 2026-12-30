# PulseClip AI — Windows x64 release channel

## Repository
Create a GitHub repository **PulseClipAI**. Initial README is convenient (initial commit).
Public repository: source code and release assets become public; visitors can use updates without login.
Private repository: source and assets remain private; the unauthenticated updater cannot access the private Releases. Do not paste passwords or personal access tokens into app settings.
A separate public release repository with scoped publish credentials can be configured later if source must remain private.

Only source files and synthetic test assets belong in Git, not recordings, profiles, model caches, logs containing private data, API keys, or the user's local history.

## First release
1. Upload the source tree, including hidden `.github/workflows/windows-release.yml`.
2. The first main push containing the workflow starts the Windows build. Actions → PulseClip Windows x64 → Run workflow with publish unchecked is also available for test-only builds.
3. Review successful test and packaged self-test steps, and download the temporary artifact for a Windows smoke install. Verify on a real PC before distributing widely.
4. Run workflow with publish checked (or explicitly push a tag exactly matching `pulseclip/__init__.py`, e.g. `v0.35.0`). Build/test/packaging must succeed before publishing. The workflow creates all files in a draft before making it latest; an existing tag/release is not overwritten.
5. Users download `PulseClipAI_Setup_x64.exe` once. The installer uses a ready-built onedir x64 application, not local Python compilation. FFmpeg/Tesseract/VLC are checked and installed as necessary from WinGet. An optional AST model still uses its separate script and installation.
6. In-app updater uses the generated `https://github.com/OWNER/REPO/releases/latest/download/release_feed.json`.
   Every new release with a greater version exposes a manifest and binary ZIP. The app checks at launch (option can be disabled), asks before staging/starting installation, checks exact size, SHA-256, per-file hashes, ZIP paths and version. GitHub redirects are limited to the configured repository's release paths and GitHub asset CDN. No automatic execution without the user's action.
7. For future releases bump the version in `pulseclip/__init__.py`, installer scripts and release notes; run the workflow. Retained version folders allow rollback (close the application, run Restore_Previous_Version.bat). Windows Apps & Features removal preserves recorded videos, local data and models.

## Scope and limitations
- Source distribution can still build via Install_or_Update.bat; binary update/installer requires successful Windows CI.
- GitHub Actions build uses Windows Server 2022 x64, which is not the user's physical Windows 11 PC. NVENC, live VLC, actual Dota match and AST quality still require real hardware testing.
- Installer is not Authenticode-signed. SHA-256 over GitHub HTTPS gives integrity and repository-bound transport, not independent publisher identity. Never bypass Windows security warnings. A trusted code-signing certificate/managed signing service is a separate task.
- Workflow runs on main version/workflow changes, when manually requested or on an explicit version tag; no scheduled paid jobs, no purchases, no external publishing except a requested release.
- The release channel is compiled into the binary package by `make_binary_release.py`. The source ZIP does not embed an active endpoint. No GitHub release or workflow run is confirmed before a repository is connected and Actions succeeds.
