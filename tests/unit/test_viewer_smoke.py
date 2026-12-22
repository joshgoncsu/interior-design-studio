"""Headless smoke test of the viewer page on the sample house, at iPhone size.

Runs where Playwright and a Chromium-family browser are installed: CI installs Playwright
(requirements-dev.txt) and uses the runner's Google Chrome; elsewhere it skips. No network:
fonts and three.js requests are blocked, so the 3D tab must show its fallback message.
"""

import copy
import json
import os
import pathlib
import shutil

import pytest

import build_viewer as bv
from conftest import SAMPLE, SCENARIO_PROPOSAL, make_scenario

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


def open_page(browser, url, storage_throws=False, scheme="light", route=None):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, color_scheme=scheme)
    ctx.route("**/*", route or (lambda r: r.continue_() if r.request.url.startswith("file://") else r.abort()))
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


# --- review fixes

EVIL = '<img src=x onerror="window.PWN=1"> </script><script>window.PWN=2</script>'


def crafted_page(tmp_path, edit):
    """A viewer page for the sample house with one scenario whose snapshot `edit(snapshot)` has been changed after the
    build (to reach states the checker doesn't produce on its own)."""
    scen = make_scenario(tmp_path / "scen")
    snap = bv.build_snapshot(SAMPLE, "2026-01-12", scenarios=[scen])
    edit(snap)
    out = tmp_path / "viewer.html"
    out.write_text(bv.render(snap), encoding="utf-8")
    return out.as_uri()


def test_text_from_a_scenario_is_shown_literally(browser, tmp_path):
    def edit(snap):
        sc = snap["scenarios"][0]
        sc["title"] = EVIL
        planned = next(i for i in sc["rooms"][0]["items"] if i["id"] == "kitchen-base-w1")
        planned["notes"] = EVIL
        sc["findings"][0]["detail"] = EVIL
        sc["gone"][0]["detail"] = EVIL
    page, errors = open_page(browser, crafted_page(tmp_path, edit))
    page.click("#scenario-btn")
    assert EVIL in page.locator("#scenario-menu").inner_text()
    page.click("#scenario-menu [data-scn=sc-test]")
    assert EVIL in page.locator("#banner").inner_text()
    tap_center(page, "#plan path.it[data-id='kitchen-base-w1']")
    assert EVIL in page.locator("#sheet-body").inner_text()
    page.click("#sheet-close")
    page.click("a[data-tab=review]")
    assert EVIL in page.locator("#review").inner_text()
    assert page.locator("details.GONE").inner_text().count("window.PWN=1") == 1
    assert page.locator("img").count() == 0
    assert page.evaluate("typeof window.PWN") == "undefined"
    assert errors == []


def test_review_order_markers_and_gone_group(browser, tmp_path):
    def edit(snap):
        sc = snap["scenarios"][0]
        sc["findings"].reverse()                     # the unchanged ones now come before the new ones
        kit10 = next(f for f in sc["findings"] if f["rule"] == "KIT-10")
        kit10.update(change="changed", severity="INFO", was={"severity": "WARN", "detail": "old"})
    page, errors = open_page(browser, crafted_page(tmp_path, edit))
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.click("a[data-tab=review]")
    warns = page.locator("details.WARN .finding").all_inner_texts()
    assert len(warns) == 3 and all("New" in t for t in warns)
    page.evaluate("document.querySelector('details.INFO').open = true")
    info = page.locator("details.INFO .finding")
    assert "New" in info.first.inner_text() and "Changed · was WARN" in info.nth(1).inner_text()
    assert page.locator("details.SKIP .finding .mark.plan").count() == 1      # a planned item's finding that isn't new
    assert "Planned item" in page.locator("details.SKIP").text_content()
    assert page.locator("details:not(.GONE) .mark.gone").count() == 0
    assert page.locator(".finding.gone").count() == 2 and page.locator("details.GONE .finding.gone").count() == 2
    assert errors == []


