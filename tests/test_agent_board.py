import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from multiprocessing import Pool
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import agent_board as AB  # noqa: E402


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_BOARD_DIR", str(tmp_path))
    return tmp_path


def _post_many(args):
    d, k = args
    os.environ["AGENT_BOARD_DIR"] = d
    for i in range(25):
        AB.post("note", f"msg {k}-{i}", agent=f"a{k}")


def test_post_ids_truncation_and_concurrent_writers(board):
    m = AB.post("note", "x" * 500, agent="claude", files=["scripts/a.py"])
    assert m["id"] == 1 and len(m["summary"]) == AB.SUMMARY_MAX and m["files"] == ["scripts/a.py"]
    with Pool(4) as p:
        p.map(_post_many, [(str(board), k) for k in range(4)])
    rows = [json.loads(line) for line in (board / "agent_board.jsonl").read_text().splitlines()]
    ids = [r["id"] for r in rows]
    assert len(rows) == 101 and sorted(ids) == list(range(1, 102)) and len(set(ids)) == 101
    with pytest.raises(ValueError):
        AB.post("gossip", "bad kind", agent="claude")


def test_claims_conflict_expire_and_release(board):
    AB.claim(["scripts/checkin.py"], "adding latent line", agent="claude", ttl_h=4)
    with pytest.raises(AB.ClaimConflict) as e:
        AB.claim(["scripts/checkin.py", "tests/x.py"], "other work", agent="codex")
    assert "claude" in str(e.value)
    AB.claim(["scripts/checkin.py"], "own claim again is fine", agent="claude")
    AB.claim(["scripts/checkin.py"], "forced", agent="codex", force=True)
    assert {c["agent"] for c in AB.open_claims()} == {"claude", "codex"}
    AB.release(agent="claude")
    assert {c["agent"] for c in AB.open_claims()} == {"codex"}
    AB.release(["scripts/checkin.py"], agent="codex")
    assert AB.open_claims() == []
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    AB.claim(["a.py"], "stale", agent="old", ttl_h=1, now=past - timedelta(hours=1))
    assert AB.open_claims() == []


def test_brief_is_bounded_and_tracks_unread(board):
    AB.post("checkin", "12-12: tags complete; 2 mm gate anecdotal", agent="checkin")
    for i in range(400):
        AB.post("note", f"note number {i} " + "y" * 150, agent="codex")
    AB.post("decision", "baseline default = full nasal", agent="codex")
    AB.post("report", "latent: k=6 frozen", agent="claude")
    AB.post("question", "should restless be a covariate?", agent="codex")
    AB.claim(["scripts/latent_factors.py"], "tuning", agent="codex")
    b = AB.brief(agent="claude")
    assert len(b.encode()) <= AB.BRIEF_MAX_BYTES
    for s in ("Claims", "codex", "latest checkin", "latest report", "baseline default", "should restless", "unread"):
        assert s in b, s
    assert "more not shown" in b and "unread: 0" not in AB.brief(agent="claude")   # what didn't fit stays unread
    assert "older unread not shown" in AB.read(agent="claude")[0]
    assert "unread: 0" in AB.brief(agent="claude")
    AB.post("note", "new from codex", agent="codex")
    AB.post("note", "my own note", agent="claude")
    lines = AB.read(agent="claude", peek=True)
    assert [ln for ln in lines if "new from codex" in ln] and not [ln for ln in lines if "my own note" in ln]
    assert AB.read(agent="claude") and AB.read(agent="claude") == []


def test_post_safe_never_raises(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("AGENT_BOARD_DIR", str(blocker / "sub"))
    assert AB.post_safe("report", "x", agent="t") is None


def test_cli_round_trip(board):
    env = {**os.environ, "AGENT_BOARD_DIR": str(board), "AGENT_NAME": "cli"}
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_board.py"), *a],
                                    env=env, capture_output=True, text=True)
    assert run("post", "--kind", "decision", "--summary", "hello").returncode == 0
    assert run("claim", "--files", "a.py", "--summary", "w").returncode == 0
    env["AGENT_NAME"] = "other"
    assert run("claim", "--files", "a.py", "--summary", "w").returncode == 3
    out = run("brief").stdout
    assert "hello" in out and "a.py" in out


def test_checkin_board_summary_is_short_and_robust():
    import checkin as CI
    r = {"today": "2020-03-10", "tags": {"message": "Tags complete for the last week."},
         "context": {"ok": True},
         "uars": {"gate": {"mm": 2.0, "nights": 3, "basis": "2 mm", "steady_clean": 0, "steady_total": 0, "adaptation": 3,
                           "circadian_stabilized": True, "power": "anecdotal"},
                  "symptoms": {"jaw": {"alert": False}}, "direction": "continuity mixed; autonomic better"},
         "latent": {"basis": "2 mm", "n": 3, "steady": 0, "power": "anecdotal",
                    "scores": {"F1": {"adj_z": -0.3}, "dom_frag": {"adj_z": 1.2}}}}
    s = CI.board_summary(r)
    assert s.startswith("2020-03-10") and "2 mm" in s and "anecdotal" in s and len(s) <= AB.SUMMARY_MAX
    assert CI.board_summary({"today": "2020-03-10"}).startswith("2020-03-10")


