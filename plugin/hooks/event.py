# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""The Switchyard hook: one script behind every hook event.

Usage (from hooks.json): uv run --script event.py <HookEventName>, the hook's
JSON on stdin.

Invariants: stdlib only, so `uv` runs it with nothing to install. It sends
only the fields docs/specs/plugin-skeleton-C.md lists, so command text, file
contents, tool output and prompt text beyond one line never leave the machine.
It never prints, queues or logs the token, and never prints an exception's
text. It always exits 0: a hook that fails must not slow or break a session.
"""

import http.client
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

HOOKS = {
    "SessionStart": "session_start", "UserPromptSubmit": "prompt", "Stop": "stop",
    "Notification": "notification", "SessionEnd": "session_end",
    "PreToolUse": "tool_start", "PostToolUse": "tool_end", "MessageDisplay": "line",
    # PermissionRequest fires when the prompt appears, about 6 s before the
    # Notification does; Interrupt is the only hook that fires when Finn presses
    # Escape (no Stop follows). Interrupt is new in Claude Code 2.1.337.
    "PermissionRequest": "permission", "Interrupt": "interrupt",
}
#: Sent through the queue; everything else is sent once and dropped.
LASTING = frozenset({"session_start", "prompt", "wake", "stop", "notification", "session_end",
                     "permission", "interrupt"})

#: Commands sent as `command` (matched against the whole command). The server
#: holds the same list and drops anything else; a test keeps them identical.
COMMAND_WHITELIST = [
    re.compile(r"run-reviewed( -s)? /srv/fe-pro/review/[A-Za-z0-9._-]+\.sh"),
]

#: Seconds the whole run may spend on the network, per hook. SessionStart is
#: synchronous (its hook timeout is 5), SessionEnd gets 1.5 from Claude Code.
BUDGET = {"session_start": 3.0, "session_end": 1.0}
DEFAULT_BUDGET = 5.0
CONNECT_TIMEOUT = 2.0
# macOS's own root certificates. python.org's Python on a Mac trusts nothing
# until its "Install Certificates" step is run, so every HTTPS send there read
# as unreachable (the Mac, 2026-12-08); `uv` picks that Python when it is
# installed. The file is root-owned, and loading it only adds roots: the
# certificate and the hostname are still checked.
MAC_ROOTS = "/etc/ssl/cert.pem"
READ_TIMEOUT = 5.0

QUEUE_MAX_AGE = 7 * 24 * 3600
QUEUE_MAX_FILES = 1000
#: A claimed file this old belongs to a run that was killed mid-send.
CLAIM_STALE = 60
TRANSCRIPT_TAIL = 256 * 1024

# What the sends and the queue report. A status (int) is the server's answer.
UNREACHABLE = "unreachable"

START_LINES = {
    "off": "Switchyard is off for this repo.",
    "not_set_up": "Switchyard is on but failed to start: this machine has no server URL or token set.",
    UNREACHABLE: "Switchyard is on but failed to reach the server; events are queued.",
    401: "Switchyard is on but failed to sign in: the server refused this machine's token.",
    403: "Switchyard is on but failed to register this session: this machine's token can't write sessions.",
}

# The desktop app never shows `systemMessage` (measured 2026-12-08), so there
# the session saying it is the only way Finn hears of it.
TELL_FINN = (" Tell the user this in one line at the start of your first reply,"
             " and use in-chat mode.")


def utcnow():
    return datetime.now(timezone.utc)


def stamp(moment):
    """UTC to the millisecond: a short turn's prompt and stop fall in one
    second, and their async hooks reach the server in either order."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000)


def cut(text, limit):
    return text[:limit]


# -- configuration ------------------------------------------------------------

def read_config(env):
    """(server url, token, machine); the first two None when not set up. The
    URL must be http(s): urllib-style schemes such as file: are never followed."""
    url = (env.get("CLAUDE_PLUGIN_OPTION_SERVER_URL") or "").strip().rstrip("/")
    token = (env.get("CLAUDE_PLUGIN_OPTION_TOKEN") or "").strip()
    machine = (env.get("CLAUDE_PLUGIN_OPTION_MACHINE") or "").strip() or socket.gethostname()
    parts = urlsplit(url)
    if not token or parts.scheme not in ("http", "https") or not parts.hostname:
        return None, None, machine
    return url, token, machine


