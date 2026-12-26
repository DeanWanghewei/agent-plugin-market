"""Run with python tests/browser_smoke.py after installing Playwright and Chromium."""
import json
import shlex
from urllib.parse import urlsplit

from playwright.sync_api import expect

from browser_common import WEB, check_below, fixture, run_cases


def check_dropdowns(page):
    page.route("**/*", fixture)
    page.goto("https://hub.test/")
    page.tap("#account summary")
    page.tap("#tenant")
    expect(page.locator("#dropdown")).to_be_visible()
    page.tap("#dropdown [aria-selected=true]")
    expect(page.locator("#dropdown")).to_be_hidden()
    page.click("#account summary")
    page.click('[data-route="metrics"]')
    days = page.locator("#days")
    days.evaluate("""el => {
        for (let i = 31; i <= 80; i++) el.add(new Option(String(i)));
        el.lastChild.disabled = true;
        el.style.marginTop = '160px';
    }""")
    panel = check_below(page, "#days")
    assert panel.evaluate("el => el.scrollHeight > el.clientHeight")
    # Once settled, an idle picker must not force layout on every frame.
    assert days.evaluate("""async el => {
        const frame = () => new Promise(requestAnimationFrame);
        await frame();
        await frame();
        let reads = 0;
        const rect = el.getBoundingClientRect.bind(el);
        el.getBoundingClientRect = () => { reads++; return rect(); };
        for (let i = 0; i < 6; i++) await frame();
        delete el.getBoundingClientRect;
        return reads < 3;
    }""")
    days.evaluate("el => el.style.marginTop = '120px'")
    page.wait_for_function("""() => {
        const box = document.querySelector('#days').getBoundingClientRect();
        const top = document.querySelector('#dropdown').getBoundingClientRect().top;
        return box.bottom <= top && top < box.bottom + box.height;
    }""")
    page.keyboard.press("End")
    expect(panel.locator(".active")).to_have_text("79")
    expect(panel.locator(".active")).to_be_in_viewport()
    page.keyboard.press("7")
    page.keyboard.press("Escape")
    expect(days).to_have_value("30")
    check_below(page, "#days")
    days.evaluate("el => el.add(new Option('81'))")
    expect(panel.get_by_text("81", exact=True)).to_be_visible()
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    expect(days).to_have_value("81")


def check_native_dropdowns(page):
    # A cached shell or failed optional script must still allow manual installation.
    page.route("**/*", fixture)
    page.route("**/dropdown.js", lambda route: route.abort())
    page.goto("https://hub.test/")
    page.click('[data-kind="skill"]')
    page.click("[data-detail]")
    expect(page.locator("#target")).to_have_attribute("list", "agentExamples")


