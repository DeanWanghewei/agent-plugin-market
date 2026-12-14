# Agent Hub

团队内部的 Agent 资源市场，支持 Skill、MCP、角色、提示词、规则、智能体、工作流和智能体团队。当前版本可单机运行，包含 Web 市场、公司 SSO 适配、租户及成员管理、ZIP 与登记 Git 源提交、MCP 和 Skill 共同维护、CLI 推送、人工审批、签名分发、热门排序、评论和安装看板，以及面向不同 Agent 的 `agpm` 客户端。

## 分享和使用资源

在「资源市场 → 发布资源 → 在线编辑」选择类型，填写标识、版本、标题和说明。可以直接粘贴正文、插入示例或从本地文本文件填入。详情页的分享链接固定到具体版本，仅该团队有权限的成员可打开。正文可直接复制、导出 Markdown 或下载带清单的 ZIP。使用 `agpm export data/demo-role@1.0.0` 可将校验过签名和摘要的正文输出到标准输出。只有 Skill 和 MCP 使用 `agpm install` 安装。

| 资源 | 清单 type | 正文文件 | 在市场中使用 |
| --- | --- | --- | --- |
| 角色 | role | ROLE.md | 复制角色设定和沟通方式 |
| 提示词 | prompt | PROMPT.md | 填写 `{{读者}}` 等参数后复制或导出 |
| 规则 | rule | RULE.md | 查看和导出团队约定 |
| 智能体 | agent | AGENT.md | 组合角色、技能和工具 |
| 工作流 | workflow | WORKFLOW.md | 分享步骤、输入输出和引用资源 |
| 智能体团队 | team | TEAM.md | 说明成员分工、交接和验收方式 |

这六类资源也支持 Git 或 ZIP 导入。把 UTF-8 正文（最大 256 KiB）和 `plugin.json` 放在同一目录，市场仅分发这两个文件。以智能体为例，若当前团队已发布 `reviewer@1.0.0`，可以使用下列清单，另写 `AGENT.md` 描述职责。

```json
{
  "schemaVersion": 1,
  "name": "review-assistant",
  "version": "1.0.0",
  "type": "agent",
  "title": "代码审查助手",
  "description": "按团队审查规范给出修改建议",
  "references": ["reviewer@1.0.0"]
}
```

智能体、工作流和智能体团队可选填 `references`，最多引用 50 个本团队已发布的资源，每个标识只能选择一个版本。平台在提交和批准时检查引用。ZIP 保存引用清单，引用的内容需单独获取。平台不执行工作流或自动部署智能体。

## 直接下载独立客户端

登录市场，打开「客户端」，确认运行 agpm 的平台。支持 macOS Apple Silicon、Windows x64 和 Linux x64（glibc，CI 使用 Ubuntu 22.04）。浏览器可能隐藏架构，远程开发时请选择实际运行命令的系统。独立版包含 Python 和客户端依赖，无需安装 Node.js、npm 或访问公网包仓库。插件本身可能有额外的运行要求。

- **复制安装命令**。在 macOS / Linux 终端或 Windows x64 PowerShell 执行。使用系统 curl 下载，校验 SHA-256 后放在用户目录 `~/.local/share/agent-hub/bin/<版本>-<摘要前缀>/`，仅更新当前终端 PATH。新终端请复制页面的 PATH 命令。再次执行会核对已有文件，冲突时停止。
- **直接下载**。请从可信市场取得文件并核对 SHA-256（macOS 用 `shasum -a 256`，Linux 用 `sha256sum`，PowerShell 用 `Get-FileHash`）。放到固定的 PATH 目录，改名为 `agpm` 或 `agpm.exe`，macOS / Linux 执行 `chmod 700 agpm`。运行 `agpm --version`、`agpm doctor`，按弹窗提示注册市场并登录。系统若拦截未公证或未签名程序，请联系管理员。
- **更新与回退**。重新复制安装命令即可并存新旧版本。切换 PATH 可回退。MCP 绑定引用安装时的绝对路径，迁移时用新版本运行 `agpm configure` 并复查注册。确认没有引用后再删除旧版本目录。Windows MCP 需要插件提供 `windows-amd64` 的 .exe 入口，秘密输入由系统凭据管理器保存。

### Linux 在线升级

按 [Linux 单机部署指南](deploy/README.md) 一次性配置 GitHub 签名发布和 systemd 升级器。之后推送 main 并通过 CI 即生成可用构建。超管在「系统升级」查看版本、提交和历史，确认后升级或切回上一运行环境。默认每 6 小时检查，未接入的实例保持原有部署方式。

### 部署包含三平台客户端的服务端