def opted_out(env):
    return (env.get("SWITCHYARD") or "").strip().lower() == "off"


def queue_dir(env):
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(base, "switchyard-queue")


# -- what an event carries -----------------------------------------------------

def first_line(text):
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def last_line(text):
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()
    return ""


def relative(path, cwd):
    """`path` relative to `cwd` when it is inside it, else as given."""
    try:
        full, base = os.path.normpath(path), os.path.normpath(cwd)
        if os.path.commonpath([full, base]) == base:
            return os.path.relpath(full, base)
    except (ValueError, TypeError):
        pass
    return path


def label_for(tool, tool_input, cwd):
    """A short description of what a tool is doing, or "" for none. Only the
    fields named here are read, so nothing else in tool_input can leave."""
    if not isinstance(tool_input, dict):
        return ""

    def text(key):
        value = tool_input.get(key)
        return value if isinstance(value, str) else ""

    if tool in ("Read", "Edit", "Write"):
        path = text("file_path")
        return cut(relative(path, cwd) if path else "", 200)
    if tool == "NotebookEdit":
        path = text("notebook_path")
        return cut(relative(path, cwd) if path else "", 200)
    if tool in ("Grep", "Glob"):
        return cut(text("pattern"), 200)
    if tool == "WebFetch":
        try:
            return cut(urlsplit(text("url")).hostname or "", 200)
        except ValueError:
            return ""
    if tool in ("Bash", "Agent", "Task"):
        return cut(text("description"), 200)
    return ""


def kept_command(tool, tool_input):
    """The Bash command only when it is whitelisted, else None."""
    if tool != "Bash" or not isinstance(tool_input, dict):
        return None
    command = tool_input.get("command")
    if isinstance(command, str) and any(p.fullmatch(command) for p in COMMAND_WHITELIST):
        return command
    return None


def git(cwd, *args):
    """git's output, or None when git is missing, fails or is slow. Run with
    -C and nothing else from the environment: the plugin only reads."""
    try:
        done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True,
                              timeout=2, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def normalize_remote(url):
    """(identity, name) for a remote URL, or None when it can't be read as one.
    The scp form (git@github.com:Owner/Repo.git) and https read the same."""
    url = url.strip()
    scheme = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(.*)$", url)
    if scheme:
        host, _, path = scheme.group(1).partition("/")
    else:
        host, colon, path = url.partition(":")
        if not colon or "/" in host:
            return None
    host = host.rpartition("@")[2]
    if scheme and re.fullmatch(r".*:\d+", host):
        host = host.rpartition(":")[0]
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4].rstrip("/")
    if not host or not path:
        return None
    return "git:" + host.lower() + "/" + path.lower(), path.rpartition("/")[2]


def project_of(cwd, machine):
    """{"identity", "name"} for the folder's repo, or None outside git."""
    if not cwd:
        return None
    top = git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return None
    origin = git(cwd, "remote", "get-url", "origin")
    found = normalize_remote(origin) if origin else None
    if found:
        identity, name = found
    else:
        identity = "local:" + machine + ":" + top
        name = os.path.basename(top.rstrip("/\\")) or top
    return {"identity": cut(identity, 512), "name": cut(name, 200)}


def title_of(transcript_path):
    """Claude Code's own title for the session, from the tail of the transcript
    (undocumented format, docs/claude-code_constraints.md): the last custom-title
    entry, else the last ai-title. None when there is none or it can't be read."""
    if not isinstance(transcript_path, str) or not transcript_path:
        return None
    try:
        with open(transcript_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - TRANSCRIPT_TAIL))
            data = fh.read()
        lines = data.decode("utf-8", errors="replace").splitlines()
        if size > TRANSCRIPT_TAIL:
            lines = lines[1:]  # the first line is cut in the middle
    except OSError:
        return None
    custom = ai = None
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "custom-title" and isinstance(entry.get("customTitle"), str):
            custom = entry["customTitle"]
        elif entry.get("type") == "ai-title" and isinstance(entry.get("aiTitle"), str):
            ai = entry["aiTitle"]
    title = custom if custom else ai
    return cut(title, 200) if title else None


