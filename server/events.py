"""Session events from the plugin: validating them and applying them.

Invariants: runs no SQL (it calls db.py) and decides no identity (auth.py
resolves the request; this module only asks `auth.allowed`). Activity (the
running tool and the live text) lives only in the `Activity` map below, in
memory: it is never passed to db.py, never logged and so never in a backup.
The map is correct because production runs one uvicorn worker (CLAUDE.md Hard
rules). The command whitelist here is a copy of the plugin's; a test holds the
two identical.
"""

import re
import threading
from datetime import datetime, timedelta, timezone

from server import auth, db

LASTING = ("session_start", "prompt", "wake", "stop", "notification", "session_end",
           "permission", "interrupt")
ACTIVITY = ("tool_start", "tool_end", "line")
EVENTS = LASTING + ACTIVITY

#: Commands the server will keep when a tool_start sends one. Anything else is
#: dropped on arrival, whatever the plugin sent: the plugin trims too, but a
#: command is the one field that can hold a secret, so both ends check.
COMMAND_WHITELIST = [
    re.compile(r"run-reviewed( -s)? /srv/fe-pro/review/[A-Za-z0-9._-]+\.sh"),
]

#: The state each lasting event sets (notification is handled apart).
STATE_OF = {"session_start": "waiting", "prompt": "working", "wake": "working",
            "stop": "waiting", "session_end": "ended", "permission": "needs_permission",
            "interrupt": "waiting"}
#: These bring a shelved or hidden project back; stop, notification and
#: session_end don't, so an old session closing can't undo Finn putting it away.
REVIVES = ("session_start", "prompt", "wake")

FUTURE_SLACK = timedelta(minutes=5)
SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,100}")


class Invalid(Exception):
    pass


def _string(data, key, limit, required=False):
    """A string of at most `limit` characters; None when absent or empty."""
    value = data.get(key)
    if value is None:
        if required:
            raise Invalid(key)
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise Invalid(key)
    if required and not value:
        raise Invalid(key)
    return value or None


def _stamp(moment):
    """An event time: UTC to the millisecond, always three digits, so the
    stored times order as strings. Whole seconds weren't enough: a short turn's
    prompt and stop share a second, and their async hooks arrive in either order."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000)


def _when(value, now):
    """The event's time, as `_stamp` writes it. It must carry its zone (a naive
    time can't be ordered against the others); one more than five minutes
    ahead of the server's clock is clamped to now, so a wrong clock can't pin
    a session's state in the future."""
    if not isinstance(value, str):
        raise Invalid("at")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise Invalid("at") from None
    if moment.tzinfo is None:
        raise Invalid("at")
    moment = moment.astimezone(timezone.utc)
    if moment > now + FUTURE_SLACK:
        moment = now
    return _stamp(moment)


def _project(data):
    project = data.get("project")
    if project is None:
        return None
    if not isinstance(project, dict):
        raise Invalid("project")
    return {"identity": _string(project, "identity", 512, required=True),
            "name": _string(project, "name", 200, required=True)}


def parse(data, now):
    """The event as a validated dict, or None. Only the fields the spec lists
    are read; anything else in the body is ignored and never stored."""
    if not isinstance(data, dict):
        return None
    try:
        name = data.get("event")
        if name not in EVENTS:
            raise Invalid("event")
        session_id = data.get("session_id")
        if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
            raise Invalid("session_id")
        event = {"event": name, "session_id": session_id, "at": _when(data.get("at"), now)}
        if name in LASTING:
            event.update(
                machine=_string(data, "machine", 100), surface=_string(data, "surface", 100),
                folder=_string(data, "folder", 1024), title=_string(data, "title", 200),
                project=_project(data))
        if name == "session_start":
            _string(data, "source", 20)
        elif name == "prompt":
            event["prompt_line"] = _string(data, "prompt_line", 200)
        elif name == "stop":
            background = data.get("background", 0)
            if (not isinstance(background, int) or isinstance(background, bool)
                    or not 0 <= background <= 100_000):
                raise Invalid("background")
            event["background"] = background
        elif name == "notification":
            event["notification_type"] = _string(data, "notification_type", 100)
        elif name == "session_end":
            _string(data, "reason", 100)
        elif name in ("tool_start", "tool_end"):
            event["tool"] = _string(data, "tool", 200, required=True)
            if name == "tool_start":
                event["label"] = _string(data, "label", 200) or ""
                event["command"] = _kept_command(data.get("command"))
        elif name == "line":
            event["text"] = _string(data, "text", 300, required=True)
    except Invalid:
        return None
    return event


def _kept_command(command):
    """The command if it is a string matching the whitelist, else None. A
    wrong type is dropped too: the event still succeeds."""
    if isinstance(command, str) and any(p.fullmatch(command) for p in COMMAND_WHITELIST):
        return command
    return None


