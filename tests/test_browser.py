"""The web page in a real browser, with the made-up Fernleigh calls: add, match the columns, check, read, download.

Needs a Chromium for Playwright: python3 -m playwright install chromium
A missing browser fails these tests; they are not skipped.
"""
import json
import os
import re
import threading

import pytest
from playwright.sync_api import expect, sync_playwright
from samples import EXAMPLES

from callmagpie import web

CALLS = EXAMPLES / "fernleigh-calls.csv"
MAP = json.loads((EXAMPLES / "fernleigh-map.json").read_text())


@pytest.fixture(scope="module")
def url():
    server = web.make_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        chromium = p.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser, url):
    context = browser.new_context(accept_downloads=True, timezone_id="Europe/London")
    tab = context.new_page()
    errors = []
    tab.on("pageerror", lambda e: errors.append(str(e)))
    tab.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    tab.goto(url)
    yield tab
    context.close()
    assert errors == []


def heading(page, text):
    expect(page.locator("main h1")).to_have_text(text)


def answered(page, act):
    """Do something that asks the server for a screen, and wait until that screen is drawn."""
    with page.expect_response(lambda r: r.url.endswith("/step")):
        act()
    expect(page.locator("#main[aria-busy]")).to_have_count(0)


def download(page, locator):
    with page.expect_download() as info:
        locator.click()
    with open(info.value.path(), encoding="utf-8") as f:
        return info.value.suggested_filename, f.read()


def match_columns(page):
    """Set every column the way the sample map has it, one choice at a time as a person would."""
    for field, column in MAP.items():
        if field in ("timeFormat", "states"):
            continue
        select = page.locator(f'select[data-field="{field}"]')
        if not select.is_visible():  # a field with no column waits under "Add another field"
            page.get_by_text("Add another field").click()
        if select.input_value() != column:
            answered(page, lambda: select.select_option(column))
    for word, state in MAP["states"].items():
        select = page.locator(f'select[data-state="{word}"]')
        if select.input_value() != state:
            answered(page, lambda: select.select_option(state))


def test_from_records_to_result_call_and_downloads(page, url):
    page.locator("#file").set_input_files(str(CALLS))
    heading(page, "Match your columns")
    # A changed column is kept when the screen is drawn again.
    staff = page.locator('select[data-field="agent"]')
    answered(page, lambda: staff.select_option(""))
    expect(staff).to_have_value("")
    expect(staff).to_be_hidden()  # with no column, the field moves under "Add another field"
    match_columns(page)
    expect(staff).to_have_value("Staff")

    answered(page, lambda: page.locator('[data-go="confirm"]').click())
    expect(page.locator('[data-go="result"]')).to_be_visible()
    expect(page.locator("main table tbody tr")).to_have_count(5)
    expect(page.locator('select[name="tz"]')).to_have_value("Europe/London")
    expect(page.locator("main")).to_contain_text("07700 900605")

    answered(page, lambda: page.locator('[data-go="result"]').click())
    rows = page.locator("#rows tr")
    expect(page.get_by_role("heading", name="All calls")).to_be_visible()
    expect(rows).to_have_count(25)
    page.locator("#more").click()
    expect(rows).to_have_count(125)
    gave_up = page.locator('[data-filter="gave"]')
    count = int(gave_up.inner_text().split()[-1].replace(",", ""))
    assert count > 0
    gave_up.click()
    expect(gave_up).to_have_attribute("aria-pressed", "true")
    expect(rows).to_have_count(min(count, 25))
    expect(rows.first).to_contain_text("Gave up")

    name, report = download(page, page.locator('[data-download="report"]'))
    assert name == "call-report.html" and "07700 900" in report
    page.locator('input[name="mask"]').check()
    _, masked = download(page, page.locator('[data-download="report"]'))
    assert not re.search(r"07700 900\d{3}", masked)
    name, open_cdr = download(page, page.locator('[data-download="open-cdr"]'))
    assert name == "open-cdr.json" and json.loads(open_cdr)
    name, saved_map = download(page, page.locator('[data-download="map"]'))
    assert name == "callmagpie-map.json"
    saved = json.loads(saved_map)
    assert {k: saved[k] for k in MAP if k != "states"} == {k: v for k, v in MAP.items() if k != "states"}

    page.locator('[data-filter="all"]').click()
    first = rows.first.locator("button[data-call]")
    call_id = first.get_attribute("data-call")
    answered(page, first.click)
    expect(page.get_by_role("button", name="← All calls")).to_be_visible()
    name, one = download(page, page.locator('[data-download="report"]'))
    assert name == "one-call.html" and one
    _, one_cdr = download(page, page.locator('[data-download="open-cdr"]'))
    assert call_id in one_cdr and len(one_cdr) < len(open_cdr)
    answered(page, page.get_by_role("button", name="← All calls").click)
    expect(rows).not_to_have_count(0)

    # The saved column map takes the same file straight to the check step.
    page.goto(url)
    page.locator("#map").set_input_files({"name": "callmagpie-map.json", "mimeType": "application/json",
                                          "buffer": saved_map.encode()})
    expect(page.locator("#mapname")).to_contain_text("Loaded")
    page.locator("#file").set_input_files(str(CALLS))
    expect(page.locator('[data-go="result"]')).to_be_visible()


@pytest.mark.parametrize("width", [1280, 390, 360])
def test_compare_two_periods(page, url, width):
    """#11: two files, what changed, and nothing from a single call on screen."""
    page.set_viewport_size({"width": width, "height": 800})
    answered(page, page.get_by_role("button", name="Compare two periods").click)
    heading(page, "Compare two periods")
    page.locator("#map").set_input_files(str(EXAMPLES / "fernleigh-map.json"))
    expect(page.locator("#mapname")).to_contain_text("Loaded")
    whole = CALLS.read_text()
    fewer = "".join(line for line in whole.splitlines(True) if "/12/2026" not in line or not line.split(",")[2].startswith("11/"))
    page.get_by_label("File for Period A").set_input_files({"name": "before.csv", "mimeType": "text/csv", "buffer": whole.encode()})
    expect(page.locator('[data-name="calls"]')).to_have_text("before.csv")
    answered(page, lambda: page.get_by_label("File for Period B").set_input_files(
        {"name": "after.csv", "mimeType": "text/csv", "buffer": fewer.encode()}))
    changed = page.locator("#changed")
    expect(changed).to_contain_text("Missed calls per day")
    expect(changed).to_contain_text("differ in length")
    expect(page.locator('[data-name="calls"]')).to_have_text("before.csv")
    expect(page.locator('[data-name="callsB"]')).to_have_text("after.csv")
    expect(changed).not_to_contain_text("07700")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/compare-{width}.png", full_page=True)
    answered(page, lambda: page.get_by_label("File for Period B").set_input_files(
        {"name": "same.csv", "mimeType": "text/csv", "buffer": whole.encode()}))
    expect(changed).to_contain_text("no change")
    expect(changed).not_to_contain_text("per day")
