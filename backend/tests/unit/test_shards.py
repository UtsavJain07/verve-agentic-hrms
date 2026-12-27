"""CI's shard map names every test file exactly once, so splitting the suite skips no test."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TESTPATHS = ("backend/tests", "evals/tests")
MAP = ROOT / "backend/tests/shards.json"


def collected_files() -> set[str]:
    found: set[str] = set()
    for base in TESTPATHS:
        for pattern in ("test_*.py", "*_test.py"):
            found |= {
                f.relative_to(ROOT).as_posix()
                for f in (ROOT / base).rglob(pattern)
                if "__pycache__" not in f.parts
            }
    return found


def test_every_test_file_is_in_exactly_one_shard() -> None:
    shards: dict[str, list[str]] = json.loads(MAP.read_text(encoding="utf-8"))
    assert sorted(shards) == ["1", "2"]
    listed = [f for files in shards.values() for f in files]
    assert len(listed) == len(set(listed)), "a file is in two shards"
    files = collected_files()
    assert set(listed) - files == set(), "the map names a file that does not exist"
    missing = files - set(listed)
    assert missing == set(), (
        "a test file is in no shard: add it to one in backend/tests/shards.json"
    )
