"""Headless tests of the viewer's thumbs and chips (SPEC §7.2, §7.3) with a fake `window.claude` database injected before
the page runs. Same setup as test_viewer_smoke.py: iPhone size, no network, the 3D CDN blocked."""

import json
import re
import shutil

import pytest

import build_viewer as bv
from conftest import SAMPLE, make_scenario

sync_api = pytest.importorskip("playwright.sync_api")

FAKE = """
(() => {
  const cfg = %s;
  window.__docs = Object.assign({}, cfg.prefill);
  window.__writes = [];
  window.__subs = 0;
  const snap = (id, d) => ({id, exists: true, data: () => d, metadata: {fromCache: false}});
  const listeners = [];
  const docsOf = (name) => Object.entries(window.__docs).filter(([p]) => p.startsWith(name + '/')).map(([p, d]) => snap(p.split('/')[1], d));
  const deliver = (fn, name, cache) => { const docs = cache ? [] : docsOf(name);
    fn({docs, size: docs.length, empty: !docs.length, metadata: {fromCache: cache, hasPendingWrites: false}}); };
  const fakeDb = {
    collection: (name) => ({onSnapshot: (fn, err) => {
      window.__subs++;
      if (cfg.get_throws) { setTimeout(() => err && err({code: 'unavailable', message: 'no'}), 0); return () => {}; }
      if (cfg.cache_only) { setTimeout(() => deliver(fn, name, true), 0); return () => {}; }
      if (cfg.cache_first) setTimeout(() => deliver(fn, name, true), 0);
      if (cfg.never) return () => {};
      setTimeout(() => deliver(fn, name, false), cfg.cache_first ? 1500 : 0);
      listeners.push(() => deliver(fn, name, false));
      return () => {};
    }}),
    doc: (path) => ({set: async (data) => {
      if (cfg.set_throws) throw {code: 'invalid_argument', message: 'no'};
      await new Promise((r) => setTimeout(r, cfg.set_delay || 0));
      window.__writes.push({path, data: JSON.parse(JSON.stringify(data))});
      window.__docs[path] = data;
      listeners.forEach((f) => f());
    }}),
  };
  window.claude = {use: (n) => (cfg.use_never ? new Promise(() => {}) : Promise.resolve(n === 'db' && !cfg.null_db ? fakeDb : null))};
})();
"""


@pytest.fixture(scope="module")
def scenario_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fb-viewer")
    scen = make_scenario(tmp / "scen", title="Open the west wall")
    out = tmp / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scen)]) == 0
    return out.as_uri()


@pytest.fixture(scope="module")
def browser():
    exe = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        except Exception as exc:
            pytest.skip(f"no headless Chromium: {exc}")
        yield b
        b.close()


def open_page(browser, url, scheme="light", fake=True, timezone=None, clock=False, **cfg):
    kw = {"timezone_id": timezone} if timezone else {}
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, color_scheme=scheme, **kw)
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("file://") else r.abort())
    if fake:
        ctx.add_init_script(FAKE % json.dumps(cfg))
    page = ctx.new_page()
    if clock:
        page.clock.install()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_timeout(300)
    return page, errors


def to_review(page, scenario=True):
    if scenario:
        page.click("#scenario-btn")
        page.click("#scenario-menu [data-scn=sc-test]")
    page.click("a[data-tab=review]")
    page.wait_for_selector("#view-review", state="visible")


def writes(page):
    return page.evaluate("window.__writes")


ROW = {"target": "sc-test", "target_kind": "scenario", "verdict": "down", "chips": ["too-modern"], "note": "too sleek",
       "scenario": "sc-test", "option": "opt-a", "room": "kitchen", "date": "2025-12-14", "updated": "2025-12-14T22:57:00.000Z"}


def test_card_sits_at_the_top_of_the_review_tab_in_a_scenario_only(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    page.click("a[data-tab=review]")
    assert page.locator(".fb").count() == 0                              # nothing on the as-built view
    to_review(page)
    card = page.locator("#review > .fb")
    assert card.count() == 1 and page.locator("#review").evaluate("e => e.firstElementChild.classList.contains('fb')")
    assert "this proposal" in card.inner_text()
    assert page.locator(".fb-thumb svg").count() == 2 and "👍" not in card.inner_text()      # icons, not emoji text
    for sel in (".fb-thumb.up", ".fb-thumb.down"):
        assert page.locator(sel).bounding_box()["height"] >= 44
        assert page.locator(sel).get_attribute("aria-pressed") == "false"
    assert page.locator(".fb-chips").count() == 0                         # chips appear after a verdict
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn='']")
    assert page.locator(".fb").count() == 0
    assert errors == []


