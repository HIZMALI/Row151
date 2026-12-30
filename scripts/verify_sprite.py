"""Private live checks, never using a fixture as evidence of a connector read."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

import httpx

from row151.box import Box, CourseReader, Unavailable, discover
from row151.engine import ASSIGNMENTS, replay, results, search
from row151.pack import APPROVED, ROOT, parse
from row151.sources import now
from row151.suite import evaluate, plan_set

JSON_APPROVED = "3a365fd80aa00d60b54922df42c0a8e7d69339d0e4faf7b163c4a7445a735090"


def check(condition):
    if not condition:
        raise ValueError("Unexpected verification result")


def matches(raw):
    exact = sha256(raw).hexdigest() == APPROVED
    try:
        normalized = json.dumps(json.loads(raw), sort_keys=True).encode("utf-8")
        content = sha256(normalized).hexdigest() == JSON_APPROVED
    except (ValueError, UnicodeError, RecursionError):
        content = False
    return {"bytes": len(raw), "raw_match": exact, "json_match": content}


def service_check(client, case, finding, pack, output):
    response = client.get(f"/api/{case}/preview").raise_for_status()
    preview = response.json()
    run = client.post("/api/search", json={"case": case}).raise_for_status().json()
    download = client.get(f"/api/{case}/proof.sql").raise_for_status()
    expected = finding.summary()
    for record in (preview, run):
        check(record["case"] == case and record["source"]["status"] in ("fresh", "cached"))
        check(record["version"] == pack.version and record["students"] == len(pack.students))
        check(record["submissions"] == len(pack.submissions) and record["before"] == expected["before"])
    check(all(run[k] == expected[k] for k in ("after", "cells", "insert", "verified", "student")))
    check(download.headers["X-Row151-Source"] in ("fresh", "cached"))
    check(download.headers["X-Row151-Verified"] == run["source"]["verified_at"])
    check(download.headers["Content-Disposition"] == 'attachment; filename="proof.sql"')
    check(download.content == finding.proof.encode("utf8"))
    proof = download.content.decode("utf8")
    check(replay(proof) == finding.before + finding.after)
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(proof)
        check(results(db, finding.assignment) == finding.after)
    if output:
        (output / f"{case}.sql").write_bytes(download.content)
    return {"preview": preview["source"], "search": run["source"], "proof": download.headers["X-Row151-Source"],
            **{key: run[key] for key in ("before", "after", "cells", "version", "student")},
            "proof_sha256": sha256(download.content).hexdigest(), "multisets_match": True}


def set_check(client, pack, output):
    initial = client.get("/api/test-set").raise_for_status().json()
    plan = plan_set(pack).for_source(initial["source"]["status"])
    check(initial["plan"] == plan.token and not plan.reason)
    threshold = next((i for i,s in enumerate(plan.steps) if s.action.kind == "exact_cutoff"), None)
    check(threshold is not None)
    partial = plan.full[:threshold] + "0" + plan.full[threshold+1:]
    checks = {}
    for name, mask in (("row151-test-set", plan.full), ("without-cutoff", partial)):
        selection = dict(plan=initial["plan"], mask=mask)
        selected = initial if mask == plan.full else client.post(
            "/api/test-set", json=selection).raise_for_status().json()
        expected, script = evaluate(plan, mask)
        check(all(selected[k] == value for k, value in expected.items()))
        check(selected["source"]["status"] in ("fresh","cached"))
        download = client.post("/api/test-set/download", json=selection).raise_for_status()
        check(download.headers["Content-Disposition"] == 'attachment; filename="row151-test-set.sql"')
        check(download.headers["X-Row151-Source"] in ("fresh","cached"))
        check(download.content == script.encode("utf8"))
        check(sha256(download.content).hexdigest() == download.headers["X-Row151-Digest"] == selected["digest"])
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(download.content.decode("utf8"))
            check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
            check(not db.execute("PRAGMA foreign_key_check").fetchall())
        if output:
            (output / (name + ".sql")).write_bytes(download.content)
        checks[name] = selected
        print(f"PASS {name} | {len(selected['caught'])} of {selected['total']} variants detected")
    return checks


def verify(service=False, *, read_only=False, save=False):
    provider = CourseReader(discover()) if read_only else Box.configured(export=True)
    raw = provider.read()
    report = {"read_at_utc": now(), **matches(raw)}
    print(json.dumps(report), flush=True)
    pack = parse(raw, public=True)
    check(report["json_match"])
    report.update(version=pack.version, students=len(pack.students), submissions=len(pack.submissions),
                  cases=list(ASSIGNMENTS), checks={})
    print("PASS connected Box gateway and exact approved sample")
    if not read_only:
        provider.check_destination()
        print("PASS separate Proofs folder and documented upload route")
    output = None
    if save:
        check(service)
        output = ROOT / ".checks"
        output.mkdir(mode=0o700, exist_ok=True)
    with httpx.Client(base_url="http://127.0.0.1:8080", trust_env=False,
                      timeout=30, follow_redirects=False) as client:
        if service:
            page = client.get("/").raise_for_status()
            check("Find the missing test" in page.text)
        for case, assignment in ASSIGNMENTS.items():
            finding = search(pack, assignment)
            check(finding.action and finding.newly_split)
            if service:
                report["checks"][case] = service_check(client, case, finding, pack, output)
            print(f"PASS {case} and clean replay")
        if service:
            report["sets"] = set_check(client, pack, output)
    if output:
        (output / "service.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("Read-only verification complete. No upload was attempted.")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", action="store_true", help="Also verify the local Sprite service")
    parser.add_argument("--read-only", action="store_true", help="Require only the fixed Box input path")
    parser.add_argument("--save", action="store_true", help="Keep verified service proofs in private .checks")
    args = parser.parse_args()
    try:
        verify(args.service, read_only=args.read_only, save=args.save)
    except (Unavailable, ValueError, OSError, KeyError, TypeError, sqlite3.Error, httpx.HTTPError):
        sys.exit("Live check failed. Check provider, routes, policy, fixed IDs and sample bytes privately.")