def build_event(hook, data, env, machine, now):
    """The event to send for this hook, or None. Reads only the fields below."""
    name = HOOKS.get(hook)
    session_id = data.get("session_id")
    if name is None or not isinstance(session_id, str) or not session_id:
        return None
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else ""
    event = {"session_id": session_id, "event": name, "at": stamp(now)}

    if name == "tool_start" or name == "tool_end":
        tool = data.get("tool_name")
        if not isinstance(tool, str) or not tool:
            return None
        event["tool"] = cut(tool, 200)
        if name == "tool_start":
            tool_input = data.get("tool_input")
            event["label"] = label_for(tool, tool_input, cwd)
            command = kept_command(tool, tool_input)
            if command is not None:
                event["command"] = command
        return event
    if name == "line":
        delta = data.get("delta")
        text = last_line(delta) if isinstance(delta, str) else ""
        if not text:
            return None
        event["text"] = cut(text, 300)
        return event

    if name == "prompt":
        prompt = data.get("prompt") if isinstance(data.get("prompt"), str) else ""
        if prompt.lstrip().startswith("<task-notification>"):
            # A rewake or a finished background command: not Finn, so not presence.
            event["event"] = "wake"
        else:
            event["prompt_line"] = cut(first_line(prompt), 200)
    elif name == "session_start":
        event["source"] = cut(str(data.get("source") or ""), 20)
    elif name == "stop":
        tasks = data.get("background_tasks")
        event["background"] = sum(
            1 for t in tasks if isinstance(t, dict) and t.get("status") == "running"
        ) if isinstance(tasks, list) else 0
    elif name == "notification":
        event["notification_type"] = cut(str(data.get("notification_type") or ""), 100)
    elif name == "session_end":
        event["reason"] = cut(str(data.get("reason") or ""), 100)

    # Every lasting event registers the session if it is the first to arrive.
    event["machine"] = cut(machine, 100)
    event["surface"] = cut(env.get("CLAUDE_CODE_ENTRYPOINT") or "", 100)
    event["folder"] = cut(cwd, 1024)
    event["project"] = project_of(cwd, machine)
    if event["event"] in ("session_start", "prompt", "wake", "stop"):
        title = title_of(data.get("transcript_path"))
        if title:
            event["title"] = title
    return event


# -- sending ---------------------------------------------------------------------