def test_chips_follow_the_verdict_and_save_writes_the_right_document(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    to_review(page)
    assert page.locator(".fb-save").is_disabled()
    page.click(".fb-thumb.down")
    assert page.locator(".fb-thumb.down").get_attribute("aria-pressed") == "true"
    labels = page.locator(".fb-chips .chip").all_inner_texts()
    assert labels == ["Too modern", "Too traditional", "Too pricey", "Too busy", "Wrong color", "Won’t fit".replace("’", "'"), "Not practical", "Don't need"]
    for chip in page.locator(".fb-chips .chip").all():
        assert chip.bounding_box()["height"] >= 44
    page.click("[data-chip=too-modern]")
    page.click("[data-chip=too-busy]")
    page.click("[data-chip=too-busy]")                                    # toggled off again
    page.fill(".fb-note input", "  glossy slab fronts  ")
    assert page.locator(".fb-save").is_enabled()
    assert writes(page) == []                                             # nothing written before Save
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    (w,) = writes(page)
    assert w["path"] == "feedback/sc-test"
    d = w["data"]
    assert set(d) == {"target", "target_kind", "verdict", "chips", "note", "scenario", "option", "room", "date", "updated"}
    assert (d["target"], d["target_kind"], d["verdict"], d["chips"], d["note"]) == ("sc-test", "scenario", "down", ["too-modern"], "glossy slab fronts")
    assert (d["scenario"], d["option"], d["room"]) == ("sc-test", "opt-a", "kitchen")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", d["date"]) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T[\d:.]+Z", d["updated"])
    page.wait_for_function("document.querySelector('.fb-status').textContent.startsWith('Saved')")
    assert page.locator(".fb-save").is_disabled()
    assert errors == []


def test_nothing_is_written_on_load_and_existing_docs_are_read(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, prefill={"feedback/sc-test": ROW})
    assert page.evaluate("window.__subs") == 1 and writes(page) == []
    to_review(page)
    assert writes(page) == []
    assert page.locator(".fb-thumb.down").get_attribute("aria-pressed") == "true"
    assert page.locator("[data-chip=too-modern]").get_attribute("aria-pressed") == "true"
    assert page.locator(".fb-note input").input_value() == "too sleek"
    assert page.locator(".fb-status").inner_text() == "Saved Dec 14, 2025"             # another year than the clock's


