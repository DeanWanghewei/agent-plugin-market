"""Playwright smoke test for resource editing, sharing and reuse with mocked API data."""
import json
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_smoke import fixture

prompt = dict(name="summarize", version="1.0.0", title="总结", description="简短摘要", type="prompt", sourceTenant="untrusted")
item = dict(manifest=prompt, source={"kind": "editor"}, tenant="one", owned=True, comments=0, sha256="abc")
body = "给{{读者}}写摘要。{{读者}}需要建议。<script>alert(1)</script>"


def market(route):
    url = urlsplit(route.request.url)
    if url.path.endswith(("/plugins","/catalog")):
        kind = parse_qs(url.query).get("kind", ["prompt"])[0]
        if kind in ("team", "workflow", "rule", "agent", "role"):
            meta = dict(prompt, name=kind, type=kind, references=[] if kind in ("rule", "role") else ["sdk@2.0.0"])
            return route.fulfill(json=[dict(item, manifest=meta)])
        return route.fulfill(json=[item] if kind == "prompt" else [])
    if url.path.endswith("/comments"):
        return route.fulfill(json={"items": []})
    if url.path.endswith("/latest"):
        return route.fulfill(json={"version": "1.0.0"})
    if url.path.endswith("/document"):
        assert "/untrusted/" not in url.path
        status = "revoked" if "/workflow/" in url.path else "published"
        return route.fulfill(json={"text": body, "suggestion": "1.3.4",
                                   "references": [{"ref": "sdk@2.0.0", "type": "role" if "/agent/" in url.path else "mcp", "status": status}]})
    if url.path.endswith("/releases/summarize/1.0.0"):
        data = dict(item, tenant=url.path.split("/")[3], releaseNotes="新版说明")
        return route.fulfill(json=dict(descriptor=json.dumps(data), owned=True, commentsAllowed=True,
                                       current_version="1.0.0", versions=["1.0.0", "0.10.0", "0.9.0"],
                                       versionNotes={"1.0.0":"新版说明", "0.10.0":"修复 <输入>", "0.9.0":"初版"}))
    if "/releases/" in url.path:
        kind = url.path.split("/")[-2]
        meta = dict(prompt, name=kind, type=kind, references=[] if kind in ("rule","role") else ["sdk@2.0.0"])
        return route.fulfill(json=dict(descriptor=json.dumps(dict(item,manifest=meta)),owned=True))
    if url.path.endswith("/team-demo/publication-context"):
        return route.fulfill(json=dict(intent="create"))
    if url.path.endswith("/collab/publication-context"):
        return route.fulfill(json=dict(intent="update", scope="team", direct=False, revision=1, tags=["只读"]))
    if url.path == "/api/share/preview":
        assert route.request.post_data_json == {"token":"same-page"}
        return route.fulfill(json=dict(prompt,tenant="one",expires_at=2000000000))
    if url.path.endswith("/publication-context"):
        return route.fulfill(json=dict(intent="update",scope="team",revision=1,base_version="1.0.0",tags=["大数据", "测试"]))
    if url.path.endswith("/releases"):
        return route.fulfill(json={"status": "published"})
    return fixture(route)


