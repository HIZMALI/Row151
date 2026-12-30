"""Private instructor state. Nothing in the web application imports this module."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3

from .box import Box, Unavailable
from .engine import ASSIGNMENTS, CONDITIONS, TEMPLATE_VERSION, search
from .pack import parse
from .sources import now


class ReviewNeeded(Exception):
    pass


def fingerprint(finding):
    return sha256(finding.proof.encode()).hexdigest()


def report(pack, finding):
    data = finding.summary()
    lines = [
        "# Row 151", "", data["goal"], "",
        f"Course pack v{pack.version} · SQL templates v{TEMPLATE_VERSION}",
        "", "## Add this test", "", "~~~sql", data["insert"], "~~~", "",
        f"| Query | Original rows | New rows | Student {data['student']} |",
        "| --- | ---: | ---: | ---: |",
    ]
    for i, label in enumerate(data["labels"]):
        lines.append(f"| {chr(65+i)} · {label} | {data['before'][i]} | {data['after'][i]} | {data['cells'][i]} |")
    lines += [
        "", "Missing means the query returned no row for this student.",
        "Keep the reference result as the expected output for this test.",
        "The search covers fixed variants and a bounded set of one-row changes.",
        "", "## Verified replay", "",
        "Run this script in an empty SQLite database to compare both sets of results.",
        "", "~~~sql", finding.proof.rstrip(), "~~~", "",
    ]
    return "\n".join(lines).encode()


class Instructor:
    def __init__(self, directory: Path, provider):
        self.provider = provider
        self.root = directory
        directory.mkdir(exist_ok=True, parents=True, mode=0o700)
        self.path = directory / "memory.sqlite3"
        with closing(self.connect()) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS synced (
                course TEXT PRIMARY KEY, digest TEXT NOT NULL, verified_at TEXT NOT NULL
              );
              CREATE TABLE IF NOT EXISTS reviews (
                course TEXT, assignment TEXT, digest TEXT, proof TEXT, approved INTEGER,
                PRIMARY KEY(course, assignment)
              );
              CREATE TABLE IF NOT EXISTS rules (
                course TEXT, assignment TEXT, pack_version INTEGER, template_version INTEGER,
                kind TEXT, precondition TEXT, accepted_at TEXT,
                PRIMARY KEY(course, assignment)
              );
            """)

    def connect(self):
        return sqlite3.connect(self.path)

    def sync(self):
        pack = parse(self.provider.read())
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO synced VALUES (?,?,?)", (pack.course, pack.digest, now()))
        return pack

    def _run(self, case):
        pack = self.sync()
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT kind, precondition FROM rules WHERE course=? AND assignment=? "
                "AND pack_version=? AND template_version=?",
                (pack.course, case, pack.version, TEMPLATE_VERSION),
            ).fetchone()
        kind = row[0] if row and row[1] == CONDITIONS.get(row[0]) else None
        return pack, search(pack, ASSIGNMENTS[case], remembered=kind)

    def audit(self, case):
        pack, finding = self._run(case)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO reviews VALUES (?,?,?,?,0)",
                       (pack.course, case, pack.digest, fingerprint(finding)))
        return finding

    def _review(self, case, *, approved):
        pack, finding = self._run(case)
        with closing(self.connect()) as db:
            entry = db.execute("SELECT digest, proof, approved FROM reviews WHERE course=? AND assignment=?",
                               (pack.course, case)).fetchone()
        if (not finding.action or not finding.newly_split or not entry
                or entry[:2] != (pack.digest, fingerprint(finding))
                or (approved and not entry[2])):
            raise ReviewNeeded("Run a fresh audit and approve the verified change.")
        return pack, finding

    def approve(self, case):
        pack, finding = self._review(case, approved=False)
        kind = finding.action.kind
        with closing(self.connect()) as db, db:
            changed = db.execute("UPDATE reviews SET approved=1 WHERE course=? AND assignment=? "
                                 "AND digest=? AND proof=?",
                                 (pack.course, case, pack.digest, fingerprint(finding)))
            if changed.rowcount != 1:
                raise ReviewNeeded("The audit changed.")
            db.execute("INSERT OR REPLACE INTO rules VALUES (?,?,?,?,?,?,?)",
                       (pack.course, case, pack.version, TEMPLATE_VERSION, kind, CONDITIONS[kind], now()))
        return finding

    def export(self, case):
        pack, finding = self._review(case, approved=True)
        body = report(pack, finding)
        name = f"row151-{case}-{sha256(body).hexdigest()}.md"
        if isinstance(self.provider, Box):
            box = self.provider
            # Every attempt, including a retry after a crash, first reconciles by name and bytes.
            if box.verify_report(name, body):
                return "Existing Box report verified"
            if parse(box.read()).digest != pack.digest:
                raise ReviewNeeded("The course changed. Audit again.")
            try:
                box.create_report(name, body)
            except Unavailable:
                if not box.verify_report(name, body):
                    raise Unavailable("Unconfirmed upload") from None
            else:
                if not box.verify_report(name, body):
                    raise Unavailable("Read-back failed")
            return "Box report verified"
        destination = self.root / "Proofs" / name
        destination.parent.mkdir(exist_ok=True, mode=0o700)
        if parse(self.provider.read()).digest != pack.digest:
            raise ReviewNeeded("The course changed. Audit again.")
        try:
            with destination.open("xb") as out:
                out.write(body)
        except FileExistsError:
            pass
        if destination.read_bytes() != body:
            raise ReviewNeeded("Unexpected report content.")
        return "Local report verified"
