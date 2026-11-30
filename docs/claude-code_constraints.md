# Claude Code constraints

Hard limits of Claude Code that features must be designed around. Measured or documented facts only, each dated.

## Documented, not yet measured (read in Anthropic's docs, 2026-11-26 to 2026-11-30)

Gathered by the planning chat (`docs/Planning/origin-handoff.md` §11). Step A's spike confirms or corrects them; move each one to a measured section, with its date, once it has been checked.

- **Hooks** fire the same events in the terminal, IDE extensions, the desktop app and cloud sessions. Events include SessionStart/End, UserPromptSubmit, Stop, StopFailure, PreToolUse, PostToolUse, PostToolBatch, Notification, PermissionRequest, MessageDisplay. Every hook gets `session_id`, `transcript_path`, `cwd`, `permission_mode`. Notification types include `permission_prompt`, `idle_prompt`, `agent_needs_input`, `agent_completed`. Stop gets `last_assistant_message` and can block (`decision: "block"`, or exit 2). (code.claude.com/docs/en/hooks)
- **HTTP hooks** POST the hook's JSON to a URL; default timeout 600 s; a non-2xx or connection failure is a non-blocking error unless `onFailure: "block"`. (same)
- **`"async": true`** command hooks run in the background (timeout not enforced; output delivered next turn). **`"asyncRewake": true`** wakes Claude on exit 2 **even when the session is idle**; its timeout **is** enforced. (same)
- **SessionStart** can return `additionalContext` (≤10,000 chars) and runs again on resume (`source: "resume"`). (same)
- **PreToolUse can answer AskUserQuestion**: `permissionDecision: "allow"` plus `updatedInput` with `answers`. PermissionRequest hooks can return allow/deny. (same)
- **Agent view** (`claude agents`, research preview) lists background sessions; `claude agents --json --all` gives `state` (working/blocked/done/failed/stopped), `status`, `waitingFor`. No documented non-interactive way to send a reply. Background sessions survive closing the terminal and sleep; a reboot stops them; an unattached idle session's process stops after about an hour (pin to keep it). (code.claude.com/docs/en/agent-view)
- **The desktop app's Code sidebar** only lists sessions created in the app; CLI sessions don't appear (GitHub issues #22723, #43786, #58670).
- **Mods** work in the CLI and the desktop app's Code tab, and can draw panes and bands with tabs, buttons and text fields; they run with full user permissions, not sandboxed. (code.claude.com/docs/en/plugins/mods/overview)
- **Channels**: an MCP server (stdio subprocess) pushes `notifications/claude/channel` events into a running session; events queue and are processed in order; it can relay permission prompts. Custom channels need `--dangerously-load-development-channels` plus a confirmation during the research preview; the flag is ignored with `-p`. (code.claude.com/docs/en/channels-reference)
- **Remote Control** lets you continue local sessions from another device; they still run on your machine. (code.claude.com/docs/en/remote-control)

## Measured

Nothing yet.
