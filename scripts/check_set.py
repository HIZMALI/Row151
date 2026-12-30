"""Development-only replay with the independent seed queries. No network or app imports."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from sample import verify_examples as oracle

SAMPLE = json.loads((Path(__file__).resolve().parents[1] / "sample/course-pack.json").read_bytes())


def snapshot(db):
    return {case: oracle.results(db, case) for case in oracle.CASES}


def exposed(rows):
    return sorted(f"{case}-{i}" for case, variants in rows.items()
                  for i, variant in enumerate(variants) if variant != variants[0])


def sizes(rows):
    return {case: [counter.total() for counter in group] for case, group in rows.items()}


def cells(rows, case, student):
    values = []
    for counter in rows[case]:
        matches = [row for row in counter.elements() if row[0] == student]
        assert len(matches) <= 1
        if not matches:
            values.append("Missing")
        elif len(matches[0]) == 1:
            values.append("Listed")
        else:
            values.append("NULL" if matches[0][1] is None else str(matches[0][1]))
    return values


def check_set(raw, data, sample=SAMPLE):
    assert sha256(raw).hexdigest() == data["digest"]
    with closing(oracle.build(sample)) as source, closing(sqlite3.connect(":memory:")) as db:
        before = snapshot(source)
        statements, sql = [], ""
        for line in raw.decode("utf8").splitlines(keepends=True):
            sql += line
            if sqlite3.complete_statement(sql):
                cursor = db.execute(sql)
                if cursor.description:
                    statements.append(Counter(cursor))
                sql = ""
        assert not sql.strip() and not db.in_transaction
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        after = snapshot(db)
        assert statements == [result for snap in (before, after) for group in snap.values() for result in group]
        assert sizes(before) == data["before"] and sizes(after) == data["after"]
        assert exposed(before) == data["initial"] and exposed(after) == data["caught"]
        selected = [s for enabled, s in zip(data["mask"], data["steps"]) if enabled == "1"]
        for step in selected:
            source.execute(step["sql"])
        for table in ("students", "submissions"):
            query = f"SELECT * FROM {table} ORDER BY id"
            actual = db.execute(query).fetchall()
            assert actual == source.execute(query).fetchall() and len(actual) == data[table]
        observed = {}
        for v in data["variants"]:
            case, i = v["id"].split("-")
            assert v["caught"] == (v["id"] in exposed(after))
            if v["student"] is not None:
                found = cells(after, case, v["student"])
                assert v["cells"] == [found[0], found[int(i)]]
                observed[v["id"]] = dict(student=v["student"], cells=v["cells"])
        return dict(mask=data["mask"], initial=exposed(before), caught=exposed(after),
                    students=data["students"], submissions=data["submissions"],
                    before=sizes(before), after=sizes(after), observations=observed,
                    selects=len(statements), integrity="ok", foreign_keys="ok", multisets_match=True)
