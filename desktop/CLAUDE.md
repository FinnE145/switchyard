# desktop/ — the Tauri desktop shell (laptop sessions)

The desktop shell wraps the same web UI the server serves and adds what a browser can't: the terminal page, and opening the Claude app or copying a prompt for start-session actions (`docs/design.md` §3.5, §4; roadmap step M). It is built and run on Finn's Windows laptop (the G14), from the clone at `C:\Users\finne\Projects\switchyard`; the macOS build is decided in step M. **Laptop sessions work in this folder** (and the docs it touches); everything else (`server/`, `plugin/`, `web/`, `deploy/`, `tools/`, `tests/`) is changed and tested in the fe-pro checkout.

The root `CLAUDE.md` applies here too, except what it says only for fe-pro: *Commands* (the venv, pytest, the dev port), *fe-pro* (sudo, reading `/srv/fe-pro/` directly) and the `.claude/settings.json` note. From the laptop, read the box's files with `ssh fe-pro-agent "cat /srv/fe-pro/SERVER.md"` (and `/srv/fe-pro/services/switchyard.md` once it exists). Always `fe-pro-agent`, never `fe-pro`: plain `fe-pro` is Tailscale SSH and waits for Finn's browser approval.

## Laptop (Windows)
- **The Claude desktop app is MSIX-packaged**: writes to AppData, HKCU or the certificate store from your shell tools are silently redirected and nothing else sees them. Never install a toolchain or library under AppData. Persistent settings (`setx`, registry) go to me as commands for the app's Terminal panel or a normal terminal, which aren't redirected.
- **Write edit scripts to a file with the file tool and run that**: through the shell tool's heredocs, a `\0` came out as a real NUL and made git treat a source file as binary, a `\n` became a real newline inside a string literal, and apostrophes broke the quoting twice.
- **Python's text mode rewrites every line ending of a CRLF file** (`open().read()` folds `\r\n`, and a stray `\r\r\n` into two lines; `write()` puts back `\n`). Read and write bytes, or check `git diff --stat` for a whole-file change before committing.

## Commands
- **Build / run / test:** none yet — step M records them here, each with a measured time.

## Git
This checkout shares the repo with fe-pro's (root `CLAUDE.md`, *Git Workflow*):
- pull the branch before starting a phase;
- a step's branch is pushed at the end of Plan, after asking;
- push again only when I say, so the other machine can pull.
