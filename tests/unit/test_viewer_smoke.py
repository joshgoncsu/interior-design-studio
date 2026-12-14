"""Headless smoke test of the viewer page on the sample house, at iPhone size.

Runs where Playwright and a Chromium-family browser are installed: CI installs Playwright
(requirements-dev.txt) and uses the runner's Google Chrome; elsewhere it skips. No network:
fonts and three.js requests are blocked, so the 3D tab must show its fallback message.
"""

import shutil

import pytest

import build_viewer as bv
from conftest import SAMPLE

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