def test_post_commit_hook_is_tracked_and_executable():
    h = ROOT / ".githooks" / "post-commit"
    assert h.exists() and os.access(h, os.X_OK) and "agent_board.py" in h.read_text()


def test_brief_keeps_newest_and_never_hides_an_unread_notice(board):
    for i in range(6):
        AB.post("decision", f"old decision {i} " + "z" * 200, agent="codex")
    for i in range(3):
        AB.post("code", f"commit {i} " + "z" * 200, agent="git")
    for k in ("checkin", "report"):
        AB.post(k, f"a {k} " + "z" * 200, agent="bot")
    AB.read(agent="claude")
    new = [AB.post("note", f"NEW-{i} " + "z" * 200, agent="codex")["id"] for i in range(3)]
    AB.post("decision", "NEW-decision " + "z" * 200, agent="codex")
    b = AB.brief(agent="claude")
    assert len(b.encode()) <= AB.BRIEF_MAX_BYTES
    assert "commit 2" in b and "NEW-decision" in b and "NEW-2" in b
    missing = [n for i, n in enumerate(new) if f"NEW-{i}" not in b]
    still = "\n".join(AB.read(agent="claude", peek=True))
    assert all(f"#{n} " in still for n in missing)
    assert "more not shown" in b


def test_brief_marks_everything_read_when_it_all_fits(board):
    AB.post("note", "short", agent="codex")
    b = AB.brief(agent="claude")
    assert "short" in b and "more not shown" not in b
    assert AB.read(agent="claude") == []


def test_ref_with_hash_answers_a_question(board):
    q = AB.post("question", "is this open?", agent="codex")
    AB.post("note", "yes", agent="codex", ref=f"#{q['id']}")
    AB.read(agent="claude")
    assert "is this open?" not in AB.brief(agent="claude")


def test_claim_paths_are_normalized(board):
    AB.claim(["./scripts/x.py"], "w", agent="a")
    for f in ("scripts/x.py", "scripts/../scripts/x.py", str(ROOT / "scripts" / "x.py")):
        with pytest.raises(AB.ClaimConflict):
            AB.claim([f], "w", agent="b")
    AB.release([str(ROOT / "scripts" / "x.py")], agent="a")
    assert AB.open_claims() == []


def _claim_once(args):
    d, k = args
    os.environ["AGENT_BOARD_DIR"] = d
    try:
        AB.claim(["same.py"], "race", agent=f"r{k}")
        return True
    except AB.ClaimConflict:
        return False


def test_only_one_of_many_concurrent_claims_wins(board):
    with Pool(8) as p:
        assert sum(p.map(_claim_once, [(str(board), k) for k in range(40)], chunksize=1)) == 1


def test_claim_checks_for_a_clash_inside_the_lock(board, monkeypatch):
    import fcntl
    real, held = AB.open_claims, []

    def spy(*a, **k):
        with open(board / "agent_board.lock", "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        return real(*a, **k)

    monkeypatch.setattr(AB, "open_claims", spy)
    AB.claim(["a.py"], "w", agent="a")
    assert held == [True]


def test_cursor_file_is_replaced_not_rewritten(board):
    AB._set_cursor("a", 1)
    before = (board / "agent_board_cursors.json").stat().st_ino
    AB._set_cursor("b", 2)
    assert (board / "agent_board_cursors.json").stat().st_ino != before
    assert json.loads((board / "agent_board_cursors.json").read_text()) == {"a": 1, "b": 2}
    assert not list(board.glob(".agent_board_cursors.*"))


def test_post_after_a_torn_line_is_not_lost(board):
    AB.post("note", "one", agent="a")
    with open(board / "agent_board.jsonl", "a") as fh:
        fh.write('{"id": 2, "torn')
    AB.post("note", "two", agent="a")
    assert [m["summary"] for m in AB.messages()] == ["one", "two"]


def test_post_commit_hook_passes_odd_file_names_whole(tmp_path):
    import shutil
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "agent_board.py", repo / "scripts")
    env = {**os.environ, "AGENT_BOARD_DIR": str(tmp_path / "b"), "GIT_CONFIG_GLOBAL": os.devnull}
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                                     "-c", f"core.hooksPath={tmp_path / 'none'}", *a],
                                    cwd=repo, env=env, check=True, capture_output=True)
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "root")
    for name in ("a b.txt", "*.py", "é.txt"):
        (repo / name).write_text("x")
        git("add", "--", f":(literal){name}")
    git("commit", "-q", "-m", "odd names; $(touch pwned)")
    subprocess.run(["sh", str(ROOT / ".githooks" / "post-commit")], cwd=repo, env=env, check=True)
    m = json.loads((tmp_path / "b" / "agent_board.jsonl").read_text())
    assert set(m["files"]) == {"a b.txt", "*.py", "é.txt"} and not (repo / "pwned").exists()
