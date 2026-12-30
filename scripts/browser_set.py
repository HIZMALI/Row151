"""Exercise the combined worksheet against the running local service."""
from hashlib import sha256
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from scripts.check_set import check_set

OUT = Path(__file__).resolve().parents[1] / "evidence" / "04" / "local"
URL = "http://127.0.0.1:8080/"
API = URL + "api/test-set"
MISSED = "Without a score of 60, the test misses the “Above 60” mistake."


def observe(page):
    # Test-only browser clock, from navigation or input to the matching DOM update.
    page.add_init_script("""
        window.measuredTimes = {};
        const starts = {open: 0};
        document.addEventListener('click', e => {
            if (e.target.closest('#run')) starts.find = performance.now();
            if (e.target.closest('#build')) starts.build = performance.now();
            if (e.target.matches('#choices input')) starts.change = performance.now();
        }, true);
        const ready = (name, state) => {
            if (state && name in starts) {
                window.measuredTimes[name] ??= +(performance.now() - starts[name]).toFixed(1);
                delete starts[name];
            }
        };
        new MutationObserver(() => {
            ready('open', document.querySelector('.actions:not([hidden]) #run:enabled'));
            ready('find', document.querySelector('#build:not([hidden])'));
            const checked = document.querySelector('#suite[open] #get-set:enabled');
            ready('build', checked);
            ready('change', checked);
        }).observe(document, {childList:true, attributes:true, subtree:true});
    """)


def screenshot(page, name):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#suite-body").evaluate("e => e.scrollWidth <= e.clientWidth")
    expect(page.locator("#get-set")).to_be_in_viewport()
    expect(page.locator("#lost")).to_be_in_viewport()
    page.screenshot(path=OUT / name)


def verify_view(page, data):
    expect(page.locator("#get-set")).to_be_enabled()
    expected = data["caught"]
    assert page.locator("#variants .caught").count() == len(expected)
    assert page.locator("#class-size").text_content() == f"{data['students']} students · {data['submissions']} submissions"
    for i, variant in enumerate(data["variants"]):
        tr = page.locator("#variants tbody tr").nth(i)
        assert tr.locator("th").text_content().startswith(variant["label"])
        assert tr.locator("td").all_text_contents() == [str(variant["student"]), *variant["cells"]]
        assert tr.get_attribute("class") == ("caught" if variant["id"] in expected else "missed")


def download(page, data, name):
    verify_view(page, data)
    with page.expect_download(timeout=6000) as event:
        page.locator("#get-set").click()
    assert event.value.suggested_filename == "row151-test-set.sql"
    path = OUT / name
    event.value.save_as(path)
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == data["digest"]
    return check_set(raw, data)


def exercise(page, width):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda m: errors.append(m.type) if m.type in ("warning","error") else None)
    page.on("response", lambda r: errors.append(r.status) if not r.ok else None)
    observe(page)
    page.goto(URL)
    page.evaluate("document.fonts.ready")
    expect(page.locator("#build")).to_be_hidden()
    page.locator("#run").click()
    expect(page.locator(".value")).to_have_text(["0","Missing","1"])
    button = page.locator("#build")
    button.scroll_into_view_if_needed()
    button.focus()
    prior_y = page.evaluate("scrollY")
    with page.expect_response(API) as response:
        page.keyboard.press("Enter")
    full = response.value.json()
    expect(page.locator("#back")).to_be_focused()
    expect(page.locator("#tally")).to_contain_text("These rows catch all 4.")
    screenshot(page, f"{width}-set.png")
    expect(page.locator("#suite [role=status]")).to_have_count(1)
    expect(page.locator("#suite [aria-live]")).to_have_count(0)
    page.locator("#why summary").click()
    why = page.locator("#explain")
    expect(why).to_contain_text(f"{full['tried']} trials across {full['rounds']} rounds")
    expect(why).to_contain_text("The table above reflects your selection.")
    why.locator("p").first.scroll_into_view_if_needed()
    assert page.locator("#suite-body").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.screenshot(path=OUT / f"{width}-why.png")
    why.locator("div").last.scroll_into_view_if_needed()
    expect(why.locator("div").last).to_be_in_viewport()
    expect(page.locator("#back")).to_be_in_viewport()
    page.locator("#why summary").click()
    a = download(page, full, f"{width}-full.sql")
    assert full["mask"] == "111" and a["observations"]["repeat-1"]["cells"] == ["3","2"]
    cutoff = page.get_by_role("checkbox", name="Add a score of exactly 60")
    with page.expect_response(API) as response:
        cutoff.uncheck()
    part = response.value.json()
    expect(page.locator("#lost")).to_have_text(MISSED)
    expect(page.locator("#tally")).to_contain_text("3 of 4")
    screenshot(page, f"{width}-part.png")
    b = download(page, part, f"{width}-partial.sql")
    assert part["mask"] == "110" and b["observations"]["repeat-1"]["cells"] == ["2","1"]
    boxes = page.locator("#choices input")
    boxes.nth(0).uncheck()
    expect(page.locator("#lost")).to_have_text("No longer caught — Inner join, Count all rows, Above 60.")
    expect(page.locator("#absence")).to_contain_text("Student 151 isn’t in this class")
    expect(page.locator("#announcement")).to_contain_text("No longer caught")
    expect(page.locator("#variants .missed")).to_have_count(3)
    screenshot(page, f"{width}-multiple.png")
    boxes.nth(1).uncheck()
    expect(page.locator("#lost")).to_have_text("Original data only. All 4 wrong queries still match their references.")
    expect(page.locator("#tally")).to_contain_text("catch 0 of 4")
    expect(page.locator("#get-set")).to_be_disabled()
    expect(page.locator("#lost")).to_be_in_viewport()
    assert page.locator("#suite-body").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.screenshot(path=OUT / f"{width}-empty.png")
    boxes.nth(0).check()
    expect(page.locator("#variants .caught")).to_have_count(2)
    boxes.nth(1).check()
    expect(page.locator("#lost")).to_have_text(MISSED)
    with page.expect_response(API) as response:
        cutoff.press("Space")
    restored = response.value.json()
    expect(page.locator("#tally")).to_contain_text("These rows catch all 4.")
    assert restored["digest"] == full["digest"]
    verify_view(page, restored)
    page.locator("#why summary").click()
    expect(page.locator("#explain pre")).to_have_count(len(full["steps"]))
    expect(page.locator("#explain")).to_contain_text("Total after this step")
    assert page.locator("#suite-body").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.locator("#back").click()
    expect(button).to_be_focused()
    expect(page.locator(".value")).to_have_text(["0","Missing","1"])
    assert abs(page.evaluate("scrollY") - prior_y) < 2
    page.locator("#reset").click()
    expect(button).to_be_hidden()
    expect(page.locator("#people svg")).to_have_count(150)
    assert not errors, errors
    print(f"PASS {width} | initial, build, 4/4, remove cutoff, 3/4, both SQL replays, multiple, empty, restore, focus, Back, Undo")
    times = page.evaluate("window.measuredTimes")
    assert set(times) == {"open", "find", "build", "change"}
    return dict(timings_ms=times, replays=[a, b])


