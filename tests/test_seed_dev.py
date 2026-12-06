from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server import db
from server.app import Config, create_app
from tools import seed_dev


def test_the_seed_refuses_a_path_outside_dev(tmp_path):
    # source: docs/specs/server-skeleton-B.md "Tests" -- seed_dev refuses a path outside .dev/
    root = tmp_path / "checkout"
    (root / ".dev").mkdir(parents=True)
    (root / ".dev-other").mkdir()
    (root / "elsewhere").mkdir()
    (root / "escape").symlink_to(root / "elsewhere")
    for bad in (root / "x.db", root / "elsewhere" / "x.db", root / ".dev-other" / "x.db",
                root / ".dev", root / ".dev" / ".." / "x.db", "/srv/stacks/switchyard/data/s.db"):
        with pytest.raises(ValueError):
            seed_dev.check_path(str(bad), root=str(root))
    (root / ".dev" / "link").symlink_to(root / "elsewhere")
    with pytest.raises(ValueError):
        seed_dev.check_path(str(root / ".dev" / "link" / "x.db"), root=str(root))
    good = root / ".dev" / "sub" / "x.db"
    assert seed_dev.check_path(str(good), root=str(root)) == str(good.resolve())


def test_main_refuses_without_creating_anything(tmp_path, capsys):
    # source: docs/specs/server-skeleton-B.md "Tests" -- seed_dev refuses a path outside .dev/
    target = tmp_path / "prod.db"
    assert seed_dev.main(["seed_dev.py", str(target)]) == 1
    assert not target.exists()
    assert "refusing" in capsys.readouterr().err


def test_the_sample_shows_what_the_read_api_hides_and_shows(tmp_path, db_path, secret_path, dev_config):
    # source: docs/specs/server-skeleton-B.md "Module layout" -- the seed is varied: shelved, hidden, draft, superseded, several action types, an answer
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        seed_dev._fill(conn)
        assert db.project_count(conn) == 3
    with TestClient(create_app(dev_config)) as client:
        secret = Path(secret_path).read_text()
        header = {"Authorization": f"Bearer {secret}"}
        projects = client.get("/api/projects", headers=header).json()["projects"]
        assert [(p["name"], p["shelved"]) for p in projects] == [
            ("Shelved idea", True), ("Switchyard", False)]
        main = projects[1]["id"]
        sessions = client.get(f"/api/projects/{main}", headers=header).json()["sessions"]
        assert [s["title"] for s in sessions] == ["Step B implement", "Planning chat"]
        # source: docs/specs/plugin-skeleton-C.md "Modules" -- the seed gives a few sessions a state
        assert [s["state"] for s in sessions] == ["working", None]
        assert sessions[0]["first_prompt"] == "/flow implement B"
        tasks = client.get(f"/api/sessions/{sessions[0]['id']}", headers=header).json()["tasks"]
        assert [t["name"] for t in tasks] == [
            "Initial questions", "Live checks", "Deploy", "Scrapped plan", "Done task"]
        assert [t["draft"] for t in tasks] == [False, False, True, False, False]
        assert tasks[3]["superseded"] is True and tasks[4]["done_at"] is not None
        assert tasks[0]["continue_to"] == tasks[1]["id"]
        assert tasks[1]["depends_on"] == [tasks[0]["id"]]
        assert tasks[1]["conditions"] == ["bluetooth disconnected"]
        assert [a["type"] for a in tasks[0]["actions"]] == [
            "question", "command", "gate", "check", "open", "start_session", "open_chat"]
        assert tasks[0]["actions"][0]["answers"][0]["payload"] == {"choice": "45651"}


def test_seeding_a_database_that_already_has_projects_is_refused(tmp_path):
    # characterization -- a second run would fail on the unique session keys halfway; it refuses up front
    root = str(tmp_path)
    path = str(tmp_path / ".dev" / "s.db")
    seed_dev.seed(path, root)
    with closing(db.connect(path)) as conn:
        assert db.project_count(conn) == 3
    with pytest.raises(ValueError):
        seed_dev.seed(path, root)
    with closing(db.connect(path)) as conn:
        assert db.project_count(conn) == 3
