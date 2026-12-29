"""Exercise the real local redirect and CLI exchange with disposable accounts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from queue import Queue
import shlex
import socket
import sys
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
import uvicorn

from browser_common import check_below


def check(directory, origin):
    from agpm import cli, server
    browser_urls = Queue()
    def launch(url):
        browser_urls.put(url)
        return True

    with sync_playwright() as pw, patch.object(cli.webbrowser, "open", launch), \
            patch.object(sys.stdin, "isatty", return_value=True), ThreadPoolExecutor(1) as pool:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(8000)
        unnecessary = []
        page.on("request", lambda r: unnecessary.append(r.url) if r.url.endswith("/api/client") else None)
        for publish in (False, True):
            session = pool.submit(cli.login, publish, manage_access=publish, can_delete=publish)
            try:
                page.goto(browser_urls.get(timeout=5))
                if publish:
                    page.click("#switchUser")
                page.fill('[name="username"]', "owner")
                page.fill('[name="password"]', "fixture")
                page.click("#login button[type=submit]")
                expect(page.locator("#accept")).to_be_visible()
                page.reload()
                expect(page.locator("#accept")).to_be_visible()
                expect(page.locator("#approve")).to_be_hidden()
                assert ("直接发布" in page.locator("#deviceInfo").inner_text()) == publish
                assert ("关闭链接和撤销团队授权" in page.locator("#deviceInfo").inner_text()) == publish
                assert ("永久删除" in page.locator("#deviceInfo").inner_text()) == publish
                page.click("#accept")
                expect(page.locator("body")).to_contain_text("已收到授权")
                session.result(timeout=5)
                assert cli.api("/me")["username"] == "owner"
            finally:
                if not session.done():
                    with server.database(write=True) as db:
                        db.execute("DELETE FROM devices")
        page.goto(origin + "/#device=00000000.12345." + "a"*32)
        expect(page.locator("#approve")).to_be_visible()
        expect(page.locator("#dialogError")).to_contain_text("设备码已失效")
        assert not unnecessary
        browser.close()

    with server.database(write=True) as db:
        db.execute("INSERT INTO tenants VALUES ('team','Team')")
        db.execute("INSERT INTO members VALUES ('team','owner','publisher')")
    blob = cli.api("/examples/issue-summary.zip", binary=True)
    meta = server.candidates(server.archive(blob))[0]["manifest"]
    bundle = directory / "demo.zip"
    manifest = directory / "plugin.json"
    bundle.write_bytes(blob)
    manifest.write_text(json.dumps(meta))
    with patch.object(sys, "argv", ["agpm", "push", "team/issue-summary", "--access", "restricted", "--manifest", str(manifest),
                                   "--bundle", str(bundle), "--tag", "大数据", "--tag", "SQL"]):
        assert cli.main() == 0
    for scope in ("team", "restricted"):
        with patch.object(sys, "argv", ["agpm", "access", "set", "team/issue-summary", "--scope", scope, "--yes"]):
            assert cli.main() == 0
        assert cli.api("/t/team/plugins/issue-summary/access")["scope"] == scope
    assert cli.api("/t/team/plugins/issue-summary/latest")["version"] == "1.0.0"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        def login(name, url):
            page = browser.new_page()
            page.set_default_timeout(6000)
            page.goto(url)
            page.fill('[name="username"]',name)
            page.fill('[name="password"]',"fixture")
            page.click("#login button[type=submit]")
            return page

        owner = login("owner", origin)
        owner.click('[data-scope="me/resources"]')
        owner.click('[data-tag="大数据"]')
        expect(owner.locator('[data-tag="大数据"]')).to_have_attribute("aria-pressed", "true")
        owner.click("[data-detail]")
        expect(owner.locator("#detailMain")).to_be_visible()
        expect(owner.locator("#detailTags span")).to_have_text(["大数据", "SQL"])
        owner.click("#showTagEditor")
        owner.fill("#editTags input", "测" * 33)
        owner.click("#editTags .primary")
        expect(owner.locator("#editTags input")).to_have_attribute("aria-invalid", "true")
        owner.fill("#editTags input", "大数据、测试，<b>SQL</b>")
        owner.click("#editTags .primary")
        expect(owner.locator("#detailTags span")).to_have_text(["大数据", "测试", "<b>SQL</b>"])
        expect(owner.locator("#detailTags b")).to_have_count(0)
        expect(owner.locator('[aria-controls="changelog"]')).to_have_count(0)
        owner.click("#accessPanel")
        owner.click("#generate")
        url = owner.input_value("#secret")
        assert url.startswith(origin + "/#share=")
        # An existing link and the ordinary address both follow new releases.
        meta["version"] = "1.1.0"
        manifest.write_text(json.dumps(meta))
        with patch.object(sys, "argv", ["agpm", "push", "team/issue-summary", "--access", "restricted",
                                       "--base-version", "1.0.0", "--release-notes", "更新 <摘要>", "--manifest", str(manifest), "--bundle", str(bundle)]):
            assert cli.main() == 0
        guest = login("guest",url)
        expect(guest.locator("#claim")).to_be_visible()
        assert guest.url == origin + "/"
        guest.click("#claim")
        expect(guest.locator("#command")).to_contain_text("team/issue-summary@1.1.0 --tenant team")
        expect(guest.locator("#collaborators")).to_have_count(0)
        expect(guest.locator("#showTagEditor")).to_have_count(0)
        expect(guest.locator(".release-notes")).to_contain_text("更新 <摘要>")
        expect(guest.locator("#detailNav button")).to_have_text(["概览", "历史版本"])
        expect(guest.locator("#changelog")).to_be_hidden()
        guest.click('[aria-controls="changelog"]')
        expect(guest.locator("#detailMain")).to_be_hidden()
        expect(guest.locator("#copyInstallPrompt")).to_be_hidden()
        expect(guest.locator(".change-entry .version-badge")).to_have_text(["v1.0.0"])
        expect(guest.locator(".change-entry p")).to_have_text(["此版本未提供更新说明"])
        guest.click("#compareVersions")
        expect(guest.locator("#compareResult")).to_contain_text("文件内容和执行权限未变")
        expect(guest.locator("#compareResult")).to_contain_text("更新 <摘要>")
        guest.click('[aria-controls="detailMain"]')
        check_below(guest, "#versions").get_by_text("v1.0.0", exact=True).click()
        expect(guest.locator("#command")).to_contain_text("team/issue-summary@1.0.0 --tenant team")
        guest.evaluate("navigator.clipboard.writeText = async text => { window.copied = text }")
        expect(guest.locator(".release-notes")).to_contain_text("未提供更新说明")
        guest.click('[aria-controls="changelog"]')
        expect(guest.locator(".change-entry .version-badge")).to_have_text(["v1.0.0"])
        guest.click('[aria-controls="detailMain"]')
        expect(guest.locator("#versions")).to_have_value("1.0.0")
        guest.click("#pinVersion")
        assert guest.evaluate("window.copied") == origin + "/?resource=team%2Fissue-summary%401.0.0"
        with guest.expect_download() as download:
            guest.click("#downloadVersion")
        assert download.value.suggested_filename == "issue-summary-1.0.0.zip"
        assert download.value.path().read_bytes() == blob
        guest.click("#share")
        address = guest.evaluate("window.copied")
        assert address == origin + "/?resource=team%2Fissue-summary"
        guest.goto(address)
        expect(guest.locator("#command")).to_contain_text("team/issue-summary@1.1.0 --tenant team")
        expect(guest.locator("#versions option")).to_have_count(2)
        assert guest.locator("#accessPanel").count()==0
        # The recipient has a CLI session but no membership in the source team.
        with server.database(write=True) as db:
            token = server.issue(db,"guest","cli")
        guest_state = directory / "guest"
        cli.save_json(guest_state / cli.session_path(origin).relative_to(cli.STATE), dict(origin=origin,token=token))
        env=dict(os.environ,AGPM_STATE_DIR=str(guest_state),HOME=str(directory),
                 AGPM_SIGNING_KEY=server.signing_key.public_key().public_bytes_raw().hex())
        command = [sys.executable,"-m","agpm.cli"]
        if os.environ.get("AGPM_TEST_BINARY"):
            command = [os.environ["AGPM_TEST_BINARY"]]
        def search(*filters):
            return json.loads(subprocess.check_output([*command, "search", "--json", *filters], env=env))

        found, = search("--tag", "测试", "--tag", "大数据", "--type", "skill")
        assert found["ref"] == "team/issue-summary@1.1.0" and found["action"] == "install"
        assert found["market"] == origin and found["tags"] == ["大数据", "测试", "<b>SQL</b>"]
        args = [found["ref"], "--agent", "codex"]
        install = [*command,"install",*args]
        subprocess.run([*install,"--dry-run"],env=env,check=True)
        target = directory / ".agents/skills/issue-summary/SKILL.md"
        assert not target.exists()
        subprocess.run([*install,"--yes"],env=env,check=True)
        assert target.is_file()
        guest.select_option("#versions", "1.0.0")
        expect(guest.locator("#versions")).to_have_value("1.0.0")
        guest.click("#maintenance summary")

        def maintenance(action):
            guest.select_option("#maintenanceAction", action)
            text = guest.locator("#maintenancePrompt").text_content()
            return [[*command, *shlex.split(line.replace("AGENT", "codex").replace("SCOPE", "user"))[1:]]
                    for line in text.splitlines() if line.startswith("agpm ")]

        listing, inspect = maintenance("inspect")
        assert b"team/issue-summary@1.1.0" in subprocess.check_output(listing, env=env)
        assert b"issue-summary" in subprocess.check_output(inspect, env=env)
        _, _, whoami, preview, update, _ = maintenance("update")
        assert b"guest" in subprocess.check_output(whoami, env=env)
        subprocess.run(preview, env=env, check=True)
        assert b"team/issue-summary@1.1.0" in subprocess.check_output(listing, env=env)
        subprocess.run([*update, "--yes"], env=env, check=True)
        assert b"team/issue-summary@1.0.0" in subprocess.check_output(listing, env=env)
        _, _, _, rollback, _ = maintenance("rollback")
        subprocess.run([*rollback, "--yes"], env=env, check=True)
        assert b"team/issue-summary@1.1.0" in subprocess.check_output(listing, env=env)
        _, _, uninstall, _ = maintenance("uninstall")
        guest.click("#close")
        expect(guest.locator("article")).to_have_count(1)
        owner.click("#done")
        owner.click("[data-revoke-link]")
        owner.click("#acceptDecision")
        expect(owner.locator("#generate")).to_have_text("创建授权链接")
        failed = subprocess.run([*install,"--dry-run"],env=env,capture_output=True)
        assert failed.returncode and b"404" in failed.stderr
        assert search("--tag", "大数据") == []
        subprocess.run([*uninstall,"--yes"],env=env,check=True)
        assert not target.exists()
        guest.goto(address)
        expect(guest.locator("#notice")).to_contain_text("未找到")
        guest.evaluate("navigator.clipboard.writeText = async text => {window.requestText = text}")
        guest.click("#requestAccess")
        expect(guest.locator("#requestAccess")).to_have_text("已复制", timeout=1200)
        assert "team/issue-summary" in guest.evaluate("window.requestText")
        expect(guest.locator("#cards .blank")).to_be_visible()
        guest.click('[data-route="settings"]')
        expect(guest.locator('[data-view="accounts"], [data-view="updates"], [data-view="members"]')).to_have_count(0)
        guest.click("#askCreate")
        guest.fill("#askTeam [name=label]", "Beta")
        guest.fill("#askTeam [name=requested_slug]", "beta")
        guest.fill("#askTeam [name=purpose]", "test")
        guest.click("#askTeam button")
        expect(guest.locator("[data-cancel]")).to_be_visible()
        owner.click("#close")
        # The already rendered card predates the new release.
        owner.click("[data-detail]")
        expect(owner.locator("#versions")).to_have_value("1.1.0")
        expect(owner.locator("#detailMain .release-notes")).to_contain_text("更新 <摘要>")
        owner.click("#close")
        owner.click('[data-route="activity"]')
        owner.get_by_role("button", name="审批建队").click()
        expect(owner.locator("#teamPanel .line:focus")).to_contain_text("beta")
        owner.click('[data-request="create"][data-action="approve"]')
        expect(owner.locator('[data-grant="beta"]')).to_be_visible()
        guest.reload()
        guest.click('[data-route="settings"]')
        guest.click('[data-view="settings"]')
        guest.check('#teamSettings [name="invite"]')
        guest.click("#teamSettings button")
        expect(guest.locator('#teamSettings [name="invite"]')).to_be_checked()
        owner.click('[data-route="market"]')
        owner.click("[data-detail]")
        owner.click("#accessPanel")
        expect(owner.locator("#candidates")).to_be_hidden()
        owner.click("#findTargets")
        expect(owner.locator("#sharingPanel")).to_contain_text("无需加入接收团队")
        owner.check("#candidates input")
        owner.check("#includeSource")
        owner.select_option("#audience", "platform")
        owner.select_option("#audience", "custom")
        expect(owner.locator("#candidates input")).to_be_checked()
        owner.click("#applyScope")
        owner.click("#cancelDecision")
        expect(owner.locator("#candidates input")).to_be_checked()
        owner.click("#applyScope")
        owner.click("#acceptDecision")
        expect(owner.locator("#drawer")).to_contain_text("已邀请 1")
        assert cli.api("/t/team/plugins/issue-summary/access")["scope"] == "team"
        guest.click('[data-route="activity"]')
        guest.get_by_role("button", name="处理邀请").click()
        expect(guest.locator("#teamPanel .line:focus")).to_contain_text("team/issue-summary")
        guest.click('[data-inbox][data-action="accept"]')
        expect(guest.locator('[data-action="unsubscribe"]')).to_be_visible()
        guest.click('[data-route="market"]')
        guest.click("[data-detail]")
        expect(guest.locator("#command")).to_contain_text("team/issue-summary@1.1.0 --tenant team")
        expect(guest.locator("#versions option")).to_have_count(2)
        assert search("测试", "--tenant", "team") == [found]
        # The invited collaborator remains outside the source team.
        owner.click("#close")
        owner.click('[data-kind="role"]')
        owner.click("#publish")
        owner.click("#readSource")
        for key, value in dict(slug="story", title="Story", description="Example", document="Original").items():
            owner.fill(f'#upload [name="{key}"]', value)
        owner.fill('#upload [name=tags]', "测试，文档")
        expect(owner.locator("#includeSource")).to_be_checked()
        expect(owner.locator("#accessPreview")).to_contain_text("Team")
        owner.uncheck("#includeSource")
        owner.click("#submitVersion")
        owner.click("#returnMine")
        owner.click('[data-tag="测试"]')
        expect(owner.locator("#cards article")).to_have_count(2)
        owner.click('[data-tag="文档"]')
        expect(owner.locator("#cards article")).to_have_count(1)
        owner.get_by_role("button", name="Story", exact=True).click()
        owner.get_by_role("button", name="协作者", exact=True).click()
        owner.fill("#maintainers input", "guest")
        owner.get_by_role("button", name="添加协作者", exact=True).click()
        expect(owner.locator("#maintainers .line")).to_contain_text("guest")
        owner.click('[aria-controls="detailMain"]')
        owner.click("#showTagEditor")
        owner.fill("#editTags input", "测试，文档，场景")
        with owner.expect_response("**/plugins/story/tags") as saved:
            owner.click("#editTags .primary")
        assert saved.value.ok, saved.value.text()
        expect(owner.locator("#detailTags span")).to_have_text(["测试", "文档", "场景"])
        owner.click("#collaborators")
        owner.fill("#maintainers input", "guest")
        with owner.expect_response(lambda r: r.url.endswith("/maintainers") and r.request.method == "PUT") as added:
            owner.click("#maintainers form button")
        assert added.value.ok, added.value.text()
        guest.reload()
        guest.click('[data-scope="me/resources"]')
        guest.get_by_role("button", name="Story", exact=True).click()
        expect(guest.locator("#collaborators, #accessPanel")).to_have_count(0)
        guest.get_by_role("button", name="收藏", exact=True).click()
        expect(guest.get_by_role("button", name="取消收藏")).to_be_visible()
        guest.get_by_role("button", name="订阅更新", exact=True).click()
        expect(guest.get_by_role("button", name="取消订阅")).to_be_visible()
        guest.click("#resourceMenu summary")
        guest.click("#newVersion")
        expect(guest.locator('#upload [name="tags"]')).to_be_hidden()
        expect(guest.locator('#upload [name="version"]')).to_have_value("1.0.1")
        guest.fill('#upload [name="document"]', "Updated")
        guest.click("#submitVersion")
        expect(guest.locator('#upload [name="release_notes"]')).to_be_focused()
        guest.fill('#upload [name="release_notes"]', "更新正文")
        guest.click("#submitVersion")
        expect(guest.locator("#notice")).to_contain_text("已提交给资源所有者")
        expect(guest.locator("[data-update]")).to_have_count(0)
        guest.locator("tr").filter(has_text="待所有者确认").locator("[data-review]").click()
        expect(guest.locator("#documentBody")).to_have_text("Updated")
        doc, = search("--tag", "文档", "--type", "role")
        assert doc["action"] == "export" and doc["ref"] == "team/story@1.0.0", doc
        assert subprocess.check_output([*command, doc["action"], doc["ref"]], env=env) == b"Original"
        expect(guest.locator("#review, #transfer, #deleteVersion, [data-delete-plugin]")).to_have_count(0)
        guest.click("#close")
        owner.click("#close")
        owner.click('[data-route="activity"]')
        owner.click('[data-messages="pending"]')
        owner.locator("#activityList .line").filter(has_text="team/story").get_by_role("button", name="审核版本").click()
        expect(owner.locator("#documentBody")).to_have_text("Updated")
        expect(owner.locator(".release-notes")).to_contain_text("更新正文")
        owner.click("#compareVersions")
        expect(owner.locator("#compareResult .removed")).to_have_text("-Original")
        expect(owner.locator("#compareResult .added")).to_have_text("+Updated")
        owner.click('#review [value="publish"]')
        expect(owner.locator("#decisionMessage")).to_contain_text("team/story")
        owner.fill("#decision textarea", "Reviewed")
        owner.press("#decision textarea", "Enter")
        expect(owner.locator("#decision")).to_be_visible()
        owner.click("#acceptDecision")
        expect(owner.locator("#sheet")).to_be_hidden()
        guest.click('[data-route="activity"]')
        guest.click('[data-messages="system"]')
        guest.locator("#activityList .line").filter(has_text="team/story").get_by_role("button", name="查看新版").click()
        expect(guest.locator("#documentBody")).to_have_text("Updated")
        expect(guest.locator('[data-messages="system"]')).to_have_text("系统通知 0")
        guest.click("#close")
        guest.click('[data-route="market"]')
        for personal in ("recent", "subscribed", "starred"):
            with guest.expect_response("**/me/resources?*personal=" + personal + "*"):
                guest.select_option("#personalView", personal)
            expect(guest.get_by_role("button", name="Story", exact=True)).to_be_visible()
        guest.get_by_role("button", name="Story", exact=True).click()
        expect(guest.locator("#documentBody")).to_have_text("Updated")
        doc, = search("--tag", "文档", "--type", "role")
        assert doc["action"] == "export" and doc["ref"] == "team/story@1.0.1", doc
        assert subprocess.check_output([*command, doc["action"], doc["ref"]], env=env) == b"Updated"
        # Owner updates preserve untouched tags, replace the full set or explicitly clear it.
        owner.click('[data-route="market"]')
        for before, edit, after in [
            ("测试，文档，场景", None, ["测试", "文档", "场景"]),
            ("测试，文档，场景", "大数据、测试,SQL，sql", ["大数据", "测试", "SQL"]),
            ("大数据，测试，SQL", "大数据，SQL", ["大数据", "SQL"]),
            ("大数据，SQL", "", []),
        ]:
            owner.get_by_role("button", name="Story", exact=True).click()
            owner.click("#resourceMenu summary")
            owner.click("#newVersion")
            tags = owner.locator('#upload [name="tags"]')
            expect(tags).to_have_value(before)
            if edit is not None:
                tags.fill(edit)
            owner.fill('#upload [name="release_notes"]', "修订正文")
            with owner.expect_request("**/v2/releases") as submitted:
                owner.click("#submitVersion")
            payload = submitted.value.post_data_buffer.decode()
            assert ('name="clear_tags"' in payload) == (edit == "")
            assert ('name="tags"' in payload) == bool(edit)
            owner.click("#returnMine")
            story, = search("--type", "role", "story")
            assert story["tags"] == after, story
        assert search("--tag", "大数据", "--type", "role") == []
        # Personal sharing works without a team invitation or a claim link.
        owner.click('[data-kind="role"]')
        owner.click("#publish")
        owner.click("#readSource")
        for key, value in dict(slug="handbook", title="Guest handbook", description="Example", document="For guest").items():
            owner.fill(f'#upload [name="{key}"]', value)
        owner.uncheck("#includeSource")
        owner.click("#findAccount")
        owner.fill("#inviteAccount", "guest")
        owner.click("#addAccount")
        owner.click("#submitVersion")
        expect(owner.locator("#decisionMessage")).to_contain_text("guest")
        owner.click("#acceptDecision")
        owner.click("#sharePublished")
        expect(owner.locator("#includeSource")).not_to_be_checked()
        expect(owner.locator('[data-user="guest"]')).to_be_checked()
        assert cli.api("/t/team/plugins/handbook/access")["scope"] == "restricted"
        guest.click("#close")
        guest.click('[data-scope="catalog"]')
        guest.select_option("#personalView", "shared")
        guest.get_by_role("button", name="Guest handbook", exact=True).click()
        expect(guest.locator("#documentBody")).to_have_text("For guest")
        expect(guest.locator("#accessPanel, #newVersion, #collaborators")).to_have_count(0)
        personal, = search("handbook", "--type", "role")
        assert personal["ref"] == "team/handbook@1.0.0"
        export = [*command, "export", personal["ref"]]
        assert subprocess.check_output(export, env=env) == b"For guest"
        owner.uncheck('[data-user="guest"]')
        owner.click("#applyScope")
        expect(owner.locator("#decisionMessage")).to_contain_text("guest")
        owner.click("#acceptDecision")
        expect(owner.locator("#sharingPanel")).to_contain_text("权限已保存")
        assert guest.request.get(origin + "/api/t/team/releases/handbook/1.0.0/artifact").status == 404
        failed = subprocess.run(export, env=env, capture_output=True)
        assert failed.returncode and not failed.stdout and b"404" in failed.stderr
        assert search("handbook", "--type", "role") == []
        guest.goto(origin + "/?resource=team%2Fhandbook")
        expect(guest.locator("#notice")).to_contain_text("未找到")
        expect(guest.get_by_role("button", name="Guest handbook", exact=True)).to_have_count(0)
        owner.click("#close")
        owner.click('[data-route="settings"]')
        owner.click('[data-view="accounts"]')
        owner.fill("#directoryQuery", "guest")
        row = owner.locator("#teamPanel tbody tr")
        expect(row).to_contain_text("beta · 团队管理员")
        row.get_by_role("button", name="停用").click()
        owner.fill("#decision textarea", "测试账号停用")
        owner.click("#acceptDecision")
        expect(row).to_contain_text("已停用")
        assert guest.request.get(origin + "/api/me").status == 401
        row.get_by_role("button", name="恢复").click()
        expect(owner.locator("#decision")).to_contain_text("beta · 团队管理员")
        owner.fill("#decision textarea", "已复核")
        owner.click("#acceptDecision")
        expect(row).to_contain_text("正常")
        assert guest.request.get(origin + "/api/me").status == 401
        owner.click('[data-view="teams"]')
        owner.click("#newTeam")
        owner.fill("#create [name=id]", "DataAnalys")
        owner.fill("#create [name=label]", "数据分析师")
        owner.click("#create button")
        expect(owner.locator("#create [aria-invalid=true]")).to_have_count(2)
        owner.fill("#create [name=id]", "data-analys")
        owner.fill("#create [name=admin]", "unknown")
        owner.click("#create button")
        expect(owner.locator("#dialogError")).to_contain_text("首位管理员")
        expect(owner.locator("#create [name=label]")).to_have_value("数据分析师")
        owner.fill("#create [name=admin]", "owner")
        owner.click("#create button")
        expect(owner.locator('[data-manage-team="data-analys"]')).to_be_visible()
        owner.click('[data-route="releases"]')
        skill = owner.locator(".release-list").filter(has_text="team / issue-summary")
        skill.locator("tr").filter(has_text="v1.1.0").locator("[data-review]").click()
        owner.click("#deleteVersion")
        expect(owner.locator("#decisionMessage")).to_contain_text("team/issue-summary@1.1.0")
        expect(owner.locator("#decisionMessage")).to_contain_text("默认版本将为 v1.0.0")
        owner.click("#cancelDecision")
        expect(skill.locator("tbody tr")).to_have_count(2)
        owner.click("#deleteVersion")
        owner.click("#acceptDecision")
        expect(skill.locator("tbody tr")).to_have_count(1)
        skill.locator("[data-delete-plugin]").click()
        expect(owner.locator("#decisionMessage")).to_contain_text("终止全部分享")
        owner.click("#acceptDecision")
        expect(skill).to_have_count(0)
        with patch.object(sys, "argv", ["agpm", "delete", "team/handbook", "--all", "--yes"]):
            assert cli.main() == 0
        assert owner.request.get(origin + "/api/t/team/plugins/handbook/latest").status == 404
        browser.close()
    cli.api("/logout", {})


def main():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
        with patch.dict(os.environ, AGPM_SUPER_ADMINS="owner", AGPM_DEV_USERS='{"owner":"fixture","guest":"fixture"}', AGPM_SSO_HOST="",
                        AGPM_STATE_DIR=tmp + "/client", AGPM_ORIGIN=origin, AGPM_DATA=tmp + "/server",
                        AGPM_MARKET="", DISPLAY=":99", SSH_CONNECTION="", NO_PROXY="127.0.0.1"):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from agpm import auth
            # The dev provider normally permits only port 8000. Use the same
            # isolated accounts on a random loopback port to avoid collisions.
            with patch.object(auth, "providers", return_value=auth.providers("http://127.0.0.1:8000")):
                from agpm import server
            service = uvicorn.Server(uvicorn.Config(server.app, loop="asyncio", access_log=False, log_level="warning"))
            thread = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if service.started:
                        break
                    time.sleep(.05)
                assert service.started
                check(Path(tmp), origin)
            finally:
                service.should_exit = True
                thread.join(timeout=5)


if __name__ == "__main__":
    main()
