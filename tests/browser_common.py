"""Shared mock routes and isolated browser scenarios."""
import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1] / "agpm/web"


def fixture(route):
    path = urlsplit(route.request.url).path.lstrip("/")
    if path in ("", "guide.html", "llms.txt", "theme.js", "market.js", "dropdown.js", "compare.js", "activity.js", "audience.js", "style.css"):
        return route.fulfill(path=WEB / (path or "index.html"))
    if path == "api/me":
        return route.fulfill(json={"username": "admin", "superAdmin": True, "tenants": [
            {"id": "one", "label": "团队一", "role": "admin"},
            {"id": "two", "label": "团队二", "role": "member"},
        ]})
    if path == "api/admin/tenants":
        return route.fulfill(json=[dict(id="one", label="团队一")])
    if path == "api/t/one/members":
        return route.fulfill(json=[dict(user="admin", role="admin"), dict(user="dev", role="publisher")])
    if path == "api/sessions":
        return route.fulfill(json=[dict(id="test", label="Laptop", expires=1800000000, kind="cli")])
    if path == "api/device/approve":
        return route.fulfill(json=dict(name="Laptop", publish=False))
    if path == "api/client":
        return route.fulfill(json={"version": "0.2.5", "available": True, "npm": {"descriptor": {"sha256": "d"*64, "version": "0.2.5"}}})
    if path == "api/t/one/plugins/demo/latest":
        return route.fulfill(json={"version": "1.2.3"})
    if path in ("api/catalog","api/t/one/plugins","api/t/two/plugins") or "/releases/demo/" in path:
        kind = parse_qs(urlsplit(route.request.url).query).get("kind", [""])[0]
        if "/releases/demo/" in path:
            kind = "skill" if path.endswith("/1.2.3") else "mcp"
            manifest = dict(type=kind, name="demo", title="示例", description="说明内容不应进入指令", version=path.split("/")[-1])
            return route.fulfill(json=dict(descriptor=json.dumps(dict(tenant="one",manifest=manifest,sha256="a"*64,
                                            source={"kind":"zip"})),commentsAllowed=True))
        if kind in ("skill", "mcp"):
            manifest = dict(type=kind, name="demo", title="示例", description="说明内容不应进入指令", version="1.2.3" if kind=="skill" else "1.2.4")
            return route.fulfill(json=[dict(tenant="one", manifest=manifest, sha256="a"*64,
                                            source={"kind": "zip"}, installs30d=0, comments=0)])
    if path.endswith("/comments"):
        return route.fulfill(json={"items": []})
    if path.endswith("/metrics"):
        return route.fulfill(json=dict(users=0, counts=[], popular=[], agents=[], trend=[], failures=[]))
    if path == "api/auth/providers":
        return route.fulfill(json=[{"method": "password", "id": "local"}])
    return route.fulfill(json=[])


def check_below(page, selector):
    control = page.locator(selector)
    control.click()
    choices = page.locator("#dropdown")
    expect(choices).to_be_visible()
    assert not control.evaluate("el => el.matches(':open')")
    anchor, panel = control.bounding_box(), choices.bounding_box()
    assert panel["x"] <= anchor["x"] + anchor["width"] / 2 <= panel["x"] + panel["width"]
    assert anchor["y"] + anchor["height"] <= panel["y"] < anchor["y"] + 2 * anchor["height"]
    assert panel["y"] + panel["height"] <= page.viewport_size["height"]
    assert panel["x"] + panel["width"] <= page.viewport_size["width"]
    return choices


def run_cases(cases):
    parser = argparse.ArgumentParser()
    parser.add_argument("case", nargs="?", choices=list(cases), help="omit to run all cases")
    selected = parser.parse_args().case
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, (check, options) in cases.items():
            if selected and name != selected:
                continue
            print(f"Running {name}", flush=True)
            page = browser.new_page(**options)
            try:
                check(page)
            finally:
                page.close()
        browser.close()