def check_install(page):
    page.click("#account summary")
    expect(page.locator("[data-library]")).to_have_count(0)
    check_below(page, "#tenant")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    expect(page.locator("#tenant")).to_have_value("one")
    check_below(page, "#tenant").get_by_text("团队二").click()
    expect(page.locator("#publish")).to_be_visible()
    expect(page.locator("#view [aria-pressed=true]")).to_have_text("全部资源")
    page.click("#account summary")
    page.select_option("#tenant", "one")
    page.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text } }")
    page.click('[data-kind="skill"]')
    page.click("[data-detail]")
    expect(page.locator("#scope")).to_be_visible()
    expect(page.locator("#manual #target")).to_have_count(1)
    expect(page.locator("#target")).to_be_hidden()
    primary = page.locator("#copyInstallPrompt")
    before = primary.bounding_box()
    primary.click()
    expect(primary).to_have_text("已复制")
    assert primary.bounding_box() == before
    prompt = page.evaluate("window.copied")
    assert "curl -fsS" in prompt and "--save --ignore-scripts" in prompt and "--no-save" not in prompt
    assert 'export PATH="' in prompt and "目录内增删文件" in prompt
    assert "--scope user" in prompt and "--agent antigravity" in prompt and "--skills-dir" in prompt
    assert "默认安装到你当前所在的 Agent" in prompt and "无法识别当前 Agent" in prompt
    assert "说明内容不应进入指令" not in prompt
    assert "绝对路径" in prompt and "SKILL.md" in prompt and "agpm adapt" in prompt and "-local" not in prompt
    assert "agpm market add hub-test https://hub.test --tenant one" in prompt and "--tailnet" not in prompt
    assert "不要在非交互子进程" in prompt and "~/.ssh" in prompt
    assert "不要把本机绝对路径写进共享文件" in prompt
    expect(page.locator('#scope [value="universal"]')).to_have_count(1)
    page.check('#scope [value="universal"]')
    primary.click()
    shared = page.evaluate("window.copied")
    command = "one/demo@1.2.3 --tenant one --market https://hub.test --scope user --agent universal"
    assert "agpm install " + command + " --dry-run" in shared
    assert "agpm install " + command in shared.splitlines()
    assert "agpm verify " + command in shared and "agpm adapt " + command in shared
    assert "~/.agents/skills/demo" in shared and "--agent AGENT" not in shared
    expect(page.locator("#command")).to_have_text("agpm install " + command)
    page.check('#scope [value="project"]')
    expect(page.locator("#copyInstallPrompt")).to_have_text("复制 Agent 安装提示语")
    box = page.locator("#sheet").bounding_box()
    assert abs(box["x"] * 2 + box["width"] - page.viewport_size["width"]) < 2
    expect(page.locator("#close")).to_be_in_viewport()
    expect(page.locator("#copyInstallPrompt")).to_be_in_viewport()
    page.click("#installPreview summary")
    page.click("#copyInstallPrompt")
    base = "one/demo@1.2.3 --tenant one --market https://hub.test"
    args = base + " --scope project --agent AGENT"
    prompt = page.evaluate("window.copied")
    assert prompt == page.locator("#installPrompt").text_content()
    assert "agpm install --help" in prompt and "agpm help --json" in prompt
    assert f"agpm install {args} --dry-run" in prompt and f"agpm verify {args}" in prompt
    assert "--scope user" not in prompt and "项目根目录" in prompt
    assert page.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth")
    expect(page.locator("#copy")).to_be_hidden()
    page.click("#manual summary")
    expect(page.locator("#command")).to_have_text("agpm install " + base + " --scope project")
    check_below(page, "#target").get_by_text("Codex").click()
    expect(page.locator("#target")).to_have_value("codex")
    page.click("#copyInstallPrompt")
    assert page.evaluate("window.copied") == prompt
    expect(page.locator("#copyInstallPrompt")).to_be_in_viewport()
    expect(page.locator("#close")).to_be_in_viewport()
    page.click("#copy")
    assert page.evaluate("window.copied") == f"agpm install {base} --agent codex --scope project"
    page.fill("#target", "other;echo")
    expect(page.locator("#copy")).to_be_disabled()
    expect(page.locator("#command")).not_to_contain_text("other;echo")
    page.fill("#target", "antigravity")
    page.fill("#skillsDir", "../elsewhere")
    expect(page.locator("#copy")).to_be_disabled()
    page.check('#scope [value="universal"]')
    expect(page.locator("#target")).to_be_hidden()
    expect(page.locator("#skillsDir")).to_be_hidden()
    page.click("#copy")
    assert page.evaluate("window.copied") == "agpm install " + command
    page.check('#scope [value="project"]')
    expect(page.locator("#skillsDir")).to_have_value("../elsewhere")
    expect(page.locator("#copy")).to_be_disabled()
    folder = "custom agent's/skills"
    page.fill("#skillsDir", folder)
    page.click("#copy")
    assert shlex.split(page.evaluate("window.copied")) == [
        "agpm", "install", *base.split(), "--agent", "antigravity", "--scope", "project", "--skills-dir", folder]
    assert page.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth")
    assert page.locator("#installPrompt").text_content() == prompt
    position = page.locator("#detailScroll").evaluate("e => e.scrollTop")
    assert position > 0
    page.click("#toggleComments")
    expect(page.locator("#sendComment")).to_be_disabled()
    assert page.locator("#sheet").bounding_box() == box
    page.fill("#comment-form textarea", "测试草稿")
    page.click('[aria-controls="detailMain"]')
    assert abs(page.locator("#detailScroll").evaluate("e => e.scrollTop") - position) < 2
    expect(page.locator('#scope [value="project"]')).to_be_checked()
    page.click("#toggleComments")
    expect(page.locator("#comment-form textarea")).to_have_value("测试草稿")
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/comments")) as request:
        page.click("#sendComment")
    assert request.value.post_data_json["body"] == "测试草稿"
    expect(page.locator("#comment-form textarea")).to_have_value("")
    page.click("#share")
    assert page.evaluate("window.copied") == "https://hub.test/?resource=one%2Fdemo"
    page.click("#close")

    base = base.replace("1.2.3", "1.2.4")
    page.route("**/plugins/demo/latest", lambda route: route.fulfill(json={"version":"1.2.4"}), times=1)
    page.click('[data-kind="mcp"]')
    page.click("[data-detail]")
    expect(page.locator("#target")).to_be_hidden()
    page.click("#manual summary")
    expect(page.locator('#scope [value="universal"]')).to_have_count(0)
    expect(page.locator("#skillsDir")).to_have_count(0)
    page.fill("#target", "zcode")
    expect(page.locator("#command")).to_have_text(f"agpm install {base} --agent zcode --scope user")
    page.check('#scope [value="project"]')
    expect(page.locator("#command")).to_have_text(f"agpm install {base} --agent zcode --scope project")
    page.fill("#target", "dsh")
    expect(page.locator("#command")).to_have_text(f"agpm install {base} --agent dsh --scope project")
    page.check('#scope [value="user"]')
    page.click("#manual summary")
    page.evaluate("() => { navigator.clipboard.writeText = async () => { throw Error('denied') } }")
    page.click("#share")
    expect(page.locator("#decision input[readonly]")).to_have_value("https://hub.test/?resource=one%2Fdemo")
    page.click("#acceptDecision")
    expect(page.locator("#sheet")).to_be_visible()
    page.click("#copyInstallPrompt")
    expect(page.locator("#installPrompt")).to_be_visible()
    prompt = page.evaluate("getSelection().toString()")
    assert prompt == page.locator("#installPrompt").text_content()
    assert f"agpm configure {base} --scope user" in prompt and "--agent dsh" in prompt
    assert "command 和 args" in prompt and "stdio" in prompt and "实际加载" in prompt
    assert "--agent zcode --scope user" not in prompt
    assert "握手" in prompt and "agpm inspect" in prompt and "SKILL.md" not in prompt
    assert "128 KiB" in prompt and "--set" in prompt and "重启会话" in prompt
    assert prompt.index("明确回复同意") < prompt.index("agpm verify one/demo")
    page.click("#close")
    page.evaluate("delete navigator.clipboard.writeText")


