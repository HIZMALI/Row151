"""Only numeric course data and known case IDs can cross the data boundary."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "sample" / "course-pack.json"
APPROVED = "1ec34608c66c95912b402c878a81099e2ad36969f2fbd57b4cc77bda9cbdb28f"
MAX_BYTES = 65_536
CASES = ("roster", "repeat", "cutoff")
FIELDS = {"course_id", "version", "case_ids", "student_ids", "submissions"}


def unique_keys(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate key")
    return obj


def integer(value, low=1, high=2_147_483_646):
    return type(value) is int and low <= value <= high


@dataclass(frozen=True)
class Pack:
    students: tuple[int, ...]
    submissions: tuple[tuple[int, int, int], ...]
    digest: str
    version: int = 1
    course: str = "sql-lab"


def parse(raw: bytes, *, public=False) -> Pack:
    if len(raw) > MAX_BYTES:
        raise ValueError("Course pack is too large")
    digest = sha256(raw).hexdigest()
    if public and digest != APPROVED:
        raise ValueError("Unapproved sample")
    try:
        data = json.loads(raw.decode("utf8"), object_pairs_hook=unique_keys)
    except (UnicodeError, RecursionError, ValueError):
        raise ValueError("Invalid course pack") from None
    if (type(data) is not dict or data.keys() != FIELDS or data["course_id"] != "sql-lab"
            or not integer(data["version"], 1, 1) or data["case_ids"] != list(CASES)):
        raise ValueError("Unsupported course pack")
    students, rows = data["student_ids"], data["submissions"]
    if (type(students) is not list or not 1 <= len(students) <= 500
            or not all(map(integer, students)) or len(students) != len(set(students))):
        raise ValueError("Invalid student IDs")
    if type(rows) is not list or len(rows) > 2000:
        raise ValueError("Invalid submissions")
    known, used = set(students), set()
    for row in rows:
        if (type(row) is not list or len(row) != 3 or not integer(row[0]) or row[0] in used
                or not integer(row[1]) or row[1] not in known or not integer(row[2], 0, 100)):
            raise ValueError("Invalid submission")
        used.add(row[0])
    return Pack(tuple(sorted(known)), tuple(sorted(map(tuple, rows))), digest)
