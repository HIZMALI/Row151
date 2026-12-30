from contextlib import closing
from dataclasses import replace
from itertools import permutations
import json

import pytest

from row151 import suite
from row151.engine import Action, database
from row151.pack import parse
from scripts.check_set import cells, check_set, exposed, oracle, sizes, snapshot

FIXED = (
    ("INSERT INTO students VALUES (?)", (151,)),
    ("INSERT INTO submissions VALUES (?,?,?)", (151,1,52)),
    ("INSERT INTO submissions VALUES (?,?,?)", (152,1,60)),
)
INNER, STAR, DISTINCT, ABOVE = "roster-1", "roster-2", "repeat-1", "cutoff-1"
EXPECTED = {
    "000": [], "001": [ABOVE], "010": [DISTINCT], "011": [ABOVE,DISTINCT],
    "100": [INNER,STAR], "101": [ABOVE,INNER,STAR], "110": [DISTINCT,INNER,STAR],
    "111": [ABOVE,DISTINCT,INNER,STAR],
}


@pytest.mark.parametrize("mask", EXPECTED)
def test_fixed_regression_class_independent_of_planner(data, mask):
    with closing(oracle.build(data)) as db:
        original = snapshot(db)
        assert not exposed(original)
        assert sizes(original) == {"roster":[150,150,150],"repeat":[150,150],"cutoff":[105,105]}
        for flag, (statement, params) in zip(mask, FIXED):
            if flag == "1":
                db.execute(statement, params)
        assert exposed(snapshot(db)) == EXPECTED[mask]


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_fixed_edits_are_independent(data, order):
    with closing(oracle.build(data)) as db:
        mask = list("000")
        for i in order:
            db.execute(*FIXED[i])
            mask[i] = "1"
            assert exposed(snapshot(db)) == EXPECTED["".join(mask)]
        rows = snapshot(db)
        assert sizes(rows) == {"roster":[151,150,151],"repeat":[151,151],"cutoff":[106,105]}
        assert cells(rows, "roster", 151) == ["0","Missing","1"]
        assert cells(rows, "repeat", 1) == ["3","2"]
        assert cells(rows, "cutoff", 1) == ["Listed","Missing"]
        assert db.execute("SELECT score FROM submissions WHERE student_id=1 ORDER BY id").fetchall() == [(52,),(52,),(60,)]


def test_real_plan_and_all_subsets(pack, data, monkeypatch):
    plan = suite.plan_set(pack)
    assert not plan.initial and [s.cumulative for s in plan.steps] == [2,3,4]
    assert [s.action.params for s in plan.steps] == [args for _, args in FIXED]
    assert plan.steps[1].observations["repeat"] == ["2","1"]
    assert plan.steps[2].observations["repeat"] == ["3","2"]
    monkeypatch.setattr(suite, "candidates", lambda _: pytest.fail("Selection searched again"))
    for mask, expected in EXPECTED.items():
        result, sql = suite.evaluate(plan, mask)
        assert result["caught"] == expected
        assert result["students"] == 150 + int(mask[0])
        assert result["submissions"] == 150 + mask[1:].count("1")
        assert sql.count("CREATE TABLE students") == 1 and sql.count("CREATE TABLE submissions") == 1
        assert suite.evaluate(plan, mask) == (result, sql)
        replay = check_set(sql.encode(), result, data)
        assert replay["selects"] == 14
        assert {v["id"] for v in result["variants"] if v["lost"]} == set(EXPECTED["111"]) - set(expected)


@pytest.mark.parametrize("size", [1, 7, 37])
def test_sparse_reversed_classes(data, size):
    ids = [100+i*5 for i in range(size)]
    data.update(student_ids=ids[::-1], submissions=[[500+i*7,s,41+i%10] for i,s in enumerate(ids)][::-1])
    plan = suite.plan_set(parse(json.dumps(data).encode()))
    assert plan.steps[0].action.student == max(ids)+1
    assert plan.steps[1].action.params == (max(r[0] for r in data["submissions"])+1, 100, 41)
    result, sql = suite.evaluate(plan, plan.full)
    assert check_set(sql.encode(), result, data)["caught"] == EXPECTED["111"]
    data["submissions"].reverse()
    assert suite.plan_set(parse(json.dumps(data).encode())).steps == plan.steps