def check_maintenance(page, kind):
    from agpm.cli_help import build_parser
    parser = build_parser()
    page.click("#maintenance summary")
    for action in ("inspect", "update", "rollback", "uninstall"):
        page.select_option("#maintenanceAction", action)
        page.click("#copyMaintenance")
        prompt = page.evaluate("window.copied")
        assert prompt == page.locator("#maintenancePrompt").text_content()
        commands = [parser.parse_args(shlex.split(line.replace("AGENT", "codex").replace("SCOPE", "project"))[1:])
                    for line in prompt.splitlines() if line.startswith("agpm ")]
        assert all(cmd.market == "https://hub.test" for cmd in commands)
        assert [cmd.action for cmd in commands[:2]] == ["list", "inspect"]
        targets = [cmd for cmd in commands if hasattr(cmd, "plugin")]
        if kind == "dsh":
            assert all((cmd.tenant, cmd.agent, cmd.scope, cmd.dsh_profile) ==
                       ("one", "dsh", "user", "web") for cmd in targets)
        else:
            assert all((cmd.tenant, cmd.agent, cmd.scope) == ("one", "codex", "project") for cmd in targets)
        assert targets[0].plugin == f"one/{kind}"
        if action == "inspect":
            assert len(commands) == 2
        else:
            assert targets[-1].action == action and not targets[-1].yes
            assert "等待我明确确认" in prompt
            assert commands[-1].action == "list"
            if action == "update":
                assert targets[-2].dry_run and not targets[-1].dry_run
                assert targets[-1].plugin == targets[-2].plugin == f"one/{kind}@1.0.0"
            else:
                assert targets[-1].plugin == f"one/{kind}"


def check_install_versions(page):
    kinds = ("skill", "mcp")
    versions = ["2.0.0", "1.0.0"]

    def manifest(kind, version):
        return dict(type=kind, name=kind, title=kind, description="示例", version=version)

    def release(route):
        kind, version = urlsplit(route.request.url).path.split("/")[-2:]
        data = dict(tenant="one", manifest=manifest(kind, version), sha256="a"*64, source={"kind":"zip"})
        route.fulfill(json=dict(descriptor=json.dumps(data), versions=versions, current_version=versions[0]))

    page.route("**/*", fixture)
    page.route("**/api/catalog?*", lambda route: route.fulfill(json=[
        dict(tenant="one", manifest=manifest(kind, versions[0])) for kind in kinds]))
    page.route("**/plugins/*/latest", lambda route: route.fulfill(json={"version": versions[0]}))
    page.route("**/releases/*/*", release)
    page.goto("https://hub.test/")
    page.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text } }")
    for kind in kinds:
        card = page.locator("h3 button").get_by_text(kind, exact=True)
        card.click()
        expect(page.locator('#scope [value="user"]')).to_be_checked()
        expect(page.locator("#target")).to_have_value("")
        expect(page.locator("#manual")).to_have_js_property("open", False)
        page.check('#scope [value="project"]')
        page.click("#manual summary")
        if kind == "skill":
            page.fill("#skillsDir", "custom/skills")
        # Keep edits made while the requested version is still loading.
        pending = []
        page.route("**/releases/*/1.0.0", lambda route: pending.append(route), times=1)
        with page.expect_request("**/releases/*/1.0.0"):
            page.select_option("#versions", "1.0.0")
        page.fill("#target", "codex")
        expect(page.locator("#versions")).to_have_value("2.0.0")
        release(pending.pop())
        expect(page.locator("#versions")).to_have_value("1.0.0")
        expect(page.locator('#scope [value="project"]')).to_be_checked()
        expect(page.locator("#target")).to_be_visible()
        expect(page.locator("#target")).to_have_value("codex")
        base = f"agpm install one/{kind}@1.0.0 --tenant one --market https://hub.test"
        folder = " --skills-dir 'custom/skills'" if kind == "skill" else ""
        expect(page.locator("#command")).to_have_text(base + " --agent codex --scope project" + folder)
        expect(page.locator("#installPrompt")).to_contain_text(base + " --scope project --agent AGENT --dry-run")
        check_maintenance(page, kind)
        if kind == "skill":
            page.check('#scope [value="universal"]')
            page.select_option("#versions", "2.0.0")
            expect(page.locator("#versions")).to_have_value("2.0.0")
            expect(page.locator('#scope [value="universal"]')).to_be_checked()
            expect(page.locator("#command")).to_contain_text("--scope user --agent universal")
            page.check('#scope [value="project"]')
            expect(page.locator("#skillsDir")).to_have_value("custom/skills")
        page.click("#close")
        card.click()
        expect(page.locator('#scope [value="user"]')).to_be_checked()
        expect(page.locator("#target")).to_have_value("")
        expect(page.locator("#manual")).to_have_js_property("open", False)
        if kind == "skill":
            expect(page.locator("#skillsDir")).to_have_value("")
        page.click("#close")


