# Agent Hub

**[打开资源市场 · hub.wangzipei.cn](https://hub.wangzipei.cn/)**　[B 站演示（约 70 秒）](https://www.bilibili.com/video/BV1wU2LzUEqp/)　[使用指南（免登录）](https://hub.wangzipei.cn/guide.html)　[单机部署](deploy/README.md)

Agent Hub 帮团队集中管理 Skill、MCP 服务和 DeepSeek Harness（DSH）插件。选一个资源，比较两个版本改了哪些文件，指定安装到当前项目，再把同一份资源分享给其他团队。

登录市场后，在「全部资源」里按名称或标签搜索。你能看到平台公开资源和已获授权的内容。第一次使用可参照[客户端安装步骤](https://hub.wangzipei.cn/guide.html#install)。

[![Agent Hub 资源市场，展示发布简报、知识库检索和开源快报三项示例资源](https://raw.githubusercontent.com/DeanWanghewei/agent-plugin-market/main/docs/market-preview.png)](https://hub.wangzipei.cn/)

*上图使用示例数据。点击图片进入在线市场。*

市场还支持角色、提示词、规则、智能体、工作流和智能体团队。可通过 ZIP、登记的 Git 源或 `agpm` 客户端提交资源，多人共同维护，由所有者发布。单机部署支持公司 SSO、团队与成员管理、签名分发、热门排序、评论和安装看板。

## 团队与访问范围

登录后默认进入「全部资源」，可查看平台公开、本团队可见、已领取、指定个人、团队授权和自己管理的资源。切换到「我管理的」只显示本人拥有或作为协作者维护的资源。可按名称、描述、标签或来源团队名称、标识搜索。点击类型下方的标签筛选，选中多个标签时只显示同时具备这些标签的资源。排序旁可切换列表和卡片，浏览器会记住选择。未加入团队也能领取链接。

所有者可在发布时填写多个标签，如「大数据，测试，SQL」。用中英文逗号或顿号分隔，每项最多 10 个标签，每个最多 32 字，英文不区分大小写。标签对能查看资源的用户可见，全部版本共用。

从 0.11.0 起，网页更新资源会自动填入原标签。不修改就保留，删掉部分只保留剩余标签，全部删掉并成功发布就清空。只改标签可直接在详情点「编辑标签」，无需发版。协作者提交新版不会改变标签。使用 agpm 0.10.0 及以上直接发布时可重复传入 `--tag 大数据 --tag 测试`，填写会替换整组标签，省略会保留原标签。

在「系统设置 → 我的团队」申请创建或加入团队，平台管理员审批建队，团队管理员审批入队。团队的入队目录与共享邀请分别开启，默认都关闭。退队或降权前需先交接资源并保留有效管理员。

团队标识最多 50 个字符，用小写英文字母和数字，单词间可用单个连字符，如 `data-analys`。标识创建后固定。团队名称可用中文，如「数据分析师」，最多 200 个字符。申请建队获批后，申请人成为首位管理员。平台管理员从「团队管理」直接创建时，必须填写首位管理员的市场用户名，可填自己的账号。该账号须已登录过市场且未停用。

平台管理员在「系统设置 → 用户管理」按姓名、账号、团队标识或角色搜索，可筛选正常或已停用账号。停用和恢复都需要填写理由。停用会撤销所有会话、个人领取权限及指定个人授权，恢复前请复核原团队角色。

在「发布资源」中先选「发布到」的团队。首次发布默认勾选归属团队全员。点「指定其他团队」可按名称或标识搜索，也可以「指定个人」。需要平台公开时须主动选择并确认，所有登录账号（含外部账号）都能下载完整归档。更新沿用原有权限，变更范围影响全部在架版本和后续版本。管理员和审阅者仍可按职责审查。

所有者可在资源详情或版本管理中打开「分享与权限」。勾选时能预览保存后谁可用、谁需等待管理员接受、将收回哪些授权。

- **只给 B 团队使用**。在 A 发布时，取消勾选 A 全员，点「指定其他团队」选 B。要让 A、B 共用，就保留 A 的勾选。归属始终是 A。已有资源还要核对已选授权、链接和协作者，取消不再需要的授权。
- **邀请其他团队**。无需加入对方团队。对方管理员须在「系统设置 → 基本设置」开启「接收共享邀请」，并在 7 天内到「共享邀请」接受。每次最多邀请 50 个团队。对已发布资源，选择接收团队时可查看未覆盖的直接引用，单独勾选本人拥有且可分享的引用资源，一起发出邀请。嵌套引用仍需逐项核对。
- **只给某个人使用**。填写对方已登录过市场的有效账号，添加后保存。对方立即获得使用和下载权限。共同维护请另加协作者。
- **用链接分享**。普通地址要求已有权限。非公开资源可创建 1、7 或 30 天的授权链接，登录后主动领取。重置或关闭链接会终止依赖它的领取权限。不要把授权链接放入命令或发给 Agent。
- **确认使用权**。同一资源在「全部资源」只显示一次。多条授权可同时生效，收回其中一条仍可能通过其他途径访问。安装和导出使用来源团队与固定版本。用 `agpm whoami` 核对账号。下架、隐藏或撤权不会删除本机文件。

**升级提醒**　已有资源保留原范围。原有有效链接、领取记录和已接受的团队授权继续覆盖全部在架及后续版本。待接受邀请仍须对方确认。下架单个版本不会终止整项授权。

## 用 CLI 管理已有资源的范围

资源所有者在浏览器确认设备权限后，可在终端逐项操作。每次登录会替换本机该市场的当前会话，需要同时发布时用 `agpm login --manage-access --publish`。仅有发布权限的设备不能改范围。

```sh
agpm login --manage-access
agpm access get team/demo
agpm access set team/demo --scope team
```

把 `team/demo` 换成来源团队和资源标识，不带版本。范围可选 `team`、`restricted`、`platform`，影响全部在架和后续版本。默认保留链接、个人及团队授权。加 `--revoke-all` 同时关闭所有链接、撤销个人授权、团队授权和待接受邀请，协作者保留。已有指定个人授权时，撤销全部分享需要 agpm 0.12.0 或更新版本。非交互需加 `--yes`，扩大到平台公开还须加 `--confirm-platform`，所有登录账号都可下载。若权限或版本发生变化，请重新查看后确认。旧市场请使用网页的「分享与权限 → 基础权限」。

## 分享和使用资源

- 在线编辑的草稿仅保存在当前浏览器标签页，按账号、归属团队和更新来源区分。会话过期后同账号可恢复。主动退出、换账号或关闭标签页前请另存重要内容。恢复新资源草稿时请重新选择使用范围。原版本已变化时可在新版更新窗口查看旧稿，手动合并。ZIP 和 Git 来源需要重新读取。
- 「个人筛选」可查我的收藏、最近使用、更新订阅、分享给我的和我领取的。最近使用包括打开详情，以及服务端收到的安装、更新、回退和验证成功记录。
- 在详情点「订阅更新」，有新版时到「消息中心 → 系统通知」查看。打开最新版后提醒消失。消息中心也汇总版本确认、团队申请、邀请和个人分享，进入时或手动刷新时更新。
- 「历史版本」可对比两版说明、正文或归档文件变化、引用和声明权限。切换「使用版本」保留所选 Agent、安装范围及手动填写的目录。已安装的 Skill、MCP 和 DSH 插件可复制维护提示语，在原安装环境检查、更新、回退或卸载。网页无法读取本机安装记录。

在「资源市场 → 发布资源 → 在线编辑」选择类型，填写标识、版本、标题和说明。可以直接粘贴正文、插入示例或从本地文本文件填入。「复制地址」生成整项资源的普通地址，接收人需要已有使用权。从市场列表或普通地址打开详情时，「概览」默认展示最新在架版本的更新说明。有多个在架版本时，可在「历史版本」按从新到旧的顺序查看旧版说明。切换「使用版本」会同时更新概览中的说明、正文、安装命令和 ZIP 下载。「复制固定版本链接」可让有权限的人打开指定版本，下架后不会自动改用新版。正文可直接复制、导出 Markdown 或下载带清单的 ZIP。使用 `agpm export data/demo-role@1.0.0` 可将校验过签名和摘要的正文输出到标准输出。Skill、MCP 和 DSH 插件使用 `agpm install` 安装。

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

智能体、工作流和智能体团队可选填 `references`，最多引用 50 个本团队已发布的资源，每个标识只能选择一个版本。平台在提交和发布时检查引用。ZIP 保存引用清单，引用的内容需单独获取。平台不执行工作流或自动部署智能体。

## 让 Agent 上传本地 Skill

把技能目录和市场首页地址发给 Agent 即可。首页正文和登录页均提示先在本机运行 `agpm --version`。Agent 可直接读取同一市场的 [`/llms.txt`](agpm/web/llms.txt)，缺少合适版本时再通过 `/api/client` 选包、校验 SHA-256 并安装。读取指南和下载客户端无需网页登录。

用 `agpm whoami --market 市场地址` 核对账号和团队。需要注册或发布授权时，由你在本机终端核对公钥、运行 `agpm login --market 市场地址 --publish` 并确认设备。指定团队和可见范围后，Agent 为每个 Skill 分别准备清单和 ZIP，逐个执行 `agpm push` 并报告结果。详见[发布与更新插件](#发布与更新插件)。

## 直接下载独立客户端

在登录页点「下载客户端」，或登录后打开「客户端」，确认运行 agpm 的平台。支持 macOS Apple Silicon、Windows x64 和 Linux x64（glibc，CI 使用 Ubuntu 22.04）。浏览器可能隐藏架构，远程开发时请选择实际运行命令的系统。独立版包含 Python 和客户端依赖，无需安装 Node.js、npm 或访问公网包仓库。插件本身可能有额外的运行要求。

- **复制安装命令**。在 macOS / Linux 终端或 Windows x64 PowerShell 执行。使用系统 curl 下载，校验 SHA-256 后放在用户目录 `~/.local/share/agent-hub/bin/<版本>-<摘要前缀>/`，仅更新当前终端 PATH。新终端请复制页面的 PATH 命令。再次执行会核对已有文件，冲突时停止。
- **直接下载**。请从可信市场取得文件并核对 SHA-256（macOS 用 `shasum -a 256`，Linux 用 `sha256sum`，PowerShell 用 `Get-FileHash`）。放到固定的 PATH 目录，改名为 `agpm` 或 `agpm.exe`，macOS / Linux 执行 `chmod 700 agpm`。运行 `agpm --version`、`agpm doctor`，按弹窗提示注册市场并登录。系统若拦截未公证或未签名程序，请联系管理员。
- **更新与回退**。重新复制安装命令即可并存新旧版本。切换 PATH 可回退。MCP 绑定引用安装时的绝对路径，迁移时用新版本运行 `agpm configure` 并复查注册。确认没有引用后再删除旧版本目录。Windows MCP 需要插件提供 `windows-amd64` 的 .exe 入口，秘密输入由系统凭据管理器保存。

### Linux 在线升级

按 [Linux 单机部署指南](deploy/README.md) 一次性配置 GitHub 签名发布和 systemd 升级器。之后推送 main 并通过 CI 即生成可用构建。超管在「系统设置 → 系统升级」查看版本、提交和历史，确认后升级或切回上一运行环境。默认每 6 小时检查，未接入的实例保持原有部署方式。

### 部署包含三平台客户端的服务端

CI 的 `client` 任务分别在三种系统构建并测试独立客户端，`distribution` 汇总为 `agent-hub-server` 制品。下载其中的 wheel，安装到服务端环境并重启。也可在各目标系统用 Python 3.13 执行以下命令，构建过程不依赖 GitHub。

```sh
python -m pip install '.[standalone]'
python scripts/build_client.py
```

将三个系统生成的 `dist/clients/` 内容（可执行文件及同名 .sha256）汇总在同一受信目录。源码部署默认读取 `dist/clients/`。在服务端构建目录执行 `AGPM_BUNDLE_CLIENTS=dist/clients python -m pip wheel --no-deps --wheel-dir dist .` 将三平台客户端打入 wheel，缺少任一版本或摘要不匹配时构建失败。普通 wheel 仍只内置 npm 客户端。任一部署都可用 `AGPM_CLIENT_DIR` 指定外部只读目录替代默认目录，允许只部署部分平台。添加、更新或撤回文件后重启服务，重新打开页面。

服务端启动时校验版本化文件名、架构和 SHA-256，并在内存中保留有效文件。公开接口 `GET /api/client` 的 `platforms` 按 `darwin-arm64`、`windows-amd64`、`linux-amd64` 列出可用版本，下载路径为 `/api/client/download/<平台>`。`npm` 字段包含 npm 包的签名描述及 SHA-256。原有 `available` 和 `/api/client/download` 仍指 npm 包。市场对每项 descriptor 按 `agpm.package.canonical` 编码签发 Ed25519 签名（signature 为 Base64），可用管理员提供的公钥独立核验。复制命令仅校验页面给出的摘要，请使用可信 HTTPS 或受信 Tailnet。部署目录应仅由发布者写入。系统级 Developer ID、公证、Authenticode 需另行配置，若给可执行文件签名，须在打包前重新生成摘要。

## 通过 npm 安装客户端

支持 macOS 和 Linux，需要 Node.js 18+、Python 3.11+、venv 和 pip。首次运行时会从 PyPI 安装客户端依赖，后续命令复用独立环境。可设置 `AGPM_PYTHON` 指定 Python 解释器。

从团队市场的「客户端」入口选择 npm 并下载客户端包，在下载目录执行以下命令。把市场地址和签名公钥替换为管理员提供的值。

```sh
client="$HOME/.local/share/agent-hub/client"
mkdir -p "$client"
cp ./agent-plugin-market-0.16.0.tgz "$client/"
npm install --prefix "$client" --save --ignore-scripts --no-audit --no-fund "$client/agent-plugin-market-0.16.0.tgz"
export PATH="$HOME/.local/share/agent-hub/client/node_modules/.bin:$PATH"
export AGPM_ORIGIN=https://market.example.org
export AGPM_SIGNING_KEY='<管理员提供的 Ed25519 公钥>'
agpm doctor
agpm login
```

保留安装目录和包。新终端需重新执行上面的 `export PATH`，也可将该行加入 `~/.zshrc` 或 `~/.bashrc`。首次运行可通过 `PIP_INDEX_URL` 指定可信镜像。离线环境请预备当前系统和 Python 版本所需的全部依赖包，设置 `PIP_NO_INDEX=1` 和 `PIP_FIND_LINKS` 指向依赖目录。

Wheel 内置同版本客户端。源码部署优先使用 `agpm/web/` 或 `dist/` 内的同版本包，缺失时按 package.json 的文件清单自动打包，重启后刷新。可用 `AGPM_CLIENT_TARBALL` 指定同版本文件。服务端可通过 `AGPM_PIP_INDEX_URL` 向用户公开无凭据的 HTTPS 镜像地址，请勿在路径中包含令牌。部署后的在线文档位于 `/guide.html`。

## 查询客户端用法

从 0.2.12 起，运行 `agpm help` 查看流程，运行 `agpm help install` 或 `agpm help market add` 查看参数、示例和排错建议。旧版使用 `agpm --help`、`agpm install --help` 和 `agpm market add --help`。请先替换示例值，启动 MCP 前需单独获得用户同意。

Agent 可用 `agpm help --json` 读取完整命令树，或用 `agpm help install --json` 只读一个命令。标准输出为单个 JSON 对象。`schema_version` 为 1，`version` 为客户端版本，`commands` 按子命令名称索引，`arguments` 列出位置参数和选项。未知主题退出码为 2。查询帮助无需登录，npm 首次启动仍会初始化 Python 依赖。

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

## 让 Agent 搜索并使用资源

市场和客户端升级到 0.10.0 后，普通登录即可搜索。默认搜索当前市场中账号能使用的最新在架版本，包含已领取和跨团队授权的资源，即使配置了默认团队也会跨团队搜索。指定 `--tenant data` 可限定来源团队。关键词、类型和标签可以组合，省略关键词可以浏览。多次指定 `--tag` 要求全部精确匹配。

```sh
agpm search SQL --market work --type skill --tag 大数据 --tag 测试 --json
agpm search --market work --tenant data --type prompt --json
```

`--json` 返回数组，未命中时为 `[]`。Agent 按用途、来源和描述选择结果，沿用同一市场和返回的 `ref`（来源团队/资源名@版本）。`action` 为 `install` 时先预演，核对目标 Agent、范围与权限，获得安装授权后再安装。为 `export` 时直接导出文档。下列坐标和 Agent 请替换为实际值。

```sh
agpm install data/sql-check@1.2.0 --market work --agent codex --dry-run
agpm install data/sql-check@1.2.0 --market work --agent codex --yes
agpm export data/test-plan@1.0.0 --market work
```

搜索不会下载或运行资源。安装和导出会重新校验授权、签名和摘要。资源已下架或权限已撤销时，重新搜索并核对来源。MCP 需要的敏感信息由用户在本机输入，启动握手前另行确认。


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

打开 [市场](http://127.0.0.1:8000)，分别用两个账号登录一次。用 alice 创建 `data` 团队，填写自己为首位管理员，将 reviewer 添加为发布者。两人均可创建自己的资源，校验通过后直接发布。已发布条目会出现在市场。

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

在 Skill 或 MCP 详情中点击「复制 Agent 安装提示语」，粘贴到当前 Agent 的对话里。默认范围为「个人全局」。仅限项目使用时，复制前选「当前项目」，在目标项目里发起对话。提示语会固定市场、团队和版本，指导 Agent 核实接入方式、预演安装、检查插件中的绝对路径和失效引用并验证修复。也可展开「手动安装」，填写目标 Agent 标识或留空在终端选择，再复制命令。

无需手动全局安装。Agent 可在用户目录准备客户端，MCP 启动时会继续使用它。安装提示语需要 agpm 0.2.5 或更高版本。规则、智能体、工作流和智能体团队详情支持「复制 Agent 接入提示语」，包含正文及直接引用的指定版本。已下架或撤销的引用会阻止生成接入提示语。

### 托管 DeepSeek Harness 插件

从 0.13.0 起，可从 Git 或 ZIP 导入根目录含 `plugin.json` 的 DSH 项目。[清单示例](agpm/web/guide.html#dsh)和 [AI Workflow 打包工具](examples/ai-workflow/README.md)演示了如何将项目服务、看板、内嵌查看器和共享代码放在同一版本里。工作流文档仍用于分享操作步骤与引用。

- 在 `type: "dsh"` 的清单内，`dsh.plugins` 每项用 `path` 指定包目录（根目录用 `.`），`name` 和 `version` 对应包内 package.json。按需填写 `requires` 依赖的包名和 `optional` 可选包名。必需依赖必须随包提供且无环。可选声明仅用于提示。`embedded: true` 的组件随包提供文件，跳过原生注册。每个注册包需提供 DSH 入口和 `dsh.bundle.patch`。
- `dsh.files` 列出额外的必需文件。导入保留目录结构，包括嵌套资源，排除隐藏路径、依赖目录和常见缓存等。它会分发清单之外的文件，发布前请逐项核对，勿上传任务、配置或凭据。请预先打包运行依赖。市场静态检查清单、入口和文件，不执行插件或解析 patch 的运行效果。
- 在详情选择 Desktop 或 Web。仅支持个人范围，每个配置分别维护。使用 DSH_HOME 或默认主目录下的 .dsh。macOS Desktop 优先使用应用内置命令，其他情况从 PATH 查找 dsh，也可用 AGPM_DSH_BIN 指定可信命令的绝对路径。Desktop 请先初始化一次。

```sh
agpm install data/ai-workflow@4.0.0 --agent dsh --scope user --dsh-profile web --dry-run
agpm install data/ai-workflow@4.0.0 --agent dsh --scope user --dsh-profile web
agpm verify data/ai-workflow --agent dsh --scope user --dsh-profile web
```

预演会在内存中校验归档并检查声明的 Node.js 和 Python 版本、同名冲突及已有安装。DSH 插件可以宿主身份运行代码，请先核对来源并保存工作，退出对应应用或 Web 进程再确认变更。客户端按依赖顺序向 DSH 提交注册请求，链接到同一份受管目录。宿主决定加载顺序，插件需能等待依赖服务就绪。验证和统计只确认受管文件与原生注册。请重启 DSH 检查宿主服务、插件启用和实际功能。

将安装命令中的 `install` 换成 `inspect`、`update`、`rollback` 或 `uninstall`，去掉版本号并保留原配置。更新支持 `--dry-run`，回退会重新校验上一版的使用权和摘要。遇到本机修改或已有同名插件时停止，不会接管原安装。操作中断后核对原配置并重试原命令，客户端会尝试恢复已登记版本。首次安装中断后已无法取包，或卸载中断且列表没有记录时，可用原团队、标识和配置执行不带版本号的 `uninstall` 清理本次安装。卸载仅移除受管注册和文件。

### 给新 Agent 安装

`--agent` 接受自定义标识，例如 `antigravity`、`dsh` 或 `my-agent`。用小写字母或数字，单词之间可加连字符，最长 64 个字符。标识用于本机维护和安装统计。`agpm doctor` 仅探测内置适配的 Codex 和 ZCode。新 Agent 无需在市场登记，先核对其支持的资源类型和范围。

- **个人通用 Skill** 在详情页选择「个人通用」，或运行 `agpm install team/demo --scope user --agent universal`（替换团队和技能名）。只安装一份到 `~/.agents/skills/demo`，支持该目录的 Agent 可跨项目读取。更新、回退和卸载沿用 `--scope user --agent universal`。已有同名安装请用 `agpm list --all` 查看原标识并沿用。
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
- **npm 客户端** Python 升级后先执行 `agpm doctor` 刷新稳定启动入口。旧版安装的 MCP 可用 `agpm configure data/catalog` 重新填写变量并更新启动路径。注册市场时由用户在终端核对公钥，登录时在浏览器确认设备和权限。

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

## 发布与更新插件

首次运行 <code>agpm login --publish</code> 打开默认浏览器。浏览器已登录时请核对终端设备码、账号和权限、确认一次，CLI 通过本机随机端口接收一次性校验信息并向市场换取会话。本机回调超时后，0.2.10 服务端与客户端会提示改用新的手动设备码。也可使用 `agpm login --publish --no-browser`，手动输入 5 分钟有效的设备码。仅安装时可省略 `--publish`。

网页与 CLI 会话分别在连续 30 天未使用后过期，使用时自动续期。个人菜单「已授权设备」可以撤销 CLI 会话。旧版提交授权仍只能提交已有资源，需重新授权一次才能创建和直接发布。

使用 agpm 0.2.13 或更新版本。非交互首次创建须指定 `--access platform|team|restricted` 中的一项，从 0.12.0 起交互默认 `team`。更新平台公开资源用 `--access platform` 确认。已有有效分享链接、个人授权、团队授权或待接受邀请时，更新也须用 `--access` 确认当前范围，新版会继承分享。不支持 `--access` 的旧客户端新建仍为本团队，更新公开资源需要升级。发布者和团队管理员可以从网页或 CLI 首次创建资源，提交人成为所有者。第一次发布准备好清单和 ZIP 后执行

```sh
agpm login --publish
agpm push data/glossary --access team --manifest plugin.json --bundle glossary-1.0.0.zip
# 更新时递增清单版本并指定原版本
agpm push data/glossary@1.1.0 --base-version 1.0.0 --release-notes "补充常用术语和用法示例" --manifest plugin.json --bundle glossary-1.1.0.zip
```

首次发布可选填更新说明。更新已有资源时，网页和 CLI 均须提供本次更新说明（最多 2000 字），与资源的长期功能描述分开。说明随版本一起签名，对所有有权使用该版本的人可见，请勿填写敏感信息。更新前请将发布客户端升级至 0.4.0 或更高版本。

所有者提交后直接签名发布。所有类型的资源都支持协作者。所有者打开「资源市场 → 我管理的 → 资源名称 → 协作者」，输入已登录过市场且未停用的平台账号，可跨团队添加，来源团队的只读审阅者除外，点「添加协作者」。同一页可以移除。协作者可以查看历史和待审归档，从详情「⋯ → 从此版本更新」或 CLI 提交升级，由所有者确认发布或驳回。升级前留存的待审版本同样由所有者处理。登记源仍限发布者和管理员。移除授权、退出团队或改为只读审阅者后，旧设备也会失去相应权限。

添加首位协作者前，所有者需处理未记录原版本的历史提交。每个资源一次只接受一个待确认升级，每名提交人在同一团队最多积压 50 个待确认版本。共同维护时双方必须提供实际开发所基于的版本。无可用版本时填 `--base-version none`。提交和确认发布时核对当前最高可用版本，冲突返回 409。原版本已变化时，所有者驳回提交，协作者合并后换新版本号重试。

所有者和管理员可下架或撤销单个版本。管理员还可隐藏整个资源，阻止全部版本展示、下载和新发布。恢复可见时只恢复隐藏前在架的版本。来源团队成员可在详情「评论」中评论平台公开或本团队资源，作者或团队管理员可删除。「最受欢迎」按有权查看的来源团队近 30 天安装人数去重排名，同分按资源标识排序，无法查看安装统计的资源排在后面。

### 永久删除插件或版本

只有仍具备来源团队发布者或管理员角色的现任所有者可删除。资源被管理员隐藏时需先恢复。在「版本管理」中，点某一行的「查看 → 删除此版本」可单独删除，资源标题栏的「删除整个资源」会删除所有版本，包括待确认提交。最后一个版本只能通过整项删除移除。

服务端和 CLI 从 0.16.0 起支持删除。先核对市场和账号，在浏览器中单独授权删除，再按需选择一条删除命令。

```sh
agpm login --delete
agpm whoami
agpm delete team/demo@1.2.0   # 仅删除指定版本
agpm delete team/demo --all   # 删除整个资源
```

非交互执行须加 `--yes`。登录会替换当前市场会话，需要同时发布或管理范围时可组合 `--publish` 和 `--manage-access`。权限或版本变化后，请重新核对目标。

删除会永久移除市场归档，已安装的本机副本不变。固定版本链接和引用失效，普通地址指向剩余最高在架版。删除单版保留分享。整项删除同时清除评论、标签、收藏、订阅和协作者，并终止全部分享。审计和历史统计保留。只有删除时的所有者可在原团队重建同名资源，类型必须保持一致，需重新设置权限。版本号不可复用，且须高于历次已发布版本。

## 认证提供方与部署

- 公司 SSO 通过 `AGPM_SSO_HOST` 启用。填 SSO 主机名或主机加端口，市场以 HTTPS 请求 `/api/login`。
- Linux DO Connect 通过 `AGPM_LINUXDO_CLIENT_ID` 和 `AGPM_LINUXDO_CLIENT_SECRET` 启用。在 [Linux DO Connect](https://wiki.linux.do/Community/LinuxDoConnect) 注册回调 `https://<市场域名>/api/auth/linuxdo/callback`，并设置同一 HTTPS `AGPM_ORIGIN`。可与公司 SSO 并用。管理员以 Linux DO 的稳定账号标识 `linuxdo:<id>` 添加成员，市场顶部会显示该标识。
- Linux DO 的 `AGPM_LINUXDO_BACKCHANNEL` 默认使用 `primary`。服务器无法访问主域名时，可设为 `alternate`，让令牌交换和用户资料请求走[官方备用接口](https://linux.do/t/topic/1144530) `connect.linuxdo.org`。浏览器仍访问 `connect.linux.do`，回调地址不变。配置不接受自定义域名，切换后需重启对应服务。
- GitHub 使用独立的 [OAuth App](https://github.com/settings/applications/new)，回调为 `https://<市场域名>/api/auth/github/callback`。同时配置 `AGPM_GITHUB_CLIENT_ID` 和 `AGPM_GITHUB_CLIENT_SECRET`。登录使用 PKCE S256，只需公开个人资料。若已有应用授予过其他权限，请新建仅用于登录的应用。使用稳定的 `github:<数字 ID>` 管理成员。
- 两家 OAuth 可同时启用。将 `AGPM_ORIGIN` 设为实际 HTTPS 站点根地址，通过仅服务账号可读的环境文件加载凭据。反代保留 Origin，关闭回调查询参数日志。新账号须由管理员授权才能访问团队资源。
- 多个入口共用同一库时，公网进程另设 `AGPM_AUTH_REALM=public`，不要加载内网试用账号。不同值隔离网页会话、设备授权、OAuth 登录请求和分享链接。账号、角色、已领取的资源授权和签名身份仍然共享。内网可不设此项以保留已有会话。更换值后需重新登录、重新生成链接，恢复旧值可能让未过期的旧凭证重新生效。所有入口要使用兼容的应用版本，升级和备份时统一停写。
- 各登录适配器返回 `Identity(provider, subject, handle, label)`。`provider + subject` 在 `identities` 表中映射到本地用户，显示名仅用于展示。适配器实现账号密码校验，或 OAuth 跳转和回调校验，再注册到 [agpm/auth.py](agpm/auth.py)。会话、市场权限和 CLI 设备授权由市场统一管理，同名账号不会自动合并。
- 部署时关闭本机试用账号，通过 HTTPS 反向代理访问。配置 `AGPM_SUPER_ADMINS` 为逗号分隔的本地账号标识。先让首位管理员登录，再创建团队。用 `uvicorn agpm.server:app --no-access-log` 启动，反向代理同样关闭 OAuth 回调的查询参数日志。
- 单机部署用一个应用进程和持久化 `AGPM_DATA`。数据库含私有制品和账号会话。签名私钥默认保存在 `AGPM_DATA/signing.key`，以运行用户身份单独保管和备份。正式部署可通过 `AGPM_SIGNING_KEY_FILE` 指向当前用户独占的 32 字节 Ed25519 原始私钥文件，权限 0600 或 0400。首次升级自动迁移旧库密钥，公钥不变。历史备份和日志文件仍可能包含旧密钥，仍须保护。恢复数据库时一并恢复匹配的密钥。
- 反代部署时，在 Uvicorn 用 `--proxy-headers --forwarded-allow-ips` 指定实际可信反代地址，并让代理覆盖客户端地址头。普通 JSON 请求上限 64 KiB，归档最大 32 MiB。每账号每分钟最多提交 30 次、上报 120 次，每团队最多保留 50 个待审版本。
- 所有者可在「版本管理 → 查看」转让资源给本团队管理员或发布者。所有者失去发布者或管理员角色后，不能再操作资源。团队管理员可填写原因代为转让、驳回待确认提交，也可在隐藏期间下架或撤销个别版本。平台管理员可在「系统设置 → 团队管理」填写原因补充管理员。两种操作均记录审计。个人菜单可撤销已授权的 CLI 设备。

## 图形化发布与维护

登录页和市场首页都可打开[发布与维护指南](agpm/web/guide.html)。在市场点击「发布资源」，选择 Git 仓库、上传 ZIP 或登记源，读取后选资源目录。Skill 从 SKILL.md 自动填写，MCP 和 DSH 插件从 plugin.json 读取。首次创建和所有者更新均直接发布，协作者提交由所有者确认。更新时从版本管理复用来源，调整版本号后重新提交。

## 配置 Git 导入源

- 公开仓库使用 HTTPS 地址，默认支持 github.com 和 gitlab.com。可用 `AGPM_GIT_HOSTS` 增加受信任的 Git 主机，逗号分隔，按需包含端口。仅登记由运维控制的地址。服务端需安装 Git，使用浅拉取并固定提交，导入超时 120 秒。

- 用管理员维护的只读镜像同步 GitHub 或 Gitea，或者登记服务器已有仓库。示例 `AGPM_SOURCES='{"data-skills":{"tenant":"data","repo":"/srv/agpm/data-skills.git","ref":"refs/heads/main","path":"skills/glossary"}}'`。导入时把 ref 固定到 commit，归档选定目录。发布者通过浏览器提交制品清单。服务器上的 ZIP 可从管理机器上传。

## 构建与测试

已提供 [GitHub Actions 测试工作流](.github/workflows/ci.yml)，安装包可用 `python -m pip wheel --no-deps --wheel-dir dist .` 构建。使用 `mkdir -p dist && npm pack --pack-destination dist` 在 dist 目录构建客户端包。把实例数据库、私有制品、公司配置及 OAuth 密钥留在部署环境。

## 范围与验证

试点实现选用 Python CLI、FastAPI、SQLite 和同源静态 Web。发布时执行结构校验和签名，数据库保留版本与操作记录。PostgreSQL/S3 分离部署、隔离导入 Worker、自动扫描、远程 MCP 和其他 Agent 的自动适配仍在后续设计范围。当前撤销截断后续下载和回滚，已落地的本机副本需手动处理。

运行 `python -m unittest discover -s tests -v` 验证所有者和协作者推送、所有者确认、OAuth 回调防重放、评论、热门排序、团队隔离、设备授权、安装、回退、握手和下架后的下载拦截。

[产品设计](docs/product.md) · [系统设计](docs/architecture.md) · [原型](docs/prototype.html)