def test_unchanged_finding_listed_before_a_new_one_is_shown_after_it(browser, tmp_path):
    def edit(snap):
        sc = snap["scenarios"][0]
        extra = {"room": "kitchen", "rule": "KIT-99", "severity": "WARN", "detail": "A crafted unchanged one.",
                 "entities": [], "change": "same"}
        sc["findings"].insert(0, extra)
    page, errors = open_page(browser, crafted_page(tmp_path, edit))
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.click("a[data-tab=review]")
    warns = page.locator("details.WARN .finding").all_inner_texts()
    assert "KIT-99" in warns[-1] or "KIT-99" in warns[-2]                    # after every New one
    assert [("New" in t) for t in warns] == sorted([("New" in t) for t in warns], reverse=True)
    assert errors == []


def test_scenario_menu_keys(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    where = lambda: page.evaluate("document.activeElement.getAttribute('data-scn')")   # noqa: E731
    page.click("#scenario-btn")
    assert where() == ""                                       # focus starts on the checked item, As-built
    page.keyboard.press("ArrowDown")
    assert where() == "sc-test"
    page.keyboard.press("ArrowDown")
    assert where() == ""                                       # wraps
    page.keyboard.press("ArrowUp")
    assert where() == "sc-test"
    page.keyboard.press("Home")
    assert where() == ""
    page.keyboard.press("End")
    assert where() == "sc-test"
    page.keyboard.press("Tab")
    assert page.locator("#scenario-menu").is_hidden()
    page.click("#scenario-btn")
    page.locator("a[data-tab=plan]").focus()                  # focus leaves the menu
    assert page.locator("#scenario-menu").is_hidden()
    page.focus("#scenario-btn")
    page.keyboard.press("ArrowDown")
    assert page.locator("#scenario-menu").is_visible()
    page.keyboard.press("Escape")
    assert page.locator("#scenario-menu").is_hidden()
    assert errors == []


def test_scenario_plan_details_clear_button_ghost_and_dimension_order(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.wait_for_selector("#plan path.it.ghost", state="attached")
    rule = page.evaluate("""() => [...document.styleSheets].flatMap((sh) => { try { return [...sh.cssRules]; } catch (e) { return []; } }).find((r) => r.selectorText === '#plan .it.ghost').cssText""")
    assert "stroke-width: 2" in rule and "stroke-dasharray: 4, 3" in rule and "opacity" not in rule     # easy to see
    # every dimension string is drawn after every item, so no planned item hides one
    order = page.eval_on_selector_all("#pz > *", "els => els.map(e => e.getAttribute('class') || '')")
    last_item = max(i for i, c in enumerate(order) if c.startswith("it "))
    first_dim = min(i for i, c in enumerate(order) if c == "dim")
    assert first_dim > last_item
    page.click("a[data-tab=review]")
    page.locator(".finding").first.click()
    page.wait_for_selector("#flag-clear", state="visible")
    page.wait_for_timeout(200)
    assert page.locator("#flag-clear").bounding_box()["height"] >= 44
    assert errors == []


def test_move_button_toggles_slide_mode_and_its_hint(browser, page_url):
    # three.js is blocked here, so this checks the control itself; the slide was checked by hand with three.js loaded
    page, errors = open_page(browser, page_url)
    page.click("a[data-tab='3d']")
    move = page.locator("#three-move")
    assert move.get_attribute("aria-pressed") == "false"
    assert "two fingers or the move button to slide" in page.locator("#three-hint").text_content()
    move.click()
    assert move.get_attribute("aria-pressed") == "true"
    assert page.locator("#three-hint").text_content().startswith("Drag to slide")
    move.click()
    assert move.get_attribute("aria-pressed") == "false"
    box = move.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44
    assert errors == []


# --------------------------------------------------------------------------- corner shapes and ghost labels (SPEC 5.2, 7.3)

CORNER_PROPOSAL = copy.deepcopy(SCENARIO_PROPOSAL)
CORNER_PROPOSAL["options"][0]["patch"]["add"][0]["corners"] = {"front-right": {"clip": 3}}
CORNER_PROPOSAL["options"][0]["patch"]["change"][0]["set"]["corners"] = {"front-left": {"clip": 6}, "back-right": {"radius": 5}}


@pytest.fixture(scope="module")
def corner_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("corner-viewer")
    scen = make_scenario(tmp / "scen", CORNER_PROPOSAL, title="Open the west wall")
    out = tmp / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    return out


def enter_scenario(page):
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.wait_for_timeout(250)


RECTS = """() => {
  const r = (e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
  const svg = document.querySelector('#plan').getBoundingClientRect();
  return {ghost: [...document.querySelectorAll('#plan .ghostlab')].map((e) => ({id: e.getAttribute('data-id'), text: e.textContent, r: r(e)})),
          labs: [...document.querySelectorAll('#plan .lab')].map(r), svg: [svg.left, svg.top, svg.right, svg.bottom]};
}"""


def overlap(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_removed_item_is_labelled_and_the_key_sits_under_the_banner(browser, corner_url, scheme):
    page, errors = open_page(browser, corner_url.as_uri(), scheme=scheme)
    assert page.locator("#banner-legend").is_hidden() and page.locator("#plan .ghostlab").count() == 0      # as built: neither
    enter_scenario(page)
    legend = page.locator("#banner-legend")
    assert legend.is_visible() and legend.inner_text() == "Magenta = new or changed · dashed = removed"
    assert page.evaluate("document.querySelector('#banner').compareDocumentPosition(document.querySelector('#banner-legend')) & 4")   # after it
    got = page.evaluate(RECTS)
    assert [(g["id"], g["text"]) for g in got["ghost"]] == [("kitchen-base-e1", "Removed: Base cabinet")]
    box = got["ghost"][0]["r"]
    assert box[0] >= got["svg"][0] and box[2] <= got["svg"][2] and box[1] >= got["svg"][1] and box[3] <= got["svg"][3]
    assert not any(overlap(box, lab) for lab in got["labs"]), "the ghost label sits on another label"
    # the label is as legible as the others: its text color differs from the halo around it
    colors = page.eval_on_selector("#plan .ghostlab", "e => { const c = getComputedStyle(e); return [c.fill, c.stroke]; }")
    assert colors[0] != colors[1]
    # tapping the label opens the ghost's detail
    tap_center(page, "#plan .ghostlab")
    assert page.locator("#sheet-body .tag.removed").inner_text() == "Removed"
    assert "Not built" in page.locator("#sheet-body").inner_text()
    assert page.locator("#sheet-title").text_content() == "Base cabinet"
    page.click("#sheet-close")
    tap_center(page, "#plan path.it.ghost")                                  # and the ghost itself still does
    assert page.locator("#sheet-title").text_content() == "Base cabinet"
    page.click("#banner .link")
    page.wait_for_timeout(200)
    assert page.locator("#banner-legend").is_hidden() and page.locator("#plan .ghostlab").count() == 0
    assert errors == []


def test_a_long_ghost_name_stays_on_the_plan_and_clear_of_the_other_labels(browser, tmp_path):
    scen = make_scenario(tmp_path / "scen", CORNER_PROPOSAL, title="Open the west wall")
    snap = bv.build_snapshot(SAMPLE, "2026-01-12", scenarios=[scen])
    room = snap["scenarios"][0]["rooms"][0]
    room["removed"][0]["name"] = "Very long name for a removed built-in cabinet"
    out = tmp_path / "v.html"
    out.write_text(bv.render(snap))
    page, errors = open_page(browser, out.as_uri())
    enter_scenario(page)
    got = page.evaluate(RECTS)
    box = got["ghost"][0]["r"]
    assert box[0] >= got["svg"][0] and box[2] <= got["svg"][2]
    assert not any(overlap(box, lab) for lab in got["labs"])
    assert errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_corner_shapes_are_drawn_on_the_plan_and_listed_in_the_detail_panel(browser, corner_url, scheme):
    page, errors = open_page(browser, corner_url.as_uri(), scheme=scheme)
    enter_scenario(page)
    d = page.get_attribute("#plan path.it[data-id='kitchen-island']", "d")
    assert d.count("L") > 4                                                  # a shaped outline, not four corners
    assert page.get_attribute("#plan path.it[data-id='kitchen-base-w1']", "d").count("L") == 4     # one clip: five points
    tap_center(page, "#plan path.it[data-id='kitchen-island']")
    body = page.locator("#sheet-body").inner_text()
    assert "Front-left corner: 6 in angled cut" in body and "Back-right corner: 5 in rounded" in body
    assert "countertop only" in body
    page.click("#sheet-close")
    tap_center(page, "#plan path.it[data-id='kitchen-base-w1']")
    assert "Front-right corner: 3 in angled cut" in page.locator("#sheet-body").inner_text()
    assert errors == []


def test_as_built_items_without_corners_have_no_corner_block(browser, page_url):
    page, errors = open_page(browser, page_url)
    tap_center(page, "#plan path.it[data-id='kitchen-island']")
    assert "corner" not in page.locator("#sheet-body").inner_text().lower()
    assert errors == []


# 3D with the real three.js, where it is unpacked (the release the page pins); skipped elsewhere so CI needs no network
THREE_DIR = pathlib.Path(os.environ.get("IDS_THREEJS_DIR", "/tmp/three-pkg/package"))
THREE_FILES = {"three.min.js": "build/three.min.js", "OrbitControls.js": "examples/js/controls/OrbitControls.js"}


def local_three(route):
    url = route.request.url
    if url.startswith("file://"):
        return route.continue_()
    for name, rel in THREE_FILES.items():
        if url.endswith(name) and "cdn.jsdelivr.net" in url:
            return route.fulfill(path=str(THREE_DIR / rel), headers={"access-control-allow-origin": "*"}, content_type="application/javascript")
    return route.abort()


@pytest.fixture
def three_browser(browser):
    if not all((THREE_DIR / rel).exists() for rel in THREE_FILES.values()):
        pytest.skip("no local three.js (set IDS_THREEJS_DIR to an unpacked three@0.147.0)")
    exe = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    try:        # software GL, on the playwright instance the module's browser came from (only one may run per process)
        b = browser.browser_type.launch(executable_path=exe, args=["--no-sandbox", "--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    except Exception as exc:
        pytest.skip(f"no headless Chromium with software GL: {exc}")
    yield b
    b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_3d_draws_the_cut_countertop_translucent_ghost_and_keeps_picking(three_browser, corner_url, tmp_path, scheme):
    html = corner_url.read_text()
    marker = "const three = {started: false, ready: false, needs: true};"
    assert marker in html
    page_file = tmp_path / "v.html"
    page_file.write_text(html.replace(marker, marker + " window.three = three;"))
    page, errors = open_page(three_browser, page_file.as_uri(), scheme=scheme, route=local_three)
    enter_scenario(page)
    page.click("a[data-tab='3d']")
    page.wait_for_function("window.three && window.three.ready", timeout=20000)
    page.wait_for_timeout(800)
    info = page.evaluate("""() => {
      const T = three.T, out = {};
      for (const m of three.picks) {
        const id = m.userData.id;
        if (!['kitchen-island', 'kitchen-base-e1', 'kitchen-base-w1'].includes(id)) continue;
        m.geometry.computeBoundingBox();
        const b = m.geometry.boundingBox, size = b.getSize(new T.Vector3());
        (out[id] = out[id] || []).push({slab: !!m.userData.slab, h: size.y, opacity: m.material.opacity, transparent: m.material.transparent,
                                        verts: m.geometry.attributes.position.count});
      }
      return out;
    }""")
    island = sorted(info["kitchen-island"], key=lambda m: m["slab"])
    assert [m["slab"] for m in island] == [False, True]                      # the cabinet below, then the countertop slab
    assert island[1]["h"] == pytest.approx(1.5) and island[0]["h"] == pytest.approx(36 - 1.5)
    assert island[1]["verts"] > island[0]["verts"]                           # the cut and the rounding add edges to the top
    assert len(info["kitchen-base-w1"]) == 2 and len(info["kitchen-base-e1"]) == 1
    ghost = info["kitchen-base-e1"][0]
    assert ghost["transparent"] and ghost["opacity"] < 0.5                   # the removed cabinet stays a translucent box
    # picking: a tap on the countertop selects the island, both of its meshes
    pos = page.evaluate("""() => {
      const T = three.T, m = three.picks.find((x) => x.userData.id === 'kitchen-island' && x.userData.slab);
      const c = new T.Box3().setFromObject(m).getCenter(new T.Vector3()).project(three.camera);
      const r = three.renderer.domElement.getBoundingClientRect();
      return [r.left + (c.x + 1) / 2 * r.width, r.top + (1 - c.y) / 2 * r.height];
    }""")
    page.touchscreen.tap(*pos)
    page.wait_for_timeout(300)
    assert page.locator("#sheet-title").text_content() == "Island"
    assert "Front-left corner: 6 in angled cut" in page.locator("#sheet-body").inner_text()
    mats = page.evaluate("three.picks.filter((m) => m.userData.id === 'kitchen-island').map((m) => m.material === three.mats.get('sel'))")
    assert mats == [True, True]
    assert errors == []


# --------------------------------------------------------------------------- whole-unit corners, the stands-out line, crowded plans

BOX_PROPOSAL = copy.deepcopy(SCENARIO_PROPOSAL)
BOX_PROPOSAL["options"][0]["patch"]["change"][0]["set"]["corners"] = {"front-left": {"clip": 6}}
BOX_PROPOSAL["options"][0]["patch"]["change"][0]["set"]["corner_scope"] = "box"


@pytest.fixture(scope="module")
def box_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("box-viewer")
    scen = make_scenario(tmp / "scen", BOX_PROPOSAL)
    out = tmp / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    return out


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_whole_unit_corner_is_listed_without_the_square_cabinet_note(browser, box_url, corner_url, scheme):
    page, errors = open_page(browser, box_url.as_uri(), scheme=scheme)
    enter_scenario(page)
    assert page.get_attribute("#plan path.it[data-id='kitchen-island']", "d").count("L") == 4        # one cut: five points
    tap_center(page, "#plan path.it[data-id='kitchen-island']")
    body = page.locator("#sheet-body").inner_text()
    assert "Front-left corner: 6 in angled cut" in body and "whole unit" in body
    assert "stays square" not in body and "stands out" not in body
    page.click("#sheet-close")
    # a countertop-only cut with no overhang says the cabinet corner stands out
    page2, errors2 = open_page(browser, corner_url.as_uri(), scheme=scheme)
    enter_scenario(page2)
    tap_center(page2, "#plan path.it[data-id='kitchen-island']")
    body = page2.locator("#sheet-body").inner_text()
    assert "stays square" in body and "stands out past the 6 in cut" in body and "corner_scope: box" in body
    assert errors == [] and errors2 == []


def test_3d_cuts_the_whole_cabinet_for_a_box_scope(three_browser, box_url, tmp_path):
    marker = "const three = {started: false, ready: false, needs: true};"
    f = tmp_path / "v.html"
    f.write_text(box_url.read_text().replace(marker, marker + " window.three = three;"))
    page, errors = open_page(three_browser, f.as_uri(), route=local_three)
    enter_scenario(page)
    page.click("a[data-tab='3d']")
    page.wait_for_function("window.three && window.three.ready", timeout=20000)
    page.wait_for_timeout(500)
    info = page.evaluate("""() => three.picks.filter((m) => m.userData.id === 'kitchen-island').map((m) => {
      m.geometry.computeBoundingBox(); return {slab: !!m.userData.slab, h: m.geometry.boundingBox.getSize(new three.T.Vector3()).y,
                                              verts: m.geometry.attributes.position.count}; })""")
    assert len(info) == 1 and not info[0]["slab"] and info[0]["h"] == pytest.approx(36)       # one body, cut through its full height
    plain = page.evaluate("three.picks.find((m) => m.userData.id === 'kitchen-base-w1').geometry.attributes.position.count")
    assert info[0]["verts"] > plain
    assert errors == []


def test_a_removed_cut_countertop_keeps_its_faint_edges_in_3d(three_browser, tmp_path):
    prop = copy.deepcopy(SCENARIO_PROPOSAL)
    scen_base = tmp_path / "base"
    shutil.copytree(SAMPLE, scen_base)
    from conftest import edit_yaml
    edit_yaml(scen_base / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-base-e1").update(corners={"front-left": {"clip": 3}}))
    scen = make_scenario(tmp_path / "scen", prop)          # removes kitchen-base-e1 from the plain sample; build the snapshot against the edited base
    snap = bv.build_snapshot(scen_base, "2026-01-12", scenarios=[scen])
    ghost = snap["scenarios"][0]["rooms"][0]["removed"][0]
    assert ghost["id"] == "kitchen-base-e1" and "outline" in ghost
    out = tmp_path / "v.html"
    marker = "const three = {started: false, ready: false, needs: true};"
    out.write_text(bv.render(snap).replace(marker, marker + " window.three = three;"))
    page, errors = open_page(three_browser, out.as_uri(), route=local_three)
    enter_scenario(page)
    page.click("a[data-tab='3d']")
    page.wait_for_function("window.three && window.three.ready", timeout=20000)
    page.wait_for_timeout(500)
    edges = page.evaluate("""() => three.picks.filter((m) => m.userData.id === 'kitchen-base-e1').map((m) => {
      const l = m.children.find((c) => c.isLineSegments); return {slab: !!m.userData.slab, transparent: l.material.transparent, opacity: l.material.opacity}; })""")
    assert len(edges) == 2 and all(e["transparent"] and e["opacity"] < 0.7 for e in edges)      # body and slab alike
    assert errors == []


def crosses(seg, box):
    """Does the segment pass through the box (sampled finely: a leader is a few dozen pixels)?"""
    (x0, y0), (x1, y1) = seg
    return any(box[0] + 1 < x0 + (x1 - x0) * t / 40 < box[2] - 1 and box[1] + 1 < y0 + (y1 - y0) * t / 40 < box[3] - 1 for t in range(41))


CROWD = copy.deepcopy(SCENARIO_PROPOSAL)
CROWD["options"][0]["patch"] = {
    "add": [{"list": "fixtures", "id": f"kitchen-base-new{i}", "kind": "base-cabinet", "position": pos, "rotation": 0, "width": 24, "depth": 24, "height": 36}
            for i, pos in enumerate(([60, 100], [100, 100], [30, 60], [130, 40]))],
    "remove": ["kitchen-base-n1", "kitchen-sink", "kitchen-dishwasher", "kitchen-base-n2", "kitchen-base-e1", "kitchen-base-e2", "kitchen-stool-1", "kitchen-stool-2"],
    "change": [{"id": "kitchen-island", "set": {"position": [72, 54]}}],
}

CROWD_RECTS = """() => {
  const rect = (e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
  const id = (e) => e.getAttribute('data-id');
  return {ghostLabels: [...document.querySelectorAll('#plan .ghostlab')].map((e) => ({id: id(e), r: rect(e)})),
          ghosts: Object.fromEntries([...document.querySelectorAll('#plan path.it.ghost')].map((e) => [id(e), rect(e)])),
          leaders: [...document.querySelectorAll('#plan .ghostlead')].map((e) => ({a: [+e.getAttribute('x1'), +e.getAttribute('y1')], b: [+e.getAttribute('x2'), +e.getAttribute('y2')]})),
          labs: [...document.querySelectorAll('#plan .lab')].map(rect),
          planned: [...document.querySelectorAll('#plan path.it.planned')].map(rect),
          walls: [...document.querySelectorAll('#plan line.wall')].map(rect),
          svg: rect(document.querySelector('#plan'))};
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_in_a_crowded_room_every_removed_label_finds_clear_space(browser, tmp_path, scheme):
    scen = make_scenario(tmp_path / "scen", CROWD)
    out = tmp_path / "v.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    page, errors = open_page(browser, out.as_uri(), scheme=scheme)
    enter_scenario(page)
    got = page.evaluate(CROWD_RECTS)
    labels = got["ghostLabels"]
    assert len(labels) == 8 and len(got["planned"]) == 5
    svg = got["svg"]
    for i, g in enumerate(labels):
        r = g["r"]
        assert r[0] >= svg[0] and r[2] <= svg[2] and r[1] >= svg[1] and r[3] <= svg[3], g["id"]
        assert not any(overlap(r, o["r"]) for o in labels[i + 1:]), f"{g['id']} overlaps another ghost label"
        assert not any(overlap(r, lab) for lab in got["labs"]), f"{g['id']} overlaps an item label"
        assert not any(overlap(r, p) for p in got["planned"]), f"{g['id']} sits on a planned item"
        assert not any(overlap(r, w) for w in got["walls"]), f"{g['id']} sits on a wall line"
        gb = got["ghosts"][g["id"]]
        gap = max(gb[0] - r[2], r[0] - gb[2], gb[1] - r[3], r[1] - gb[3])
        if gap > 8:                                                    # far from its ghost: a leader line must reach back to it
            assert any(gb[0] - 1 <= l["a"][0] + svg[0] <= gb[2] + 1 and gb[1] - 1 <= l["a"][1] + svg[1] <= gb[3] + 1
                       for l in got["leaders"]), f"{g['id']} is far from its ghost and has no leader"
    for lead in got["leaders"]:                                        # and no leader runs through a planned item
        seg = [(lead["a"][0] + svg[0], lead["a"][1] + svg[1]), (lead["b"][0] + svg[0], lead["b"][1] + svg[1])]
        assert not any(crosses(seg, p) for p in got["planned"]), "a leader line runs through a planned item"
    assert errors == []


ROOMY = copy.deepcopy(SCENARIO_PROPOSAL)
ROOMY["options"][0]["patch"] = {"add": [], "remove": ["kitchen-stool-1"], "change": []}


def test_with_room_to_spare_a_removed_label_stays_close_over_bare_floor(browser, tmp_path):
    """One small ghost in open floor: the label goes where it covers no item, inside the room, close to the ghost."""
    scen = make_scenario(tmp_path / "scen", ROOMY)
    out = tmp_path / "v.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    page, errors = open_page(browser, out.as_uri())
    enter_scenario(page)
    got = page.evaluate(CROWD_RECTS)
    bodies = page.evaluate("[...document.querySelectorAll('#plan path.it:not(.ghost)')].map(e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; })")
    [label] = got["ghostLabels"]
    r, gb = label["r"], got["ghosts"]["kitchen-stool-1"]
    walls = got["walls"]
    floor = [min(w[0] for w in walls), min(w[1] for w in walls), max(w[2] for w in walls), max(w[3] for w in walls)]
    assert not any(overlap(r, b) for b in bodies), "the label covers an item"
    assert r[0] >= floor[0] and r[2] <= floor[2] and r[1] >= floor[1] and r[3] <= floor[3], "the label left the floor"
    assert max(gb[0] - r[2], r[0] - gb[2], gb[1] - r[3], r[1] - gb[3]) <= 30, "the label is far from its ghost"
    assert errors == []


@pytest.mark.parametrize("gone", ["kitchen-range", "kitchen-island"])
def test_a_removed_label_covers_no_item_when_a_clear_spot_exists(browser, tmp_path, gone):
    """Where the nearest spot would cover an item but a clear one is a little further, the clear one wins (and, among
    equal spots, the nearest)."""
    prop = copy.deepcopy(SCENARIO_PROPOSAL)
    prop["options"][0]["patch"] = {"add": [], "remove": [gone], "change": []}
    scen = make_scenario(tmp_path / "scen", prop)
    out = tmp_path / "v.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    page, errors = open_page(browser, out.as_uri())
    enter_scenario(page)
    got = page.evaluate(CROWD_RECTS)
    bodies = page.evaluate("[...document.querySelectorAll('#plan path.it:not(.ghost)')].map(e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; })")
    [label] = got["ghostLabels"]
    assert not any(overlap(label["r"], b) for b in bodies), "the label covers an item"
    assert not any(overlap(label["r"], lab) for lab in got["labs"])
    assert errors == []


def test_a_wider_font_still_keeps_every_removed_label_on_the_plan(browser, tmp_path):
    # label widths are estimated before drawing; a wider font (CI's, or a phone's) is measured after and nudged back in
    scen = make_scenario(tmp_path / "scen", CROWD)
    out = tmp_path / "v.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    page, errors = open_page(browser, out.as_uri())
    page.add_style_tag(content="#plan .ghostlab{letter-spacing:1.5px}")
    enter_scenario(page)
    got = page.evaluate(CROWD_RECTS)
    svg = got["svg"]
    for g in got["ghostLabels"]:
        r = g["r"]
        assert r[0] >= svg[0] - 0.5 and r[2] <= svg[2] + 0.5, g["id"]
    assert errors == []


def test_soffit_is_drawn_and_opens_its_details(browser, tmp_path):
    import shutil as sh
    from conftest import edit_yaml
    house = tmp_path / "house"
    sh.copytree(SAMPLE, house)

    def add(d):
        xs, ys = zip(*d["polygon"])
        d["soffits"] = [{"id": "kitchen-soffit", "bottom": 82, "polygon": [
            [min(xs), max(ys) - 20], [max(xs), max(ys) - 20], [max(xs), max(ys)], [min(xs), max(ys)]]}]
    edit_yaml(house / "rooms/kitchen.yaml", add)
    out = tmp_path / "v.html"
    assert bv.main([str(house), "--out", str(out), "--built", "2026-01-12"]) == 0
    page, errors = open_page(browser, out.as_uri())
    assert page.locator("#plan path.soffit[data-id='kitchen-soffit']").count() == 1
    page.evaluate("openSheet('kitchen-soffit')")
    assert page.locator("#sheet-title").text_content() == "Soffit"
    assert "82" in page.locator("#sheet-body").inner_text()
    assert errors == []


def test_3d_tap_through_a_soffit_opens_the_cabinet_under_it(three_browser, tmp_path):
    from conftest import edit_yaml
    house = tmp_path / "house"
    shutil.copytree(SAMPLE, house)

    def add(d):
        xs, ys = zip(*d["polygon"])
        d["soffits"] = [{"id": "kitchen-soffit", "bottom": 84, "polygon": [
            [min(xs), min(ys)], [max(xs), min(ys)], [max(xs), max(ys)], [min(xs), max(ys)]]}]
    edit_yaml(house / "rooms/kitchen.yaml", add)
    out = tmp_path / "v.html"
    assert bv.main([str(house), "--out", str(out), "--built", "2026-01-12"]) == 0
    marker = "const three = {started: false, ready: false, needs: true};"
    out.write_text(out.read_text().replace(marker, marker + " window.three = three;"))
    page, errors = open_page(three_browser, out.as_uri(), route=local_three)
    page.click("a[data-tab='3d']")
    page.wait_for_function("window.three && window.three.ready", timeout=20000)
    page.wait_for_timeout(800)
    pos = page.evaluate("""() => {
      const T = three.T, m = three.picks.find((x) => x.userData.id === 'kitchen-island');
      const c = new T.Box3().setFromObject(m).getCenter(new T.Vector3()).project(three.camera);
      const r = three.renderer.domElement.getBoundingClientRect();
      return [r.left + (c.x + 1) / 2 * r.width, r.top + (1 - c.y) / 2 * r.height];
    }""")
    page.touchscreen.tap(*pos)
    page.wait_for_timeout(300)
    assert page.locator("#sheet-title").text_content() == "Island"
    assert errors == []