CI 的 `client` 任务分别在三种系统构建并测试独立客户端，`distribution` 汇总为 `agent-hub-server` 制品。下载其中的 wheel，安装到服务端环境并重启。也可在各目标系统用 Python 3.13 执行以下命令，构建过程不依赖 GitHub。

```sh
python -m pip install '.[standalone]'
python scripts/build_client.py
```

将三个系统生成的 `dist/clients/` 内容（可执行文件及同名 .sha256）汇总在同一受信目录。源码部署默认读取 `dist/clients/`。在服务端构建目录执行 `AGPM_BUNDLE_CLIENTS=dist/clients python -m pip wheel --no-deps --wheel-dir dist .` 将三平台客户端打入 wheel，缺少任一版本或摘要不匹配时构建失败。普通 wheel 仍只内置 npm 客户端。任一部署都可用 `AGPM_CLIENT_DIR` 指定外部只读目录替代默认目录，允许只部署部分平台。添加、更新或撤回文件后重启服务，重新打开页面。

服务端启动时校验版本化文件名、架构和 SHA-256，并在内存中保留有效文件。公开接口 `GET /api/client` 的 `platforms` 按 `darwin-arm64`、`windows-amd64`、`linux-amd64` 列出可用版本，下载路径为 `/api/client/download/<平台>`。原有 `available` 和 `/api/client/download` 仍指 npm 包。市场对每项 descriptor 按 `agpm.package.canonical` 编码签发 Ed25519 签名（signature 为 Base64），可用管理员提供的公钥独立核验。复制命令仅校验页面给出的摘要，请使用可信 HTTPS 或受信 Tailnet。部署目录应仅由发布者写入。系统级 Developer ID、公证、Authenticode 需另行配置，若给可执行文件签名，须在打包前重新生成摘要。

## 通过 npm 安装客户端

支持 macOS 和 Linux，需要 Node.js 18+、Python 3.11+、venv 和 pip。首次运行时会从 PyPI 安装客户端依赖，后续命令复用独立环境。可设置 `AGPM_PYTHON` 指定 Python 解释器。

从团队市场的「客户端」入口选择 npm 并下载客户端包，在下载目录执行以下命令。把市场地址和签名公钥替换为管理员提供的值。

```sh
client="$HOME/.local/share/agent-hub/client"
mkdir -p "$client"
cp ./agent-plugin-market-0.2.8.tgz "$client/"
npm install --prefix "$client" --save --ignore-scripts --no-audit --no-fund "$client/agent-plugin-market-0.2.8.tgz"
export PATH="$HOME/.local/share/agent-hub/client/node_modules/.bin:$PATH"
export AGPM_ORIGIN=https://market.example.org
export AGPM_SIGNING_KEY='<管理员提供的 Ed25519 公钥>'
agpm doctor
agpm login
```

保留安装目录和包。新终端需重新执行上面的 `export PATH`，也可将该行加入 `~/.zshrc` 或 `~/.bashrc`。首次运行可通过 `PIP_INDEX_URL` 指定可信镜像。离线环境请预备当前系统和 Python 版本所需的全部依赖包，设置 `PIP_NO_INDEX=1` 和 `PIP_FIND_LINKS` 指向依赖目录。

Wheel 内置同版本客户端。源码部署优先使用 `agpm/web/` 或 `dist/` 内的同版本包，缺失时按 package.json 的文件清单自动打包，重启后刷新。可用 `AGPM_CLIENT_TARBALL` 指定同版本文件。服务端可通过 `AGPM_PIP_INDEX_URL` 向用户公开无凭据的 HTTPS 镜像地址，请勿在路径中包含令牌。部署后的在线文档位于 `/guide.html`。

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

在 Skill 或 MCP 详情中点击「复制 Agent 安装提示语」，粘贴到当前 Agent 的对话里。默认范围为「个人全局」。仅限项目使用时，复制前选「当前项目」，在目标项目里发起对话。提示语会固定市场、租户和版本，指导 Agent 核实接入方式、预演安装、检查插件中的绝对路径和失效引用并验证修复。也可展开「手动安装」，填写目标 Agent 标识或留空在终端选择，再复制命令。

无需手动全局安装。Agent 可在用户目录准备客户端，MCP 启动时会继续使用它。安装提示语需要 agpm 0.2.5 或更高版本。规则、智能体、工作流和智能体团队详情支持「复制 Agent 接入提示语」，包含正文及直接引用的指定版本。已下架或撤销的引用会阻止生成接入提示语。

### 给新 Agent 安装

`--agent` 接受自定义标识，例如 `antigravity`、`dsh` 或 `my-agent`。用小写字母或数字，单词之间可加连字符，最长 64 个字符。标识用于本机维护和安装统计。`agpm doctor` 仅探测内置适配的 Codex 和 ZCode。新 Agent 无需在市场登记，先核对其支持的资源类型和范围。

