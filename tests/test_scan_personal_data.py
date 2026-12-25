import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import scan_personal_data as P  # noqa: E402

NOREPLY = "1+x@users.noreply.github.com"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A throwaway repo with fictional local subject files."""
    r = tmp_path / "r"
    (r / ".oura").mkdir(parents=True)
    (r / ".oura/lit_denylist.txt").write_text("Quillfeather\n")
    (r / "subject.local.json").write_text(json.dumps({"dates": {"trial_start": "2031-05-06"}, "recreational_drug_tags": ["Zedsubstance"]}))
    (r / "SUBJECT_ACTIVE.md").write_text("- lab result 2031-07-08\n")
    monkeypatch.setattr(P, "ROOT", r)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    return r


def commit(r, files, msg="m", email=NOREPLY):
    for name, text in files.items():
        (r / name).parent.mkdir(parents=True, exist_ok=True)
        (r / name).write_text(text)
    env = {**os.environ, **{f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "x"), ("EMAIL", email))}}
    subprocess.run(["git", "add", *files], cwd=r, check=True)
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "commit", "-qm", msg], cwd=r, check=True, env=env)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=r, check=True, capture_output=True, text=True).stdout.strip()


def test_clean_commit_passes(repo):
    commit(repo, {"a.py": "x = '2020-01-01'  # what matters\n"})
    assert P.main([]) == 0


@pytest.mark.parametrize("files,msg,email", [
    ({"a.py": "# Dr. Quillfeather\n"}, "m", NOREPLY), ({"a.py": "# quillFEATHER\n"}, "m", NOREPLY),
    ({"a.py": "r'zedsubstance'\n"}, "m", NOREPLY), ({"a.py": "d = '2031-07-08'\n"}, "m", NOREPLY), ({"a.py": "d = '2031-05-06'\n"}, "m", NOREPLY),
    ({"subject.example.json": '{"trial_start": "2020-05-06"}'}, "m", NOREPLY),
    ({"a.py": "x\n"}, "Saw Quillfeather", NOREPLY), ({"a.py": "x\n"}, "m", "me@mail.example")])
def test_each_kind_of_leak_is_found_without_printing_it(repo, capsys, files, msg, email):
    commit(repo, files, msg, email)
    assert P.main([]) == 1
    out = capsys.readouterr().out
    assert "Quillfeather" not in out and "05-06" not in out and "me@mail" not in out


def pushed(sha, old="0" * 40, ref="refs/heads/main"):
    return P.pushed([f"refs/heads/main {sha} {ref} {old}"], P.local_facts())


def test_pre_push_scans_history_not_just_the_tip(repo):
    old = commit(repo, {"a.py": "Quillfeather\n"})
    new = commit(repo, {"a.py": "clean\n"})
    facts = P.local_facts()
    assert pushed(new) == ([new, old], [])
    assert any(P.scan_commit(old, facts)) and not P.scan_commit(new, facts)
    assert pushed(new, old) == ([new], [])
    assert P.pushed([f"(delete) {'0' * 40} refs/heads/main {new}"], facts) == ([], [])


@pytest.mark.parametrize("text", ["2031/05/06", "20310506", "2031_05_06", "2031-5-6", "05/06/2031", "06.05.2031", "6 May 2031",
                                  "May 6, 2031", "6th of May 2031", "dr_quillfeather"])
def test_other_spellings_are_found(repo, text):
    commit(repo, {"a.py": f"x = 1  # {text}\n"})
    assert P.main([]) == 1


def test_accents_match_in_either_unicode_form(repo):
    (repo / ".oura/lit_denylist.txt").write_text("M\u00fcllerson\n")
    commit(repo, {"a.py": "Mu\u0308llerson\n"})
    assert P.main([]) == 1


def test_file_names_ref_names_and_author_names_are_checked(repo, capsys):
    sha = commit(repo, {"Quillfeather/2031-05-06.txt": "x\n"})
    assert P.main([]) == 1
    assert "Quillfeather" not in (out := capsys.readouterr().out) and "05-06" not in out
    assert pushed(sha, ref="refs/heads/Quillfeather")[1]
    facts = P.local_facts()
    assert P.scan_person("author", "Ann Quillfeather", NOREPLY, facts)
    assert not P.scan_person("author", "Quillfeather", "1+ann-quillfeather@users.noreply.github.com", facts)


def test_unreadable_files_are_reported(repo):
    (repo / "a.bin").write_bytes("Quillfeather".encode("utf-16"))
    commit(repo, {"b.py": "x\n"})
    subprocess.run(["git", "add", "a.bin"], cwd=repo, check=True)
    commit(repo, {"b.py": "y\n"})
    assert P.main([]) == 1


def git(r, *a):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}   # an exported identity would win over -c
    return subprocess.run(["git", "-c", "user.name=x", "-c", f"user.email={NOREPLY}", *a], cwd=r, check=True, env=env,
                          capture_output=True, text=True).stdout.strip()


def test_tags_are_scanned_and_must_lead_to_a_commit(repo):
    sha = commit(repo, {"a.py": "x\n"})
    git(repo, "tag", "-a", "ok", "-m", "fine")
    git(repo, "tag", "-a", "bad", "-m", "Saw Quillfeather")
    git(repo, "-c", "user.email=me@mail.example", "tag", "-a", "mail", "-m", "fine")
    git(repo, "tag", "tree", "HEAD^{tree}")
    assert pushed(git(repo, "rev-parse", "ok")) == ([sha], [])
    for t in ("bad", "mail", "tree"):
        assert pushed(git(repo, "rev-parse", t))[1], t


def test_a_replacement_object_does_not_hide_the_real_commit(repo):
    bad = commit(repo, {"a.py": "Quillfeather\n"})
    good = commit(repo, {"a.py": "x\n"})
    git(repo, "replace", bad, good)
    assert P.scan_commit(bad, P.local_facts())


def test_no_denylist_fails_closed(repo):
    commit(repo, {"a.py": "x\n"})
    (repo / ".oura/lit_denylist.txt").write_text("\n")
    assert P.main([]) == 2 and P.main(["--pre-push"]) == 2


def test_hook_blocks_the_push_and_honours_a_private_remote(repo, tmp_path):
    """Real `git push` to a local bare repo through .githooks/pre-push."""
    (repo / "scripts").mkdir()
    (repo / "scripts/scan_personal_data.py").write_text((REPO / "scripts/scan_personal_data.py").read_text())
    commit(repo, {"a.py": "Quillfeather\n"})
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    subprocess.run(["git", "config", "core.hooksPath", str(REPO / ".githooks")], cwd=repo, check=True)
    push = lambda: subprocess.run(["git", "push", str(bare), "main"], cwd=repo, capture_output=True, text=True)
    refs = lambda: subprocess.run(["git", "ls-remote", str(bare)], capture_output=True, text=True).stdout
    assert push().returncode != 0 and refs() == ""
    subprocess.run(["git", "config", "--add", "personalscan.privateUrl", str(bare)], cwd=repo, check=True)
    assert push().returncode == 0 and "refs/heads/main" in refs()


def test_a_push_from_a_linked_worktree_uses_the_main_checkouts_lists(repo, tmp_path):
    (repo / "scripts").mkdir()
    (repo / "scripts/scan_personal_data.py").write_text((REPO / "scripts/scan_personal_data.py").read_text())
    commit(repo, {"a.py": "x\n", "scripts/scan_personal_data.py": (REPO / "scripts/scan_personal_data.py").read_text()})
    wt, bare = tmp_path / "wt", tmp_path / "bare.git"
    git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    commit(wt, {"b.py": "Quillfeather\n"})
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    r = subprocess.run(["git", "-c", f"core.hooksPath={REPO / '.githooks'}", "push", str(bare), "side"], cwd=wt,
                       capture_output=True, text=True)
    assert r.returncode != 0 and "denylisted" in r.stdout + r.stderr, r.stdout + r.stderr
