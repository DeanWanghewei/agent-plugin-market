# Agent Hub

团队内部的 Skill 与 MCP 市场。当前版本可单机运行，包含 Web 市场、公司 SSO 适配、租户及成员管理、ZIP 与登记 Git 源提交、所有者 CLI 推送、人工审批、签名分发、热门排序、评论和安装看板，以及面向 Codex 和 ZCode 的 `agpm` 客户端。

## 通过 npm 安装客户端

支持 macOS 和 Linux，需要 Node.js 18+、Python 3.11+、venv 和 pip。首次运行时会从 PyPI 安装客户端依赖，后续命令复用独立环境。可设置 `AGPM_PYTHON` 指定 Python 解释器。

从团队市场的「客户端」入口下载客户端包，在下载目录执行以下命令。把市场地址和签名公钥替换为管理员提供的值。

```sh
npm install -g ./agent-plugin-market-0.2.0.tgz
export AGPM_ORIGIN=https://market.example.org
export AGPM_SIGNING_KEY='<管理员提供的 Ed25519 公钥>'
agpm doctor
agpm login
```

也可以通过 GitHub 安装主分支版本。

```sh
npm install -g 'git+https://github.com/DeanWanghewei/agent-plugin-market.git#main'
```

部署源码时，将匹配的客户端安装包放在 `agpm/web/` 静态目录。部署后的在线文档位于 `/guide.html`。

## 多市场与在线文档

登录前后均可从「文档」打开在线文档中心，路径为市场地址加 `/guide.html`。使用「授权 CLI」核对当前终端的登录码。以下命令按市场独立保存登录会话和公钥，使用 `--market` 临时切换。已设置 AGPM_ORIGIN 时，取消该变量后才使用默认市场。

```sh
agpm market add work https://market.example.org --tenant default
agpm market add lab https://lab.example.org --tenant data
agpm market list
agpm market use work
agpm login --market work
agpm whoami --market work
agpm search SQL --market work
agpm list --all
```



## 启动本地试点

需要 Python 3.11+ 和 Git。以下账号仅用于本机测试。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[server]'
export AGPM_DEV_USERS='{"alice":"local-alice","reviewer":"local-reviewer"}'
export AGPM_SUPER_ADMINS=alice
export AGPM_DATA=.var
python -m uvicorn agpm.server:app --host 127.0.0.1 --port 8000
```

打开 [市场](http://127.0.0.1:8000)，分别用两个账号登录一次。用 alice 创建 `data` 租户，填写自己为首位管理员，将 reviewer 添加为发布者。alice 可直接发布，也可由 reviewer 送审、alice 在「版本管理」检查并批准。已发布条目会出现在市场。

ZIP 根目录应包含 `SKILL.md`。其 frontmatter 中的 name 对应插件清单的 name。

```sh
mkdir -p /tmp/agpm-glossary
cat > /tmp/agpm-glossary/SKILL.md <<'SKILL'
---
name: glossary
description: Suggests consistent wording for common data-platform terms.
---