- **Skill** 默认使用 `.agents/skills`，ZCode 使用 `.zcode/skills`。其他目录用 `--skills-dir` 指定相对用户主目录或项目根目录的父目录，客户端会追加技能名。多个 Agent 读取同一目录时只安装一次，用原标识维护。更新、回退、验证和卸载沿用登记的目录。
- **本地 stdio MCP** 对 Codex 和 ZCode，客户端直接维护原生配置。对其他 Agent，客户端在自己的状态目录保存启动参数。确认信任后，按目标 Agent 的方式注册 `agpm inspect` 输出的 `command` 和 `args`，保留参数顺序和边界。更新、重配或回退后核对参数，卸载时同步移除原生注册。安装统计记录本机写入，握手通过只说明启动器可用，加载结果需在 Agent 中确认。

下面仅演示参数。请先核实目标 Agent 支持的目录和 stdio 接入方式，把示例目录换成实际路径。

```sh
agpm install data/glossary@1.0.0 --agent antigravity --scope project --skills-dir .example/skills --dry-run
agpm install data/catalog --agent dsh --dry-run
```

### 本机适配与验证

- **Skill** 优先使用本地配置。必须改动现有文件时，在原目录修复并审阅全部差异，执行 `agpm adapt data/glossary` 登记本机摘要，再执行 `agpm verify data/glossary`。适配后的验证只确认本机内容符合已登记状态，原始签名不覆盖本机修改。更新或回退前先自行保留差异，再用 `agpm adapt data/glossary --reset` 恢复原件。更新后重新适配。旧版创建的 `-local` 副本不受管理，迁移后请单独检查和清理。
- **MCP** 使用 `agpm install data/catalog --agent codex --dry-run` 核对输入定义。安装、更新和配置支持重复传入非敏感的 `--set folder=/tmp` 等参数。非交互安装可用 `--yes` 接受默认值。缺必填值或含秘密字段时需补足参数或使用交互终端。已安装的 MCP 使用 `agpm configure data/catalog --set folder=/tmp --yes` 可保留密钥，只更新非敏感配置。不传 `--set` 时交互重配。通过 `agpm inspect data/catalog` 查看入口、权限和脱敏变量。确认信任后再验证，随后重载 Agent。
- **npm 客户端** Python 升级后先执行 `agpm doctor` 刷新稳定启动入口。旧版安装的 MCP 可用 `agpm configure data/catalog` 重新填写变量并更新启动路径。注册市场时由用户在终端核对公钥，登录时在浏览器确认设备码。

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

第一次在 Web 创建插件时，提交人成为所有者。原有数据库升级时按最早提交人回填。MCP 和 Skill 的所有者可在「版本管理 → 查看 → 共同维护者」按账号添加或移除本租户成员、发布者和管理员。普通成员从「我的提交」进入，或从市场详情的「⋯ → 从此版本更新」进入。维护者可以查看该资源的历史版本、待审归档和审核结果，不能凭此授权创建其他资源、管理维护者或审批。登记源仍限发布者和管理员。移除授权、退出租户或改为只读审阅者后，旧设备也不能再以该授权提交。转让所有权时保留其他维护者，原所有者不会自动成为维护者。增删维护者会记录审计。

Web 更新会带上所选原版本。CLI 使用 agpm 0.2.7 或更新版本。以下示例基于 1.0.0 开发，将清单 `version` 改为 1.1.0，打好 ZIP 后执行

```sh
agpm login --publish
agpm push data/glossary@1.1.0 --base-version 1.0.0 --manifest plugin.json --bundle glossary-1.1.0.zip
```

添加首位维护者前，请管理员先处理未记录原版本的待审提交。共同维护的资源一次只接受一个待审升级。所有者和维护者都必须提供实际开发所基于的版本。没有可用的已发布版本时填 `--base-version none`。提交及审批时都会核对当前可用的最高已发布版本，冲突返回 409。请先处理待审版本，合并最新改动后再提交。过期的待审版本由管理员驳回，已用版本号不可复用。未添加共同维护者的资源仍支持旧客户端省略参数。

在浏览器确认设备拥有提交版本的权限。服务端核对租户成员资格、资源维护权限与版本号。推送成功后，可在 Web 的「版本管理」或「我的提交」查看审核状态。审核通过后，满足单调递增的最高已发布版本成为默认版本，同版本保留原制品。已加入租户的成员可以对可见插件发表评论。评论跨版本显示，作者或租户管理员可删除。「最受欢迎」按本租户近 30 天首次安装的去重人数排名，同分按插件名排序。

## 认证提供方与部署

