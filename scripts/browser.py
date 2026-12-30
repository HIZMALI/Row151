"""Local browser acceptance checks. Start python -m row151 first."""
import os
import sys
import json
from collections import Counter
from pathlib import Path
import sqlite3
from contextlib import closing

from playwright.sync_api import sync_playwright, expect

URL = "http://127.0.0.1:8080"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence" / "04" / "local"
sys.path.insert(0, str(ROOT))
from sample import verify_examples as oracle

sample = json.loads((ROOT / "sample" / "course-pack.json").read_bytes())


def check_proof(proof, case):
    with closing(oracle.build(sample)) as expected, closing(sqlite3.connect(":memory:")) as actual:
        before = oracle.results(expected, case)
        if case == "roster":
            expected.execute("INSERT INTO students VALUES (?)", (151,))
        else:
            expected.execute("INSERT INTO submissions VALUES (?, ?, ?)", (151, 1, 52 if case == "repeat" else 60))
        after = oracle.results(expected, case)
        statements, buf = [], ""
        for line in proof.splitlines(keepends=True):
            buf += line
            if sqlite3.complete_statement(buf):
                cursor = actual.execute(buf)
                if cursor.description:
                    statements.append(Counter(cursor))
                buf = ""
        assert not buf.strip() and statements == before + after
        assert oracle.results(actual, case) == after
        assert not actual.execute("PRAGMA foreign_key_check").fetchall()
        student = 151 if case == "roster" else 1
        cells = []
        for snapshot in after:
            rows = [row for row in snapshot.elements() if row[0] == student]
            assert len(rows) <= 1
            cells.append("Missing" if not rows else "Listed" if len(rows[0]) == 1 else str(rows[0][1]))
        return dict(before=[s.total() for s in before], after=[s.total() for s in after],
                    student=student, cells=cells, all_multisets_match=True, foreign_keys_ok=True)


