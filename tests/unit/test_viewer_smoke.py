"""Headless smoke test of the viewer page on the sample house, at iPhone size.

Runs where Playwright and a Chromium-family browser are installed: CI installs Playwright
(requirements-dev.txt) and uses the runner's Google Chrome; elsewhere it skips. No network:
fonts and three.js requests are blocked, so the 3D tab must show its fallback message.
"""

import json
import shutil

import pytest

import build_viewer as bv
from conftest import SAMPLE, make_scenario

sync_api = pytest.importorskip("playwright.sync_api")

THROWING_STORAGE = """
Object.defineProperty(window, 'localStorage', {get() { throw new DOMException('blocked', 'SecurityError'); }});
"""


@pytest.fixture(scope="module")
def page_url(tmp_path_factory):
    out = tmp_path_factory.mktemp("viewer") / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12"]) == 0
    return out.as_uri()


@pytest.fixture(scope="module")
def browser():
    exe = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        except Exception as exc:  # no usable browser on this machine
            pytest.skip(f"no headless Chromium: {exc}")
        yield b
        b.close()


def open_page(browser, url, storage_throws=False):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("file://") else r.abort())
    if storage_throws:
        ctx.add_init_script(THROWING_STORAGE)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_timeout(300)
    return page, errors


def test_plan_tap_opens_details_and_tabs_switch(browser, page_url):
    page, errors = open_page(browser, page_url)
    assert page.locator("#plan [data-id='kitchen-island']").count() == 1
    box = page.locator("#plan [data-id='kitchen-island']").bounding_box()
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_timeout(200)
    assert page.locator("#sheet").is_visible()
    assert page.locator("#sheet-title").text_content() == "Island"
    assert "Tape-check it" in page.locator("#sheet-body").inner_text()
    page.click("#sheet-close")
    page.click("a[data-tab=capture]")
    page.wait_for_selector("#view-capture", state="visible")          # routing runs on hashchange
    assert page.locator(".cap-list li").count() >= 1
    page.click("a[data-tab='3d']")
    page.wait_for_function("document.getElementById('three-status').textContent.includes('didn’t load')")
    assert page.locator("#view-3d").is_visible()                       # three.js is blocked here
    assert errors == []


def test_ticks_work_when_storage_throws(browser, page_url):
    page, errors = open_page(browser, page_url, storage_throws=True)
    page.click("a[data-tab=capture]")
    page.wait_for_selector("#view-capture", state="visible")
    first = page.locator(".cap-list input[type=checkbox]").first
    first.click()
    page.wait_for_timeout(100)
    assert page.locator(".cap-list input[type=checkbox]").first.is_checked()
    assert errors == []