class Activity:
    """Each session's current activity, by its database id; memory only."""

    def __init__(self):
        self._lock = threading.Lock()
        self._by_session = {}

    def get(self, session_id):
        """A copy of the entry (`tool`, `line`, `background`), or None."""
        with self._lock:
            entry = self._by_session.get(session_id)
            return None if entry is None else {
                "tool": None if entry["tool"] is None else dict(entry["tool"]),
                "line": None if entry["line"] is None else dict(entry["line"]),
                "background": entry["background"]}

    def _entry(self, session_id):
        return self._by_session.setdefault(
            session_id, {"tool": None, "line": None, "background": 0})

    def tool_start(self, session_id, tool, label, command, at):
        with self._lock:
            running = {"name": tool, "label": label, "started_at": at}
            if command is not None:
                running["command"] = command
            self._entry(session_id)["tool"] = running

    def tool_end(self, session_id, tool):
        with self._lock:
            entry = self._by_session.get(session_id)
            if entry is not None and entry["tool"] is not None and entry["tool"]["name"] == tool:
                entry["tool"] = None

    def line(self, session_id, text, at):
        with self._lock:
            self._entry(session_id)["line"] = {"text": text, "at": at}

    def stop(self, session_id, background):
        with self._lock:
            entry = self._entry(session_id)
            entry["background"] = background
            entry["tool"] = None

    def clear_tool(self, session_id):
        with self._lock:
            entry = self._by_session.get(session_id)
            if entry is not None:
                entry["tool"] = None

    def clear_line(self, session_id):
        with self._lock:
            entry = self._by_session.get(session_id)
            if entry is not None:
                entry["line"] = None

    def remove(self, session_id):
        with self._lock:
            self._by_session.pop(session_id, None)


def _may_write(principal, project_id, project_creator, session_creator):
    """The write check for a session: in a project, the project's creator is
    the one the "own" area compares with; with no project, the session's."""
    if project_id is None:
        return auth.allowed(principal, "write", None, session_creator)
    return auth.allowed(principal, "write", project_id, project_creator)


def apply(conn, principal, event, activity):
    """Apply a parsed event. Returns "ok" or "forbidden" (nothing written)."""
    if event["event"] in LASTING:
        return _apply_lasting(conn, principal, event, activity)
    return _apply_activity(conn, principal, event, activity)


def _register(conn, principal, event):
    """(session id, its project id) for the session this event belongs to, made
    if it is new; None when the principal may not write it."""
    row = db.find_session(conn, event["session_id"])
    if row is not None:
        allowed = _may_write(principal, row["project_id"], row["project_creator"],
                             row["created_by_token_id"])
        return (row["id"], row["project_id"]) if allowed else None
    project = event["project"]
    project_id = None
    if project is not None and (found := db.find_project_by_identity(
            conn, project["identity"])) is not None:
        if not auth.allowed(principal, "write", found["id"], found["created_by_token_id"]):
            return None
        project_id = found["id"]
    elif not auth.allowed_anywhere(principal, "write"):
        # A new project, or no project: any area that reaches write may make one.
        return None
    elif project is not None:
        project_id = db.ensure_project(conn, project["identity"], project["name"],
                                       principal.token_id)
    session_id = db.ensure_session(
        conn, event["session_id"], project_id, event["machine"], event["folder"],
        event["surface"], event["title"], principal.token_id)
    return session_id, project_id


def _apply_lasting(conn, principal, event, activity):
    registered = _register(conn, principal, event)
    if registered is None:
        return "forbidden"
    session_id, project_id = registered
    name, at = event["event"], event["at"]
    db.touch_session(conn, session_id, at, event["surface"], event["title"])
    state = STATE_OF.get(name)
    if name == "notification" and event["notification_type"] == "permission_prompt":
        state = "needs_permission"
    if state is not None:
        db.set_session_state(conn, session_id, state, at)
    if name == "prompt":
        db.record_prompt(conn, session_id, at, event["prompt_line"])
    if name in REVIVES and project_id is not None:
        db.revive_project(conn, project_id)
    if name == "stop":
        activity.stop(session_id, event["background"])
    elif name in ("prompt", "wake"):
        activity.clear_line(session_id)
    elif name == "interrupt":
        # Escape stops the turn with no Stop after it: the tool never finishes.
        activity.clear_tool(session_id)
    elif name == "session_end":
        activity.remove(session_id)
    return "ok"


def _apply_activity(conn, principal, event, activity):
    row = db.find_session(conn, event["session_id"])
    if row is None:
        # Activity carries no registration fields, so it can't make a session.
        return "ok"
    if not _may_write(principal, row["project_id"], row["project_creator"],
                      row["created_by_token_id"]):
        return "forbidden"
    name = event["event"]
    if name in ("tool_start", "tool_end"):
        # Approving a permission prompt fires no hook; the approved tool's
        # PostToolUse (or the next tool's PreToolUse) is the first sign the
        # session is working again. Lost with the event if the server is
        # down, which the turn's Stop then corrects.
        db.resume_after_permission(conn, row["id"], event["at"])
    if name == "tool_start":
        activity.tool_start(row["id"], event["tool"], event["label"], event["command"],
                            event["at"])
    elif name == "tool_end":
        activity.tool_end(row["id"], event["tool"])
    else:
        activity.line(row["id"], event["text"], event["at"])
    return "ok"
