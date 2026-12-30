"""Trusted SQL templates and a one-row, budgeted counterexample search."""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import sqlite3
from time import monotonic

from .pack import Pack

TEMPLATE_VERSION = 1
MAX_TRIALS, SECONDS = 32, 0.75
SCHEMA = """PRAGMA foreign_keys=ON;
CREATE TABLE students (id INTEGER PRIMARY KEY);
CREATE TABLE submissions (
  id INTEGER PRIMARY KEY,
  student_id INTEGER NOT NULL REFERENCES students(id),
  score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100)
);"""
COUNT = """SELECT s.id, COUNT(t.id) AS n
FROM students AS s
LEFT JOIN submissions AS t ON t.student_id=s.id
GROUP BY s.id
ORDER BY s.id"""
CUTOFF = """SELECT DISTINCT student_id
FROM submissions
WHERE score >= 60
ORDER BY student_id"""
ADD_STUDENT = "INSERT INTO students (id) VALUES (?)"
ADD_WORK = "INSERT INTO submissions (id, student_id, score) VALUES (?, ?, ?)"


@dataclass(frozen=True)
class Assignment:
    goal: str
    labels: tuple[str, ...]
    queries: tuple[str, ...]


ASSIGNMENTS = {
    "roster": Assignment(
        "Count submissions for every student, including those with none.",
        ("Reference", "Inner join", "Count all rows"),
        (COUNT, COUNT.replace("LEFT JOIN", "INNER JOIN"), COUNT.replace("COUNT(t.id)", "COUNT(*)")),
    ),
    "repeat": Assignment(
        "Count every submission, even when scores repeat.",
        ("Reference", "Distinct scores"),
        (COUNT, COUNT.replace("COUNT(t.id)", "COUNT(DISTINCT t.score)")),
    ),
    "cutoff": Assignment(
        "List students with at least one score of 60 or higher.",
        ("Reference", "Above 60"),
        (CUTOFF, CUTOFF.replace(">= 60", "> 60")),
    ),
}

CONDITIONS = {
    "new_student": "unused next student ID, no submissions",
    "same_score": "existing student with the same score, unused next submission ID",
    "exact_cutoff": "existing student, score 60, unused next submission ID",
    "ordinary": "existing student, ordinary score, unused next submission ID",
}


@dataclass(frozen=True)
class Action:
    kind: str
    params: tuple[int, ...]

    @property
    def student(self):
        return self.params[0] if self.kind == "new_student" else self.params[1]

    @property
    def statement(self):
        return ADD_STUDENT if self.kind == "new_student" else ADD_WORK

    def sql(self):
        return literal(self.statement, self.params)


def candidates(pack: Pack):
    """Stable order across array permutations. Prefer useful boundary probes early."""
    yield Action("new_student", (max(pack.students) + 1,))
    next_id = max((r[0] for r in pack.submissions), default=0) + 1
    scores = defaultdict(set)
    for _, sid, score in pack.submissions:
        scores[sid].add(score)
    ordered = sorted(pack.students, key=lambda s: (max(scores[s], default=-1) >= 60, s))
    for sid in ordered:
        if scores[sid]:
            yield Action("same_score", (next_id, sid, min(scores[sid])))
        yield Action("exact_cutoff", (next_id, sid, 60))
        yield Action("ordinary", (next_id, sid, 73))


def database(pack):
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    db.executemany(ADD_STUDENT, ((s,) for s in pack.students))
    db.executemany(ADD_WORK, pack.submissions)
    db.commit()
    return db


def results(db, assignment):
    return tuple(Counter(db.execute(q)) for q in assignment.queries)


def differences(rows):
    return tuple(i for i, variant in enumerate(rows) if variant != rows[0])


def trial(db, assignment, action):
    db.execute("SAVEPOINT probe")
    try:
        db.execute(action.statement, action.params)
        return results(db, assignment)
    finally:
        db.execute("ROLLBACK TO probe")
        db.execute("RELEASE probe")


def literal(statement, params):
    # Standalone SQLite scripts have no parameter binding. Only emit validated integers.
    if not all(type(n) is int for n in params):
        raise ValueError("Non-integer literal")
    return statement.split("VALUES")[0] + "VALUES (" + ", ".join(map(str, params)) + ");"


