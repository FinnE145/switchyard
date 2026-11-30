# For the next `/flow harvest`

Not a phase file: notes for the flow skill (`FinnE145/Repo-setup`), raised at the next `/flow harvest`, settled with Finn there and then moved into the skill. Harvest clears each item once it has landed or been turned down.

What goes here: anything learned in this repo that other repos should start with (a rule, a trap, a better way to run a phase or a kind of work), and anything Finn asks to have raised at the next harvest. Strip nothing yet; harvest does that. Facts about this project stay in the repo's own docs.

Each note goes under a dated heading saying where it came from (the step and phase, or "Finn"), with a proposed home in the skill if one is obvious.

## 2026-11-30 — setup

- **`docker-fe-pro`'s `deploy.sh` and `bootstrap.md` assume a laptop checkout deploying over `ssh fe-pro`.** With the main checkout on fe-pro (as here and in desk-bridge), the deploy is Finn's raw command run on the box, and Finn's global rule is that commands for him carry no `ssh` wrapper. Setup rewrote both by hand: `deploy.sh` runs on fe-pro with no ssh and no backup pull, `bootstrap.md` gives raw commands. Proposed home: `modules/docker-fe-pro/files/deploy/`, a variant keyed on the `fe-pro` module's "where the checkout lives" answer.
- **`docker-fe-pro`'s backup pull to the laptop is Symr's habit, not a default.** Finn (2026-11-30): he doesn't usually pull backups to the laptop; SERVER.md's OS-drive backups are the norm. Proposed home: the module's "What setup asks" could default to no pull.
- **The `fe-pro` module's laptop-side read command uses `ssh fe-pro`**, which is Tailscale SSH and waits for browser approval; agents use `fe-pro-agent` (Finn's global CLAUDE.md). Proposed home: `modules/fe-pro/MODULE.md`, `{{READ_HOW}}` for the laptop.
- **A new service's port must be checked against what's listening, not only SERVER.md's index.** 45680 looked free in the index but desk-bridge's configurator holds it (and 45681, 45690). Setup checked `ss -ltn` and `/srv/fe-pro/*.md` and `services/*.md` (`fe-home-migration-plan.md` reserves 45600/45601). Finn's convention (2026-11-30): a service takes **456x0**, with **456x1** for its second port (dev, or a second listener); only when none is free, 457xx. Proposed home: `modules/docker-fe-pro/MODULE.md`, "What setup asks", the container port.