def check(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", market)
    page.goto("https://hub.test/")
    expect(page.locator("#filter button")).to_have_count(9)
    page.evaluate("location.hash='share=same-page'")
    expect(page.locator("#claim")).to_be_visible()
    assert "#" not in page.url
    page.click("#close")
    page.click('[data-kind="prompt"]')
    page.click("[data-detail]")
    expect(page.locator("#target")).to_have_count(0)
    page.fill("#parameters textarea", "工程师")
    expect(page.locator("#documentBody")).to_have_text(body.replace("{{读者}}", "工程师"))
    expect(page.get_by_role("button", name="协作者", exact=True)).to_be_in_viewport()
    expect(page.locator("#detailMain .release-notes p")).to_have_text("新版说明")
    expect(page.locator("#detailMain")).not_to_contain_text("初版")
    assert page.locator("#detailNav").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.get_by_role("button", name="历史版本").click()
    expect(page.locator("#changelog")).to_be_visible()
    expect(page.locator("#changelog .version-badge")).to_have_text(["v0.10.0", "v0.9.0"])
    expect(page.locator("#changelog p")).to_have_text(["修复 <输入>", "初版"])
    expect(page.locator("#resourceMenu")).to_be_hidden()
    expect(page.locator(".detail-actions")).to_be_hidden()
    page.click("#toggleComments")
    expect(page.locator("#changelog")).to_be_hidden()
    page.click('[aria-controls="detailMain"]')
    expect(page.locator("#parameters textarea")).to_have_value("工程师")
    page.click("#resourceMenu summary")
    with page.expect_download() as download:
        page.click("#saveDocument")
    assert download.value.path().read_text() == body.replace("{{读者}}", "工程师")
    page.click("#resourceMenu summary")
    page.click("#newVersion")
    expect(page.locator('[name="document"]')).to_have_value(body)
    expect(page.locator('[name="version"]')).to_have_value("1.3.4")
    expect(page.locator('#upload [name="tags"]')).to_have_value("大数据，测试")
    page.fill('[name="document"]', "我的旧稿")
    page.click("#close")
    # Opening the latest version should make old work available for manual merging only.
    newer = dict(item, manifest=dict(prompt, version="1.0.1"))
    page.route("**/summarize/1.0.1", lambda route: route.fulfill(json=dict(
        descriptor=json.dumps(newer), owned=True, current_version="1.0.1")))
    page.route("**/summarize/publication-context", lambda route: route.fulfill(json=dict(
        intent="update", scope="team", revision=2, base_version="1.0.1")), times=1)
    page.goto("https://hub.test/?resource=one%2Fsummarize%401.0.1")
    page.click("#resourceMenu summary")
    page.click("#newVersion")
    expect(page.locator("#restoreDraft")).to_have_text("查看旧稿", timeout=1000)
    page.click("#restoreDraft")
    expect(page.locator("#olderDraft textarea")).to_have_value("我的旧稿")
    expect(page.locator("#olderDraft textarea")).not_to_be_editable()
    expect(page.locator("#olderDraft")).to_contain_text("1.0.0")
    expect(page.locator('[name="document"]')).to_have_value(body)
    page.click("#close")
    page.click('[data-kind="team"]')
    page.click("#publish")
    page.check('#importForm [value="remote"]')
    page.fill('[name="repository"]', "github.com/owner/repo")
    page.fill('[name="ref"]', "bad..ref")
    page.click("#readSource")
    assert "https://github.com" in page.locator('[name="repository"]').evaluate("e => e.validationMessage")
    assert ".." in page.locator('[name="ref"]').evaluate("e => e.validationMessage")
    repo = page.locator('[name="repository"]')
    assert "2 至 8 段" in repo.evaluate("e => e.validationMessage")
    for path in ("org/.repo", "org/répo", "org/" * 8 + "repo", "org/repo?q=main"):
        repo.fill("https://gitlab.com/" + path)
        assert not repo.evaluate("e => e.validity.valid")
    repo.fill("https://gitlab.com/" + "org/" * 7 + "my_repo.git/")
    assert repo.evaluate("e => e.validity.valid")
    page.fill('[name="repository"]', "https://github.com/owner/repo.git")
    page.fill('[name="ref"]', "feature/team-v1.0")
    assert page.locator("#importForm").evaluate("f => f.checkValidity()")
    page.check('#importForm [value="editor"]')
    page.click("#readSource")
    expect(page.locator('[name="kind"]')).to_have_value("team")
    slug, version = page.locator('[name="slug"]'), page.locator('[name="version"]')
    slug.fill("Team--Demo")
    version.fill("1.00.3")
    page.click("#submitVersion")
    expect(slug).to_be_focused()
    assert "code-review" in slug.evaluate("e => e.validationMessage")
    assert "前导零" in version.evaluate("e => e.validationMessage")
    for value in ("v1.0.0", "1.2", "1.0.0-alpha", "1.0." + "1" * 45):
        version.fill(value)
        assert not version.evaluate("e => e.validity.valid")
    page.click("#submitVersion")
    page.fill('[name="document"]', "早期草稿")
    page.click("#back")
    page.check('#importForm [value="remote"]')
    versions = ["02.0.0", ["3.4.5"], "9007199254740993.0.0", "0.1.1"]
    choices = [dict(folder=str(i), manifest=dict(prompt, name="git-demo", version=value),
                    suggestion="9007199254740992.0.0" if i == 2 else "1.0.2", files=[])
               for i, value in enumerate(versions)]
    page.route("**/preview", lambda route: route.fulfill(json=dict(
        token="preview", origin={}, choices=choices)), times=1)
    page.click("#readSource")
    expect(slug).to_have_value("git-demo")
    assert version.evaluate("e => e.validity.valid")
    expect(page.locator("#upload [aria-invalid=true]")).to_have_count(0)
    for i, expected in enumerate(("1.0.2", "1.0.2", "9007199254740993.0.0", "1.0.2")):
        page.select_option('[name="folder"]', str(i))
        expect(version).to_have_value(expected)
        expect(page.locator("#versionHint")).to_contain_text("清单" if i == 2 else "建议")
    page.select_option('[name="folder"]', "0")
    page.uncheck("#includeSource")
    page.select_option('[name="folder"]', "1")
    expect(page.locator("#includeSource")).to_be_checked()
    page.select_option('[name="folder"]', "0")
    expect(page.locator("#includeSource")).not_to_be_checked()
    page.click("#back")
    page.check('#importForm [value="editor"]')
    page.click("#readSource")
    expect(page.locator('[name="document"]')).to_have_value("")
    expect(page.locator("#restoreDraft")).to_be_visible()
    version.fill("1.0.0")
    lookups = []
    page.route("**/team-demo/publication-context", lambda route: lookups.append(route), times=1)
    page.fill('[name="slug"]', "team-demo")
    page.fill('[name="title"]', "编辑组")
    page.fill('#upload [name="description"]', "团队写作")
    page.click("#insertTemplate")
    page.select_option("#pickRef", "summarize@1.0.0")
    expect(page.locator("#selectedRefs")).to_contain_text("summarize@1.0.0")
    assert page.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.fill('[name="release_notes"]', "改进示例")
    page.click("#submitVersion")
    assert len(lookups) == 1
    assert page.locator("#upload").evaluate("form => form.inert")
    lookups.pop().fulfill(status=409, json={"detail":"请重新确认"})
    expect(page.locator("#dialogError")).to_have_text("请重新确认")
    expect(page.locator('[name="document"]')).to_be_editable()
    page.fill('[name="document"]', "核对后的正文")
    with page.expect_request("**/releases") as request:
        page.click("#submitVersion")
    payload = request.value.post_data_buffer.decode()
    assert 'name="scope"\r\n\r\nteam' in payload and 'name="intent"\r\n\r\ncreate' in payload
    assert '"references":["summarize@1.0.0"]' in payload and "核对后的正文" in payload
    expect(page.locator("#notice")).to_contain_text("已发布")
    page.click("#publish")
    page.click("#readSource")
    slug = page.locator('#upload [name="slug"]')
    tags = page.locator('#upload [name="tags"]')
    slug.fill("team-demo")
    page.fill('[name="title"]', "更新")
    tags.fill("草稿标签")
    slug.fill("existing")
    slug.press("Tab")
    expect(tags).to_have_value("大数据，测试")
    slug.fill("collab")
    slug.press("Tab")
    expect(page.locator("#submitHint")).to_contain_text("从此版本更新")
    expect(page.locator("#submitVersion")).to_be_hidden()
    expect(tags).to_be_hidden()
    # A slower response for a previously selected resource must not change this draft.
    pending = []
    for name in ("delayed", "denied"):
        endpoint = f"**/{name}/publication-context"
        page.route(endpoint, lambda route: pending.append(route), times=1)
        slug.fill(name)
        with page.expect_request(endpoint):
            slug.press("Tab")
        expect(tags).not_to_be_editable()
    slug.fill("existing")
    slug.press("Tab")
    expect(tags).to_have_value("大数据，测试")
    pending.pop().fulfill(status=403, json={"detail": "没有权限"})
    pending.pop().fulfill(json=dict(intent="update", scope="team", revision=99, tags=["过期"]))
    page.wait_for_load_state("networkidle")
    expect(tags).to_have_value("大数据，测试")
    expect(page.locator("#dialogError")).to_be_empty()
    tags.fill("")
    page.fill('#upload [name="description"]', "团队写作")
    page.click("#insertTemplate")
    page.fill('[name="release_notes"]', "改进示例")
    with page.expect_request("**/releases") as request:
        page.click("#submitVersion")
        page.click("#acceptDecision")
    payload = request.value.post_data_buffer.decode()
    for key, value in [("intent","update"),("revision","1"),("base_version","1.0.0")]:
        assert f'name="{key}"\r\n\r\n{value}' in payload
    assert 'name="clear_tags"\r\n\r\ntrue' in payload and 'name="tags"' not in payload
    page.click('[data-route="market"]')
    page.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text } }")
    for kind in ("team", "workflow", "rule", "agent", "role"):
        page.click(f'[data-kind="{kind}"]')
        expect(page.locator("article .tag")).to_have_class("tag " + kind)
        page.click("[data-detail]")
        expect(page.locator("#sheet")).to_be_visible()
        box = page.locator("#sheet").bounding_box()
        assert abs(box["x"] * 2 + box["width"] - page.viewport_size["width"]) < 2
        if kind == "role":
            page.click("#copyDocument")
            assert page.evaluate("window.copied") == body
            page.click("#close")
            continue
        expect(page.locator("#copyIntegration")).to_be_in_viewport()
        assert page.locator("#drawer").evaluate("e => e.scrollWidth <= e.clientWidth")
        if kind == "workflow":
            expect(page.locator("#refStates")).to_contain_text("已撤销")
            expect(page.locator("#copyIntegration")).to_be_disabled()
        else:
            page.click("#copyIntegration")
            copied = page.evaluate("window.copied")
            assert kind.upper() + ".md" in copied
            if kind == "agent":
                assert "agpm install --help" in copied and "agpm help --json" in copied
                assert "agpm export one/sdk@2.0.0" in copied and "agpm whoami" in copied
            if kind == "team":
                assert "--agent AGENT --yes" in copied
                assert "agpm install one/sdk@2.0.0" in copied and "明确回复同意" in copied
                assert "默认安装到你当前所在的 Agent" in copied and "--agent dsh" in copied
                assert "command 和 args" in copied and "实际加载" in copied
        page.click("#close")
    page.evaluate("sessionStorage.setItem('agpmTenant','one')")
    page.goto("https://hub.test/?resource=two%2Fsummarize%401.0.0")
    expect(page.locator("#documentBody")).to_have_text(body)
    expect(page.locator("#newVersion")).to_be_hidden()
    expect(page.locator("#collaborators, #accessPanel")).to_have_count(0)
    page.click("#resourceMenu summary")
    expect(page.locator("#newVersion")).to_have_count(0)  # demoted owner in team two
    expect(page.locator("#saveDocument")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#saveDocument")).to_be_hidden()
    expect(page.locator("#sheet")).to_be_visible()
    # Opening an address must not change the next publication's team.
    assert page.evaluate("sessionStorage.getItem('agpmTenant')") == "one"
    width = page.viewport_size["width"]
    assert page.locator("#sheet").bounding_box()["width"] >= min(900, width)
    page.locator("#detailScroll").evaluate("e => e.scrollTop = e.scrollHeight")
    expect(page.locator("#close")).to_be_in_viewport()
    page.keyboard.press("Escape")
    expect(page.locator("#sheet")).to_be_hidden()
    assert not errors, errors



def check_tag_filter(page):
    delayed = []
    tags = ["大数据", "测试", "<b>tag</b>", *[f"标签{i}" for i in range(6)], "x" * 32]
    row = dict(item, tags=tags)

    def respond(route):
        url = urlsplit(route.request.url)
        if url.path == "/api/catalog":
            if parse_qs(url.query).get("tag") == ["大数据"]:
                return delayed.append(route)
            return route.fulfill(json=[row])
        return fixture(route)

    page.route("**/*", respond)
    page.goto("https://hub.test/")
    expect(page.locator("#tagFilter [data-tag]")).to_have_count(8)
    expect(page.locator("#tagFilter b, #cards b")).to_have_count(0)
    with page.expect_request("**/catalog?*tag=*"):
        page.click('[data-tag="大数据"]')
    page.click("#moreTags")
    expect(page.locator("#tagFilter [aria-pressed=true]")).to_have_text("大数据", timeout=1000)
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    with page.expect_request("**/catalog?*tag=*") as next_request:
        page.click('[data-tag="测试"]')
    assert parse_qs(urlsplit(next_request.value.url).query)["tag"] == ["大数据", "测试"]
    delayed.pop().fulfill(json=[])
    expect(page.locator("#cards article")).to_have_count(1)
    page.click("#clearTags")
    expect(page.locator("#tagFilter [aria-pressed=true]")).to_have_count(0)
    page.close()


def check_market_failures(page):
    pending = []
    long_version = "2026.12." + "1" * 36
    other = dict(item, tenant="two", manifest=dict(prompt, version=long_version))

    def respond(route):
        path = urlsplit(route.request.url).path
        if path == "/api/catalog":
            return route.fulfill(json=[dict(item, owned=False)])
        if path == "/api/me/resources":
            return route.fulfill(json=[other])
        if path == "/api/me":
            return route.fulfill(json=dict(username="owner", tenants=[
                dict(id=t, label=t, role="publisher") for t in ("one", "two")]))
        if path.endswith("/two/reviews"):
            return pending.append(route)
        if path.endswith("/two/plugins/summarize/latest"):
            return route.fulfill(json=dict(version=long_version))
        if path.endswith("/releases/summarize/" + long_version):
            return route.fulfill(json=dict(descriptor=json.dumps(other), owned=True))
        if path.endswith("/publication-context"):
            return route.fulfill(json=dict(intent="update", base_version=long_version, revision=1))
        if path.endswith("/document"):
            return route.fulfill(json=dict(text=body, suggestion="2.0.0"))
        return fixture(route)

    page.route("**/*", respond)
    page.goto("https://hub.test/")
    expect(page.locator("#resultCount")).to_have_text("1 个资源")
    page.route("**/me/resources?*", lambda route: route.fulfill(status=503, json=dict(detail="暂时不可用")), times=1)
    with page.expect_response("**/me/resources?*"):
        page.click('[data-scope="me/resources"]')
    expect(page.locator("#cards article")).to_have_count(0, timeout=1000)
    expect(page.locator("#resultCount")).not_to_have_text("1 个资源")
    page.click("#retryCatalog")
    expect(page.locator(".resource-side")).to_contain_text(long_version)
    assert page.locator("article").evaluate("""row =>
        row.querySelector(".version-badge").getBoundingClientRect().bottom <=
        row.querySelector("p").getBoundingClientRect().top""")
    page.click("[data-detail]")
    page.click("#resourceMenu summary")
    with page.expect_request("**/two/reviews"):
        page.click("#newVersion")
    page.click("#close")
    page.click("#account summary")
    with page.expect_response("**/one/reviews"):
        page.select_option("#tenant", "one")
    with page.expect_response("**/two/reviews"):
        pending.pop().fulfill(json=[])
    # Wait until the browser has consumed the delayed response.
    page.wait_for_load_state("networkidle")
    expect(page.locator("#sheet")).to_be_hidden(timeout=1000)
    expect(page.locator("#upload")).to_have_count(0)


def check_maintainers(page):
    names = []
    revisions = []
    members = dict(username="owner", role="publisher")
    meta = dict(name="demo", type="skill", title="共建", description="示例", version="1.0.0")
    descriptor = dict(manifest=meta, tenant="one", files=["SKILL.md"], source={"kind": "zip"}, sha256="a"*64)

    def respond(route):
        path = urlsplit(route.request.url).path
        if path.endswith("/latest"):
            return route.fulfill(json=dict(version="1.0.0"))
        if path == "/api/me/resources":
            return route.fulfill(json=[dict(manifest=meta, tenant="two", scope="restricted", owned=True),
                                       dict(manifest=prompt, tenant="one", scope="team", owned=True),
                                       dict(manifest=meta, tenant="one", scope="platform", maintainer=True)])
        if path.endswith("/demo/access"):
            return route.fulfill(json=dict(scope="team", revision=1, hidden=False, sharing=True, maintainers=[],
                sharingState=dict(links=[], grants=[]),
                versions=[dict(version=v, status=status, references=[])
                          for v, status in [("1.0.0","published"), ("0.9.0","withdrawn")]]))
        if path == "/api/me":
            return route.fulfill(json=dict(username=members["username"],
                                           tenants=[dict(id="one", label="团队", role=members["role"]), dict(id="two", label="来源", role="publisher")]))
        if path.endswith("/maintainers"):
            if route.request.method == "PUT":
                change = route.request.post_data_json
                revisions.append(change["revision"])
                if change["action"] == "add":
                    names.append(change["username"])
                else:
                    names.remove(change["username"])
            return route.fulfill(json=dict(names=names,disabled=[],revision=len(revisions)+1))
        if path.endswith("/reviews"):
            return route.fulfill(json=[dict(owner="owner", maintainer=members["username"] in names,
                                            submitter="owner", descriptor=dict(descriptor, manifest=dict(meta,version=v)),
                                            status="published", scope="team", revision=len(revisions)+1,
                                            current_version="1.0.0") for v in ("1.0.0","0.9.0")])
        if path.endswith("/two/releases/demo/1.0.0"):
            return route.fulfill(json=dict(descriptor=json.dumps(dict(descriptor, tenant="two")), owned=True))
        if path.endswith("/one/releases/summarize/1.0.0"):
            return route.fulfill(json=dict(descriptor=json.dumps(item), owned=members["username"]=="owner",
                                           maintainer=members["username"]=="dev"))
        if path.endswith("/document"):
            return route.fulfill(json=dict(text=body, suggestion="1.1.1"))
        if path.endswith("/releases/demo/1.0.0"):
            return route.fulfill(json=dict(descriptor=json.dumps(descriptor), owned=False, maintainer=True))
        if path.endswith("/publication-context"):
            return route.fulfill(json=dict(intent="update",scope="team",revision=1,base_version="1.1.0"))
        if path.endswith("/preview"):
            return route.fulfill(json=dict(origin={"kind": "zip"}, token="sample",
                                           choices=[dict(descriptor, folder="", suggestion="1.0.1",
                                                         scope="team",revision=1,current_version="1.0.0", tags=["SQL", "测试"],
                                                         owned=members["username"] == "owner"),
                                                dict(descriptor, folder="other", manifest=dict(meta, name="other"))]))
        if path.endswith("/releases"):
            return route.fulfill(status=409, json={"detail": "原版本已变化"})
        return fixture(route)

    page.route("**/*", respond)
    page.goto("https://hub.test/")
    expect(page.locator("#cards .blank")).to_be_visible()
    expect(page.locator("#view button")).to_have_text(["全部资源", "我管理的"])
    page.click('[data-scope="me/resources"]')
    expect(page.locator("#cards .scope-badge")).to_have_text(["受限", "归属团队", "平台公开"])
    page.click('[data-detail="0"]')
    expect(page.get_by_role("button", name="协作者", exact=True)).to_be_in_viewport()
    page.click("#collaborators")
    expect(page.locator("#shareVersion")).to_have_count(0)
    page.fill("#maintainers input", "peer")
    with page.expect_request(lambda req: req.method == "PUT" and req.url.endswith("/two/plugins/demo/maintainers")):
        page.click("#maintainers form button")
    expect(page.locator("#maintainers .line")).to_contain_text("peer")
    page.click("[data-remove-maintainer]")
    page.keyboard.press("Escape")
    expect(page.locator("#sheet")).to_be_visible()
    expect(page.locator("#maintainers .line")).to_contain_text("peer")
    page.click("[data-remove-maintainer]")
    page.click("#acceptDecision")
    expect(page.locator("#maintainers .line")).to_have_count(0)
    page.click('[aria-controls="detailMain"]')
    expect(page.locator("#scope")).to_be_visible()
    page.click("#accessPanel")
    page.evaluate("navigator.clipboard.writeText = async text => { window.copied = text }")
    page.click("#ordinary")
    assert page.evaluate("window.copied") == "https://hub.test/?resource=two%2Fdemo"
    page.click("#close")
    page.click('[data-detail="1"]')
    page.click("#collaborators")
    page.fill("#maintainers input", "doc-collaborator")
    with page.expect_request(lambda req: req.method == "PUT" and req.url.endswith("/one/plugins/summarize/maintainers")):
        page.click("#maintainers form button")
    expect(page.locator("#maintainers .line")).to_contain_text("doc-collaborator")
    page.click("[data-remove-maintainer]")
    page.click("#acceptDecision")
    expect(page.locator("#maintainers .line")).to_have_count(0)
    page.click("#close")
    page.click('[data-route="releases"]')
    expect(page.locator(".release-list .version-badge")).to_have_text(["v1.0.0", "v0.9.0"])
    expect(page.locator("[data-access]")).to_have_count(1)
    expect(page.locator("[data-collaborators]")).to_have_text(["协作者"])
    expect(page.locator("tr [data-access], tr [data-collaborators]")).to_have_count(0)
    expect(page.locator(".release-list .scope-badge")).to_have_text("归属团队")
    page.click("[data-access]")
    expect(page.locator("#generate")).to_be_visible()
    expect(page.locator("#includeSource")).to_be_checked()
    expect(page.locator("#shareVersion")).to_have_count(0)
    expect(page.locator(".share-coverage")).to_contain_text("全部在架版本和后续发布的版本")
    pending = []
    page.route("**/links", lambda route: pending.append(route))
    with page.expect_request("**/links"):
        page.click("#generate")
    expect(page.locator("#generate")).to_be_disabled(timeout=900)
    expect(page.locator("#includeSource")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(page.locator("#sheet")).to_be_visible()
    assert pending[0].request.url.endswith("/plugins/demo/links")
    pending.pop().fulfill(json=dict(token="example", expires_at=1900000000))
    expect(page.locator("#secret")).to_have_value("https://hub.test/#share=example")
    page.click("#done")
    expect(page.locator("#findTargets")).to_be_visible()
    page.uncheck("#includeSource")
    expect(page.locator("#generate")).to_be_disabled()
    page.check("#includeSource")
    expect(page.locator("#generate")).to_be_visible()
    page.route("**/demo/share-targets?*", lambda route:route.fulfill(json=[
        dict(id="beta",label="Beta",uncovered=1,uncovered_refs=["role@1.0.0"],invitable_names=["role"]),
        dict(id="more",label="More",uncovered=1,uncovered_refs=["role@1.0.0"],invitable_names=["role"])]))
    page.click("#findTargets")
    page.check('#candidates [value="beta"]')
    page.check("[data-ref]")
    page.click("#findAccount")
    page.fill("#inviteAccount","peer")
    page.click("#addAccount")
    expect(page.locator("[data-ref]")).to_be_checked(timeout=800)
    page.check('#candidates [value="more"]')
    expect(page.locator("[data-ref]")).not_to_be_checked()
    expect(page.locator("#refAccess")).to_contain_text("重新勾选")
    page.check("[data-ref]")
    page.route("**/demo/audience", lambda route:route.fulfill(status=422,json={"detail":"账号已停用"}))
    page.click("#applyScope")
    with page.expect_request("**/demo/audience") as changed:
        page.click("#acceptDecision")
    assert changed.value.post_data_json["reference_names"] == ["role"]
    expect(page.locator("#dialogError")).to_have_text("账号已停用")
    expect(page.locator("[data-ref]")).to_be_checked()
    page.route("**/demo/audience", lambda route: route.fulfill(status=409, json={"detail":"权限已变化"}))
    page.click("#applyScope")
    page.click("#acceptDecision")
    expect(page.locator("#dialogError")).to_have_text("权限已变化")
    expect(page.locator("[data-ref]")).to_be_checked(timeout=1000)
    expect(page.locator("#accessPreview")).to_contain_text("peer")
    page.click("#reloadAccess")
    expect(page.locator("#accessPreview")).not_to_contain_text("peer")
    page.click("#close")
    page.click("[data-collaborators]")
    for name in ["peer", "dev"]:
        page.fill("#maintainers input", name)
        page.click("#maintainers form button")
        expect(page.locator("#maintainers .line").last).to_contain_text(name)
    page.locator("[data-remove-maintainer]").first.click()
    page.click("#acceptDecision")
    expect(page.locator("#maintainers .line")).to_have_count(1)
    assert names == ["dev"]
    assert revisions[-3:] == list(range(len(revisions)-2, len(revisions)+1))
    page.click("#close")
    page.click("#publish")
    page.check('input[value="zip"]')
    page.set_input_files("#zip input", {"name": "test.zip", "mimeType": "application/zip", "buffer": b"test"})
    page.click("#readSource")
    page.fill('[name="release_notes"]', "内部说明")
    expect(page.locator('#upload [name="tags"]')).to_have_value("SQL，测试")
    page.fill('#upload [name="tags"]', "修改")
    page.select_option('[name="folder"]', "other")
    expect(page.locator('#upload [name="tags"]')).to_have_value("")
    expect(page.locator('[name="release_notes"]')).to_have_value("", timeout=1000)
    page.select_option('[name="folder"]', "")
    expect(page.locator('#upload [name="tags"]')).to_have_value("修改")
    expect(page.locator('[name="release_notes"]')).to_have_value("内部说明")
    page.fill('#upload [name="tags"]', "")
    page.fill('[name="release_notes"]', "改进示例")
    with page.expect_request("**/releases") as request:
        page.click("#submitVersion")
    payload = request.value.post_data_buffer.decode()
    assert 'name="base_version"\r\n\r\n1.0.0' in payload and "publish_now" in payload
    assert 'name="clear_tags"\r\n\r\ntrue' in payload and 'name="tags"' not in payload
    expect(page.locator("#dialogError")).to_contain_text("原版本已变化")
    expect(page.locator('#upload [name="tags"]')).to_have_value("")
    members.update(username="dev", role="member")
    # A newer release between opening the document and editing must not
    # silently substitute a different base for the collaborator's draft.
    page.goto("https://hub.test/?resource=one%2Fsummarize%401.0.0")
    page.click("#resourceMenu summary")
    page.click("#newVersion")
    expect(page.locator("#submitVersion")).to_have_text("提交给所有者")
    page.fill('[name="release_notes"]', "改进示例")
    with page.expect_request("**/releases") as request:
        page.click("#submitVersion")
    payload = request.value.post_data_buffer.decode()
    assert 'name="base_version"\r\n\r\n1.0.0' in payload and "publish_now" not in payload
    expect(page.locator("#dialogError")).to_contain_text("原版本已变化")
    expect(page.locator('[name="document"]')).to_have_value(body)
    page.goto("https://hub.test/?resource=one%2Fdemo%401.0.0")
    expect(page.locator("#collaborators, #accessPanel")).to_have_count(0)
    expect(page.locator("#drawer")).to_contain_text("agpm login --market https://hub.test --publish")
    expect(page.locator("#drawer")).to_contain_text("--base-version 1.0.0")
    page.click("#resourceMenu summary")
    page.click("#newVersion")
    page.set_input_files("#zip input", {"name": "test.zip", "mimeType": "application/zip", "buffer": b"test"})
    page.click("#readSource")
    expect(page.locator("#submitVersion")).to_have_text("提交给所有者")
    page.fill('[name="release_notes"]', "改进示例")
    with page.expect_request("**/releases") as request:
        page.click("#submitVersion")
    payload = request.value.post_data_buffer.decode()
    assert 'name="base_version"\r\n\r\n1.0.0' in payload and "publish_now" not in payload
    expect(page.locator("#dialogError")).to_contain_text("原版本已变化")
    expect(page.locator('[name="version"]')).to_have_value("1.0.1")
    page.click("#close")
    page.click('[data-route="releases"]')
    expect(page.locator("[data-update]")).to_be_visible()
    page.click("[data-review]")
    expect(page.locator("#maintainers, #transfer, #review")).to_have_count(0)
    members.update(username="admin", role="admin")
    page.goto("https://hub.test/")
    expect(page.locator("#cards .blank")).to_be_visible()
    page.click('[data-route="releases"]')
    page.click("[data-review]")
    expect(page.locator("#transfer [name=note]")).to_be_visible()
    expect(page.locator("#maintainers, #review [value=publish]")).to_have_count(0)
    expect(page.locator("#review [value=withdraw]")).to_be_visible()
    with page.expect_request("**/plugins/demo/visibility") as visibility:
        page.click("#review [value=hide]")
        page.fill("#decision textarea", "暂停分发")
        page.click("#acceptDecision")
    assert visibility.value.method == "PUT"
    assert visibility.value.post_data_json == dict(hidden=True, note="暂停分发", revision=len(revisions)+1)
    expect(page.locator("#sheet")).not_to_be_visible()



def check_review(page):
    sent = []
    pending = False
    meta = dict(name="demo", type="skill", title="示例", description="示例", version="1.0.0")
    descriptor = dict(manifest=meta, tenant="one", files=["SKILL.md"], source={"kind": "zip"}, sha256="b"*64)

    def respond(route):
        path = urlsplit(route.request.url).path
        version = "1.1.0" if pending else None
        if path.endswith("/reviews"):
            rows = [dict(owner="admin", current_version="1.0.0", revision=5, scope="team",
                         status="pending" if v == version else "published", submitter="dev",
                         descriptor=dict(descriptor, manifest=dict(meta, version=v)))
                    for v in [version, "1.0.0", "0.9.0", "0.10.0"] if v]
            return route.fulfill(json=rows)
        if path.endswith("/review"):
            sent.append(route.request.post_data_json)
            return route.fulfill(json={})
        if path.endswith("/releases/demo/1.0.0"):
            return route.fulfill(json=dict(descriptor=json.dumps(descriptor), owned=True, pending_version=version))
        if path.endswith("/publication-context"):
            return route.fulfill(json=dict(intent="update", scope="team", revision=5,
                                           base_version="1.0.0", pending_version=version))
        return fixture(route)

    page.route("**/*", respond)
    page.goto("https://hub.test/")
    page.click('[data-route="releases"]')
    page.click('[data-review="0"]')
    expect(page.locator("#review input")).to_have_count(0)
    page.click("#review [value=withdraw]")
    expect(page.locator("#decisionMessage")).to_contain_text("one/demo")
    expect(page.locator("#decisionMessage")).to_contain_text("v1.0.0")
    expect(page.locator("#decisionMessage")).to_contain_text("v0.10.0")
    expect(page.locator("#acceptDecision")).to_be_disabled()
    page.fill("#decision textarea", "暂停")
    page.press("#decision textarea", "Enter")
    expect(page.locator("#decision textarea")).to_have_value("暂停\n")
    page.click("#cancelDecision")
    assert not sent
    page.click("#review [value=revoke]")
    page.fill("#decision textarea", "发现风险")
    page.click("#acceptDecision")
    expect(page.locator("#sheet")).to_be_hidden()
    assert sent == [dict(decision="revoke", revision=5, sha256="b"*64, note="发现风险")]

    # Another author could have submitted a version since we opened the resource.
    page.goto("https://hub.test/?resource=one%2Fdemo%401.0.0")
    page.click("#resourceMenu summary")
    pending = True
    page.click("#newVersion")
    expect(page.locator("#review [value=publish]")).to_be_visible()
    expect(page.locator("[data-update]")).to_have_count(0)
    page.click("#close")
    page.goto("https://hub.test/?resource=one%2Fdemo%401.0.0")
    page.click("#resourceMenu summary")
    expect(page.locator("#newVersion")).to_have_count(0)
    expect(page.locator("#history")).to_contain_text("待确认")
    page.click("#history")
    page.click("#review [value=publish]")
    expect(page.locator("#decisionMessage")).to_contain_text("v1.1.0")
    page.fill("#decision textarea", "核对完成")
    page.press("#decision textarea", "Enter")
    expect(page.locator("#decision")).to_be_visible()
    assert len(sent) == 1
    pending = False
    page.click("#acceptDecision")
    expect(page.locator("[data-update]")).to_be_visible()
    assert sent[-1] == dict(decision="publish", revision=5, sha256="b"*64, note="核对完成")


def check_publish_teams(page):
    def respond(route):
        path = urlsplit(route.request.url).path
        if path == "/api/me":
            return route.fulfill(json=dict(username="owner", tenants=[
                dict(id="one", label="团队一", role="member"),
                dict(id="two", label="数据", role="publisher"),
                dict(id="three", label="研发", role="admin")]))
        if path.endswith("/share-targets"):
            assert path.startswith("/api/t/three/")
            return route.fulfill(json=[dict(id="two", label="数据")])
        if path.endswith("/publication-context"):
            return route.fulfill(json=dict(intent="create"))
        return market(route)

    page.route("**/*", respond)
    page.goto("https://hub.test/")
    page.click("#publish")
    expect(page.locator("#publishTenant option")).to_have_count(2)
    page.select_option("#publishTenant", "three")
    expect(page.locator("#publishTenant")).to_have_value("three")
    page.click("#readSource")
    for name, value in dict(slug="draft", title="周报", description="每周", document="临时正文").items():
        page.fill(f'#upload [name="{name}"]', value)
    expect(page.locator("#includeSource")).to_be_checked()
    page.uncheck("#includeSource")
    page.press('[name="document"]', "Escape")
    page.click("#publish")
    page.click("#readSource")
    expect(page.locator("#restoreDraft")).to_be_hidden()
    page.click("#back")
    page.select_option("#publishTenant", "three")
    page.click("#readSource")
    page.fill('[name="slug"]', "second")
    page.fill('[name="document"]', "第二篇")
    page.press('[name="document"]', "Escape")
    page.click("#publish")
    page.select_option("#publishTenant", "three")
    page.click("#readSource")
    expect(page.locator("#savedDrafts option")).to_have_count(2,timeout=1500)
    page.select_option("#savedDrafts", label="周报 · draft")
    page.click("#restoreDraft")
    expect(page.locator('[name="document"]')).to_have_value("临时正文")
    expect(page.locator("#includeSource")).not_to_be_checked()
    page.click("#submitVersion")
    expect(page.locator("#decision")).to_contain_text("所有者和协作者")
    page.click("#cancelDecision")
    page.click("#findTargets")
    page.check("#candidates input")
    page.click("#findAccount")
    page.fill("#inviteAccount", "peer")
    page.click("#addAccount")
    expect(page.locator("#accessPreview")).to_contain_text("peer")
    page.select_option("#audience", "platform")
    page.select_option("#audience", "custom")
    expect(page.locator("#candidates input")).to_be_checked()
    expect(page.locator("#includeSource")).not_to_be_checked()
    assert page.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.route("**/three/v2/releases", lambda route: route.fulfill(status=401,json={}),times=1)
    page.click("#submitVersion")
    page.click("#acceptDecision")
    expect(page.locator(".welcome")).to_be_visible()
    page.reload()
    page.click("#publish")
    page.select_option("#publishTenant", "three")
    page.click("#readSource")
    expect(page.locator("#savedDrafts option")).to_have_count(2, timeout=1200)
    page.select_option("#savedDrafts", label="周报 · draft")
    page.click("#restoreDraft")
    expect(page.locator('[name="document"]')).to_have_value("临时正文")
    expect(page.locator("#accessPreview")).not_to_contain_text("peer")
    page.click("#findTargets")
    page.check("#candidates input")
    page.click("#findAccount")
    page.fill("#inviteAccount", "peer")
    page.click("#addAccount")
    with page.expect_request("**/three/v2/releases") as req:
        page.click("#submitVersion")
        page.click("#acceptDecision")
    payload = req.value.post_data_buffer.decode()
    for name, val in [("target_ids","two"),("user_ids","peer"),("scope","restricted")]:
        assert f'name="{name}"\r\n\r\n{val}' in payload
    expect(page.locator("#notice")).to_contain_text("已发布")
    assert page.evaluate("Object.keys(sessionStorage).filter(k=>k.startsWith('agpm-editor:')).length") == 1
    page.route("**/api/me", lambda route: route.fulfill(json=dict(username="other",tenants=[])))
    page.reload()
    expect(page.locator("#filter")).to_be_visible()
    assert not page.evaluate("Object.keys(sessionStorage).some(k=>k.startsWith('agpm-editor:'))")


def check_updates(page):
    release = dict(version="0.2.8", build=2, commit="b"*40, sha256="c"*64, notes="fix <script>test</script>")
    state = dict(enabled=True, version="0.2.8", commit="a"*40, available=True, latest=release,
                 history=[], repo="example/repo")
    actions = []
    replies = []

    def respond(route):
        if urlsplit(route.request.url).path == "/api/admin/updates":
            if route.request.method == "POST":
                actions.append(route.request.post_data_json)
                if actions[-1]["action"] == "install":
                    replies.extend([dict(state, busy=True), None,
                                    dict(state, commit=release["commit"], available=False)])
                return route.fulfill(json={"queued": True})
            if replies:
                data = replies.pop(0)
                if data is None:
                    return route.fulfill(status=503)
                return route.fulfill(json=data)
            return route.fulfill(json=state)
        return fixture(route)

    page.route("**/*", respond)
    page.goto("https://hub.test/")
    page.click('[data-route="settings"]')
    page.click('[data-view="updates"]')
    expect(page.locator("#page")).to_contain_text("fix <script>test</script>")
    page.click("#checkUpdate")
    page.click("#installUpdate")
    page.click("#cancelDecision")
    assert actions == [{"action": "check"}]
    with page.expect_response(lambda r: r.url.endswith("/admin/updates") and r.request.method == "POST"):
        page.click("#installUpdate")
        page.click("#acceptDecision")
    assert actions[-1] == {"action": "install", "target": "2:" + release["commit"] + ":" + release["sha256"]}
    expect(page.locator("#installUpdate")).to_be_disabled()
    expect(page.locator("#page")).to_contain_text("正在重新连接", timeout=8000)
    expect(page.locator("#page")).to_contain_text("暂无更高版本", timeout=8000)
    state.update(previous=dict(release, slot="cached"))
    page.reload()
    page.click('[data-route="settings"]')
    page.click('[data-view="updates"]')
    expect(page.locator("#rollbackUpdate")).to_be_visible()
    expect(page.locator("#installUpdate")).to_have_count(0)
    state.update(enabled=False)
    page.reload()
    page.click('[data-route="settings"]')
    page.click('[data-view="updates"]')
    expect(page.locator("#page")).to_contain_text("尚未启用")
    expect(page.locator("#installUpdate")).to_have_count(0)


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in (320, 1280):
            page = browser.new_page(viewport={"width": width, "height": 800})
            page.set_default_timeout(4000)
            check(page)
            page.close()
        check_tag_filter(browser.new_page(viewport={"width":320, "height":800}))
        check_market_failures(browser.new_page(viewport={"width":320, "height":800}))
        check_maintainers(browser.new_page())
        check_publish_teams(browser.new_page(viewport={"width":320, "height":800}))
        check_review(browser.new_page())
        check_updates(browser.new_page())
        browser.close()