Ask for the team's glossary before standardizing terms in a document.
SKILL
python -m zipfile -c /tmp/agpm-glossary.zip /tmp/agpm-glossary/SKILL.md
```

发布时填写以下清单。需要变量的 stdio MCP 可参照 [MCP 清单](examples/plugin.json)，归档须包含对应硬件平台的运行产物。

```json
{
  "schemaVersion": 1,
  "name": "glossary",
  "version": "1.0.0",
  "type": "skill",
  "title": "团队术语表",
  "description": "统一文档中的数据平台术语"
}
```

## 安装与验证

在另一终端激活虚拟环境。下面从本机测试实例取得公钥。真实部署时，由管理员通过可信渠道提供公钥，客户端将其固定为 `AGPM_SIGNING_KEY`。

```sh
export AGPM_ORIGIN=http://127.0.0.1:8000
export AGPM_SIGNING_KEY="$(curl -fsS "$AGPM_ORIGIN/api/signing-key" | python -c 'import json, sys; print(json.load(sys.stdin)["ed25519"])')"
agpm login
agpm doctor
agpm install data/glossary@1.0.0 --tenant data --agent codex --scope project --dry-run
agpm install data/glossary@1.0.0 --tenant data --agent codex --scope project
agpm verify data/glossary --tenant data --agent codex --scope project
agpm list
agpm uninstall data/glossary --tenant data --agent codex --scope project
```

MCP 安装按清单提示填写变量。敏感输入通过终端隐藏输入，保存到 macOS Keychain 或有桌面会话的 Linux Secret Service。Agent 启动本机 `agpm run` 绑定，启动器仅将所需凭据传给 MCP 进程。项目级 MCP 配置引用本机安装路径，用于本机验证。团队成员分别安装。验证只检查目录或 MCP 握手，Agent 加载情况在 Agent 中确认。

## 提交已有插件的新版本

第一次在 Web 创建插件时，提交人成为所有者。原有数据库升级时按最早提交人回填。更新清单中的 `version`，打好 ZIP 后执行：

```sh
agpm login --publish
agpm push data/glossary@1.1.0 --manifest plugin.json --bundle glossary-1.1.0.zip
```

在浏览器确认设备拥有提交版本的权限。服务端核对租户成员资格、插件所有权与版本号。推送成功后，可在 Web 的「版本管理」或「我的提交」查看审核状态。审核通过后，满足单调递增的最高已发布版本成为默认版本，同版本保留原制品。已加入租户的成员可以对可见插件发表评论。评论跨版本显示，作者或租户管理员可删除。「最受欢迎」按本租户近 30 天首次安装的去重人数排名，同分按插件名排序。

## 认证提供方与部署

- 公司 SSO 通过 `AGPM_SSO_HOST` 启用。填 SSO 主机名或主机加端口，市场以 HTTPS 请求 `/api/login`。
- Linux DO Connect 通过 `AGPM_LINUXDO_CLIENT_ID` 和 `AGPM_LINUXDO_CLIENT_SECRET` 启用。在 [Linux DO Connect](https://wiki.linux.do/Community/LinuxDoConnect) 注册回调 `https://<市场域名>/api/auth/linuxdo/callback`，并设置同一 HTTPS `AGPM_ORIGIN`。可与公司 SSO 并用。管理员以 Linux DO 的稳定账号标识 `linuxdo:<id>` 添加成员，市场顶部会显示该标识。
- 各登录适配器返回 `Identity(provider, subject, handle, label)`。`provider + subject` 在 `identities` 表中映射到本地用户，显示名仅用于展示。适配器实现账号密码校验，或 OAuth 跳转和回调校验，再注册到 [agpm/auth.py](agpm/auth.py)。会话、市场权限和 CLI 设备授权由市场统一管理，同名账号不会自动合并。
- 部署时关闭本机试用账号，通过 HTTPS 反向代理访问。配置 `AGPM_SUPER_ADMINS` 为逗号分隔的本地账号标识。先让首位管理员登录，再创建租户。用 `uvicorn agpm.server:app --no-access-log` 启动，反向代理同样关闭 OAuth 回调的查询参数日志。
- 单机部署用一个应用进程和持久化 `AGPM_DATA`。数据库含私有制品、账号会话和签名私钥，备份与访问控制应覆盖整个数据目录。

## 图形化发布与维护

登录页和市场首页都可打开[发布与维护指南](agpm/web/guide.html)。在市场点击「发布插件」，选择 Git / GitHub、上传 ZIP 或登记源，读取后选插件目录。Skill 从 SKILL.md 自动填写，MCP 从 plugin.json 读取。租户管理员可直接发布，其他发布者和 CLI 提交由管理员审核。更新时从版本管理复用来源，调整版本号后重新提交。

## 配置 Git 导入源

- 公开仓库使用 HTTPS 地址，默认支持 github.com 和 gitlab.com。可用 `AGPM_GIT_HOSTS` 增加受信任的 Git 主机，逗号分隔，按需包含端口。仅登记由运维控制的地址。服务端需安装 Git，使用浅拉取并固定提交，导入超时 120 秒。

- 用管理员维护的只读镜像同步 GitHub 或 Gitea，或者登记服务器已有仓库。示例 `AGPM_SOURCES='{"data-skills":{"tenant":"data","repo":"/srv/agpm/data-skills.git","ref":"refs/heads/main","path":"skills/glossary"}}'`。导入时把 ref 固定到 commit，归档选定目录。发布者通过浏览器提交制品清单。服务器上的 ZIP 可从管理机器上传。

## 构建与测试

已提供 [GitHub Actions 测试工作流](.github/workflows/ci.yml)，安装包可用 `python -m pip wheel --no-deps --wheel-dir dist .` 构建。使用 `npm pack --pack-destination .` 在仓库根目录构建客户端包。把实例数据库、私有制品、公司配置及 OAuth 密钥留在部署环境。

## 范围与验证

试点实现选用 Python CLI、FastAPI、SQLite 和同源静态 Web。审批执行结构校验、人工核查和签名，数据库保留版本与审核记录。PostgreSQL/S3 分离部署、隔离导入 Worker、自动扫描、跨租户共享、远程 MCP 和其他 Agent 的自动适配仍在后续设计范围。当前撤销截断后续下载和回滚，已落地的本机副本需手动处理。

运行 `python -m unittest discover -s tests -v` 验证所有者推送、版本审批、OAuth 回调防重放、评论、热门排序、租户隔离、设备授权、安装、回退、握手和下架后的下载拦截。

[产品设计](docs/product.md) · [系统设计](docs/architecture.md) · [原型](docs/prototype.html)
