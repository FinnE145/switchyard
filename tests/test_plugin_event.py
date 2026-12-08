"""The plugin's hook script (plugin/hooks/event.py): what it sends, how it
queues, what it prints at start. The network is a fake `post`; git is real."""

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import threading
import time

import pytest

ROOT = pathlib.Path(__file__).parent.parent
PLUGIN = ROOT / "plugin"
TOKEN = "sy_TOKEN-SENTINEL-71"


def _load():
    spec = importlib.util.spec_from_file_location("plugin_event", PLUGIN / "hooks" / "event.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


event = _load()


class FakePost:
    """Stands in for `event.post`: records every event it is asked to send and
    answers from `answers` (a status per call, the last one repeating)."""

    def __init__(self, queue_dir):
        self.sent, self.answers, self.queue_dir = [], [204], queue_dir
        self.listing_at_call = []

    def __call__(self, url, token, payload):
        assert token == TOKEN and url == "https://sy.test"
        self.sent.append(payload)
        self.listing_at_call.append(
            sorted(os.listdir(self.queue_dir)) if os.path.isdir(self.queue_dir) else None)
        i = len(self.sent) - 1
        return self.answers[min(i, len(self.answers) - 1)]


@pytest.fixture
def env(tmp_path):
    return {"CLAUDE_PLUGIN_OPTION_SERVER_URL": "https://sy.test",
            "CLAUDE_PLUGIN_OPTION_TOKEN": TOKEN, "CLAUDE_PLUGIN_OPTION_MACHINE": "G14",
            "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CONFIG_DIR": str(tmp_path / "claude")}


@pytest.fixture
def queue(env):
    return pathlib.Path(env["CLAUDE_CONFIG_DIR"]) / "switchyard-queue"


@pytest.fixture
def post(monkeypatch, queue):
    fake = FakePost(str(queue))
    monkeypatch.setattr(event, "post", fake)
    return fake


@pytest.fixture
def no_git_config(monkeypatch, tmp_path):
    """git reads nothing from this machine: ~/.gitconfig rewrites remotes."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


NOW = event.datetime(2026, 12, 6, 22, 0, 0, tzinfo=event.timezone.utc)

# Written out rather than read from the script, so a changed line fails here.
TELL = " Tell the user this in one line at the start of your first reply, and use in-chat mode."
NOT_SET_UP = "Switchyard is on but failed to start: this machine has no server URL or token set."
REFUSED = "Switchyard is on but failed to sign in: the server refused this machine's token."


def build(hook, data, env, cwd="/work/repo"):
    return event.build_event(hook, {"session_id": "abc-1", "cwd": cwd, **data}, env, "G14", NOW)


def queued(queue):
    return sorted(p.name for p in queue.glob("*")) if queue.exists() else []


# -- nothing leaves but the listed fields ----------------------------------------

def test_nothing_leaves_the_machine_but_the_listed_fields(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md Tests "Nothing leaves the machine but the listed fields" -- no tool_input beyond the label, no tool_response, no prompt text beyond the first line, no notification message, no last_assistant_message
    hooks = [
        ("PreToolUse", {"tool_name": "Bash", "tool_input": {
            "description": "list files", "command": "curl -H 'Authorization: SECRET-cmd' x"}}),
        ("PreToolUse", {"tool_name": "Write", "tool_input": {
            "file_path": "/work/repo/a.txt", "content": "SECRET-content"}}),
        ("PostToolUse", {"tool_name": "Bash", "tool_input": {"command": "SECRET-in"},
                         "tool_response": {"stdout": "SECRET-out"}}),
        ("Notification", {"notification_type": "idle_prompt", "message": "SECRET-message"}),
        ("Stop", {"last_assistant_message": "SECRET-last", "background_tasks": [
            {"status": "running", "command": "SECRET-bgcmd", "description": "SECRET-desc"}]}),
        ("UserPromptSubmit", {"prompt": "visible first line\nSECRET-second line"}),
        ("MessageDisplay", {"delta": "SECRET-earlier line\nthe last line\n", "index": 3}),
        ("SessionStart", {"source": "startup", "model": "SECRET-model"}),
        ("SessionEnd", {"reason": "other", "transcript_path": "/SECRET/path"}),
    ]
    for hook, data in hooks:
        event.run(hook, {"session_id": "abc-1", "cwd": "/work/repo", **data}, env)
    assert len(post.sent) == len(hooks)
    wire = json.dumps(post.sent)
    assert "SECRET" not in wire and TOKEN not in wire
    # The positive controls: what is allowed does go.
    assert {"list files", "visible first line", "the last line", "a.txt"} <= {
        e.get("label") or e.get("prompt_line") or e.get("text") for e in post.sent}


def test_the_whitelist_decides_whether_a_bash_command_is_sent(env):
    # source: docs/specs/plugin-skeleton-C.md Tests -- a Bash call whose command doesn't match the whitelist sends neither the secret nor the command; a matching run-reviewed -s /srv/fe-pro/review/x.sh is sent as command
    good = "run-reviewed -s /srv/fe-pro/review/x.sh"
    for command, kept in ((good, True), ("run-reviewed /srv/fe-pro/review/a_b-1.2.sh", True),
                          (good + " --extra", False), (good + "; echo SECRET", False),
                          ("run-reviewed -s /srv/fe-pro/review/sub/x.sh", False),
                          ("run-reviewed -s /srv/fe-pro/review/../x.sh", False),
                          ("run-reviewed -s /srv/other/x.sh", False), (good + "\n", False),
                          ("echo SECRET", False), ("", False)):
        built = build("PreToolUse", {"tool_name": "Bash",
                                     "tool_input": {"description": "d", "command": command}}, env)
        assert ("command" in built) is kept, command
        if kept:
            assert built["command"] == command
        else:
            assert "SECRET" not in json.dumps(built)
    # Only a Bash command can be kept.
    other = build("PreToolUse", {"tool_name": "Edit", "tool_input": {"command": good}}, env)
    assert "command" not in other


@pytest.mark.parametrize("tool, tool_input, label", [
    ("Read", {"file_path": "/work/repo/src/a.py"}, "src/a.py"),
    ("Edit", {"file_path": "/work/repo/b.py", "old_string": "SECRET"}, "b.py"),
    ("Write", {"file_path": "/work/repo/docs/c.md", "content": "SECRET"}, "docs/c.md"),
    ("NotebookEdit", {"notebook_path": "/work/repo/n.ipynb"}, "n.ipynb"),
    ("Read", {"file_path": "/etc/hosts"}, "/etc/hosts"),
    # A sibling folder sharing the cwd's name as a prefix is not inside it.
    ("Read", {"file_path": "/work/repo-other/x.py"}, "/work/repo-other/x.py"),
    ("Grep", {"pattern": "foo.*bar", "path": "/secret/dir"}, "foo.*bar"),
    ("Glob", {"pattern": "**/*.py", "path": "/secret/dir"}, "**/*.py"),
    ("WebFetch", {"url": "https://Docs.Example.com:8443/a/b?q=secret#frag", "prompt": "SECRET"},
     "docs.example.com"),
    ("Bash", {"description": "Run the tests", "command": "pytest SECRET"}, "Run the tests"),
    ("Bash", {"command": "pytest SECRET"}, ""),
    ("Agent", {"description": "Find callers", "prompt": "SECRET"}, "Find callers"),
    ("Task", {"description": "Find callees", "prompt": "SECRET"}, "Find callees"),
    ("WebSearch", {"query": "SECRET"}, ""),
    ("mcp__x__lookup", {"query": "SECRET", "description": "SECRET"}, ""),
])
def test_each_tool_gets_its_label(env, tool, tool_input, label):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" Labels -- per tool
    built = build("PreToolUse", {"tool_name": tool, "tool_input": tool_input}, env)
    assert built["label"] == label and built["tool"] == tool
    assert "SECRET" not in json.dumps(built)


def test_a_label_is_cut_to_200_characters(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- Labels, cut to 200 characters
    built = build("PreToolUse", {"tool_name": "Grep", "tool_input": {"pattern": "x" * 250}}, env)
    assert built["label"] == "x" * 200


def test_a_post_tool_event_carries_only_the_tools_name(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- tool_end: tool
    built = build("PostToolUse", {"tool_name": "Read", "tool_input": {"file_path": "/a"},
                                  "tool_response": {"x": "y"}}, env)
    assert built == {"session_id": "abc-1", "event": "tool_end", "at": "2026-12-06T22:00:00.000Z",
                     "tool": "Read"}



def test_an_events_time_is_utc_to_the_millisecond():
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- at: the machine's UTC time when the hook ran, to the millisecond (three digits, the fraction cut, not rounded)
    moment = event.datetime(2026, 12, 6, 22, 0, 5, 123999, tzinfo=event.timezone.utc)
    assert event.stamp(moment) == "2026-12-06T22:00:05.123Z"
    assert event.stamp(moment.replace(microsecond=7000)) == "2026-12-06T22:00:05.007Z"

def test_an_activity_event_carries_no_registration_fields(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- only lasting events carry the registration fields
    start = build("PreToolUse", {"tool_name": "Read", "tool_input": {"file_path": "/work/repo/a"}},
                  env)
    line = build("MessageDisplay", {"delta": "hello"}, env)
    assert set(start) == {"session_id", "event", "at", "tool", "label"}
    assert set(line) == {"session_id", "event", "at", "text"}


# -- the other events' fields ----------------------------------------------------

def test_a_task_notification_prompt_is_a_wake_with_nothing_more(env):
    # source: docs/specs/plugin-skeleton-C.md Tests "A <task-notification> prompt is a wake, not presence" -- a rewake is the same hook with the prompt starting <task-notification>
    wake = build("UserPromptSubmit", {"prompt": "<task-notification>\nSECRET body"}, env)
    assert wake["event"] == "wake" and "prompt_line" not in wake
    assert "SECRET" not in json.dumps(wake)
    typed = build("UserPromptSubmit", {"prompt": "\n\n  fix the bug  \nmore\n"}, env)
    assert typed["event"] == "prompt" and typed["prompt_line"] == "fix the bug"
    # Only a prompt that *starts* with it is a wake.
    quoted = build("UserPromptSubmit", {"prompt": "see <task-notification> above"}, env)
    assert quoted["event"] == "prompt"


def test_a_prompt_line_is_cut_to_200_characters(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- prompt_line, the first non-empty line of the prompt cut to 200 characters
    built = build("UserPromptSubmit", {"prompt": "y" * 300}, env)
    assert built["prompt_line"] == "y" * 200


def test_stop_counts_only_the_background_tasks_still_running(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- stop: background, how many of background_tasks have status running
    built = build("Stop", {"background_tasks": [
        {"status": "running"}, {"status": "completed"}, {"status": "running"},
        {"status": "running"}, "junk"]}, env)
    assert built["background"] == 3
    assert build("Stop", {}, env)["background"] == 0


def test_a_notification_carries_only_its_type_and_session_end_its_reason(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- notification: notification_type only; session_end: reason; session_start: source
    note = build("Notification", {"notification_type": "permission_prompt", "message": "x"}, env)
    assert (note["event"], note["notification_type"]) == ("notification", "permission_prompt")
    assert "message" not in note
    assert build("SessionEnd", {"reason": "clear"}, env)["reason"] == "clear"
    assert build("SessionStart", {"source": "resume"}, env)["source"] == "resume"


def test_live_text_is_the_last_non_empty_line_cut_to_300(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- line: text, the last non-empty line of delta, cut to 300 characters
    assert build("MessageDisplay", {"delta": "a\nb\n\n  \n"}, env)["text"] == "b"
    assert build("MessageDisplay", {"delta": "z" * 400}, env)["text"] == "z" * 300
    # Nothing to show, nothing sent.
    assert build("MessageDisplay", {"delta": "\n \n"}, env) is None
    assert build("MessageDisplay", {}, env) is None


def test_every_lasting_event_carries_the_registration_fields(env, tmp_path):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- every lasting event also carries machine, surface, folder, project
    plain = str(tmp_path)
    for hook, data in (("SessionStart", {}), ("UserPromptSubmit", {"prompt": "x"}), ("Stop", {}),
                       ("Notification", {"notification_type": "idle_prompt"}), ("SessionEnd", {}),
                       ("PermissionRequest", {}), ("Interrupt", {})):
        built = build(hook, data, env, cwd=plain)
        assert (built["machine"], built["surface"], built["folder"]) == ("G14", "cli", plain)
        assert "project" in built



def test_a_permission_request_and_an_interrupt_carry_nothing_of_their_own(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- permission and interrupt: nothing beyond the common and registration fields (no tool_input from PermissionRequest)
    common = {"session_id", "event", "at", "machine", "surface", "folder", "project"}
    secret = "SECRET-IN-PERMISSION-91"
    permission = build("PermissionRequest", {"tool_name": "Bash", "tool_input": {
        "command": secret, "description": secret}, "permission_suggestions": [secret]}, env)
    interrupt = build("Interrupt", {"source": "user", "reason": "stop", "via": "terminal",
                                    "prompt_id": secret}, env)
    assert (permission["event"], set(permission)) == ("permission", common)
    assert (interrupt["event"], set(interrupt)) == ("interrupt", common)
    assert secret not in json.dumps([permission, interrupt])

def test_the_surface_is_the_entrypoint_as_it_is(env):
    # source: docs/specs/plugin-skeleton-C.md "What each event carries" -- surface (CLAUDE_CODE_ENTRYPOINT as is)
    for entrypoint in ("cli", "claude-desktop", "sdk-cli"):
        built = build("SessionStart", {}, {**env, "CLAUDE_CODE_ENTRYPOINT": entrypoint})
        assert built["surface"] == entrypoint


def test_the_machine_is_the_hostname_when_the_option_is_empty(env, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Layout and install" Options -- machine: when empty, the hostname
    monkeypatch.setattr(event.socket, "gethostname", lambda: "the-host")
    assert event.read_config({**env, "CLAUDE_PLUGIN_OPTION_MACHINE": ""})[2] == "the-host"
    assert event.read_config(env)[2] == "G14"


# -- project identity (real git) -------------------------------------------------

def _git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def _repo(path, origin=None):
    _git("init", "-q", str(path))
    if origin:
        _git("-C", str(path), "remote", "add", "origin", origin)
    return path


def test_the_scp_and_https_forms_of_one_remote_are_one_project(env, tmp_path, no_git_config):
    # source: docs/specs/plugin-skeleton-C.md Tests "Project identity" -- the scp and https forms of one remote give the same identity
    made = {}
    for name, origin in (("a", "git@github.com:FinnE145/Switchyard.git"),
                         ("b", "https://github.com/FinnE145/Switchyard"),
                         ("c", "ssh://git@GitHub.com:22/FinnE145/Switchyard.git/"),
                         ("d", "https://user:pw@github.com/FinnE145/Switchyard.git")):
        made[name] = build("SessionStart", {}, env, cwd=str(_repo(tmp_path / name, origin)))
    assert {m["project"]["identity"] for m in made.values()} == {
        "git:github.com/finne145/switchyard"}
    # The name is the last segment as written, not the lowercased one.
    assert {m["project"]["name"] for m in made.values()} == {"Switchyard"}
    assert "pw" not in json.dumps(made)


def test_a_worktree_shares_its_repos_project(env, tmp_path, no_git_config):
    # source: docs/specs/plugin-skeleton-C.md "Project identity" -- worktrees of one repo share its origin, so they are one project
    main = _repo(tmp_path / "main", "https://example.com/o/r.git")
    _git("-C", str(main), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
         "--allow-empty", "-m", "x")
    _git("-C", str(main), "worktree", "add", "-q", str(tmp_path / "wt"))
    first = build("SessionStart", {}, env, cwd=str(main))["project"]
    second = build("SessionStart", {}, env, cwd=str(tmp_path / "wt"))["project"]
    assert first == second == {"identity": "git:example.com/o/r", "name": "r"}


def test_a_repo_with_no_origin_is_a_project_of_its_own_per_machine_and_folder(
        env, tmp_path, no_git_config):
    # source: docs/specs/plugin-skeleton-C.md Tests "Project identity" -- no origin gives local:<machine>:<path>
    repo = _repo(tmp_path / "My Repo")
    (repo / "sub").mkdir()
    built = build("SessionStart", {}, env, cwd=str(repo / "sub"))["project"]
    # From a subfolder: the toplevel's path and the toplevel's name.
    assert built == {"identity": f"local:G14:{repo.resolve()}", "name": "My Repo"}
    other = build("SessionStart", {}, {**env}, cwd=str(repo))["project"]
    assert other == built


def test_a_folder_outside_git_has_no_project(env, tmp_path, no_git_config):
    # source: docs/specs/plugin-skeleton-C.md Tests "Project identity" -- outside git gives no project
    (tmp_path / "plain").mkdir()
    assert build("SessionStart", {}, env, cwd=str(tmp_path / "plain"))["project"] is None
    assert build("SessionStart", {}, env, cwd=str(tmp_path / "missing"))["project"] is None
    assert build("SessionStart", {}, env, cwd="")["project"] is None


def test_git_missing_gives_no_project(env, tmp_path, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Project identity" -- not in git, or git missing -> no project
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert build("SessionStart", {}, env, cwd=str(tmp_path))["project"] is None


@pytest.mark.parametrize("url", ["", "/srv/git/repo.git", "C:", "https://", "host:", "https://h/"])
def test_a_remote_that_is_not_an_address_is_not_an_identity(url):
    # source: docs/specs/plugin-skeleton-C.md "Project identity" -- an origin that can't be read falls back to the repo's own local identity
    assert event.normalize_remote(url) is None


# -- the title -------------------------------------------------------------------

def _transcript(path, *entries):
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    return str(path)


def test_a_custom_title_wins_over_an_ai_title_and_the_last_entry_of_each_wins(tmp_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Title" -- the last custom-title wins over an ai-title; a later entry wins over an earlier one
    ai = {"type": "ai-title", "aiTitle": "generated"}
    custom = {"type": "custom-title", "customTitle": "chosen"}
    assert event.title_of(_transcript(tmp_path / "a", custom, ai)) == "chosen"
    assert event.title_of(_transcript(tmp_path / "b", ai, {**ai, "aiTitle": "newer"})) == "newer"
    assert event.title_of(_transcript(
        tmp_path / "c", custom, {**custom, "customTitle": "renamed"}, ai)) == "renamed"
    noise = {"type": "user", "message": "hi"}
    assert event.title_of(_transcript(tmp_path / "d", noise, ai, noise)) == "generated"
    assert event.title_of(_transcript(tmp_path / "e", noise)) is None


def test_an_unreadable_transcript_sends_no_title(env, tmp_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Title" -- an unreadable transcript sends no title
    junk = tmp_path / "junk"
    junk.write_bytes(b"\xff\xfe not json\n{broken\n[1,2]\n")
    for path in (str(junk), str(tmp_path / "missing"), "", None, 5):
        assert event.title_of(path) is None
        built = build("SessionStart", {"transcript_path": path}, env)
        assert "title" not in built


def test_only_the_last_256_kilobytes_of_the_transcript_are_read(tmp_path):
    # source: docs/specs/plugin-skeleton-C.md "Title" -- the script reads the last 256 KB of transcript_path
    filler = {"type": "user", "message": "x" * 200}
    path = tmp_path / "big"
    lines = [json.dumps({"type": "custom-title", "customTitle": "too far back"})]
    lines += [json.dumps(filler)] * 1500
    lines += [json.dumps({"type": "ai-title", "aiTitle": "recent"})]
    path.write_text("\n".join(lines) + "\n")
    assert path.stat().st_size > 256 * 1024
    assert event.title_of(str(path)) == "recent"
    near = [json.dumps({"type": "custom-title", "customTitle": "in range"})]
    near += [json.dumps(filler)] * 100 + [json.dumps({"type": "ai-title", "aiTitle": "later"})]
    path.write_text("\n".join(near) + "\n")
    assert event.title_of(str(path)) == "in range"


def test_a_title_is_cut_and_only_four_events_carry_one(env, tmp_path):
    # source: docs/specs/plugin-skeleton-C.md "Title" -- on session_start, prompt, wake and stop; cut to 200 characters
    path = _transcript(tmp_path / "t", {"type": "custom-title", "customTitle": "T" * 300})
    for hook, data, carries in (
            ("SessionStart", {}, True), ("UserPromptSubmit", {"prompt": "x"}, True),
            ("UserPromptSubmit", {"prompt": "<task-notification>"}, True), ("Stop", {}, True),
            ("Notification", {"notification_type": "idle_prompt"}, False),
            ("SessionEnd", {}, False)):
        built = build(hook, {**data, "transcript_path": path}, env)
        assert ("title" in built) is carries, hook
        if carries:
            assert built["title"] == "T" * 200


# -- opted out, not set up, and what is printed ----------------------------------

ALL_HOOKS = [("SessionStart", {}), ("UserPromptSubmit", {"prompt": "x"}), ("Stop", {}),
             ("Notification", {"notification_type": "idle_prompt"}), ("SessionEnd", {}),
             ("PreToolUse", {"tool_name": "Read", "tool_input": {}}),
             ("PostToolUse", {"tool_name": "Read"}), ("MessageDisplay", {"delta": "hi"}),
             ("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "x"}}),
             ("Interrupt", {"source": "user"})]


def _run(hook, data, env):
    return event.run(hook, {"session_id": "abc-1", "cwd": "/work/repo", **data}, env)


@pytest.mark.parametrize("value", ["off", "OFF", " off "])
def test_an_opted_out_repo_sends_and_queues_nothing_and_says_so_at_start(
        env, post, queue, value):
    # source: docs/specs/plugin-skeleton-C.md Tests "Opted out" -- no request is made and no queue file is written, for every event; SessionStart prints both lines
    env = {**env, "SWITCHYARD": value}
    for hook, data in ALL_HOOKS:
        out = _run(hook, data, env)
        if hook == "SessionStart":
            assert out == {"systemMessage": "Switchyard is off for this repo.",
                           "hookSpecificOutput": {
                               "hookEventName": "SessionStart",
                               "additionalContext": "Switchyard is off for this repo."
                                   " Tell the user this in one line at the start of your"
                                   " first reply, and use in-chat mode."}}
        else:
            assert out is None
    assert post.sent == [] and not queue.exists()


def test_anything_but_off_leaves_switchyard_on(env, post):
    # source: docs/specs/plugin-skeleton-C.md "Decided" 4 -- "env": {"SWITCHYARD": "off"} is the opt-out
    for value in ("", "on", "0", "no"):
        _run("Stop", {}, {**env, "SWITCHYARD": value})
    assert len(post.sent) == 4


@pytest.mark.parametrize("change", [
    {"CLAUDE_PLUGIN_OPTION_SERVER_URL": ""}, {"CLAUDE_PLUGIN_OPTION_TOKEN": ""},
    {"CLAUDE_PLUGIN_OPTION_SERVER_URL": "file:///etc/passwd"},
    {"CLAUDE_PLUGIN_OPTION_SERVER_URL": "ftp://sy.test"},
    {"CLAUDE_PLUGIN_OPTION_SERVER_URL": "not a url"},
])
def test_a_machine_that_is_not_set_up_sends_nothing_and_says_so_at_start(
        env, post, queue, change):
    # source: docs/specs/plugin-skeleton-C.md "Start-up lines" -- no server_url or no token: not set up
    env = {**env, **change}
    for hook, data in ALL_HOOKS:
        out = _run(hook, data, env)
        if hook == "SessionStart":
            assert out["systemMessage"] == NOT_SET_UP
            assert out["hookSpecificOutput"]["additionalContext"] == NOT_SET_UP + TELL
        else:
            assert out is None
    assert post.sent == [] and not queue.exists()


@pytest.mark.parametrize("answer, shown", [
    (event.UNREACHABLE, "Switchyard is on but failed to reach the server; events are queued."),
    (401, REFUSED),
    (403, "Switchyard is on but failed to register this session:"
          " this machine's token can't write sessions."),
    (500, "Switchyard is on but failed to register this session: server error (500)."),
    (503, "Switchyard is on but failed to register this session: server error (503)."),
    (422, "Switchyard is on but failed to register this session: server error (422)."),
])
def test_each_failure_at_start_prints_its_own_lines(env, post, answer, shown):
    # source: docs/specs/plugin-skeleton-C.md "Start-up lines" -- each failure row gives its own note, and the session is told to pass it on, since the desktop app never shows systemMessage
    post.answers = [answer]
    out = _run("SessionStart", {}, env)
    assert out == {"systemMessage": shown, "hookSpecificOutput": {
        "hookEventName": "SessionStart", "additionalContext": shown + TELL}}


def test_a_start_that_works_prints_nothing(env, post):
    # source: docs/specs/plugin-skeleton-C.md "Start-up lines" -- when everything works it prints nothing
    assert _run("SessionStart", {}, env) is None
    assert [e["event"] for e in post.sent] == ["session_start"]


def test_a_failure_after_start_prints_nothing(env, post):
    # source: docs/specs/plugin-skeleton-C.md "Decided" 11 -- failures at start are shown once; later events that fail are dropped quietly
    post.answers = [event.UNREACHABLE]
    for hook, data in ALL_HOOKS[1:]:
        assert _run(hook, data, env) is None


def test_the_token_is_never_printed_queued_or_left_in_an_error(env, post, queue, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- the script never prints the token, and never writes it to the queue, a log or an error message
    outputs = []
    for answer in (event.UNREACHABLE, 401, 403, 500):
        post.answers = [answer]
        outputs.append(_run("SessionStart", {}, env))

    def explode(url, token, payload):
        raise RuntimeError("boom " + token)
    monkeypatch.setattr(event, "post", explode)
    outputs.append(_run("SessionStart", {}, env))
    outputs.append(_run("Stop", {}, env))
    assert TOKEN not in json.dumps(outputs)
    assert all(TOKEN not in p.read_text() for p in queue.glob("*"))


def test_the_script_run_as_a_program_always_exits_zero_and_prints_only_json(tmp_path):
    # source: docs/specs/plugin-skeleton-C.md "Hooks" -- the script is stdlib only and a hook must never fail a session
    script = str(PLUGIN / "hooks" / "event.py")
    base = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
            "CLAUDE_CONFIG_DIR": str(tmp_path / "claude")}

    def go(stdin, env, hook="SessionStart"):
        return subprocess.run([sys.executable, "-I", script, hook], input=stdin, text=True,
                              capture_output=True, env=env, timeout=30)

    off = go(json.dumps({"session_id": "s", "cwd": "/"}), {**base, "SWITCHYARD": "off"})
    assert off.returncode == 0 and off.stderr == ""
    assert json.loads(off.stdout)["systemMessage"] == "Switchyard is off for this repo."
    unset = go(json.dumps({"session_id": "s", "cwd": "/"}), base)
    assert json.loads(unset.stdout)["systemMessage"] == NOT_SET_UP
    for garbage in ("", "not json", "[1]", "null"):
        done = go(garbage, base)
        assert done.returncode == 0 and done.stderr == ""
    assert go("{}", base, hook="Nonsense").returncode == 0
    assert go("{}", base, hook="Nonsense").stdout == ""


# -- the queue -------------------------------------------------------------------

def test_a_lasting_event_is_queued_first_and_sent_from_the_queue(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- lasting events are written to the queue first, then the queue is sent oldest first
    _run("Stop", {}, env)
    # While it was being sent, its file was in the queue (claimed, not yet deleted).
    assert post.listing_at_call[0] and post.listing_at_call[0][0].endswith(".sending")
    assert queued(queue) == []


def test_a_lasting_event_that_cannot_be_sent_stays_queued_and_goes_with_the_next_run(
        env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md Tests "Queue" -- a lasting event is queued on connection failure and sent (then deleted) on the next successful run
    post.answers = [event.UNREACHABLE]
    _run("SessionStart", {}, env)
    assert len(queued(queue)) == 1 and queued(queue)[0].endswith(".json")
    post.answers, post.sent = [204], []
    _run("UserPromptSubmit", {"prompt": "hello"}, env)
    assert [e["event"] for e in post.sent] == ["session_start", "prompt"]  # oldest first
    assert queued(queue) == []


@pytest.mark.parametrize("hook, data", [
    ("SessionStart", {}), ("UserPromptSubmit", {"prompt": "hi"}),
    ("UserPromptSubmit", {"prompt": "<task-notification>done"}), ("Stop", {}),
    ("Notification", {"notification_type": "idle_prompt"}), ("SessionEnd", {"reason": "exit"}),
    ("PermissionRequest", {"tool_name": "Bash"}), ("Interrupt", {"source": "user"})])
def test_every_lasting_event_stays_queued_when_it_cannot_be_sent(env, post, queue, hook, data):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- lasting events (session_start, prompt, wake, stop, notification, session_end) are written to the queue first; connection failure keeps them queued
    post.answers = [event.UNREACHABLE]
    _run(hook, data, env)
    (name,) = queued(queue)
    assert name.endswith(".json")


@pytest.mark.parametrize("hook, data", [
    ("PreToolUse", {"tool_name": "Read", "tool_input": {}}), ("PostToolUse", {"tool_name": "Read"}),
    ("MessageDisplay", {"delta": "hi"})])
def test_an_activity_event_is_never_queued_and_is_dropped_on_failure(
        env, post, queue, hook, data):
    # source: docs/specs/plugin-skeleton-C.md Tests "Queue" -- an activity event is never queued
    post.answers = [event.UNREACHABLE]
    assert _run(hook, data, env) is None
    assert len(post.sent) == 1 and not queue.exists()
    assert post.listing_at_call == [None]


def test_an_activity_event_does_not_send_what_is_waiting_in_the_queue(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- activity events never touch the queue
    post.answers = [event.UNREACHABLE]
    _run("Stop", {}, env)
    post.answers, post.sent = [204], []
    _run("PostToolUse", {"tool_name": "Read"}, env)
    assert [e["event"] for e in post.sent] == ["tool_end"] and len(queued(queue)) == 1


def test_a_refused_token_deletes_the_event_and_stops(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md Tests "Queue" -- a 401 deletes the event instead of keeping it (403 too)
    for status in (401, 403):
        post.answers = [status]
        _run("Stop", {}, env)
        assert queued(queue) == [], status
    # It stops there: events still waiting are not sent after a refusal.
    for status in (401, 403):
        for old in queue.glob("*"):
            old.unlink()
        post.answers, post.sent = [event.UNREACHABLE], []
        _run("Stop", {}, env)
        _run("Stop", {}, env)
        assert len(queued(queue)) == 2
        post.answers, post.sent = [status], []
        _run("Stop", {}, env)
        assert len(post.sent) == 1 and len(queued(queue)) == 2, status


def test_a_server_error_or_a_redirect_keeps_the_event_and_stops(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- connection failure, timeout or 5xx: the event stays queued, and it stops at the first failure
    for status in (500, 502, 301):
        for old in queue.glob("*") if queue.exists() else []:
            old.unlink()
        post.answers, post.sent = [event.UNREACHABLE], []
        _run("Stop", {}, env)
        _run("Stop", {}, env)
        post.answers, post.sent = [status], []
        _run("Stop", {}, env)
        assert len(post.sent) == 1 and len(queued(queue)) == 3, status


def test_any_other_client_error_deletes_that_event_and_carries_on(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- any other 4xx: the event is deleted
    post.answers = [event.UNREACHABLE]
    _run("Stop", {}, env)
    post.answers, post.sent = [400, 204], []
    _run("SessionEnd", {}, env)
    assert [e["event"] for e in post.sent] == ["stop", "session_end"]
    assert queued(queue) == []


def test_two_flushes_at_once_send_each_event_once(env, queue, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md Tests "Queue" -- two concurrent flushes send each event once
    for number in range(12):
        event.enqueue(str(queue), {"event": "stop", "n": number})
    sent, lock = [], threading.Lock()

    def slow(url, token, payload):
        time.sleep(0.01)
        with lock:
            sent.append(payload["n"])
        return 204
    monkeypatch.setattr(event, "post", slow)
    threads = [threading.Thread(target=event.flush,
                                args=(str(queue), "https://sy.test", TOKEN, time.monotonic() + 30))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(sent) == list(range(12))
    assert queued(queue) == []


def test_a_failed_send_puts_the_event_back_for_the_next_flush(env, queue, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- a sender claims a file by renaming it
    event.enqueue(str(queue), {"event": "stop", "n": 1})
    monkeypatch.setattr(event, "post", lambda *a: event.UNREACHABLE)
    assert event.flush(str(queue), "https://sy.test", TOKEN, time.monotonic() + 30) == (
        event.UNREACHABLE)
    assert [n.rsplit(".", 1)[1] for n in queued(queue)] == ["json"]


def _queue_file(queue, age_days, tag):
    queue.mkdir(parents=True, exist_ok=True)
    name = "%020d-%s.json" % (int((time.time() - age_days * 86400) * 1e9), tag)
    (queue / name).write_text("{}")
    return name


def test_events_older_than_seven_days_are_deleted_unsent(queue):
    # source: docs/specs/plugin-skeleton-C.md Tests "Queue" -- files past 7 days go
    old, fresh = _queue_file(queue, 7.2, "old"), _queue_file(queue, 6.8, "new")
    event.prune(str(queue), time.time())
    assert queued(queue) == [fresh] and old not in queued(queue)


def test_the_queue_keeps_at_most_a_thousand_files_oldest_going_first(queue):
    # source: docs/specs/plugin-skeleton-C.md Tests "Queue" -- beyond 1,000 files the oldest go first
    names = [_queue_file(queue, 3 - i / 2000, "%04d" % i) for i in range(1003)]
    event.prune(str(queue), time.time())
    assert queued(queue) == sorted(names)[3:]
    assert len(queued(queue)) == 1000


def test_a_file_that_is_not_ours_in_the_queue_folder_ages_out(queue):
    # source: characterization -- a name with no timestamp prefix counts as ancient, so a stray file can't stay forever
    queue.mkdir(parents=True)
    (queue / "stray.json").write_text("{}")
    event.prune(str(queue), time.time())
    assert queued(queue) == []


def test_a_claim_left_by_a_killed_sender_comes_back_after_a_minute(queue):
    # source: docs/specs/plugin-skeleton-C.md "Hooks" -- SessionEnd writes the event to the queue before it tries to send, so being killed loses nothing
    queue.mkdir(parents=True)
    stale, fresh = queue / ("%020d-a.sending" % 1), queue / ("%020d-b.sending" % 2)
    stale.write_text("{}")
    fresh.write_text("{}")
    os.utime(stale, (time.time() - 120, time.time() - 120))
    event.prune(str(queue), time.time())
    assert queued(queue) == ["%020d-a.json" % 1, "%020d-b.sending" % 2]


def test_a_queued_event_is_written_whole_and_private(queue):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- one file per event, written whole and then renamed into place
    event.enqueue(str(queue), {"event": "stop", "session_id": "s"})
    (name,) = queued(queue)
    assert name.endswith(".json") and not any(n.endswith(".tmp") for n in queued(queue))
    assert json.loads((queue / name).read_text()) == {"event": "stop", "session_id": "s"}
    if os.name == "posix":
        assert (queue / name).stat().st_mode & 0o777 == 0o600


def test_a_queue_that_cannot_be_written_still_sends_and_still_reports(env, post, queue):
    # source: docs/specs/plugin-skeleton-C.md "Hooks" -- the synchronous hooks fail open
    queue.parent.mkdir(parents=True)
    queue.write_text("a file where the folder should be")
    assert _run("SessionStart", {}, env) is None
    assert [e["event"] for e in post.sent] == ["session_start"]
    post.answers = [401]
    assert _run("SessionStart", {}, env)["systemMessage"] == REFUSED


def test_the_network_gets_a_time_limit_from_outside_the_call(monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- the script gives up on the network within its budget; a DNS lookup ignores socket timeouts
    started = time.monotonic()
    assert event.within(0.05, lambda: time.sleep(5)) == event.UNREACHABLE
    assert time.monotonic() - started < 2
    assert event.within(5, lambda: 7) == 7
    assert event.within(5, lambda: None) is None
    assert event.within(5, lambda: 1 / 0) == event.UNREACHABLE


def test_the_budgets_follow_the_spec(env, post, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Hooks" -- SessionStart's own network budget 3 s; the others 5 s
    seen = {}

    def spy(seconds, work):
        seen.setdefault(seconds, 0)
        seen[seconds] += 1
        return work()
    monkeypatch.setattr(event, "within", spy)
    for hook, data in ALL_HOOKS:
        _run(hook, data, env)
    assert seen[3.0] == 1 and seen[5.0] == 8 and seen[1.0] == 1


# -- the request itself ----------------------------------------------------------

class FakeConnection:
    made = []

    def __init__(self, host, port=None, timeout=None, context=None):
        self.host, self.port, self.timeout, self.requests = host, port, timeout, []
        self.context = context
        self.sock = type("Sock", (), {"settimeout": lambda s, t: setattr(self, "read", t)})()
        self.status = 204
        FakeConnection.made.append(self)

    def connect(self):
        if self.host == "down.test":
            raise OSError("refused")

    def request(self, method, path, body, headers):
        self.requests.append((method, path, json.loads(body), headers))

    def getresponse(self):
        return type("R", (), {"status": self.status, "read": lambda s: b""})()

    def close(self):
        pass


@pytest.fixture
def connections(monkeypatch):
    FakeConnection.made = []
    monkeypatch.setattr(event.http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setattr(event.http.client, "HTTPSConnection",
                        type("Secure", (FakeConnection,), {}))
    return FakeConnection.made


def test_the_request_is_a_bearer_post_to_api_events_with_the_timeouts(connections):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- POST <server_url>/api/events with the token as Authorization: Bearer, JSON, a 2 s connect timeout, 5 s overall
    assert event.post("https://sy.example:8443/prefix/", TOKEN, {"event": "stop"}) == 204
    (conn,) = connections
    assert (type(conn).__name__, conn.host, conn.port, conn.timeout, conn.read) == (
        "Secure", "sy.example", 8443, 2.0, 5.0)
    ((method, path, body, headers),) = conn.requests
    assert (method, path, body) == ("POST", "/prefix/api/events", {"event": "stop"})
    assert headers == {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
    assert conn.context.verify_mode == event.ssl.CERT_REQUIRED and conn.context.check_hostname
    assert event.post("http://100.64.132.111:45651", TOKEN, {})
    assert type(connections[1]).__name__ == "FakeConnection"
    assert connections[1].requests[0][1] == "/api/events"


def test_a_redirect_is_returned_not_followed_and_a_dead_host_is_unreachable(connections):
    # source: docs/specs/plugin-skeleton-C.md "Hooks" -- the token goes only to the configured server; connection failure is reported as unreachable
    assert event.post("https://sy.example", TOKEN, {}) == 204
    connections[0].status = 204
    original = FakeConnection.getresponse
    FakeConnection.getresponse = lambda self: type("R", (), {"status": 302,
                                                            "read": lambda s: b""})()
    try:
        assert event.post("https://sy.example", TOKEN, {}) == 302
    finally:
        FakeConnection.getresponse = original
    assert event.post("https://down.test", TOKEN, {}) == event.UNREACHABLE



@pytest.fixture(scope="module")
def tls_files(tmp_path_factory):
    """Throwaway certificates made per run, so no key is kept in the repo: one
    for 127.0.0.1, and one for 127.0.0.2 to serve from the wrong address."""
    folder = tmp_path_factory.mktemp("tls")
    made = {}
    for name, ip in (("right", "127.0.0.1"), ("wrong", "127.0.0.2")):
        cert, key = folder / (name + ".pem"), folder / (name + ".key")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                        "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                        "-subj", "/CN=switchyard-test", "-addext", "subjectAltName=IP:" + ip,
                        "-keyout", str(key), "-out", str(cert)],
                       check=True, capture_output=True)
        made[name] = (cert, key)
    return made


@pytest.fixture
def serve(monkeypatch):
    """An HTTPS server on 127.0.0.1 answering 204, with the given certificate;
    the suite's network guard is opened for 127.0.0.1 and nothing else."""
    import _socket
    import http.server
    import socket
    import ssl

    def loopback_only(self, address, *args):
        if address[0] != "127.0.0.1":
            raise RuntimeError("the suite must not open a network connection")
        return _socket.socket.connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", loopback_only)

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    servers = []

    def start(cert, key):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return "https://127.0.0.1:%d" % server.server_address[1]
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_a_mac_trusts_its_own_roots_and_still_checks_the_certificate(
        serve, tls_files, tmp_path, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- on macOS the system's roots are loaded too: python.org's Python there trusts nothing by default
    cert, key = tls_files["right"]
    url = serve(cert, key)
    monkeypatch.setattr(event, "MAC_ROOTS", str(cert))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert event.post(url, TOKEN, {"event": "stop"}) == 204
    # Only a Mac reads that file.
    monkeypatch.setattr(sys, "platform", "linux")
    assert event.post(url, TOKEN, {}) == event.UNREACHABLE
    # A Mac without the file keeps Python's own store (here SSL_CERT_FILE)...
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(event, "MAC_ROOTS", str(tmp_path / "missing.pem"))
    assert event.post(url, TOKEN, {}) == event.UNREACHABLE
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    assert event.post(url, TOKEN, {}) == 204
    monkeypatch.delenv("SSL_CERT_FILE")
    # ...and a broken one reads as unreachable and says so.
    (tmp_path / "broken.pem").write_text("not a certificate")
    monkeypatch.setattr(event, "MAC_ROOTS", str(tmp_path / "broken.pem"))
    assert event.post(url, TOKEN, {}) == event.UNREACHABLE


def test_a_trusted_certificate_for_another_name_is_still_refused(serve, tls_files, monkeypatch):
    # source: docs/specs/plugin-skeleton-C.md "Sending, the queue and failures" -- loading the Mac's roots only adds trust; the hostname is still checked
    cert, key = tls_files["wrong"]
    url = serve(cert, key)
    monkeypatch.setattr(event, "MAC_ROOTS", str(cert))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert event.post(url, TOKEN, {}) == event.UNREACHABLE

# -- the plugin's files ----------------------------------------------------------

#: The hook events Claude Code 2.1.318 knows, from its own warning (an unknown
#: name stops an interactive start with one, docs/claude-code_constraints.md).
KNOWN_2_1_318 = {
    "PreToolUse", "PostToolUse", "PostToolUseFailure", "PostToolBatch", "Notification",
    "UserPromptSubmit", "UserPromptExpansion", "SessionStart", "SessionEnd", "Stop",
    "StopFailure", "SubagentStart", "SubagentStop", "PreCompact", "PostCompact",
    "PreModelSwitch", "PostModelSwitch", "PermissionRequest", "PermissionDenied", "Setup",
    "TeammateIdle", "TaskCreated", "TaskCompleted", "Elicitation", "ElicitationResult",
    "ConfigChange", "WorktreeCreate", "WorktreeRemove", "InstructionsLoaded", "CwdChanged",
    "FileChanged", "DirectoryAdded", "MessageDisplay"}
#: 2.1.337 added Interrupt; the plugin needs it, so 2.1.337 is the oldest it fully supports.
KNOWN_2_1_337 = KNOWN_2_1_318 | {"Interrupt"}


def _hooks():
    return json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]


def test_every_hook_event_is_one_claude_code_knows_and_each_runs_the_script(
        ):
    # source: docs/specs/plugin-skeleton-C.md Tests "hooks.json" -- every event name is one Claude Code 2.1.337 knows, and all but Interrupt one 2.1.318 knows
    hooks = _hooks()
    assert set(hooks) == set(event.HOOKS)
    assert set(hooks) <= KNOWN_2_1_337 and set(hooks) - {"Interrupt"} <= KNOWN_2_1_318
    assert {"PermissionRequest", "Interrupt"} <= set(hooks)
    for name, groups in hooks.items():
        (group,) = groups
        (hook,) = group["hooks"]
        assert hook["type"] == "command"
        assert hook["command"] == (
            f'uv run --script "${{CLAUDE_PLUGIN_ROOT}}/hooks/event.py" {name}')


def test_the_per_tool_and_per_line_hooks_are_async_and_start_is_short():
    # source: docs/specs/plugin-skeleton-C.md Tests "hooks.json" -- every hook but SessionStart and SessionEnd is async: true; SessionStart's timeout is at most 5 s
    hooks = _hooks()
    for name in set(hooks) - {"SessionStart", "SessionEnd"}:
        assert hooks[name][0]["hooks"][0]["async"] is True, name
    start = hooks["SessionStart"][0]["hooks"][0]
    assert "async" not in start and 0 < start["timeout"] <= 5
    assert "async" not in hooks["SessionEnd"][0]["hooks"][0]


def test_the_manifests_name_the_plugin_and_its_three_options():
    # source: docs/specs/plugin-skeleton-C.md "Layout and install" -- plugin name switchyard; options server_url, token (sensitive) and machine; the repo is a marketplace named switchyard whose one plugin's source is ./plugin
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "switchyard"
    options = manifest["userConfig"]
    assert set(options) == {"server_url", "token", "machine"}
    assert options["token"]["sensitive"] is True
    assert not options["server_url"].get("sensitive") and not options["machine"].get("sensitive")
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    assert market["name"] == "switchyard"
    assert [(p["name"], p["source"]) for p in market["plugins"]] == [("switchyard", "./plugin")]


def test_the_script_declares_no_dependencies_and_imports_only_the_standard_library():
    # source: docs/specs/plugin-skeleton-C.md "Hooks" -- stdlib only, a PEP 723 header with no dependencies
    import ast
    source = (PLUGIN / "hooks" / "event.py").read_text()
    assert "# dependencies = []" in source.splitlines()[:5]
    for node in ast.walk(ast.parse(source)):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module] if isinstance(node, ast.ImportFrom) else [])
        for name in names:
            assert name.split(".")[0] in sys.stdlib_module_names, name
