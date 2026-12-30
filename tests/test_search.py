from collections import Counter
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import pytest

from sample import verify_examples as oracle
from row151 import engine
from row151.engine import (ASSIGNMENTS, Action, candidates, database, differences, focus,
                           replay, results, search, sizes, trial)
from row151.pack import CASES, MAX_BYTES, parse


def encode(data):
    return parse(json.dumps(data).encode())


@pytest.mark.parametrize("n", (1, 7, 37, 149, 150))
def test_independent_reference(data, n):
    for key in ("student_ids", "submissions"):
        data[key] = data[key][:n]
    with closing(oracle.build(data)) as reference:
        report = oracle.inspect(reference, data)
        for case in CASES:
            found = search(encode(data), ASSIGNMENTS[case])
            assert found.before == tuple(oracle.results(reference, case))
            assert report[case]["probes"][found.action.kind] == len(found.newly_split)
            assert found.action.params[0] == n+1
            with closing(sqlite3.connect(":memory:")) as clean:
                clean.executescript(found.proof)
                assert found.after == tuple(oracle.results(clean, case))
                assert clean.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("case,before,after,cells", [
    ("roster", [150]*3, [151,150,151], ["0","Missing","1"]),
    ("repeat", [150]*2, [150,150], ["2","1"]),
    ("cutoff", [105]*2, [106,105], ["Listed","Missing"]),
])
def test_every_result(pack, case, before, after, cells):
    f = search(pack, ASSIGNMENTS[case])
    assert sizes(f.before) == before and sizes(f.after) == after
    assert f.summary()["cells"] == cells
    assert replay(f.proof) == f.before + f.after
    assert search(pack, ASSIGNMENTS[case]).proof == f.proof


def test_unordered_sparse_keys(data):
    data.update(student_ids=[70, 3, 18], submissions=[[999,3,82], [8,70,52], [56,18,69]])
    pack = encode(data)
    assert search(pack, ASSIGNMENTS["roster"]).action == Action("new_student", (71,))
    assert search(pack, ASSIGNMENTS["repeat"]).action == Action("same_score", (1000,70,52))
    assert search(pack, ASSIGNMENTS["cutoff"]).action == Action("exact_cutoff", (1000,70,60))
    data["submissions"].reverse()
    data["student_ids"].reverse()
    assert list(candidates(pack)) == list(candidates(encode(data)))


def test_no_submissions(data):
    data["submissions"] = []
    pack = encode(data)
    assert search(pack, ASSIGNMENTS["cutoff"]).action.params == (1,1,60)
    assert search(pack, ASSIGNMENTS["repeat"], "same_score").action is None


def test_original_already_sufficient(data):
    data["student_ids"].append(999)
    f = search(encode(data), ASSIGNMENTS["roster"])
    assert differences(f.before) == (1,2)
    assert f.action is None and f.tried == 0


def test_ignores_existing_differences(data):
    data["submissions"].append([1000,1,52])
    assignment = ASSIGNMENTS["roster"]
    mixed = replace(assignment, queries=assignment.queries + ASSIGNMENTS["repeat"].queries[1:],
                    labels=assignment.labels + ("Distinct",))
    f = search(encode(data), mixed)
    assert differences(f.before) == (3,) and f.newly_split == [1,2]


def test_maximize_newly_exposed(pack):
    a = ASSIGNMENTS["roster"]
    mixed = replace(a, labels=a.labels + ("Distinct",), queries=a.queries + ASSIGNMENTS["repeat"].queries[1:])
    f = search(pack, mixed, remembered="same_score")
    assert f.action.kind == "new_student" and not f.recalled
    assert f.newly_split == [1,2] and f.tried == 32


def test_equivalent_control_and_budget(pack):
    a = ASSIGNMENTS["repeat"]
    same = replace(a, queries=(a.queries[0], a.queries[0].replace("COUNT(t.id)", "COUNT(t.score)")))
    f = search(pack, same)
    assert f.tried == 32 and not f.action
    assert f.summary()["outcome"] == "No difference found within this search"
    assert search(pack, a, seconds=0).tried == 0
    assert search(pack, a, limit=1).action is None


def test_multisets_and_null():
    assert differences((Counter([(1,), (1,), (2,)]), Counter([(2,), (1,), (2,)]))) == (1,)
    assert differences((Counter([(1,), (2,)]), Counter([(2,), (1,)]))) == ()
    assert focus((Counter([(3,None)]), Counter(), Counter([(3,0)])), 3) == ["NULL","Missing","0"]


def test_all_probes_rollback(pack):
    a = ASSIGNMENTS["roster"]
    with closing(database(pack)) as db:
        baseline = results(db, a)
        for action in list(candidates(pack))[:8]:
            trial(db, a, action)
            assert results(db, a) == baseline
            assert db.execute("SELECT count(*) FROM submissions").fetchone() == (150,)
        with pytest.raises(sqlite3.IntegrityError):
            trial(db, a, Action("new_student",(1,)))
        assert results(db, a) == baseline and not db.in_transaction


def test_replay_failure_is_fatal(pack, monkeypatch):
    monkeypatch.setattr(engine, "replay", lambda _: ())
    with pytest.raises(ValueError, match="Clean database"):
        search(pack, ASSIGNMENTS["roster"])


@pytest.mark.parametrize("field,value", [
    ("student_ids", []), ("student_ids", [1,1]), ("student_ids", ["Ada"]),
    ("student_ids", [True]), ("student_ids", [0]), ("student_ids", list(range(1,502))),
    ("submissions", [[1,1,63],[1,2,46]]), ("submissions", [[1,999,50]]),
    ("submissions", [[1,True,50]]), ("submissions", [[1,1,False]]),
    ("submissions", [[1,1,-1]]), ("submissions", [[1,1,101]]), ("submissions", [[1,1,50.25]]),
    ("submissions", [[1,1,50,"Ada"]]), ("submissions", [[1,1,50]]*2001),
    ("case_ids", ["roster","dynamic"]), ("course_id", "unknown"), ("version", True),
    ("sql", "SELECT 1"), ("url", "http://example.com"), ("student_name","Ada"),
])
def test_invalid_fields(data, field, value):
    data[field] = value
    with pytest.raises(ValueError):
        encode(data)


def test_malformed(raw):
    for content in (b"{", b"[]" , b" "*(MAX_BYTES+1), b'{"version":1,'+raw[1:], b"["*2000):
        with pytest.raises(ValueError):
            parse(content)
    with pytest.raises(ValueError, match="Unapproved"):
        parse(raw+b" ", public=True)

def test_distinct_candidate_databases(pack, monkeypatch):
    users = []
    def observe(db, assignment, action):
        users.append(db)
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        return trial(db, assignment, action)
    monkeypatch.setattr(engine, "trial", observe)
    f = search(pack, ASSIGNMENTS["cutoff"])
    assert len(set(users)) == f.tried == 3