def check_dsh(page):
    from agpm.cli_help import build_parser
    parser = build_parser()
    versions = ["2.0.0", "1.0.0"]
    service = dict(name="@local/service", path="plugins/service", version="1.0.0")
    panel = dict(name="@local/panel", path="plugins/panel", version="2.0.0",
                 requires=["@local/service", "@local/viewer"], optional=["@local/chat"])
    viewer = dict(name="@local/viewer", path="plugins/viewer", version="1.0.0", embedded=True)
    dsh = dict(plugins=[service, panel, viewer], node=22, python="3.10", services=["webServer"],
               files=["index.html"])
    meta = dict(schemaVersion=1, type="dsh", name="dsh", title="工作流", description="不要传给命令",
                version=versions[0], dsh=dsh)
    data = dict(tenant="one", manifest=meta, sha256="a"*64, source={"kind":"zip"})
    page.route("**/*", fixture)
    page.route("**/api/client", lambda route: route.fulfill(json=dict(
        version="0.13.0", available=True, npm=dict(descriptor=dict(sha256="d"*64, version="0.13.0")))))
    page.route("**/api/catalog?*kind=dsh*", lambda route: route.fulfill(json=[data]))
    page.route("**/plugins/dsh/latest", lambda route: route.fulfill(json={"version": versions[0]}))
    page.route("**/releases/dsh/*", lambda route: route.fulfill(json=dict(
        descriptor=json.dumps(dict(data, manifest=dict(meta, version=route.request.url.split("/")[-1]))),
        versions=versions, current_version=versions[0])))
    info = dict(releaseNotes="", permissions={}, references=[], title="工作流", description="示例")
    page.route("**/dsh/2.0.0/compare?base=1.0.0", lambda route: route.fulfill(json=dict(
        before=dict(info, version="1.0.0", dsh=dict(dsh, node=20)),
        after=dict(info, version="2.0.0", dsh=dsh),
        files=dict(added=[], removed=[], changed=["plugin.json"], executableAdded=[], executableRemoved=[]))))
    page.route("**/preview", lambda route: route.fulfill(json=dict(
        token="preview", origin={}, choices=[dict(folder="", manifest=meta, files=["index.html"])])))
    page.route("**/v2/releases", lambda route: route.fulfill(json=dict(status="published", scope="team")))
    page.goto("https://hub.test/")
    page.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text } }")
    page.click('[data-kind="dsh"]')
    page.click("[data-detail]")
    expect(page.locator("#target, #scope, #skillsDir")).to_have_count(0)
    expect(page.locator("#dshProfile [value=desktop]")).to_be_checked()
    expect(page.locator("#pathTip")).to_contain_text("完全退出")
    expect(page.locator("#command")).to_contain_text("--agent dsh --scope user --dsh-profile desktop")
    for label in ("必需依赖", "@local/service", "可选依赖", "@local/chat", "内嵌", "@local/viewer",
                  "Node.js ≥ 22", "Python ≥ 3.10", "webServer", "index.html"):
        expect(page.locator(".dsh-summary")).to_contain_text(label)
    page.click('[aria-controls="changelog"]')
    page.click("#compareVersions")
    expect(page.locator("#compareResult")).to_contain_text("DSH 组合清单变更")
    expect(page.locator("#compareResult")).to_contain_text('"node": 20')
    page.click('[aria-controls="detailMain"]')
    page.check("#dshProfile [value=web]")
    page.click("#manual summary")
    page.select_option("#versions", "1.0.0")
    expect(page.locator("#versions")).to_have_value("1.0.0")
    expect(page.locator("#dshProfile [value=web]")).to_be_checked()
    page.click("#copy")
    manual = page.evaluate("window.copied")
    assert manual.endswith("--agent dsh --scope user --dsh-profile web")
    page.click("#copyInstallPrompt")
    prompt = page.evaluate("window.copied")
    assert manual + " --dry-run" in prompt and manual in prompt.splitlines()
    assert "0.13.0" in prompt and "确认信任" in prompt and "实际加载" in prompt
    assert "不要传给命令" not in prompt and "--agent AGENT" not in prompt
    commands = [parser.parse_args(shlex.split(line)[1:]) for line in prompt.splitlines()
                if line.startswith(("agpm install ", "agpm verify ", "agpm inspect "))]
    assert [cmd.action for cmd in commands] == ["install", "install", "inspect", "verify"]
    assert all((cmd.plugin, cmd.agent, cmd.dsh_profile) == ("one/dsh@1.0.0", "dsh", "web") for cmd in commands)
    assert page.locator("#detailScroll").evaluate("e => e.scrollWidth <= e.clientWidth")
    check_maintenance(page, "dsh")
    page.click("#close")
    page.click("#publish")
    expect(page.locator('#importForm [value="remote"]')).to_be_checked()
    page.check('#importForm [value="zip"]')
    page.set_input_files("#zip input", {"name":"dsh.zip", "mimeType":"application/zip", "buffer":b"test"})
    page.click("#readSource")
    expect(page.locator("#dshPreview")).to_contain_text("@local/panel")
    with page.expect_request("**/v2/releases") as request:
        page.click("#submitVersion")
    assert json.dumps(dsh, separators=(",", ":")) in request.value.post_data_buffer.decode()
    expect(page.locator("#notice")).to_contain_text("已发布")


def check_comparison(page):
    versions = ["2.0.0", "1.1.0", "1.0.0"]
    meta = dict(type="role", name="story", title="示例", description="示例", version="2.0.0")
    data = dict(tenant="one", manifest=meta, sha256="a"*64, source={"kind":"editor"}, files=["ROLE.md"])
    page.route("**/*", fixture)
    page.route("**/api/catalog?*", lambda route: route.fulfill(json=[data]))
    page.route("**/plugins/story/latest", lambda route: route.fulfill(json={"version": versions[0]}))
    page.route("**/releases/story/2.0.0", lambda route: route.fulfill(json=dict(
        descriptor=json.dumps(data), versions=versions, current_version=versions[0])))
    page.route("**/document*", lambda route: route.fulfill(json={"text": "示例正文"}))
    page.route("**/reviews", lambda route: route.fulfill(json=[dict(
        descriptor=dict(data, manifest=dict(meta, version="3.0.0")), current_version=versions[0],
        status="pending", owner="admin", submitter="dev", scope="team")]))
    info = dict(releaseNotes="说明", permissions={}, references=[], title="示例", description="示例")
    page.route("**/compare?base=1.0.0", lambda route: route.fulfill(json=dict(
        before=dict(info, version="1.0.0"), after=dict(info, version="1.1.0"),
        diff="-旧正文\n+<script>新正文</script>\n")))
    page.route("**/compare?base=2.0.0&review=true", lambda route: route.fulfill(json=dict(
        before=dict(info, version="2.0.0"), after=dict(info, version="3.0.0", permissions={"network":True}),
        diff="+待审内容\n")))
    page.goto("https://hub.test/")
    page.click("[data-detail]")
    page.click('[aria-controls="changelog"]')
    page.select_option("#compareTarget", "1.1.0")
    expect(page.locator("#compareVersions")).to_be_disabled()
    page.select_option("#compareBase", "1.0.0")
    with page.expect_request("**/one/releases/story/1.1.0/compare?base=1.0.0"):
        page.click("#compareVersions")
    expect(page.locator("#compareResult")).to_contain_text("<script>新正文</script>")
    expect(page.locator("#compareResult script")).to_have_count(0)
    expect(page.locator("#versions")).to_have_value("2.0.0")
    assert page.locator("#detailScroll").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.click("#close")
    page.click('[data-route="releases"]')
    page.click(".release-head [data-review]")
    with page.expect_request("**/one/releases/story/3.0.0/compare?base=2.0.0&review=true"):
        page.click("#compareVersions")
    expect(page.locator("#compareResult")).to_contain_text("声明权限已变更")
    expect(page.locator("#compareResult")).to_contain_text("待审内容")