def post(url, token, event):
    """POST one event; the status, or UNREACHABLE for a connection failure or
    timeout. A redirect is never followed: the token must go to the configured
    host and nowhere else."""
    parts = urlsplit(url)
    conn = None
    try:
        if parts.scheme == "https":
            conn = http.client.HTTPSConnection(parts.hostname, parts.port,
                                               timeout=CONNECT_TIMEOUT, context=tls_context())
        else:
            conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=CONNECT_TIMEOUT)
        conn.connect()
        conn.sock.settimeout(READ_TIMEOUT)
        conn.request("POST", parts.path.rstrip("/") + "/api/events",
                     body=json.dumps(event).encode("utf-8"),
                     headers={"Authorization": "Bearer " + token,
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        response.read()
        return response.status
    except (OSError, http.client.HTTPException):
        return UNREACHABLE
    finally:
        if conn is not None:
            conn.close()


def tls_context():
    """The default checks, plus macOS's roots on a Mac."""
    context = ssl.create_default_context()
    if sys.platform == "darwin" and os.path.exists(MAC_ROOTS):
        context.load_verify_locations(MAC_ROOTS)
    return context


def sent(status):
    return isinstance(status, int) and 200 <= status < 300


# -- the queue -------------------------------------------------------------------

def enqueue(directory, event):
    """Write the event whole under a temporary name, then rename it into place,
    so a flush never reads half of one. Names sort oldest first."""
    os.makedirs(directory, exist_ok=True)
    name = "%020d-%s" % (time.time_ns(), secrets.token_hex(4))
    temporary = os.path.join(directory, name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(event, fh)
    os.rename(temporary, os.path.join(directory, name + ".json"))


def _queued_at(name):
    """Seconds since the epoch at which a queue file was written (its name's
    leading digits); 0 for a name that isn't ours, which then ages out."""
    digits = name.split("-", 1)[0]
    return int(digits) / 1e9 if digits.isdigit() else 0


def prune(directory, now):
    """Delete what is past 7 days, then the oldest beyond 1,000 files; put back
    a claim whose sender was killed."""
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return
    live = []
    for name in names:
        path = os.path.join(directory, name)
        try:
            if name.endswith(".json"):
                # Its age is the name's: the time it was queued. The file's own
                # mtime moves with every claim, so a failing event would never age out.
                if now - _queued_at(name) > QUEUE_MAX_AGE:
                    os.remove(path)
                else:
                    live.append(path)
            elif name.endswith((".sending", ".tmp")) and now - os.stat(path).st_mtime > CLAIM_STALE:
                if name.endswith(".sending"):
                    os.rename(path, path[:-len(".sending")] + ".json")
                else:
                    os.remove(path)
        except OSError:
            continue
    for path in live[:max(0, len(live) - QUEUE_MAX_FILES)]:
        try:
            os.remove(path)
        except OSError:
            pass


def flush(directory, url, token, deadline):
    """Send the queue oldest first; None when it is all sent, else the first
    problem (UNREACHABLE or a status). A sender claims a file by renaming it, so
    two hooks running at once never send one event twice."""
    problem = None
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith(".json"))
    except OSError:
        return None
    for name in names:
        if time.monotonic() > deadline:
            return problem or UNREACHABLE
        path = os.path.join(directory, name)
        claimed = path[:-len(".json")] + ".sending"
        try:
            os.rename(path, claimed)
        except OSError:
            # Another hook claimed it first. Its claim is its own: never touch it.
            continue
        try:
            os.utime(claimed)  # the claim's age is what recovery looks at
            with open(claimed, encoding="utf-8") as fh:
                event = json.load(fh)
        except (OSError, ValueError):
            # Unreadable: deleted, since it would never become sendable.
            _remove(claimed)
            continue
        status = post(url, token, event)
        if sent(status):
            _remove(claimed)
        elif status in (401, 403):
            # It would never succeed; the next session start says why.
            _remove(claimed)
            return problem or status
        elif isinstance(status, int) and 400 <= status < 500:
            _remove(claimed)
            problem = problem or status
        else:
            # Unreachable, 5xx, or a redirect (a wrong URL): keep it and stop.
            _release(claimed, path)
            return problem or status
    return problem


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _release(claimed, path):
    try:
        os.rename(claimed, path)
    except OSError:
        pass


def within(seconds, work):
    """Run `work` for at most `seconds`; its result, or UNREACHABLE if it was
    still going. A DNS lookup ignores socket timeouts, so the limit has to be
    outside the call. The abandoned thread dies with the process."""
    box = []

    def run():
        try:
            box.append(work())
        except Exception:
            box.append(UNREACHABLE)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    return box[0] if box else UNREACHABLE


# -- the run -----------------------------------------------------------------------

def start_output(problem):
    """SessionStart's JSON for a problem, or None when all is well."""
    if problem is None:
        return None
    note = START_LINES.get(
        problem, "Switchyard is on but failed to register this session: server error (%s)." % problem)
    return {"systemMessage": note,
            "hookSpecificOutput": {"hookEventName": "SessionStart",
                                   "additionalContext": note + TELL_FINN}}


def run(hook, data, env):
    """Handle one hook; returns the JSON to print, or None."""
    starting = hook == "SessionStart"
    if opted_out(env):
        return start_output("off") if starting else None
    url, token, machine = read_config(env)
    if url is None:
        return start_output("not_set_up") if starting else None
    now = utcnow()
    event = build_event(hook, data, env, machine, now)
    if event is None:
        return None
    name = event["event"]
    budget = BUDGET.get(name, DEFAULT_BUDGET)
    if name not in LASTING:
        within(budget, lambda: post(url, token, event))
        return None
    directory = queue_dir(env)
    try:
        # The queue first: being killed mid-send loses nothing.
        enqueue(directory, event)
        prune(directory, time.time())
    except OSError:
        # No queue to fall back on: send once, and say so if it was refused.
        problem = within(budget, lambda: _status_problem(post(url, token, event)))
        return start_output(problem) if starting else None
    problem = within(budget, lambda: flush(directory, url, token, time.monotonic() + budget))
    return start_output(problem) if starting else None


def _status_problem(status):
    return None if sent(status) else status


def main(argv):
    try:
        hook = argv[1]
        data = json.load(sys.stdin)
        output = run(hook, data if isinstance(data, dict) else {}, os.environ)
        if output is not None:
            sys.stdout.write(json.dumps(output))
        sys.stdout.flush()
    except Exception:
        # A hook must never break a session, and an exception's text could
        # carry a URL or a path: nothing is printed.
        pass
    # Not `return`: an abandoned network thread must not keep the process alive.
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv)
