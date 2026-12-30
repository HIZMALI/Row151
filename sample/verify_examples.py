"""Offline checks for the Row 151 teaching examples. Python 3.10+ standard library.
Only runs the fixed SQL below. This is an independent reference, not the app.
"""
from pathlib import Path
from collections import Counter
import json
import sqlite3

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE students (id INTEGER PRIMARY KEY);
CREATE TABLE submissions (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id),
    score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100)
);
"""
BASE = """SELECT s.id, COUNT(t.id) AS n
FROM students AS s LEFT JOIN submissions AS t ON t.student_id=s.id
GROUP BY s.id ORDER BY s.id"""
BOUNDARY = """SELECT DISTINCT student_id FROM submissions WHERE score >= 60 ORDER BY student_id"""
CASES = {
    "roster": [BASE, BASE.replace("LEFT JOIN", "INNER JOIN"), BASE.replace("COUNT(t.id)", "COUNT(*)")],
    "repeat": [BASE, BASE.replace("COUNT(t.id)", "COUNT(DISTINCT t.score)")],
    "cutoff": [BOUNDARY, BOUNDARY.replace(">= 60", "> 60")],
}

def build(pack):
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO students VALUES (?)", [(i,) for i in pack["student_ids"]])
    db.executemany("INSERT INTO submissions VALUES (?, ?, ?)", pack["submissions"])
    db.commit()
    return db

def results(db, case):
    return [Counter(db.execute(q).fetchall()) for q in CASES[case]]

def inspect(db, pack):
    sid = max(pack["student_ids"]) + 1
    tid = max(r[0] for r in pack["submissions"]) + 1
    first = pack["submissions"][0]
    assert first[2] < 60 and all(r[2] != 60 for r in pack["submissions"])
    probes = {
        "new_student": ("INSERT INTO students VALUES (?)", (sid,)),
        "same_score": ("INSERT INTO submissions VALUES (?, ?, ?)", (tid, first[1], first[2])),
        "exact_cutoff": ("INSERT INTO submissions VALUES (?, ?, ?)", (tid, first[1], 60)),
    }
    expect = {"roster": [2,0,0], "repeat": [0,1,0], "cutoff": [0,0,1]}
    out = {}
    for case in pack["case_ids"]:
        base = results(db, case)
        assert all(r == base[0] for r in base)
        report = {"baseline_rows":sum(base[0].values()), "baseline_queries":len(base), "probes":{}}
        for name,(sql,values) in probes.items():
            db.execute("SAVEPOINT trial")
            db.execute(sql,values)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            trial = results(db, case)
            differences = sum(r != trial[0] for r in trial[1:])
            report["probes"][name] = differences
            if name == "new_student" and case == "roster":
                focus = [[row[1] for row in r.elements() if row[0] == sid] for r in trial]
                assert focus == [[0],[],[1]]
                report["new_id"] = sid
                report["counts_by_query_for_new_id"] = [f[0] if f else None for f in focus]
                assert [sum(r.values()) for r in trial] == [sid,sid-1,sid]
            db.execute("ROLLBACK TO trial")
            db.execute("RELEASE trial")
            assert results(db, case) == base
        assert list(report["probes"].values()) == expect[case]
        out[case] = report
    return out

if __name__ == "__main__":
    pack = json.loads(Path(__file__).with_name("course-pack.json").read_text(encoding="utf8"))
    assert len(pack["student_ids"]) == len(pack["submissions"]) == 150
    db = build(pack)
    output = inspect(db, pack)
    db.close()
    print(json.dumps(output,indent=2))
    for n in (1, 7, 37, 149):
        p = {**pack,"student_ids":pack["student_ids"][:n],"submissions":pack["submissions"][:n]}
        db = build(p)
        assert inspect(db, p)["roster"]["new_id"] == n+1
        db.close()
    print("PASS: 3 cases x 3 independent probes x 5 roster sizes. Each probe rolled back.")