def check_layout(page, screenshot=None):
    def resources(route):
        meta = dict(type="skill", name="demo", title="文档摘要", description="从团队文档中提取要点。", version="1.2.3")
        route.fulfill(json=[dict(tenant=source, manifest=meta, versions=["1.2.3", "1.2.2"],
                                scope="team", installs30d=8, comments=3) for source in ("alpha", "beta", "gamma")])

    page.route("**/*", fixture)
    page.route("**/api/catalog?*", resources)
    page.goto("https://hub.test/")
    expect(page.locator("article")).to_have_count(3)
    for width in (320, 390, 768, 1330):
        page.set_viewport_size({"width": width, "height": 800})
        page.emulate_media(color_scheme="dark" if width in (320, 1330) else "light")
        assert page.locator("#sort summary span").evaluate("e => e.getClientRects().length === 1 && e.offsetHeight < 32")
        assert page.locator("#view").evaluate("e => e.children[0].getBoundingClientRect().right < e.children[1].getBoundingClientRect().left")
        page.click('[data-layout="grid"]')
        expect(page.locator("#cards")).to_have_class("grid")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        if width == 1330:
            assert page.locator("article").evaluate_all("rows => rows.every(row => row.offsetTop === rows[0].offsetTop)")
            page.reload()
            expect(page.locator('[data-layout="grid"]')).to_have_attribute("aria-pressed", "true")
        for menu in ("#account", ".top .theme-picker", "#sort"):
            page.click(menu + " summary")
            popup = page.locator(menu + " .popup")
            expect(popup).to_be_visible()
            trigger = page.locator(menu + " summary").bounding_box()
            assert popup.bounding_box()["y"] >= trigger["y"] + trigger["height"]
            assert popup.evaluate("""e => e.getBoundingClientRect().left >= 0 &&
                e.getBoundingClientRect().right <= innerWidth && e.scrollWidth <= e.clientWidth""")
            if screenshot and menu == "#sort":
                page.screenshot(path=f"{screenshot}-{width}.png")
            page.keyboard.press("Escape")
            expect(popup).to_be_hidden()
        page.click('[data-layout="list"]')