def test_saved_state_shows_after_a_reload(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    to_review(page)
    page.click(".fb-thumb.up")
    page.click("[data-chip=great-value]")
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    saved = page.evaluate("window.__docs")
    page.context.close()
    page2, _ = open_page(browser, scenario_url, prefill=saved)
    to_review(page2)
    assert page2.locator(".fb-thumb.up").get_attribute("aria-pressed") == "true"
    assert page2.locator("[data-chip=great-value]").get_attribute("aria-pressed") == "true"
    assert page2.locator(".fb-status").inner_text().startswith("Saved ")


def test_changing_the_verdict_clears_wrong_chips_and_writes_a_new_updated_time(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, prefill={"feedback/sc-test": ROW})
    to_review(page)
    page.click(".fb-thumb.up")
    assert page.locator(".fb-chips .chip").all_inner_texts() == ["Love the color", "Love the style", "Great value", "Practical", "More like this"]
    assert page.locator("[aria-pressed=true][data-chip]").count() == 0           # too-modern is gone with the old verdict
    assert page.locator(".fb-status").inner_text() == "Not saved yet"
    page.click("[data-chip=love-the-style]")
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    d = writes(page)[0]["data"]
    assert d["verdict"] == "up" and d["chips"] == ["love-the-style"] and d["updated"] != ROW["updated"]
    assert writes(page)[0]["path"] == "feedback/sc-test"


def test_saving_twice_quickly_writes_once_at_a_time(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, set_delay=400)
    to_review(page)
    page.click(".fb-thumb.up")
    page.click(".fb-save")
    assert page.locator(".fb-save").is_disabled() and page.locator(".fb-status").inner_text() == "Saving…"
    page.wait_for_function("window.__writes.length === 1")
    page.wait_for_timeout(600)
    assert len(writes(page)) == 1


def test_planned_item_control_in_the_detail_panel(browser, scenario_url):
    page, errors = open_page(browser, scenario_url)
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.wait_for_selector("#plan path.it[data-id='kitchen-base-w1']")
    page.wait_for_timeout(200)
    b = page.locator("#plan path.it[data-id='kitchen-base-w1']").bounding_box()
    page.touchscreen.tap(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    page.wait_for_selector("#sheet .fb")
    assert "this item" in page.locator("#sheet .fb").inner_text()
    page.click("#sheet .fb-thumb.down")
    page.click("#sheet [data-chip=wont-fit]")
    page.click("#sheet .fb-save")
    page.wait_for_function("window.__writes.length === 1")
    w = writes(page)[0]
    assert w["path"] == "feedback/sc-test__kitchen-base-w1"
    assert (w["data"]["target"], w["data"]["target_kind"], w["data"]["chips"], w["data"]["room"]) == ("sc-test/kitchen-base-w1", "item", ["wont-fit"], "kitchen")
    page.click("#sheet-close")
    page.click("a[data-tab=review]")
    assert page.locator("#review .fb-thumb.down").get_attribute("aria-pressed") == "false"   # the proposal's own card is separate
    assert errors == []


def test_no_control_for_an_as_built_item_in_a_scenario(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.wait_for_selector("#plan path.it[data-id='kitchen-island']")
    page.wait_for_timeout(200)
    ids = page.eval_on_selector_all("#plan path.it[data-id]", "els => els.map(e => e.getAttribute('data-id'))")
    plain = next(i for i in ids if i not in ("kitchen-base-w1", "kitchen-island", "kitchen-base-e1"))
    tap = page.locator(f"#plan path.it[data-id='{plain}']").first.bounding_box()
    page.touchscreen.tap(tap["x"] + tap["width"] / 2, tap["y"] + tap["height"] / 2)
    page.wait_for_timeout(300)
    page.wait_for_selector("#sheet:not([hidden])")                      # the sheet did open, and has no feedback control
    assert page.locator("#sheet-title").inner_text() and page.locator("#sheet .fb").count() == 0


@pytest.mark.parametrize("cfg", [{"null_db": True}, {"get_throws": True}, {}], ids=["db-null", "read-throws", "no-claude"])
def test_unavailable_database_disables_the_control_and_the_viewer_still_works(browser, scenario_url, cfg):
    page, errors = open_page(browser, scenario_url, fake=bool(cfg), **cfg)
    to_review(page)
    page.wait_for_function("document.querySelector('.fb-status').textContent.includes('can’t be saved')")
    assert page.locator(".fb-status").inner_text() == "Feedback can’t be saved here"
    assert page.locator(".fb-thumb.up").is_disabled() and page.locator(".fb-thumb.down").is_disabled() and page.locator(".fb-save").is_disabled()
    assert page.locator(".finding").count() > 0                                        # the rest of the Review tab is intact
    page.click("a[data-tab=plan]")
    page.wait_for_selector("#plan path.it")
    assert errors == []


def test_a_write_that_throws_disables_the_control(browser, scenario_url):
    page, errors = open_page(browser, scenario_url, set_throws=True)
    to_review(page)
    page.click(".fb-thumb.up")
    page.click(".fb-save")
    page.wait_for_function("document.querySelector('.fb-status').textContent.includes('can’t be saved')")
    assert page.locator(".fb-thumb.up").is_disabled() and writes(page) == []
    assert errors == []


def test_stored_text_is_shown_literally_and_unknown_chips_are_dropped(browser, scenario_url):
    evil = '<img src=x onerror="window.PWN=1"> </script><script>window.PWN=2</script>'
    row = {**ROW, "note": evil, "chips": ["too-modern", evil, "love-the-color"]}
    page, errors = open_page(browser, scenario_url, prefill={"feedback/sc-test": row})
    to_review(page)
    assert page.locator(".fb-note input").input_value() == evil
    assert page.locator("#review img").count() == 0
    assert page.evaluate("typeof window.PWN") == "undefined"
    assert page.locator("[aria-pressed=true][data-chip]").all_inner_texts() == ["Too modern"]   # the up chip and the junk are dropped
    assert errors == []


def test_garbage_documents_are_ignored(browser, scenario_url):
    page, errors = open_page(browser, scenario_url, prefill={"feedback/sc-test": {"verdict": "sideways", "chips": "x"}, "feedback/other": 5})
    to_review(page)
    assert page.locator(".fb-thumb[aria-pressed=true]").count() == 0
    assert errors == []


def test_date_is_the_local_date_not_utc(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, timezone="Pacific/Auckland")     # UTC+13 in December
    page.clock.set_fixed_time("2026-12-18T22:30:00Z")                         # local: Dec 19, 11:30
    page.reload()
    page.wait_for_timeout(300)
    to_review(page)
    page.click(".fb-thumb.up")
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    d = writes(page)[0]["data"]
    assert d["date"] == "2026-12-19" and d["updated"].startswith("2026-12-18T22:30")
    assert page.locator(".fb-status").inner_text() == "Saved Dec 19"


def test_keyboard_and_aria(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    to_review(page)
    page.focus(".fb-thumb.down")
    page.keyboard.press("Enter")
    assert page.locator(".fb-thumb.down").get_attribute("aria-pressed") == "true"
    assert page.evaluate("document.activeElement.className").startswith("fb-thumb")      # focus survives the re-render
    page.keyboard.press("Tab")
    page.keyboard.press("Space")
    assert page.locator("[data-chip=too-modern]").get_attribute("aria-pressed") == "true"
    assert page.locator(".fb-thumbs").get_attribute("role") == "group" and page.locator(".fb-status").get_attribute("role") == "status"
    assert page.locator(".fb-note label, label.fb-note").count() == 1


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_both_themes_render_without_errors(browser, scenario_url, scheme):
    page, errors = open_page(browser, scenario_url, scheme=scheme)
    to_review(page)
    page.click(".fb-thumb.down")
    assert page.locator(".fb").bounding_box()["width"] <= 390
    assert errors == []


# --- review round: what the card does with the database's answers, focus, announcements, the caret

def test_save_without_a_note_has_no_note_key(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    to_review(page)
    page.click(".fb-thumb.up")
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    assert "note" not in writes(page)[0]["data"]


def test_a_stored_mixed_direction_chip_never_goes_back_out(browser, scenario_url):
    row = {**ROW, "chips": ["too-modern", "love-the-color"]}
    page, _ = open_page(browser, scenario_url, prefill={"feedback/sc-test": row})
    to_review(page)
    page.click("[data-chip=too-busy]")
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    assert writes(page)[0]["data"]["chips"] == ["too-modern", "too-busy"]


def test_a_note_only_edit_enables_save_and_writes_it(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, prefill={"feedback/sc-test": ROW})
    to_review(page)
    assert page.locator(".fb-save").is_disabled()
    page.fill(".fb-note input", "too glossy")
    assert page.locator(".fb-save").is_enabled() and page.locator(".fb-status").inner_text() == "Not saved yet"
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 1")
    d = writes(page)[0]["data"]
    assert d["note"] == "too glossy" and d["verdict"] == "down" and d["chips"] == ["too-modern"]
    page.fill(".fb-note input", "")
    page.click(".fb-save")
    page.wait_for_function("window.__writes.length === 2")
    assert "note" not in writes(page)[1]["data"]


def test_typing_mid_string_keeps_the_caret(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    to_review(page)
    page.click(".fb-thumb.up")
    page.click(".fb-note input")
    page.keyboard.type("abcd")
    page.keyboard.press("Home")
    page.keyboard.press("ArrowRight")
    page.keyboard.type("XY")
    assert page.locator(".fb-note input").input_value() == "aXYbcd"
    assert page.evaluate("document.activeElement.selectionStart") == 3


def test_a_snapshot_arriving_while_typing_does_not_move_the_caret(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, cache_first=True)
    to_review(page)
    page.wait_for_function("!document.querySelector('.fb-thumb.up').disabled")
    page.click(".fb-thumb.up")
    page.click(".fb-note input")
    page.keyboard.type("abcd")
    page.keyboard.press("Home")
    page.keyboard.type("Z")
    page.evaluate("window.__docs['feedback/other-x'] = %s" % json.dumps({**ROW, "target": "other-x"}))
    page.keyboard.type("W")
    assert page.locator(".fb-note input").input_value() == "ZWabcd"


def test_use_pending_says_getting_ready_and_a_missing_read_disables_after_ten_seconds(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, clock=True, use_never=True)
    to_review(page)
    page.clock.run_for(30000)
    assert page.locator(".fb-status").inner_text() == "Getting feedback ready…"          # use() has not answered: not "can't"
    assert page.locator(".fb-thumb.up").is_disabled()
    page, _ = open_page(browser, scenario_url, clock=True, never=True)                  # use() answers, the read never does
    to_review(page)
    page.clock.run_for(5000)
    assert page.locator(".fb-status").inner_text() == "Getting feedback ready…"
    page.clock.run_for(6000)
    assert page.locator(".fb-status").inner_text() == "Feedback can’t be saved here"
    assert page.locator(".fb-thumb.up").is_disabled() and page.locator(".fb-save").is_disabled()


def test_an_empty_cached_read_does_not_enable_save(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, cache_only=True, prefill={"feedback/sc-test": ROW})
    to_review(page)
    page.wait_for_timeout(500)
    assert page.locator(".fb-status").inner_text() == "Getting feedback ready…"
    assert page.locator(".fb-thumb.up").is_disabled() and page.locator(".fb-save").is_disabled()
    assert page.locator(".fb-thumb.down").get_attribute("aria-pressed") == "false"


def test_the_saved_state_waits_for_the_server_copy_after_a_cached_one(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, cache_first=True, prefill={"feedback/sc-test": ROW})
    to_review(page)
    assert page.locator(".fb-thumb.up").is_disabled()                                  # the empty cached copy came first
    page.wait_for_function("!document.querySelector('.fb-thumb.up').disabled")
    assert page.locator(".fb-thumb.down").get_attribute("aria-pressed") == "true"
    assert page.evaluate("window.__subs") == 1                                         # one subscription, ever


def test_focus_stays_in_the_card_after_save_and_the_status_is_one_live_region(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    to_review(page)
    page.evaluate("document.querySelector('.fb-status').__mark = 1")
    page.click(".fb-thumb.up")
    page.click("[data-chip=practical]")
    page.focus(".fb-save")
    page.keyboard.press("Enter")
    page.wait_for_function("window.__writes.length === 1")
    page.wait_for_function("document.querySelector('.fb-status').textContent.startsWith('Saved')")
    assert page.evaluate("document.activeElement.classList.contains('fb-status')")
    assert page.evaluate("document.querySelector('.fb-status').__mark") == 1            # same node: it was updated, not rebuilt
    assert page.locator(".fb-status").get_attribute("role") == "status"


def test_a_stored_row_for_another_option_is_ignored(browser, scenario_url):
    page, _ = open_page(browser, scenario_url, prefill={"feedback/sc-test": {**ROW, "option": "opt-zzz"}})
    to_review(page)
    assert page.locator(".fb-thumb[aria-pressed=true]").count() == 0 and page.locator(".fb-status").inner_text() == ""


def test_saving_one_card_leaves_the_other_card_alone(browser, scenario_url):
    page, _ = open_page(browser, scenario_url)
    page.click("#scenario-btn")
    page.click("#scenario-menu [data-scn=sc-test]")
    page.wait_for_selector("#plan path.it[data-id='kitchen-base-w1']")
    page.wait_for_timeout(200)
    b = page.locator("#plan path.it[data-id='kitchen-base-w1']").bounding_box()
    page.touchscreen.tap(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    page.wait_for_selector("#sheet .fb")
    page.evaluate("document.querySelector('#review .fb-thumbs').__mark = 1")
    page.click("#sheet .fb-thumb.up")
    page.click("#sheet .fb-save")
    page.wait_for_function("window.__writes.length === 1")
    assert page.evaluate("document.querySelector('#review .fb-thumbs').__mark") == 1
