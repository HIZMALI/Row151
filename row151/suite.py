"""Find and replay a bounded sequence of edits on a single synthetic class."""
from contextlib import closing
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import islice
import json
from time import monotonic

from .engine import (
    ADD_STUDENT, ADD_WORK, ASSIGNMENTS, MAX_TRIALS, SCHEMA, TEMPLATE_VERSION,
    Action, candidates, database, differences, focus, literal, replay, results, sizes,
)
from .pack import Pack

MAX_STEPS = 4
SET_SECONDS = 2.0


class InvalidSelection(ValueError):
    pass


def measure(db):
    return {case: results(db, task) for case, task in ASSIGNMENTS.items()}


def caught(snapshot):
    return frozenset((case, i) for case, rows in snapshot.items() for i in differences(rows))


def counts(snapshot):
    return {case: sizes(rows) for case, rows in snapshot.items()}


def key(pair):
    case, index = pair
    return f"{case}-{index}"


def identifiers(pairs):
    return sorted(map(key, pairs))


def current_pack(db, original):
    return replace(original,
                   students=tuple(r[0] for r in db.execute("SELECT id FROM students ORDER BY id")),
                   submissions=tuple(db.execute("SELECT id,student_id,score FROM submissions ORDER BY id")))


def apply(db, action):
    if action.kind == "same_score":
        present = db.execute("SELECT 1 FROM submissions WHERE student_id=? AND score=? LIMIT 1",
                             action.params[1:]).fetchone()
        if not present:
            raise InvalidSelection("The original score is required.")
    if action.kind != "new_student" and not db.execute(
            "SELECT 1 FROM students WHERE id=?", (action.student,)).fetchone():
        raise InvalidSelection("The student row is required.")
    db.execute(action.statement, action.params)


def probe(db, action):
    db.execute("SAVEPOINT suite_probe")
    try:
        apply(db, action)
        return measure(db)
    finally:
        db.execute("ROLLBACK TO suite_probe")
        db.execute("RELEASE suite_probe")


@dataclass(frozen=True)
class Step:
    action: Action
    gained: frozenset
    cumulative: int
    totals: dict
    observations: dict

    def detail(self):
        return dict(kind=self.action.kind, student=self.action.student, sql=self.action.sql(),
                    score=None if self.action.kind == "new_student" else self.action.params[2],
                    gained=identifiers(self.gained), cumulative=self.cumulative,
                    totals=self.totals, observations=self.observations)


@dataclass(frozen=True)
class Plan:
    pack: Pack
    steps: tuple[Step, ...]
    initial: frozenset
    final: frozenset
    tried: int
    reason: str
    trials_by_round: tuple[int, ...]
    origin: str = ""

    def for_source(self, status):
        # A fresh download and its cached copy are the same source.
        return replace(self, origin="box" if status in ("fresh", "cached") else status)

    @property
    def token(self):
        signature = [self.origin, self.pack.digest, self.pack.version, TEMPLATE_VERSION,
                     [(case, a.queries, a.labels) for case, a in ASSIGNMENTS.items()],
                     [s.detail() for s in self.steps], self.reason]
        return sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()

    @property
    def full(self):
        return "1" * len(self.steps)


def plan_set(pack, *, seconds=SET_SECONDS, steps=MAX_STEPS, per_round=MAX_TRIALS):
    """Compare every candidate with the same accumulated classroom, in stable order."""
    deadline = monotonic() + min(SET_SECONDS, seconds)
    total = sum(len(task.queries)-1 for task in ASSIGNMENTS.values())
    chosen = []
    trials = []
    reason = "Step limit reached."
    with closing(database(pack)) as db:
        current = measure(db)
        initial = seen = caught(current)
        while len(seen) < total and len(chosen) < min(steps, MAX_STEPS):
            best, gain = None, frozenset()
            tried = 0
            options = candidates(current_pack(db, pack))
            for action in islice(options, max(0, min(per_round, MAX_TRIALS))):
                if monotonic() >= deadline:
                    break
                trial = probe(db, action)
                tried += 1
                observed = caught(trial)
                if not seen.issubset(observed):
                    continue
                new = observed - seen
                if len(new) > len(gain):
                    best, gain = (action, trial), new
                    if len(observed) == total:
                        break
            if tried:
                trials.append(tried)
            if monotonic() >= deadline:
                reason = "Time limit reached."
                break
            if best is None:
                reason = "No further difference found within this search."
                break
            winner, expected = best
            with closing(database(pack)) as clean:
                for previous in chosen:
                    apply(clean, previous.action)
                apply(clean, winner)
                if measure(clean) != expected:
                    raise ValueError("Unconfirmed test step")
            apply(db, winner)
            current = measure(db)
            if current != expected:
                raise ValueError("Working copy diverged")
            seen = caught(current)
            chosen.append(Step(winner, gain, len(seen), counts(current),
                               {k: focus(rows, winner.student) for k, rows in current.items()}))
        if len(seen) == total:
            reason = ""
    return Plan(pack, tuple(chosen), initial, seen, sum(trials), reason, tuple(trials))


