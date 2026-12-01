# For the next `/flow harvest`

Not a phase file: notes for the flow skill (`FinnE145/Repo-setup`), raised at the next `/flow harvest`, settled with Finn there and then moved into the skill. Harvest clears each item once it has landed or been turned down.

What goes here: anything learned in this repo that other repos should start with (a rule, a trap, a better way to run a phase or a kind of work), and anything Finn asks to have raised at the next harvest. Strip nothing yet; harvest does that. Facts about this project stay in the repo's own docs.

Each note goes under a dated heading saying where it came from (the step and phase, or "Finn"), with a proposed home in the skill if one is obvious.

## 2026-12-01 — Finn, Implement (step B), model check
When a phase stops because the model isn't the one it wants (Plan and Verify want Opus, Implement wants Sonnet), end the turn with `mcp__ccd_turn__wrap_up` instead of "reply *switched*": `ask` names the model found and the one wanted, `blocked: true`, and two reply buttons whose labels are sent to the chat as Finn's message: **"Switched to Sonnet"** (or "Switched to Opus"), first, and **"Stay on Opus"** (or "Stay on Sonnet"), meaning carry on with the current model and never ask again this session. Not `AskUserQuestion`: that one is for mid-turn multiple-choice questions, can take several, doesn't put the answer in the chat, and offers "Other". `wrap_up` is the one with exactly one prompt and two buttons that send their text as a message. Proposed home: the *First action: check the model* section of `phases/plan.md`, `implement.md` and `verify.md`, replacing the "ask him to reply switched" sentence.
