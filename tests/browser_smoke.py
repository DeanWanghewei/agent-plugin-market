"""Run with python tests/browser_smoke.py after installing Playwright and Chromium."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1] / "agpm/web"


def fixture(route):
    path = route.request.url.removeprefix("https://hub.test/").partition("?")[0]
    if path in ("", "guide.html", "theme.js", "market.js", "style.css"):
        return route.fulfill(path=WEB / (path or "index.html"))
    if path == "api/me":
        return route.fulfill(json={"username": "admin", "superAdmin": True, "tenants": [
            {"id": "one", "label": "团队一", "role": "admin"},
            {"id": "two", "label": "团队二", "role": "member"},
        ]})
    if path.endswith("/metrics"):
        return route.fulfill(json=dict(users=0, counts=[], popular=[], agents=[], trend=[], failures=[]))
    if path == "api/auth/providers":
        return route.fulfill(json=[{"method": "password", "id": "local"}])
    return route.fulfill(json=[])


def check(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", fixture)
    page.goto("https://hub.test/")
    for width in (320, 390, 768, 910, 1350):
        page.set_viewport_size({"width": width, "height": 800})
        for route, ready in [("metrics", ".stats"), ("admin", "#member"),
                             ("releases", ".panel"), ("market", "#cards .blank")]:
            page.click(f'[data-route="{route}"]')
            page.wait_for_selector(ready)
            active = page.locator('nav [aria-current="page"]')
            expect(active).to_have_attribute("data-route", route)
            assert active.evaluate("e => getComputedStyle(e, '::after').height") == "3px"
            assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert page.evaluate("['#sort','#client','#publish','#filter'].map(s => document.querySelector(s).offsetHeight)") == [40]*4
        page.click(".top .theme-picker summary")
        mode = "light" if width in (390, 910) else "dark"
        page.click(f'.top [data-theme-mode="{mode}"]')
        expect(page.locator("html")).to_have_attribute("data-theme", mode)
        page.click("#account summary")
        expect(page.locator(".identity")).to_contain_text("租户管理员")
        page.keyboard.press("Escape")
        expect(page.locator("#logout")).to_be_hidden()
    page.click('[data-route="metrics"]')
    page.click("#account summary")
    page.select_option("#tenant", "two")
    expect(page.locator('nav [aria-current="page"]')).to_have_attribute("data-route", "market")
    expect(page.locator("#publish")).to_have_count(0)
    page.click("#account summary")
    page.click("#device")
    page.click("#close")
    page.click("#account summary")
    page.click("#logout")
    expect(page.locator("#login")).to_be_visible()
    page.goto("https://hub.test/guide.html")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.click(".theme-picker summary")
    page.click('[data-theme-mode="system"]')
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    assert not errors, errors


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        check(browser.new_page())
        browser.close()