def test_preexisting_and_passing_student(data):
    data.update(student_ids=[3,9,18], submissions=[[7,3,88],[8,9,45],[15,9,45]])
    plan = suite.plan_set(parse(json.dumps(data).encode()))
    assert suite.identifiers(plan.initial) == [DISTINCT,INNER,STAR]
    assert [step.action.params for step in plan.steps] == [(16,9,60)]
    assert plan.steps[0].gained == {("cutoff",1)}
    assert suite.evaluate(plan,"0")[0]["caught"] == [DISTINCT,INNER,STAR]


def test_all_already_split(data):
    data["student_ids"].append(999)
    data["submissions"].extend([[151,1,52],[152,1,60]])
    plan = suite.plan_set(parse(json.dumps(data).encode()))
    assert not plan.steps and plan.tried == 0 and plan.initial == plan.final


def test_regression_and_rollback(data, monkeypatch):
    data.update(student_ids=[5], submissions=[[1,5,60]])
    pack = parse(json.dumps(data).encode())
    closes_gap = Action("ordinary", (2,5,61))
    with closing(database(pack)) as db:
        before = suite.measure(db)
        assert suite.caught(before) == {("cutoff",1)}
        assert not suite.caught(suite.probe(db, closes_gap))
        assert suite.measure(db) == before
    monkeypatch.setattr(suite, "candidates", lambda _: iter([closes_gap]))
    plan = suite.plan_set(pack)
    assert not plan.steps and plan.final == plan.initial


def test_reject_gain_that_hides_another_difference(data):
    # A second submission can make another mistake visible while hiding a previous one.
    from row151.engine import Assignment, CUTOFF
    disagree = Assignment("Probe", ("Reference","Variant"), (
        "SELECT student_id FROM submissions WHERE score=61",
        "SELECT student_id FROM submissions WHERE score=61 AND 0"))
    threshold = Assignment("Probe", ("Reference","Variant"), (CUTOFF, CUTOFF.replace(">=",">")))
    from unittest.mock import patch
    data.update(student_ids=[5], submissions=[[1,5,60]])
    pack = parse(json.dumps(data).encode())
    with patch.object(suite, "ASSIGNMENTS", {"previous":threshold, "new":disagree}), \
         patch.object(suite, "candidates", lambda _: iter([Action("ordinary", (2,5,61))])):
        plan = suite.plan_set(pack)
    assert not plan.steps and plan.final == {("previous",1)}


def test_search_limits_and_useless_candidate(pack, monkeypatch):
    assert suite.plan_set(pack, seconds=0).tried == 0
    assert "Time" in suite.plan_set(pack, seconds=0).reason
    partial = suite.plan_set(pack, steps=1)
    assert len(partial.steps) == 1 and "Step" in partial.reason
    assert suite.evaluate(partial, "1")[0]["caught"] == [INNER,STAR]
    monkeypatch.setattr(suite,"candidates", lambda _: iter([Action("ordinary",(151,1,73))]*200))
    none = suite.plan_set(pack, per_round=500)
    assert none.tried == 32 and not none.steps and none.reason.startswith("No further")


def test_dependent_selection_rejected(pack):
    plan = suite.plan_set(pack)
    depends = replace(plan.steps[1], action=Action("ordinary",(151,151,73)))
    with pytest.raises(suite.InvalidSelection):
        suite.evaluate(replace(plan,steps=(plan.steps[0], depends)), "01")
    depends = replace(plan.steps[2], action=Action("same_score",(152,1,36)))
    with pytest.raises(suite.InvalidSelection):
        suite.evaluate(replace(plan,steps=(plan.steps[0], depends)), "01")


def test_verified_file_required(pack, monkeypatch):
    plan = suite.plan_set(pack)
    monkeypatch.setattr(suite, "replay", lambda _: ())
    with pytest.raises(ValueError, match="Unconfirmed"):
        suite.evaluate(plan, plan.full)