def proof_sql(pack, actions, before, after):
    lines = [
        "-- Row 151 | Instructor verification file",
        "-- Contains intentionally incorrect SQL. Do not distribute as an answer key.",
        "-- Run once in an empty SQLite database. Uses fictional classroom records.",
        f"-- Course pack v{pack.version} | Query templates v{TEMPLATE_VERSION}",
        SCHEMA, "BEGIN;",
        *(literal(ADD_STUDENT, (sid,)) for sid in pack.students),
        *(literal(ADD_WORK, row) for row in pack.submissions),
        "COMMIT;",
    ]
    for phase, snapshot in (("Original class", before), ("Selected test set", after)):
        if phase == "Selected test set":
            lines.extend(["", "-- Apply only the selected rows, in plan order.", "BEGIN;"])
            for act in actions:
                if act.kind == "new_student":
                    lines.append(f"-- Add student {act.student} without a submission.")
                elif act.kind == "same_score":
                    lines.append(f"-- Give student {act.student} another submission with the same score.")
                else:
                    lines.append(f"-- Add a score of {act.params[2]} for student {act.student}.")
                lines.append(act.sql())
            lines.append("COMMIT;")
        lines.extend(["", f"-- {phase} | {len(caught(snapshot))} variants differ from their references."])
        for case, task in ASSIGNMENTS.items():
            lines.append("-- " + task.goal)
            for i, query in enumerate(task.queries):
                rows = snapshot[case][i]
                status = "reference" if not i else ("differs" if rows != snapshot[case][0] else "matches")
                lines.append(f"-- {task.labels[i]} | {status} | {rows.total()} rows")
                if status == "differs":
                    ref = snapshot[case][0]
                    sid = min(row[0] for row in ((ref - rows) + (rows - ref)))
                    expected, actual = focus((ref, rows), sid)
                    lines.append(f"-- Student {sid} | Expected {expected} | Observed {actual}")
                lines.extend([query + ";", ""])
    script = "\n".join(lines)
    expected = tuple(result for snap in (before, after) for rows in snap.values() for result in rows)
    if replay(script) != expected:
        raise ValueError("Unconfirmed combined proof")
    return script


def observations(plan, after):
    items = []
    for case, task in ASSIGNMENTS.items():
        reference, *variants = after[case]
        for i, variant in enumerate(variants, 1):
            diff = (reference - variant) + (variant - reference)
            student = min((row[0] for row in diff), default=None)
            if student is None:
                student = next((s.action.student for s in plan.steps if (case, i) in s.gained), None)
            items.append(dict(id=key((case, i)), case=case, label=task.labels[i], student=student,
                              cells=focus((reference, variant), student) if student is not None else [],
                              caught=bool(diff), lost=not diff and (case, i) in plan.final))
    return items


def evaluate(plan, mask):
    if (type(mask) is not str or len(mask) != len(plan.steps) or set(mask) - {"0", "1"}):
        raise InvalidSelection("Invalid selection")
    actions = [s.action for s, enabled in zip(plan.steps, mask) if enabled == "1"]
    with closing(database(plan.pack)) as db:
        before = measure(db)
        for action in actions:
            apply(db, action)
        after = measure(db)
        students, submissions = db.execute(
            "SELECT (SELECT COUNT(*) FROM students), (SELECT COUNT(*) FROM submissions)").fetchone()
    if caught(before) != plan.initial or (mask == plan.full and caught(after) != plan.final):
        raise ValueError("Recheck did not match plan")
    script = proof_sql(plan.pack, actions, before, after)
    variants = observations(plan, after)
    return dict(plan=plan.token, mask=mask, steps=[s.detail() for s in plan.steps],
                before=counts(before), after=counts(after), initial=identifiers(plan.initial),
                caught=identifiers(caught(after)), variants=variants, total=len(variants),
                students=students, submissions=submissions, tried=plan.tried, reason=plan.reason,
                rounds=len(plan.trials_by_round), trials_by_round=list(plan.trials_by_round),
                verified=True, digest=sha256(script.encode()).hexdigest()), script