def check(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", fixture)
    page.goto("https://hub.test/")
    for width in (320, 390, 768, 910, 1350):
        page.set_viewport_size({"width": width, "height": 800})
        for route, ready in [("metrics", ".stats"), ("settings", "[data-grant]"),
                             ("releases", ".panel"), ("market", "#cards .blank")]:
            page.click(f'[data-route="{route}"]')
            page.wait_for_selector(ready)
            active = page.locator('nav [aria-current="page"]')
            expect(active).to_have_attribute("data-route", route)
            assert active.evaluate("e => getComputedStyle(e, '::after').height") == "3px"
            assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert page.evaluate("['#sort','#client','#publish','#filter'].map(s => document.querySelector(s).offsetHeight)") == [40]*4
        page.click("#sort summary")
        expect(page.locator("#sort .popup")).to_be_in_viewport()
        page.keyboard.press("Escape")
        expect(page.locator("#sort .popup")).to_be_hidden()
        page.click("#sort summary")
        with page.expect_request("**/catalog?*order=name*"):
            page.click('[data-order="name"]')
        expect(page.locator("#sort summary")).to_have_text("名称排序")
        page.fill("#query", "demo")
        page.click('[data-kind="role"]')
        with page.expect_request("**/me/resources?*q=demo*kind=role*order=name*"):
            page.click('[data-scope="me/resources"]')
        expect(page.locator("#query")).to_have_value("demo")
        with page.expect_request("**/catalog?visible=true*"):
            page.click('[data-scope="catalog"]')
        page.click(".top .theme-picker summary")
        mode = "light" if width in (390, 910) else "dark"
        page.click(f'.top [data-theme-mode="{mode}"]')
        expect(page.locator("html")).to_have_attribute("data-theme", mode)
        page.click("#account summary")
        expect(page.locator(".identity")).to_contain_text("团队管理员")
        page.keyboard.press("Escape")
        expect(page.locator("#logout")).to_be_hidden()
        if width in (320, 1350):
            check_install(page)
    page.click('[data-route="settings"]')
    expect(page.locator("[data-grant]")).to_be_in_viewport()
    page.click('[data-manage-team="one"]')
    expect(page.locator("[data-edit]")).to_be_in_viewport()
    page.click("[data-edit]")
    expect(page.locator("#member [name=username]")).to_have_value("dev")
    expect(page.locator("#member [name=role]")).to_have_value("publisher")
    check_below(page, "#member [name=role]")
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    expect(page.locator("#member [name=role]")).to_have_value("member")
    with page.expect_request(lambda r: r.method == "PUT" and r.url.endswith("/one/members")) as change:
        page.click("#member button")
    assert change.value.post_data_json == dict(username="dev", role="member")
    expect(page.locator("#sheet")).to_be_hidden()
    page.select_option("#adminTenant", "two")
    expect(page.locator('[data-view="members"]')).to_have_count(0)
    page.select_option("#adminTenant", "one")
    expect(page.locator("[data-edit]")).to_be_visible()
    page.click('[data-route="metrics"]')
    page.click("#account summary")
    page.select_option("#tenant", "two")
    expect(page.locator('nav [aria-current="page"]')).to_have_attribute("data-route", "market")
    expect(page.locator("#publish")).to_be_visible()
    page.click("#account summary")
    page.click("#device")
    for code in ("123", "1234567G", "012345678"):
        page.fill("#approve input", code)
        page.click("#approve button")
        assert "A-F" in page.locator("#approve input").evaluate("e => e.validationMessage")
        expect(page.locator("#deviceInfo")).to_be_empty()
    page.fill("#approve input", "12ab56ef")
    page.click("#approve button")
    page.click("#deny")
    expect(page.locator("#deviceInfo")).to_contain_text("已拒绝")
    page.click("#close")
    page.click("#account summary")
    page.click("#sessions")
    page.click("[data-revoke]")
    expect(page.locator("#drawer")).to_contain_text("已撤销")
    page.click("#close")
    page.click("#client")
    expect(page.locator("#drawer a[download]")).to_have_attribute("href", "/api/client/download")
    page.click("#close")
    page.click("#account summary")
    page.click("#logout")
    expect(page.locator("#login")).to_be_visible()
    expect(page.locator("#agentHint")).to_be_visible()
    page.goto("https://hub.test/guide.html")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.click(".theme-picker summary")
    page.click('[data-theme-mode="system"]')
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.goto("http://100.64.0.4:18760/")
    page.click('[data-kind="skill"]')
    page.click("[data-detail]")
    page.click("#copyInstallPrompt")
    expect(page.locator("#copyInstallPrompt")).to_have_text("已复制")
    assert "http://100.64.0.4:18760 --tenant one --tailnet" in page.locator("#installPrompt").text_content()
    page.mouse.click(10, 120)
    expect(page.locator("#sheet")).to_be_hidden()
    assert not errors, errors


def check_agent_entry(page):
    requests = []
    page.on("request", lambda request: requests.append(urlsplit(request.url).path))
    page.route("**/*", fixture)
    page.route("**/api/me", lambda route: route.fulfill(status=401))
    page.route("**/api/auth/providers", lambda route: route.fulfill(
        json=[dict(id="linuxdo", label="Linux DO", method="oauth"), dict(id="github", label="GitHub", method="oauth")]))
    page.goto("https://hub.test/")
    for provider, name in (("linuxdo", "Linux DO"), ("github", "GitHub")):
        login = page.get_by_role("link", name=f"使用 {name} 登录")
        expect(login).to_be_visible()
        expect(login).to_have_attribute("href", f"/api/auth/{provider}/start?device=false")
    expect(page.locator("#login")).to_have_count(0)
    hint = page.locator("#agentHint")
    expect(hint).to_be_in_viewport()
    expect(hint).to_contain_text("agpm --version")
    expect(hint).to_contain_text("agpm search --json")
    expect(hint).to_contain_text("agpm push")
    expect(hint.locator('a[href="/llms.txt"]')).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    assert "/api/client" not in requests
    hint.get_by_text("下载客户端").click()
    page.select_option("#clientTarget", "npm")
    expect(page.locator("#clientCommand")).to_contain_text("https://hub.test/api/client/download")
    expect(page.locator("#clientConnect")).to_contain_text("agpm login --market https://hub.test")
    expect(page.locator("#clientConnect")).not_to_contain_text("--publish")
    expect(page.locator("#clientPublish")).to_have_text("agpm login --market https://hub.test --publish")
    assert not any(path.startswith(("/api/login", "/api/device/", "/api/client/download")) for path in requests)
    page.click("#close")
    page.route("**/api/auth/providers", lambda route: route.fulfill(status=503), times=1)
    page.reload()
    expect(page.locator("#notice")).to_be_visible()
    expect(hint).to_be_visible()
    hint.get_by_text("下载客户端").click()
    expect(page.locator("#clientTarget")).to_be_visible()
    page.click("#close")
    page.goto("https://hub.test/#device")
    page.reload()
    expect(page.locator("h1")).to_have_text("登录并授权设备")
    expect(hint).to_have_count(0)
    assert requests.count("/api/client") == 2


def check_downloads(page):
    data = {"version": "0.2.6", "available": True, "npm": {"descriptor": {"sha256": "d"*64, "version": "0.2.6"}}, "platforms": {
        target: {"descriptor": {"sha256": "c"*64, "size": 10485760, "version": "0.2.6"}}
        for target in ("darwin-arm64", "linux-amd64", "windows-amd64")
    }}
    page.route("**/*", fixture)
    page.route("**/api/client", lambda route: route.fulfill(json=data))
    page.add_init_script("""Object.defineProperty(navigator, 'userAgentData', {value: {
      platform:'Windows', getHighEntropyValues:async () => ({architecture:'x86'})}})""")
    page.set_viewport_size({"width": 320, "height": 800})
    page.goto("https://hub.test/")
    page.evaluate("navigator.clipboard.writeText = async text => { window.copied = text }")
    page.click("#client")
    expect(page.locator("#clientTarget")).to_have_value("windows-amd64")
    check_below(page, "#clientTarget")
    page.keyboard.press("Escape")
    expect(page.locator("#sheet")).to_be_visible()
    page.set_viewport_size({"width": 360, "height": 480})
    panel = check_below(page, "#clientTarget")
    page.locator("#sheet").evaluate("el => el.scrollTop = 110")
    expect(panel).to_be_hidden()
    expect(page.locator("#clientTarget")).to_have_value("windows-amd64")
    page.locator("#sheet").evaluate("el => el.scrollTop = 0")
    page.set_viewport_size({"width": 320, "height": 800})
    for target, check in (("windows-amd64", "Get-AgpmSha256"), ("linux-amd64", "sha256sum"), ("darwin-arm64", "shasum")):
        page.select_option("#clientTarget", target)
        expect(page.locator("#drawer a[download]")).to_have_attribute("href", "/api/client/download/" + target)
        page.click("#copyClient")
        expect(page.locator("#copyClient")).to_have_text("已复制")
        command = page.evaluate("window.copied")
        assert check in command and "c"*64 in command and "npm" not in command
        assert page.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.select_option("#clientTarget", "npm")
    expect(page.locator("#clientCommand")).to_contain_text("npm install")
    expect(page.locator("#clientCommand")).to_contain_text("d"*64)
    page.click("#close")
    page.click('[data-kind="skill"]')
    page.click("[data-detail]")
    prompt = page.locator("#installPrompt").text_content()
    assert "Get-AgpmSha256" in prompt and "windows-amd64" in prompt and "npm install" not in prompt
    assert "先执行下方 PATH" not in prompt
    assert "[System.Security.Cryptography.SHA256]::Create()" in prompt and "Get-FileHash" not in prompt
    for path in ("$tmp", "$dest"):
        assert prompt.index("Get-AgpmSha256 " + path) < prompt.index("& $dest --version") < prompt.index("$env:Path")
    page.click("#manual summary")
    page.fill("#skillsDir", "agent's folder")
    expect(page.locator("#command")).to_contain_text("--skills-dir 'agent''s folder'")
    data["platforms"].pop("windows-amd64")
    page.reload()
    page.click("#client")
    expect(page.locator("#drawer a[download]")).to_have_count(0)
    expect(page.locator("#clientTarget option[value=windows-amd64]")).to_be_disabled()


def check_form_guidance(page):
    page.route("**/*", fixture)
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    page.goto("https://hub.test/")
    page.click('[data-route="settings"]')
    page.click("#newTeam")
    team = page.locator("#create [name=id]")
    admin = page.locator("#create [name=admin]")
    team.fill("DataAnalys")
    page.fill("#create [name=label]", "数据分析师")
    expect(page.locator("#create")).to_contain_text("data-analys")
    expect(page.locator("#create")).to_contain_text("首位管理员用户名（必填）")
    page.click("#create button")
    expect(team).to_be_focused()
    assert "小写" in team.evaluate("e => e.validationMessage")
    assert "已登录" in admin.evaluate("e => e.validationMessage")
    expect(admin).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#create [name=label]")).to_have_value("数据分析师")
    assert page.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth")
    for value in ("-data", "data-", "data--team", "组", "a" * 51):
        team.fill(value)
        assert not team.evaluate("e => e.validity.valid")
    team.fill("data-analys")
    page.click("#create button")
    expect(admin).to_be_focused()
    admin.fill("  ")
    page.click("#create button")
    assert not sent
    admin.fill("admin")
    with page.expect_request("**/api/admin/tenants") as request:
        page.click("#create button")
    assert request.value.post_data_json == dict(id="data-analys", label="数据分析师", admin="admin")
    expect(page.locator("#sheet")).to_be_hidden()
    page.select_option("#settingsView", "mine")
    page.click("#askCreate")
    page.fill("#askTeam [name=label]", "数据分析师")
    requested = page.locator("#askTeam [name=requested_slug]")
    requested.fill("data_team")
    page.fill("#askTeam [name=purpose]", "分析")
    page.click("#askTeam button")
    assert "data-analys" in requested.evaluate("e => e.validationMessage")
    assert len(sent) == 1
    requested.fill("a" * 50)
    with page.expect_request("**/api/team-requests"):
        page.click("#askTeam button")
    expect(page.locator("#sheet")).to_be_hidden()


def check_settings(page):
    accounts = [dict(name="admin", label="管理员", roles="one/admin"),
                dict(name="dev", label="林晓", roles="one/publisher,two/member"),
                dict(name="visitor", label="访客", disabled_at=1, roles=None)]
    accounts.extend(dict(name=f"user{i}", label="普通成员", roles=None) for i in range(20))
    changes, dialogs = [], []

    def respond(route):
        path = urlsplit(route.request.url).path
        if path == "/api/admin/users":
            return route.fulfill(json=accounts)
        if path == "/api/admin/users/dev/status":
            assert route.request.method == "PUT"
            changes.append(route.request.post_data_json)
            if len(changes) == 1:
                return route.fulfill(status=503, json={"detail": "暂时无法保存"})
            accounts[1]["disabled_at"] = 2 if changes[-1]["disabled"] else None
            return route.fulfill(json={})
        if path == "/api/admin/team-requests":
            return route.fulfill(json=[dict(id=3, applicant="dev", tenant="demo", label="示例", reason="开发")])
        if path.endswith("/3/decision"):
            changes.append(route.request.post_data_json)
            return route.fulfill(json={})
        return fixture(route)

    page.on("dialog", lambda dialog: (dialogs.append(dialog.type), dialog.dismiss()))
    page.route("**/*", respond)
    page.goto("https://hub.test/")
    page.click('[data-route="settings"]')
    expect(page.locator('[data-route="admin"]')).to_have_count(0)
    page.click('[data-view="accounts"]')
    expect(page.locator("[data-status='0']")).to_have_count(0)
    visible = page.locator("#teamPanel tbody tr:visible")
    expect(visible).to_have_count(20)
    page.click("#nextPage")
    expect(visible).to_have_count(3)
    page.fill("#directoryQuery", "发布者")
    expect(visible).to_have_count(1)
    expect(visible).to_contain_text("林晓")
    page.select_option("#directoryFilter", "disabled")
    page.click("#clearDirectory")
    page.select_option("#directoryFilter", "disabled")
    expect(visible).to_contain_text("访客")
    page.select_option("#directoryFilter", "active")
    page.fill("#directoryQuery", "DEV")
    page.click("[data-status='1']")
    expect(page.locator("#decision")).to_contain_text("dev")
    page.keyboard.press("Escape")
    expect(page.locator("#decision")).to_have_count(0)
    assert not changes
    page.click("[data-status='1']")
    page.fill("#decision textarea", "   ")
    expect(page.locator("#acceptDecision")).to_be_disabled()
    page.fill("#decision textarea", " 离职 ")
    page.click("#acceptDecision")
    expect(page.locator("#decision .alert")).to_contain_text("暂时无法保存")
    expect(page.locator("#decision textarea")).to_have_value(" 离职 ")
    page.click("#acceptDecision")
    expect(page.locator("#clearDirectory")).to_be_visible()
    expect(page.locator("#directoryQuery")).to_have_value("DEV")
    assert changes == [dict(disabled=True, reason="离职")] * 2
    page.set_viewport_size({"width": 320, "height": 680})
    page.select_option("#directoryFilter", "disabled")
    expect(visible).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    page.click("[data-status='1']")
    expect(page.locator("#decision")).to_contain_text("two · 成员")
    page.fill("#decision textarea", "复核通过")
    page.route("**/api/me", lambda route: route.fulfill(status=503), times=1)
    page.click("#acceptDecision")
    expect(page.locator("#teamPanel")).to_contain_text("操作已成功")
    expect(page.locator("#decision")).to_have_count(0)
    page.click("#retryTeam")
    expect(page.locator("#clearDirectory")).to_be_visible()
    assert len(changes) == 3
    assert changes[-1] == dict(disabled=False, reason="复核通过")
    page.select_option("#settingsView", "creates")
    page.click('[data-action="reject"]')
    page.fill("#decision textarea", "请补充说明")
    page.click("#acceptDecision")
    expect(page.locator("#decision")).to_have_count(0)
    assert changes[-1] == dict(decision="reject", reason="请补充说明")
    assert not dialogs


def check_updates(page):
    state = dict(enabled=True, busy=True, version="1.0.0", history=[],
                 progress=dict(stage="正在下载安装包", downloaded=1048576, total=4194304))
    page.route("**/*", fixture)
    page.route("**/api/admin/updates", lambda route: route.fulfill(json=state))
    page.goto("https://hub.test/")
    page.click('[data-route="settings"]')
    page.click('[data-view="updates"]')
    expect(page.locator(".update-status")).to_contain_text("1.00 MiB / 4.00 MiB · 25%")
    expect(page.locator("progress")).to_have_attribute("value", "1048576")
    expect(page.locator("#checkUpdate")).to_be_disabled()
    del state["progress"]["total"]
    expect(page.locator(".update-status")).to_contain_text("总大小未知")
    expect(page.locator("progress[value]")).to_have_count(0)
    state.update(progress=dict(stage="正在安装服务和依赖"))
    expect(page.locator(".update-status")).to_contain_text("正在安装")
    state.update(progress=dict(stage="即将重启服务"))
    expect(page.locator(".update-status")).to_contain_text("即将重启")
    page.route("**/api/admin/updates", lambda route: route.fulfill(status=503), times=1)
    expect(page.locator("#page")).to_contain_text("正在重新连接服务")
    state.update(busy=False, error="启动目标版本并检查服务失败 · 目标版本未通过健康检查")
    expect(page.locator(".update-status")).to_contain_text("未通过健康检查")
    expect(page.locator("#checkUpdate")).to_be_enabled()
    state.update(error="", result="升级成功，服务已恢复")
    page.click('[data-route="settings"]')
    page.click('[data-view="updates"]')
    expect(page.locator(".update-status")).to_contain_text("升级成功")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(WEB.parents[1]))
    run_cases({
        "agent_entry": (check_agent_entry, dict(viewport={"width": 320, "height": 680})),
        "dropdowns": (check_dropdowns, dict(viewport={"width": 360, "height": 480}, has_touch=True, is_mobile=True)),
        "native_dropdowns": (check_native_dropdowns, {}),
        "install_versions": (check_install_versions, {}),
        "dsh": (check_dsh, dict(viewport={"width": 320, "height": 780})),
        "comparison": (check_comparison, dict(viewport={"width": 320, "height": 700})),
        "layout": (check_layout, {}),
        "form_guidance": (check_form_guidance, dict(viewport={"width": 320, "height": 580})),
        "settings": (check_settings, {}),
        "updates": (check_updates, {}),
        "smoke": (check, {}),
        "downloads": (check_downloads, {}),
    })
