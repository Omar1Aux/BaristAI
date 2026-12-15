"""Optional Chromium walkthrough, runs only with the browser test group enabled."""

import os
from pathlib import Path
from threading import Thread

import pytest
from werkzeug.serving import make_server

from baristai.catalog import load_catalog
from baristai.web import create_app

pytestmark = pytest.mark.skipif(os.getenv("BARISTAI_BROWSER") != "1", reason="opt-in browser suite")


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(channel=os.getenv("BARISTAI_BROWSER_CHANNEL", "chrome"))
        try:
            yield browser.new_page()
        finally:
            browser.close()


@pytest.fixture
def site(tmp_path, request):
    token = "X" * 32 if getattr(request, "param", False) else ""
    app = create_app({"DATABASE": str(tmp_path / "events.db"), "TOKEN": token, "SOURCE": None})
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", app.test_client()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_replay(page, site):
    from playwright.sync_api import expect

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_viewport_size({"width": 1366, "height": 920})
    page.goto(site[0])
    expect(page.locator("#points")).to_have_text("100")
    expect(page.locator("#duration")).to_have_text("26.0")
    expect(page.locator("#chart path")).to_have_count(2)
    if os.getenv("BARISTAI_SCREENSHOTS") == "1":
        page.screenshot(path=Path("docs/dashboard.png"), full_page=True)
    page.locator("#recording").select_option("107")
    expect(page.locator("#label")).to_have_text("No extraction")
    expect(page.locator("#points")).to_have_text("—")
    page.locator("#recording").select_option("103")
    expect(page.locator("#details")).to_contain_text("above target")
    page.locator("#speed").select_option(label="16×")
    page.locator("#play").click()
    expect(page.locator("#status")).to_have_text("Replaying")
    page.locator("#play").click()
    expect(page.locator("#status")).to_have_text("Paused")
    page.locator("#play").click()
    expect(page.locator("#status")).to_have_text("Complete", timeout=9000)
    expect(page.locator("#duration")).to_have_text("34.0")
    page.locator("#seek").press("Home")
    expect(page.locator("#points")).to_have_text("—")
    page.locator("#seek").press("ArrowRight")
    expect(page.locator("#seek")).to_have_value("1")
    expect(page.locator("#phase")).to_contain_text("Sample 2")
    page.locator("#reset").click()
    expect(page.locator("#points")).to_have_text("50")
    page.locator("#live").click()
    expect(page.locator("#help")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#live")).to_be_focused()
    page.locator("h1").click()
    for width in [768, 375, 320]:
        page.set_viewport_size({"width": width, "height": 820})
        assert page.locator("body").evaluate("(e)=>e.scrollWidth<=window.innerWidth")
        if width == 375 and os.getenv("BARISTAI_SCREENSHOTS") == "1":
            page.screenshot(path=Path("docs/mobile.png"), full_page=True)
    page.locator("summary").click()
    expect(page.locator("tbody tr")).to_have_count(53)
    page.locator("summary").focus()
    page.keyboard.press("Tab")
    log = page.get_by_role("region", name="Sensor readings")
    expect(log).to_be_focused()
    assert log.evaluate("e => e.scrollHeight > e.clientHeight")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors


@pytest.mark.parametrize("site", [True], indirect=True)
def test_live_browser(page, site):
    from playwright.sync_api import expect

    url, client = site
    rows = load_catalog()[101]

    def send(seq):
        r = client.post(
            "/api/live/demo/test/readings",
            json={**rows[seq - 1], "seq": seq, "final": seq == len(rows)},
            headers={"Authorization": "Bearer " + "X" * 32},
        )
        assert r.status_code == 201

    send(1)
    page.goto(url)
    page.locator("#live").click()
    expect(page.locator("#status")).to_have_text("Receiving")
    for seq in range(2, len(rows) + 1):
        send(seq)
    expect(page.locator("#phase")).to_contain_text("Sample 43")
    expect(page.locator("#points")).to_have_text("100")
    page.locator("#library").click()
    expect(page.locator("#status")).to_have_text("Full recording")
