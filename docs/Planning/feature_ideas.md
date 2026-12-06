# Switchyard — Feature ideas

The loose backlog the roadmap draws from. **Ideas, not commitments** — nothing here is ordered or decided. When one is picked up it becomes a lettered step in `roadmap.md` and is removed from here.

From the planning chat (`origin-handoff.md` §10, 2026-11-30):

- **A mod pane** in each session showing its tasks, with action buttons (mods work in the desktop app's Code tab; they're not sandboxed). Step A (2026-12-01) measured that a mod pane can fetch from fe-pro's tailnet address, in an SSH session and in a local G14 one: the fetch runs where the session's engine runs.
- **Channels** as a fallback for waking sessions (path 2).
- **Answering the question tool from the board** (PreToolUse + `updatedInput`).
- **A GitHub Action check** on roadmap files.
- **MQTT summary topic + desk dashboard widget** — e.g. "4 waiting · ~25 min · 2 at desk", glance only, no interaction (the desk dashboard's glance-not-triage rule). The widget belongs to the desk dashboard project; this repo would only publish the topic. Possibly a roadmap step later, depending on how much this repo must change.
- **Flow-side verify improvements** from the first answer of the chat, not yet decided: a per-feature record of what's been proven at which commit (S4), verify reordered (all autonomous work first, one batched human round, one fix pass with targeted tests, one full suite + mutation run at the end), batching requested changes into one fix pass. Probably belongs to the flow skill (inside the plugin), possibly folded into E.
- **Fresh session per verify round** from S4's record instead of resuming the old one. Finn chose to resume for now (contexts stay below ~30%, so the cache miss is acceptable) and wants to try real sessions before deciding.

From step C's plan (2026-12-06):

- **Projects for folders outside git.** C gives a session in a folder outside any git repo no project; Finn may want that changed later.

## Dropped

Recorded so they aren't re-proposed.

- **"Sitting mode"** (walk through filtered tasks one after another) — dropped by Finn: the filtered list is enough.