- 公司 SSO 通过 `AGPM_SSO_HOST` 启用。填 SSO 主机名或主机加端口，市场以 HTTPS 请求 `/api/login`。
- Linux DO Connect 通过 `AGPM_LINUXDO_CLIENT_ID` 和 `AGPM_LINUXDO_CLIENT_SECRET` 启用。在 [Linux DO Connect](https://wiki.linux.do/Community/LinuxDoConnect) 注册回调 `https://<市场域名>/api/auth/linuxdo/callback`，并设置同一 HTTPS `AGPM_ORIGIN`。可与公司 SSO 并用。管理员以 Linux DO 的稳定账号标识 `linuxdo:<id>` 添加成员，市场顶部会显示该标识。
- 各登录适配器返回 `Identity(provider, subject, handle, label)`。`provider + subject` 在 `identities` 表中映射到本地用户，显示名仅用于展示。适配器实现账号密码校验，或 OAuth 跳转和回调校验，再注册到 [agpm/auth.py](agpm/auth.py)。会话、市场权限和 CLI 设备授权由市场统一管理，同名账号不会自动合并。
- 部署时关闭本机试用账号，通过 HTTPS 反向代理访问。配置 `AGPM_SUPER_ADMINS` 为逗号分隔的本地账号标识。先让首位管理员登录，再创建租户。用 `uvicorn agpm.server:app --no-access-log` 启动，反向代理同样关闭 OAuth 回调的查询参数日志。
- 单机部署用一个应用进程和持久化 `AGPM_DATA`。数据库含私有制品和账号会话。签名私钥默认保存在 `AGPM_DATA/signing.key`，以运行用户身份单独保管和备份。正式部署可通过 `AGPM_SIGNING_KEY_FILE` 指向当前用户独占的 32 字节 Ed25519 原始私钥文件，权限 0600 或 0400。首次升级自动迁移旧库密钥，公钥不变。历史备份和日志文件仍可能包含旧密钥，仍须保护。恢复数据库时一并恢复匹配的密钥。
- 反代部署时，在 Uvicorn 用 `--proxy-headers --forwarded-allow-ips` 指定实际可信反代地址，并让代理覆盖客户端地址头。普通 JSON 请求上限 64 KiB，归档最大 32 MiB。每账号每分钟最多提交 30 次、上报 120 次，每租户最多保留 50 个待审版本。
- 租户管理员可在「版本管理 → 查看」转让资源给本租户管理员或发布者。超管可在「平台租户」填写原因补充管理员。两种操作均记录审计。个人菜单可撤销已授权的 CLI 设备。

## 图形化发布与维护

登录页和市场首页都可打开[发布与维护指南](agpm/web/guide.html)。在市场点击「发布资源」，选择 Git 仓库、上传 ZIP 或登记源，读取后选资源目录。Skill 从 SKILL.md 自动填写，MCP 从 plugin.json 读取。租户管理员可直接发布，其他发布者和 CLI 提交由管理员审核。更新时从版本管理复用来源，调整版本号后重新提交。

## 配置 Git 导入源

- 公开仓库使用 HTTPS 地址，默认支持 github.com 和 gitlab.com。可用 `AGPM_GIT_HOSTS` 增加受信任的 Git 主机，逗号分隔，按需包含端口。仅登记由运维控制的地址。服务端需安装 Git，使用浅拉取并固定提交，导入超时 120 秒。

- 用管理员维护的只读镜像同步 GitHub 或 Gitea，或者登记服务器已有仓库。示例 `AGPM_SOURCES='{"data-skills":{"tenant":"data","repo":"/srv/agpm/data-skills.git","ref":"refs/heads/main","path":"skills/glossary"}}'`。导入时把 ref 固定到 commit，归档选定目录。发布者通过浏览器提交制品清单。服务器上的 ZIP 可从管理机器上传。

## 构建与测试

已提供 [GitHub Actions 测试工作流](.github/workflows/ci.yml)，安装包可用 `python -m pip wheel --no-deps --wheel-dir dist .` 构建。使用 `mkdir -p dist && npm pack --pack-destination dist` 在 dist 目录构建客户端包。把实例数据库、私有制品、公司配置及 OAuth 密钥留在部署环境。

## 范围与验证

试点实现选用 Python CLI、FastAPI、SQLite 和同源静态 Web。审批执行结构校验、人工核查和签名，数据库保留版本与审核记录。PostgreSQL/S3 分离部署、隔离导入 Worker、自动扫描、跨租户共享、远程 MCP 和其他 Agent 的自动适配仍在后续设计范围。当前撤销截断后续下载和回滚，已落地的本机副本需手动处理。

运行 `python -m unittest discover -s tests -v` 验证所有者和共同维护者推送、版本审批、OAuth 回调防重放、评论、热门排序、租户隔离、设备授权、安装、回退、握手和下架后的下载拦截。

[产品设计](docs/product.md) · [系统设计](docs/architecture.md) · [原型](docs/prototype.html)
