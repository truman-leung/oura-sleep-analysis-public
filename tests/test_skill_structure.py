"""Phase 7 structure check: symlinks, six-field frontmatter, size limits, one-level layout."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CANON = ROOT / ".agents" / "skills"
LINKS = ROOT / ".claude" / "skills"
NEW = ("oura-biometric-validator", "sleep-phenotype-clinician", "biomedical-evidence-verifier")
ALLOWED = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


def frontmatter(p: Path) -> tuple[dict, list[str], str]:
    text = p.read_text()
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    assert m, p
    keys, meta, cur = {}, [], None
    for line in m.group(1).splitlines():
        if line.startswith("  "):
            assert cur == "metadata", f"nested key outside metadata: {line}"
            k, _, v = line.strip().partition(":")
            assert v.strip().startswith('"') or v.strip(), line
            meta.append(k)
        else:
            cur, _, v = line.partition(":")
            keys[cur] = v.strip()
    return keys, meta, m.group(2)


@pytest.mark.parametrize("name", sorted(p.name for p in CANON.iterdir() if p.is_dir()))
def test_symlink_resolves(name):
    link = LINKS / name
    assert link.is_symlink() and link.resolve() == (CANON / name).resolve()


@pytest.mark.parametrize("name", NEW)
def test_new_skill_frontmatter_and_layout(name):
    d = CANON / name
    keys, meta, body = frontmatter(d / "SKILL.md")
    assert set(keys) == ALLOWED, set(keys) ^ ALLOWED
    assert keys["name"] == name
    assert len(keys["description"]) <= 1024 and keys["description"].startswith("Use when")
    assert "Do not use" in keys["description"]
    assert {"version", "evidence_vintage"} <= set(meta)
    assert 'evidence_vintage: "2026-12"' in (d / "SKILL.md").read_text()
    assert len(body.splitlines()) < 300
    for f in d.rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts:  # bytecode from running the scripts
            rel = f.relative_to(d).parts
            assert len(rel) <= 2, f"too deep: {f}"
            if len(rel) == 2:
                assert rel[0] in {"scripts", "references", "assets", "agents"}, f


def test_verifier_is_explicit_only():
    y = (CANON / "biomedical-evidence-verifier" / "agents" / "openai.yaml").read_text()
    assert re.search(r"allow_implicit_invocation:\s*false", y)


def test_agents_md_under_codex_cap():
    assert (ROOT / "AGENTS.md").stat().st_size < 32 * 1024


def test_agents_md_is_a_slim_router():
    """AGENTS.md is a router; detailed rules live in the owning skill's references/."""
    assert (ROOT / "AGENTS.md").stat().st_size <= 10_000


def test_claude_md_loads_only_router_and_active_context():
    lines = [l.strip() for l in (ROOT / "CLAUDE.md").read_text().splitlines() if l.strip()]
    assert lines == ["@AGENTS.md", "@SUBJECT_ACTIVE.md"]


def test_moved_rule_references_exist():
    for rel in ("oura-biometric-validator/references/data-access-and-preprocessing.md",
                "oura-biometric-validator/references/multi-device-bridging.md",
                "sleep-phenotype-clinician/references/analysis-protocol.md"):
        assert (CANON / rel).is_file(), rel


@pytest.mark.parametrize("name", sorted(p.name for p in CANON.iterdir() if p.is_dir()))
def test_skill_description_is_short(name):
    keys, _, _ = frontmatter(CANON / name / "SKILL.md")
    d = keys["description"]
    assert d.startswith("Use when") and "Do not use" in d and len(d) <= 350, (name, len(d))