def focus(rows, student):
    cells = []
    for result in rows:
        matches = [r for r in result.elements() if r[0] == student]
        if not matches:
            cells.append("Missing")
        elif len(matches[0]) == 1:
            cells.append("Listed")
        else:
            value = matches[0][1]
            cells.append("NULL" if value is None else str(value))
    return cells


def sizes(rows):
    return [result.total() for result in rows]


@dataclass
class Finding:
    assignment: Assignment
    before: tuple
    after: tuple
    action: Action | None
    tried: int
    recalled: bool
    proof: str = ""

    @property
    def newly_split(self):
        return sorted(set(differences(self.after)) - set(differences(self.before)))

    def summary(self):
        return dict(
            goal=self.assignment.goal, queries=self.assignment.queries, labels=self.assignment.labels,
            before=sizes(self.before), after=sizes(self.after), already=differences(self.before),
            separated=self.newly_split, tried=self.tried, recalled=self.recalled,
            verified=bool(self.proof), insert=self.action.sql() if self.action else None,
            kind=self.action.kind if self.action else None,
            student=self.action.student if self.action else None,
            cells=focus(self.after, self.action.student) if self.action else [],
            outcome=("Difference verified" if self.action else
                     "The original data already separates every variant"
                     if len(differences(self.before)) == len(self.before) - 1
                     else "No difference found within this search"),
        )


def make_proof(pack, finding):
    assignment = finding.assignment
    lines = [
        "-- Row 151 | " + assignment.goal,
        f"-- Course pack v{pack.version} | SQL templates v{TEMPLATE_VERSION}",
        "-- Instructor copy. Includes deliberately incorrect queries. Do not use as an answer key.",
        "-- Run once in an empty SQLite database. Uses fictional classroom records.",
        SCHEMA, "BEGIN;",
        *(literal(ADD_STUDENT, (sid,)) for sid in pack.students),
        *(literal(ADD_WORK, row) for row in pack.submissions),
        "COMMIT;",
    ]
    for phase, rows in (("Before", finding.before), ("After", finding.after)):
        if phase == "After":
            if not finding.action:
                break
            lines += ["", "-- Proposed test", finding.action.sql()]
        for i, query in enumerate(assignment.queries):
            lines += ["", f"-- {phase} | {chr(65+i)} · {assignment.labels[i]} | {rows[i].total()} rows",
                      query + ";"]
    return "\n".join(lines) + "\n"


def replay(script):
    """Execute the exact downloadable statements on a fresh DB and collect each SELECT."""
    with closing(sqlite3.connect(":memory:")) as db:
        snapshots, statement = [], ""
        for line in script.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                cursor = db.execute(statement)
                if cursor.description:
                    snapshots.append(Counter(cursor))
                statement = ""
        if statement.strip() or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Invalid proof")
        return tuple(snapshots)


def search(pack: Pack, assignment: Assignment, remembered=None, *, limit=MAX_TRIALS, seconds=SECONDS):
    with closing(database(pack)) as db:
        before = results(db, assignment)
        existing = set(differences(before))
        target = len(before) - 1 - len(existing)
        actions = list(candidates(pack))
        prior = next((a for a in actions if a.kind == remembered), None)
        if prior:
            actions.remove(prior)
            actions.insert(0, prior)
        best = Finding(assignment, before, before, None, 0, False)
        deadline = monotonic() + min(SECONDS, seconds)
        for action in actions[:max(0, min(limit, MAX_TRIALS))]:
            if not target or monotonic() >= deadline:
                break
            # A candidate gets its own isolated copy, including a fresh FK setting.
            with closing(sqlite3.connect(":memory:")) as scratch:
                db.backup(scratch)
                scratch.execute("PRAGMA foreign_keys=ON")
                after = trial(scratch, assignment, action)
                if results(scratch, assignment) != before:
                    raise ValueError("Rollback check failed")
            best.tried += 1
            gained = set(differences(after)) - existing
            if len(gained) > len(best.newly_split):
                best = Finding(assignment, before, after, action, best.tried, action == prior)
                if len(gained) == target:
                    break  # No other one-row action can separate more variants.
    script = make_proof(pack, best)
    expected = before + (best.after if best.action else ())
    if replay(script) != expected:
        raise ValueError("Clean database check failed")
    best.proof = script
    return best
