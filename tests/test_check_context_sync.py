import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_context_sync as C  # noqa: E402

EXAMPLE = json.loads((Path(__file__).resolve().parent.parent / "subject.example.json").read_text())


def fixture_md(cfg: dict) -> str:
    rows = ["| Window key | Start | End | Rule |", "|---|---|---|---|"]
    rows += [f"| `{k}` | {a} | {b} | note |" for k, (a, b) in cfg["windows"].items()]
    rows += ["", "| Date key | Date |", "|---|---|"] + [f"| `{k}` | {v} |" for k, v in cfg["dates"].items()]
    return "# Active\n\n" + "\n".join(rows) + "\n"


def test_in_sync_example(tmp_path):
    p = tmp_path / "SUBJECT_ACTIVE.md"
    p.write_text(fixture_md(EXAMPLE))
    assert C.status(EXAMPLE, p) == {"ok": True, "problems": []}


def test_tracked_example_pair_in_sync():
    assert C.status(EXAMPLE, C.ACTIVE_EXAMPLE) == {"ok": True, "problems": []}
    assert C.main(["--example"]) == 0


def test_detects_changed_missing_and_extra_keys():
    md = fixture_md(EXAMPLE)
    k, (a, b) = next(iter(EXAMPLE["windows"].items()))
    md = md.replace(f"| `{k}` | {a} | {b} |", f"| `{k}` | {a} | 2099-01-01 |")
    dk = next(iter(EXAMPLE["dates"]))
    md = "\n".join(l for l in md.splitlines() if not l.startswith(f"| `{dk}`")) + "\n| `bogus_key` | 2020-01-01 |\n"
    probs = C.check(EXAMPLE, md)
    assert any(k in p and "2099-01-01" in p for p in probs)
    assert any(dk in p and "missing" in p for p in probs)
    assert any("bogus_key" in p for p in probs)


def test_missing_file(tmp_path):
    assert not C.status(EXAMPLE, tmp_path / "nope.md")["ok"]


def test_runs_without_pandas():
    """check_context_sync.py must not pull in pandas (it runs under bare python3)."""
    import subprocess
    import sys
    code = ("import sys; sys.path.insert(0, 'scripts'); import check_context_sync; "
            "assert 'pandas' not in sys.modules, 'pandas imported'")
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    subprocess.run([sys.executable, "-c", code], cwd=root, check=True)