def tap_center(page, selector):
    b = page.locator(selector).bounding_box()
    page.touchscreen.tap(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    page.wait_for_timeout(200)


def test_base_cabinet_under_a_wall_cabinet_keeps_its_tap(browser, page_url):
    page, errors = open_page(browser, page_url)
    tap_center(page, "#plan path.it[data-id='kitchen-base-n2']")
    assert page.locator("#sheet-title").text_content() == "Base cabinet"
    page.click("#sheet-body [data-open='kitchen-wall-n2']")
    page.wait_for_timeout(100)
    assert page.locator("#sheet-title").text_content() == "Wall cabinet"
    assert errors == []



@pytest.fixture(scope="module")
def scenario_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("scenario-viewer")
    scen = make_scenario(tmp / "scen", title="Open the west wall")
    out = tmp / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    return out.as_uri()


def test_without_scenarios_the_menu_stays_off_and_review_lists_the_findings(browser, page_url):
    page, errors = open_page(browser, page_url)
    btn = page.locator("#scenario-btn")
    assert btn.is_disabled() and btn.inner_text().strip() == "As-built"
    assert page.locator("#banner").is_hidden()
    assert page.locator("a[data-tab=review] small").count() == 0            # the "Phase 3" subtitle is gone
    assert page.locator("#review-badge").text_content() == "3"             # three WARNs, no ERROR
    page.click("a[data-tab=review]")
    page.wait_for_selector("#view-review", state="visible")
    assert [t.split()[0] for t in page.locator(".group summary").all_inner_texts()] == ["Warnings", "Not"]
    assert page.locator("details.SKIP").get_attribute("open") is None        # SKIP starts collapsed
    assert page.locator("details.WARN").get_attribute("open") is not None
    row = page.locator(".finding", has_text="KIT-10")
    assert "WARN" in row.inner_text() and "work triangle" in row.inner_text()
    assert page.locator(".mark").count() == 0                              # no re-check markers as built
    assert errors == []


def test_tapping_a_finding_goes_to_the_plan_and_highlights_its_items(browser, page_url):
    page, errors = open_page(browser, page_url)
    page.click("a[data-tab=review]")
    page.locator(".finding", has_text="KIT-10").click()
    page.wait_for_selector("#view-plan", state="visible")
    assert page.url.endswith("#plan")
    selected = {el for el in page.eval_on_selector_all("#plan .selected", "els => els.map(e => e.getAttribute('data-id'))")}
    assert selected == {"kitchen-fridge", "kitchen-sink"}
    assert "KIT-10" in page.locator("#flag-text").text_content()
    page.click("#flag-clear")
    assert page.locator("#plan .selected").count() == 0 and page.locator("#flagbar").is_hidden()
    assert errors == []


def test_scenario_menu_banner_and_planned_items(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    btn = page.locator("#scenario-btn")
    assert btn.is_enabled()
    assert page.locator("#plan path.it.planned").count() == 0              # as built first
    btn.click()
    assert page.locator("#scenario-menu [role=menuitemradio]").all_inner_texts()[0].startswith("As-built")
    assert page.locator("#scenario-menu [role=menuitemradio]").count() == 2
    assert "Open the west wall" in page.locator("#scenario-menu [data-scn=sc-test]").inner_text()
    page.click("#scenario-menu [data-scn=sc-test]")
    page.wait_for_timeout(200)
    assert page.locator("#scenario-menu").is_hidden()
    assert page.locator("#banner").inner_text().startswith("Proposed: Open the west wall — not built")
    planned = page.eval_on_selector_all("#plan path.it.planned", "els => els.map(e => [e.getAttribute('data-id'), e.getAttribute('data-plan')])")
    assert sorted(planned) == [["kitchen-base-w1", "added"], ["kitchen-island", "changed"]]
    assert page.locator("#plan path.it.ghost[data-id='kitchen-base-e1']").count() == 1
    assert page.locator("#plan path.it[data-id='kitchen-base-e1']:not(.ghost)").count() == 0
    # the planned stroke is the accent, dashed, not the as-built grey
    style = page.eval_on_selector("#plan path.it.planned", "e => { const c = getComputedStyle(e); return [c.strokeDasharray, c.stroke]; }")
    assert style[0] != "none" and style[1] != "rgb(107, 116, 128)"
    assert "Proposed" in page.locator("#plan-legend").inner_text() and "Removed" in page.locator("#plan-legend").inner_text()
    # detail panel: source, the New tag and the notes
    tap_center(page, "#plan path.it[data-id='kitchen-base-w1']")
    sheet = page.locator("#sheet-body").inner_text()
    assert page.locator("#sheet-title").text_content() == "Base cabinet"
    assert page.locator("#sheet-body .tag.added").inner_text() == "New"
    assert "Proposed (planned)" in sheet and "Finished end panel on the open side." in sheet
    assert "Tape-check it" not in sheet
    page.click("#sheet-close")
    tap_center(page, "#plan path.it[data-id='kitchen-island']")
    assert page.locator("#sheet-body .tag.changed").inner_text() == "Changed"
    assert "Moved 6 in toward the north wall." in page.locator("#sheet-body").inner_text()
    page.click("#sheet-close")
    tap_center(page, "#plan path.it.ghost[data-id='kitchen-base-e1']")
    assert page.locator("#sheet-body .tag.removed").inner_text() == "Removed"
    page.click("#sheet-close")
    # back to as-built through the banner link
    page.click("#banner .link")
    page.wait_for_timeout(200)
    assert page.locator("#banner").is_hidden() and page.locator("#plan path.it.planned").count() == 0
    assert page.locator("#plan path.it[data-id='kitchen-base-e1']:not(.ghost)").count() == 1
    assert btn.inner_text().strip() == "As-built"
    assert errors == []


def test_review_in_a_scenario_marks_new_gone_and_changed_and_puts_new_first(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    assert page.locator("#review-badge").text_content() == "5"             # 1 ERROR + 4 WARN
    page.click("a[data-tab=review]")
    page.wait_for_selector("#view-review", state="visible")
    assert "5 new · 2 gone · 0 changed · 3 unchanged" in page.locator(".recheck").inner_text()
    first = page.locator(".finding").first
    assert "ERROR" in first.inner_text() and "New" in first.inner_text()
    warns = page.locator("details.WARN .finding")
    marks = [("New" if "New" in t else "") for t in warns.all_inner_texts()]
    assert marks == sorted(marks, reverse=True)                            # new before the unchanged one
    assert page.locator("details.GONE .finding .mark.gone").count() == 2
    assert "KIT-05" in page.locator("details.GONE").inner_text()
    # tapping the ERROR shows its two items on the plan, one of them planned
    first.click()
    page.wait_for_selector("#view-plan", state="visible")
    selected = page.eval_on_selector_all("#plan .selected", "els => els.map(e => e.getAttribute('data-id'))")
    assert sorted(set(selected)) == ["kitchen-base-w1", "kitchen-island"]
    assert errors == []


def test_review_marks_a_changed_finding(browser, tmp_path):
    from conftest import SCENARIO_PROPOSAL
    prop = json.loads(json.dumps(SCENARIO_PROPOSAL))
    prop["options"][0]["patch"] = {"add": [], "remove": [], "change": [{"id": "kitchen-island", "set": {"position": [74, 60]}}]}
    scen = make_scenario(tmp_path / "scen", prop)
    out = tmp_path / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--scenario", str(scen)]) == 0
    page, errors = open_page(browser, out.as_uri())
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.click("a[data-tab=review]")
    assert page.locator(".mark.changed").count() >= 1 and "numbers moved" in page.locator(".mark.changed").first.inner_text()
    assert errors == []
