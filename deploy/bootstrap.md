# Bootstrap: hosting switchyard on `fe-pro`

One-time setup, run by hand. Deliberately not a script: most of this is Finn's to do, and a repeatable script that silently re-did it would be dangerous. Redeploys after this go through `deploy/deploy.sh`.

**`~/SERVER.md` on `fe-pro` is authoritative** over anything assumed here — check it first, and add this service to it when done. Every command below is run by Finn, as `finne`, in a shell already on fe-pro. Roadmap step B is the first deploy and finishes this file (its app checks, and anything the server turns out to need).

## 1. Point `switchyard.fmje.dev` at the tailnet IP

In Cloudflare's DNS for `fmje.dev`, add an **A record** `switchyard` → `fe-pro`'s tailnet IP (`SERVER.md` has it), **DNS-only** (grey cloud, not proxied). The name is public but the address is CGNAT space that only routes inside the tailnet, so anyone off it resolves the name and then can't connect — proxying it through Cloudflare's edge would trip the tripwire on the spot. Confirm from a tailnet device that `dig +short switchyard.fmje.dev` returns exactly the tailnet IP.

No redirect URI, webhook or callback is registered yet. Step G's public claude.ai endpoint adds its own (its tunnel and its auth), the way tasksmcp did (`/srv/fe-pro/services/tasksmcp.md`).

## 2. Make the `switchyard` account (uid 2010)

Its own account rather than `svc` (SERVER.md, *Accounts*, reasons 1 and 3; Finn, 2026-11-30). Group first, so the gid matches:

```bash
sudo groupadd --system --gid 2010 switchyard && sudo useradd --system --uid 2010 --gid 2010 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin switchyard
```

Then add its row to SERVER.md's *Accounts* table (and bump "next" to 2011).

## 3. Create `/srv/stacks/switchyard`

The one privileged step for the stack — `/srv/stacks` is root-owned. The stack directory (code, compose, env file) is `finne`'s, so deploys need no `sudo`; `data/` belongs to `switchyard`, so the service can write nothing else.

```bash
sudo mkdir -p /srv/stacks/switchyard && sudo chown 1000:1000 /srv/stacks/switchyard && sudo install -d -o switchyard -g switchyard -m 750 /srv/stacks/switchyard/data
```

## 4. Clone the repo

```bash
git clone https://github.com/FinnE145/switchyard.git /srv/stacks/switchyard/repo
```

## 5. Write `switchyard.env`

```bash
cp /srv/stacks/switchyard/repo/deploy/switchyard.env.example /srv/stacks/switchyard/switchyard.env && chmod 600 /srv/stacks/switchyard/switchyard.env
```

Then edit it by hand — fresh secrets, never a dev checkout's.

## 6. Set up the backup timer

```bash
sudo install -d -o switchyard -g switchyard -m 750 /var/backups/switchyard
```

```bash
sudo cp /srv/stacks/switchyard/repo/deploy/switchyard-backup.service /srv/stacks/switchyard/repo/deploy/switchyard-backup.timer /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now switchyard-backup.timer
```

Confirm with `systemctl list-timers switchyard-backup.timer`.

## 7. Build and start the container

```bash
cd /srv/stacks/switchyard/repo/deploy && docker compose up -d --build
```

## 8. Add the Caddy site block

In `/srv/stacks/caddy/Caddyfile`, add — **the `bind` line is the security boundary**; never widen it:

```caddyfile
switchyard.fmje.dev {
	bind <fe-pro tailnet IP>

	tls {
		dns cloudflare {env.CF_API_TOKEN}
	}

	reverse_proxy 127.0.0.1:45650
}
```

Then `cd /srv/stacks/caddy && docker compose restart caddy`. Confirm `ss -ltn` on the box shows `:443` bound to the tailnet IP — **not** `0.0.0.0` or `*`.

## 9. Verify

From a tailnet device, browse to `https://switchyard.fmje.dev/health` and confirm it returns 200 with a Let's Encrypt certificate (a `curl: (60)` means the DNS-01 challenge hasn't completed — `docker logs caddy`). Step B adds what to look at in the app itself.

Finally, add the service's row to the index in `~/SERVER.md` and write `/srv/fe-pro/services/switchyard.md` (what is true on the box and not in this repo), then commit them in `/srv/fe-pro`.
