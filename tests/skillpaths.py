import sys
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / ".claude" / "skills"


def add(skill: str) -> Path:
    p = SKILLS / skill / "scripts"
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
    return p