def check(page, width):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type in ("error","warning") else None)
    page.on("response", lambda res: errors.append(str(res.status)) if not res.ok else None)
    page.goto(URL)
    button = page.get_by_role("button", name="Find the missing test")
    expect(button).to_be_visible()
    page.evaluate("document.fonts.ready")

    def shot(label):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if label in ("start", "proof"):
            target = "#run" if label == "start" else "#download"
            assert page.locator(target).evaluate("el => el.getBoundingClientRect().bottom <= innerHeight")
        page.screenshot(path=OUT / f"{width}-{label}.png", full_page=not label.startswith("sql"))

    shot("start")
    assert page.locator("#people svg").count() == 150
    expect(page.locator("tbody td")).to_have_text(["150 rows"]*3)
    for _ in range(6):
        page.keyboard.press("Tab")
    expect(button).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator(".value")).to_have_text(["0","Missing","1"])
    expect(page.locator("tbody td:first-of-type")).to_have_text(["151","150","151"])
    expect(page.locator("#challenge")).to_contain_text("Verified in a clean database")
    expect(page.locator("#annotation")).to_contain_text("Student 151")
    expect(page.locator("#people svg.changed")).to_have_count(1)
    expect(page.locator("#source")).to_contain_text("Local sample")
    shot("proof")
    page.get_by_role("button", name="Show SQL").click()
    expect(page.locator("#details")).to_be_visible()
    assert page.locator("pre").count() == 4
    assert page.locator("pre").evaluate_all("(els) => els.every(e=>e.scrollWidth<=e.clientWidth)")
    shot("sql")
    note = page.locator("#details p").last
    expect(note).to_contain_text("A LEFT JOIN keeps students")
    inside = """() => {
        const d = document.querySelector("dialog[open]");
        const box = d.getBoundingClientRect();
        const p = d.querySelector("p:last-child").getBoundingClientRect();
        return p.top >= box.top && p.bottom <= box.bottom && p.bottom <= innerHeight;
    }"""
    page.keyboard.press("End")
    page.wait_for_function(inside, timeout=4000)
    expect(page.locator("#title")).to_be_in_viewport()
    expect(page.locator("#close")).to_be_in_viewport()
    page.keyboard.press("Shift+Tab")
    expect(page.locator("#close")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.locator("#content")).to_be_focused()
    shot("sql-keyboard")
    page.keyboard.press("Escape")
    expect(page.locator("#show")).to_be_focused()
    page.get_by_role("button", name="Show SQL").click()
    expect(note).to_be_visible()
    assert page.locator("#details").evaluate("d => d.scrollTop < 1")
    page.mouse.move(width//2, page.viewport_size["height"]//2)
    page.mouse.wheel(0, 1200)
    page.wait_for_function(inside, timeout=4000)
    expect(page.locator("#title")).to_be_in_viewport()
    expect(page.locator("#close")).to_be_in_viewport()
    shot("sql-scroll")
    print(f"PASS {width}px | SQL explanation visible using End and wheel, student 151 and download visible")
    page.keyboard.press("Escape")
    expect(page.locator("#show")).to_be_focused()
    page.get_by_text("Run again").click()
    expect(page.locator("#run")).to_be_enabled()
    expect(page.locator(".value")).to_have_text(["0","Missing","1"])
    for case, cells in (("roster", ["0","Missing","1"]), ("repeat", ["2","1"]), ("cutoff", ["Listed","Missing"])):
        if case != "roster":
            page.locator(f'[data-case="{case}"]').click()
            button.click()
            expect(page.locator(".value")).to_have_text(cells)
            shot(case)
        with page.expect_download() as downloaded:
            page.get_by_text("Download proof").click()
        assert downloaded.value.suggested_filename == "proof.sql"
        path = OUT / f"{width}-{case}.sql"
        downloaded.value.save_as(path)
        proof = path.read_text(encoding="utf8")
        check_proof(proof, case)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(proof)
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            assert db.execute("SELECT count(*) FROM students").fetchone()[0] == 150+(case=="roster")
            assert db.execute("SELECT count(*) FROM submissions").fetchone()[0] == 150+(case!="roster")
        page.get_by_text("Undo").click()
        expect(button).to_be_visible()
        expect(page.locator(".value")).to_have_count(0)
        expect(page.locator("#people svg")).to_have_count(150)
    page.locator("#about").click()
    guide = page.locator("#details")
    expect(guide).to_contain_text("up to 32 one-row changes within a 750 ms search budget")
    expect(guide).to_contain_text("up to 32 changes per round")
    expect(guide).to_contain_text("up to 4 rows within a 2-second search budget")
    expect(guide).to_contain_text("does not connect to Box")
    expect(guide).to_contain_text("fictional classroom records")
    expect(guide).to_contain_text("Time is checked between trials")
    assert guide.evaluate("el => el.scrollWidth <= el.clientWidth")
    shot("sql-help")
    page.keyboard.press("End")
    expect(guide.locator("p").last).to_be_in_viewport()
    expect(guide.locator("#close")).to_be_in_viewport()
    page.locator("#close").click()
    assert not errors, errors
    print(f"PASS {width}px | keyboard, SQL, 3 cases, 3 proof replays, Undo, Run again, no overflow or console errors")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("ROW151_CHROMIUM"))
        print("Chromium", browser.version)
        for w,h in [(1440,900),(1280,800),(390,844)]:
            page = browser.new_page(viewport={"width":w,"height":h}, locale="en-US", has_touch=w<500, is_mobile=w<500)
            check(page,w)
            page.close()
        first = browser.new_page()
        second = browser.new_page()
        first.goto(URL)
        first.locator("#run").click()
        expect(first.locator(".value")).to_have_count(3)
        second.goto(URL)
        expect(second.locator("tbody td")).to_have_text(["150 rows"]*3)
        expect(second.locator("#download")).to_be_hidden()
        expect(first.locator(".value")).to_have_text(["0","Missing","1"])
        print("PASS isolated visitor contexts and independent before/after comparison of all 9 downloads")
        browser.close()
