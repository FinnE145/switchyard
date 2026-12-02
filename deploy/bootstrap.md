# Bootstrap: hosting switchyard on `fe-pro`

One-time setup. Redeploys after this go through `deploy/deploy.sh`. **`~/SERVER.md` on `fe-pro` is authoritative** over anything assumed here; what is true on the box is in `/srv/fe-pro/services/switchyard.md`.

Since roadmap step O production has its own sign-in (sign up once, on the first visit, while no account exists); its mail key and origin go into `switchyard.env` by the step's `run-reviewed` script. Everything else answers 401 without one.

## 1. Point `switchyard.fmje.dev` at the tailnet IP (Finn, in Cloudflare)

In Cloudflare's DNS for `fmje.dev`, add an **A record** `switchyard` → `fe-pro`'s tailnet IP (`SERVER.md` has it), **DNS-only** (grey cloud, not proxied). The name is public but the address is CGNAT space that only routes inside the tailnet, so anyone off it resolves the name and then can't connect. Proxying it through Cloudflare's edge would trip the tripwire on the spot. From a tailnet device, `dig +short switchyard.fmje.dev` returns exactly the tailnet IP.

No redirect URI, webhook or callback is registered. Step G's public claude.ai endpoint adds its own (its tunnel and its auth).

## 2. Run the bootstrap script (Finn, as `finne`, on fe-pro)

The agent writes it to `/srv/fe-pro/review/switchyard-bootstrap.sh`, pinned to the commit it tested, and Finn runs it:

```bash
run-reviewed -s /srv/fe-pro/review/switchyard-bootstrap.sh
```

It is idempotent: a second run changes nothing. In order, it:

1. makes the account `switchyard` (2010), group first so the gid matches (SERVER.md *Accounts*: its own account because step G makes it reachable from the internet and whatever holds its answers can steer sessions). `finne` is not in its group;
2. makes `/srv/stacks/switchyard/` (`finne`, 755), clones this repo's `main` into `repo/` as `finne`, makes `data/` (`switchyard`, 750) and writes `switchyard.env` (`finne`, 600) from `deploy/switchyard.env.example`, which holds no secret;
3. makes `/var/backups/switchyard` (`switchyard`, 750) on the OS drive, installs `switchyard-backup.service` and `.timer` into `/etc/systemd/system/` and enables the timer (nightly `VACUUM INTO`, 30 days kept);
4. appends the Caddy site block below to `/srv/stacks/caddy/Caddyfile` (in place: it is bind-mounted as a single file), validates it, and reloads Caddy; a block that doesn't validate is taken out again;
5. adds `switchyard` to `stackctl`, so agent sessions can run `sudo stackctl switchyard ps|logs|restart`;
6. builds and starts the stack as `finne`, then checks it: every process is uid 2010 and the root filesystem is read-only, 45650 is bound on `127.0.0.1` only, `/health` answers 200 and `/api/projects` 401 both directly and through Caddy, `:443` is bound on the tailnet address only, and one backup run writes a non-empty file. A failed check stops the stack.

The Caddy block (**the `bind` line is the security boundary**; never widen it):

```caddyfile
switchyard.fmje.dev {
	bind <fe-pro tailnet IP>

	tls {
		dns cloudflare {env.CF_API_TOKEN}
	}

	reverse_proxy 127.0.0.1:45650
}
```

## 3. Check from a tailnet device

Browse to `https://switchyard.fmje.dev/health`: 200, `{"ok":true}`, with a Let's Encrypt certificate (a `curl: (60)` means the DNS-01 challenge hasn't completed: `docker logs caddy`). `https://switchyard.fmje.dev/api/projects` answers 401.