def startup(browser):
    page = browser.new_page()
    blocked = []
    preview = URL + "api/roster/preview"
    page.route(preview, lambda route: blocked.append(route))
    page.goto(URL)
    expect(page.locator("#goal")).to_have_text("Loading the practice data…")
    assert blocked
    blocked[0].fulfill(status=503, body="not for display")
    expect(page.locator("#goal")).to_have_text("The practice data couldn’t load.")
    expect(page.locator("body")).not_to_contain_text("not for display")
    page.unroute(preview)
    page.route(preview, lambda route: route.fulfill(status=429), times=1)
    page.get_by_role("button", name="Try again").click()
    expect(page.locator("#notice")).to_contain_text("Please try again in a minute.")
    page.get_by_role("button", name="Try again").click()
    expect(page.locator("#run")).to_be_enabled()
    expect(page.locator("#run")).to_be_visible()
    expect(page.locator("#retry")).to_be_hidden()
    page.close()
    print("PASS delayed preview, unavailable response and retry")


def contexts(browser):
    first, second = browser.new_page(), browser.new_page()
    for page, case in ((first,"repeat"),(second,"cutoff")):
        page.goto(URL)
        page.locator(f'[data-case="{case}"]').click()
        page.get_by_text("Find the missing test").click()
        page.locator("#build").click()
        expect(page.locator("#tally")).to_contain_text("catch all 4")
    first.locator("#choices input").last.uncheck()
    expect(first.locator("#lost")).to_have_text(MISSED)
    expect(second.locator("#tally")).to_contain_text("catch all 4")
    first.locator("#choices input").first.uncheck()
    first.locator("#choices input").nth(1).uncheck()
    expect(first.locator("#tally")).to_contain_text("catch 0 of 4")
    expect(first.locator("#get-set")).to_be_disabled()
    expect(second.locator("#get-set")).to_be_enabled()

    held = []
    def delay_once(route):
        if not held:
            held.append(route)
        else:
            route.continue_()
    second.route(API, delay_once)
    box = second.locator("#choices input").last
    box.uncheck()
    expect(second.locator("#get-set")).to_be_disabled()
    expect(second.locator(".measured")).to_be_hidden()
    box.check()
    expect(second.locator("#tally")).to_contain_text("catch all 4")
    assert len(held) == 1
    held[0].continue_()
    expect(second.locator("#get-set")).to_be_enabled()
    expect(second.locator("#variants .caught")).to_have_count(4)
    second.keyboard.press("Escape")
    expect(second.locator("#build")).to_be_focused()
    expect(second.locator(".value")).to_have_text(["Listed","Missing"])
    print("PASS repeat and cutoff entry, separate contexts, empty selection, delayed response, latest selection, Escape")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("ROW151_CHROMIUM"))
        print("Chromium", browser.version)
        outputs = {}
        for width,height in [(1440,900),(1280,800),(390,844)]:
            page = browser.new_page(viewport=dict(width=width,height=height), has_touch=width<500,
                                    is_mobile=width<500, locale="en-US")
            page.set_default_timeout(6000)
            outputs[width] = exercise(page, width)
            page.close()
        startup(browser)
        contexts(browser)
        browser.close()
    (OUT/"replay.json").write_text(json.dumps(outputs,indent=2), encoding="utf8")
