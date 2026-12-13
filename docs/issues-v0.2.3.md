# 问题排查与解决方案 · 无客户端（Clientless）引导与 Agent 自动安装审计（v0.2.3）

本文针对 v0.2.3 新增及重构的**「让 Agent 自动准备客户端并安装/适配 MCP、Skill 与组合资源」**功能（`setupPrompt` 免全局安装引导、`installPrompt`、`integrationPrompt`、`agpm adapt / inspect / configure --set`、`bin/prepare.py` 启动器链路）进行全链路代码审查与真机沙箱实测，重点回答**「当用户本机未安装 `agpm` 客户端时，能否正常完成插件安装」**，并给出具体修复方案。

> 前序审计记录见 [issues.md](issues.md)（v0.2.1）与 [issues-agent-install.md](issues-agent-install.md)（v0.2.2）。

## v0.2.4 核实与修复

以下审计正文保留 v0.2.3 的行为。当前用法见 [安装客户端](../README.md#通过-npm-安装客户端)。

| 编号 | 处理结果 |
| --- | --- |
| B-01、B-02 | 源码缺包时按清单生成，Wheel 内置客户端。提示语检查可用性，指定版本化文件名并对 Tailnet 地址绕过代理。 |
| B-03 | 在用户目录保留安装包和 npm 依赖记录。注册、登录前明确设置 PATH，文档说明如何持久化。 |
| B-04 | 探测版本化 Python 和 Homebrew 路径，保留初始化诊断和进度。支持可信镜像和本机离线依赖目录，未将跨平台 Python 依赖打入客户端。 |
| B-05 | 已发布资源的签名描述和制品接口可供 CLI 使用。新增 agpm export 校验后输出正文，保留浏览器审核权限。MCP 非交互验证仍需先征得启动同意。 |
| B-06 | configure --set 复用密钥引用，完整交互重配仍可更换密钥。 |
| B-07 | 模板明确目标占位符。保留 Skill 不增删文件的限制并写入提示语。按所选子目录识别脚本执行位。 |

---

## 1. 核心结论：用户未安装客户端时，能否正常完成 Plugin 安装？

**结论：仅在“服务端已手工预构建匹配版本的 `.tgz` + 用户机器默认 `python3` ≥ 3.11 + 直连公网 PyPI 畅通 + Agent 放开主目录与外网沙箱”的理想条件下可跑通单次安装；在常规部署与真实用户机器上存在 5 个断链点，且安装完成后用户在自己终端会遇到 `agpm: command not found` 或客户端被 `npm` 误删的问题。**

按执行先后顺序，未安装客户端时的逐环节实测结果如下：

| 阶段 | 执行动作（按 `setupPrompt`） | 实测状态 | 阻断 / 隐患原因 |
| --- | --- | --- | --- |
| ① 下载客户端包 | 从 `${origin}/api/client/download` 下载 `.tgz` | **有条件阻断** | 源码/Wheel 部署默认无 `dist/agent-plugin-market-0.2.3.tgz`，接口返回 `404`；回退文档 `guide.html#install` 指向 `npm install -g git+https://github.com/...#main`（需全局权限、需外网 GitHub、且远端 `main` 版本可能落后于 `0.2.3`）。此外 URL 末尾无 `.tgz`，Agent 若用 `curl -O` 保存为 `./download` 会触发 `npm ENOTDIR` 报错；Tailscale 下 `curl` 未加 `--noproxy` 会被本机系统代理拦截。 |
| ② 用户目录安装 | `npm install --prefix "$HOME/.local/share/agent-hub/client" --no-save --ignore-scripts ./包.tgz` | **存在高危隐患** | 1) Agent 默认工作区沙箱禁止写 `~/.npm` 缓存与 `~/.local/share`（直接退出码 `255`）；<br>2) **实测 `--no-save` 不生成 `package.json`**，`agent-plugin-market` 被 npm 视为游离包（extraneous），后续在该目录做任何其他 `npm install --no-save` 都会**自动清理删除 `agpm`**，导致已装好的 MCP 全部失效。 |
| ③ 首次初始化 Python 依赖 | 运行 `agpm whoami` 触发 `bin/agpm.cjs` → `bin/prepare.py` | **高频阻断** | 1) **macOS 默认 `/usr/bin/python3` 为 3.9.6**：实测即便 `PATH` 中有 `python3.11`/`3.13`，`agpm.cjs` 只调 `"python3"` 直接失败；<br>2) **必须直连公网 `pypi.org`**：内网/离线环境 100% 失败；国内弱网实测下载 `cryptography` 等耗时 >3 分钟且 `--quiet` 无输出，极易触发 Agent 命令工具（30~120 秒）超时被杀；<br>3) Ubuntu 缺 `python3-venv`（`ensurepip`）或沙箱拦截 `~/.local/state/agpm` 时，`agpm.cjs` 统一误报“需要 Python 3.11+、venv 和 pip”。 |
| ④ 用户终端注册与登录 | Agent 把 `agpm market add` 与 `agpm login` 发给用户在终端执行 | **易报错 / 后续断链** | 提示语底部的两行命令本身未拼接 `export PATH="$HOME/.local/share/agent-hub/client/node_modules/.bin:$PATH"`（也未传递 `AGPM_PYTHON`）。且该目录未写入用户永久 `PATH` 或 `~/.local/bin`，**对话结束后用户在终端执行 `agpm list / update / verify / uninstall` 全部报 `command not found`**（或命中旧版全局 `0.2.1` 导致 `adapted_files` 校验失败）。 |
| ⑤ 插件安装、适配与接入 | 执行 `install` / `configure` / `adapt` / `integrationPrompt` | **部分场景阻断** | 1) 含 `secret` 的 MCP 由用户在终端装好后，Agent 仍无法在非 TTY 用 `agpm configure --set KEY=VAL --yes` 修改非敏感路径（仍报需交互终端），且用户在终端跑 `configure --set` 会**清空已存密钥强制重输**；<br>2) **组合资源 `integrationPrompt`** 让 Agent 读取 `/?resource=...` 获取被引用文档（如 `RULE.md`），但该地址返回空 SPA HTML，`/document` 接口对 CLI 令牌返回 `403 请使用浏览器`，CLI 也无导出命令，**100% 无法读取**。 |

---

## 2. 问题总览与优先级矩阵

| 编号 | 级别 | 类别 | 涉及模块 | 问题简述 |
| --- | --- | --- | --- | --- |
| B-01 | P0 | 无客户端下载断链 | `agpm/server.py`、`agpm/web/market.js`、`guide.html` | `/api/client/download` 依赖手工预构建同版本 `.tgz`（否则 404），`setupPrompt` 未检查 `available`；回退文档 `guide.html#install` 仍用 `npm install -g git+https://...#main`，违背免全局安装且内网/版本未同步时不可用 |
| B-02 | P1 | 下载命令脆弱性 | `agpm/server.py`、`agpm/web/market.js` | 下载地址 `/api/client/download` 无 `.tgz` 后缀且提示语未给精确命令，Agent 用 `curl -O` 保存为 `download` 时 `npm install` 报 `ENOTDIR`；Tailscale 地址下 `curl` 缺少 `--noproxy` |
| B-03 | P0 | 客户端持久化与 `PATH` | `agpm/web/market.js` | `npm install --no-save` 不写 `package.json`，后续 npm 操作会当作游离包误删 `agpm`（破坏已装 MCP）；临时 `export PATH` 未落盘，导致对话后用户终端 `agpm` 不可用或与旧版全局 `agpm` 冲突 |
| B-04 | P0 | Python 首次引导失败 | `bin/agpm.cjs`、`bin/prepare.py` | macOS 默认 `python3`（3.9）未自动回退探测 `python3.11+`；首次运行强依赖公网 PyPI 且 `--quiet` 静默耗时易触发 Agent 工具超时；错误统一被 `agpm.cjs` 掩盖为“需要 Python 3.11+” |
| B-05 | P0 | 组合资源接入断链 | `agpm/web/market.js`、`agpm/server.py`、`agpm/cli.py` | `integrationPrompt` 让 Agent 读取 `/?resource=...` 获取被引用的 `rule/role/prompt` 等文档，但 SPA 链接无正文、`/document` 拒绝 CLI Token（403）、CLI 无导出子命令，Agent 完全无法获取被引用文档；且引用 MCP 的 `verify` 漏了 `--yes` |
| B-06 | P1 | MCP 混合变量适配阻断 | `agpm/cli.py` | 含 `secret` 的 MCP 安装完成后，Agent 无法用 `agpm configure --set KEY=VALUE --yes` 非交互更新非敏感路径变量；用户在终端执行 `configure --set` 还会删除钥匙串已有密钥要求全部重输 |
| B-07 | P2 | 细节与边界缺陷 | `agpm/web/market.js`、`agpm/cli.py`、`agpm/package.py` | 命令模板未显式放 `--agent` 占位符易被模型漏补；`agpm adapt` 禁止在 Skill 目录内新增本地配置文件；子目录导入 `select_folder` 在服务端归档中漏标 Windows/`writestr` 脚本可执行位 |

---

## 3. 详细问题分析与解决方案

### B-01：服务端未手工打包时 `/api/client/download` 返回 404，且回退链路失效（P0）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 978–999 行；[agpm/web/market.js](../agpm/web/market.js) 第 698 行；[agpm/web/guide.html](../agpm/web/guide.html) 第 40–45 行
- **问题分析**：
  1. `client_package()` 仅查找 `agpm/web/agent-plugin-market-<__version__>.tgz`、`dist/agent-plugin-market-<__version__>.tgz` 或 `AGPM_CLIENT_TARBALL`。但 `dist/` 被 `.gitignore` 忽略，`pyproject.toml` 构建 Python Wheel 时也不包含 `dist/` 或 `.tgz`。只要运维升级服务或按 `README.md` 源码启动时未额外执行 `npm pack --pack-destination dist`，`/api/client/download` 必定返回 `404`。
  2. `client()` 弹窗会先查 `/api/client` 的 `available` 字段，而 `setupPrompt()` 完全未检查，无条件指示 Agent 去下载 `/api/client/download`。
  3. 下载 404 后回退到 `guide.html#install`，该节命令却是 `npm install -g git+https://github.com/DeanWanghewei/agent-plugin-market.git#main`：一是 `-g` 全局安装无权限，二是内网/Tailnet 机器往往不通 GitHub，三是远端 GitHub `main` 分支版本未必与当前私有市场实例一致（例如本地开发/灰度期间远端仍为 `0.2.1`，装完仍不满足 `>= 0.2.3`）。
- **解决方案**：
  1. **服务端内存动态打包兜底（零运维依赖）**：客户端 npm 包仅由 7 个纯文本小文件（`package.json`、`pyproject.toml`、`bin/agpm.cjs`、`bin/prepare.py`、`agpm/{__init__,cli,network,package}.py`，压缩后约 18 KiB）组成。在 `pyproject.toml` 中将 `bin/*`、`package.json`、`pyproject.toml` 纳入包数据，当 `client_package()` 未找到外部 `.tgz` 时，由服务端用标准库 `tarfile`（`mode="w:gz"`，挂载 `package/` 前缀）一次性在内存或 `ROOT / CLIENT_NAME` 生成并缓存客户端 `.tgz`，确保任何部署形态下 `/api/client/download` 永远 `200` 可用且版本 100% 与服务端一致。
  2. 在 `guide.html#install` 中同步补充无需 root 权限的用户目录 `--prefix` 安装示例。

---

### B-02：下载 URL 无 `.tgz` 后缀触发 `npm ENOTDIR`，且缺少 Tailscale 绕过代理参数（P1）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 993–998 行；[agpm/web/market.js](../agpm/web/market.js) 第 698 行
- **实测复现与根因**：
  1. 下载路由路径为 `/api/client/download`（无 `.tgz` 扩展名），提示语用自然语言描述：`从 .../api/client/download 下载客户端包到临时目录，执行 npm install ... ./客户端包.tgz（替换为实际文件名）`。实测当 Agent 使用 `curl -fsSLO .../api/client/download` 下载时，落地文件名为 `./download`（无扩展名），紧接着执行 `npm install ... ./download` 会被 npm 当作目录解析并直接报错：`npm error code ENOTDIR: open .../download/package.json`。
  2. `agpm` CLI 内部访问 Tailscale `100.64.0.0/10` 地址时专门通过 `ProxyHandler({})` 绕过了本机系统代理，但未安装客户端前 Agent 使用 `curl` 下载客户端包时若机器开着 Clash/Surge 等 `HTTP_PROXY`，请求 `http://100.64.x.x:...` 会走代理失败。
- **解决方案**：
  1. 服务端同时提供带 `.tgz` 后缀的路由（如 `@app.get("/api/client/{filename}.tgz")` 或 `/api/client/agent-plugin-market.tgz`，保留 `/api/client/download` 兼容）。
  2. `setupPrompt()` 不再让模型自由发挥下载方式，而是直接给出确定性的单行命令（Tailscale 下自动附加 `--noproxy '*'`，并为沙箱环境显式指定临时 npm 缓存目录避免 `~/.npm` 写权限报错）：
     ```sh
     curl -fsSL "https://.../api/client/agent-plugin-market.tgz" -o /tmp/agent-plugin-market.tgz
     npm install --prefix "$HOME/.local/share/agent-hub/client" --save --ignore-scripts --cache /tmp/agpm-npm-cache /tmp/agent-plugin-market.tgz
     ```

---

### B-03：`--no-save` 导致客户端易被 npm 清理删除，且临时 `PATH` 导致对话后用户终端不可用（P0）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 698–703 行
- **实测复现与根因**：
  1. **`--no-save` 游离包误删风险（已实测复现）**：在空目录执行 `npm install --prefix "$HOME/.local/share/agent-hub/client" --no-save --ignore-scripts ./pkg.tgz` 不会生成 `package.json`。实测一旦后续在该 prefix 目录再执行任何其他 `npm install --no-save`，npm Arborist 会把未记录在 `package.json` 中的 `agent-plugin-market` 判定为游离包直接删除，导致 `.codex/config.toml` / `.zcode/cli/config.json` 中指向该目录的 MCP 全部瘫痪。
  2. **临时 `export PATH` 断链**：
     - `setupPrompt` 底部的两行示例命令（`agpm market add ...`、`agpm login ...`）未直接内联 `export PATH=...`（一旦模型忘记拼接或用户直接从网页“预览提示语”复制这两行到终端，立即报 `command not found: agpm`；若 Agent 探测到了非默认 `AGPM_PYTHON` 也未传递给用户终端）。
     - 对话结束后，用户自己的新终端 `PATH` 中根本没有 `$HOME/.local/share/agent-hub/client/node_modules/.bin`，后续按文档执行 `agpm list`、`agpm update`、`agpm doctor` 或网页“手动安装”命令全部失败；若机器原本装有旧版全局 `agpm 0.2.1`，用户终端还会误调旧版 CLI，导致无法识别 `adapted_files` 而拒绝校验/卸载。
- **解决方案**：
  1. 去掉 `--no-save`（若目录无 `package.json` 先写入 `{"private":true}` 再执行 `npm install --prefix ... --ignore-scripts`），使客户端包受 `package.json` 正式保护并支持平滑覆盖升级。
  2. 若检测到 `$HOME/.local/bin` 在用户的 `PATH` 中（或提示用户选择），自动将 `$HOME/.local/share/agent-hub/client/node_modules/.bin/agpm` 软链到 `$HOME/.local/bin/agpm`；同时在 `setupPrompt` 发给用户的注册/登录代码块中**直接内联写出 `export PATH="$HOME/.local/share/agent-hub/client/node_modules/.bin:$PATH"`**（而非仅靠自然语言叮嘱模型）。

---

### B-04：未安装客户端首次运行时的 Python 解释器探测、公网 PyPI 依赖与报错掩盖（P0）
- **代码位置**：[bin/agpm.cjs](../bin/agpm.cjs) 第 7–14 行；[bin/prepare.py](../bin/prepare.py) 第 10–44 行
- **实测复现与根因**：
  1. **macOS Python 3.9 陷阱（已实测复现）**：macOS 系统自带 `/usr/bin/python3` 为 `3.9.6`。许多开发者通过 `uv`、`pyenv` 或 Homebrew 安装了 `python3.11` / `python3.12` / `python3.13`，但在非登录子进程或部分 `PATH` 顺序下 `python3` 仍指向 `3.9.6`。`agpm.cjs` 只硬编码尝试 `process.env.AGPM_PYTHON || "python3"`，实测即使同目录 `PATH` 下存在 `python3.11` 也会直接报错退出。
  2. **公网 PyPI 强耦合与静默超时**：客户端 `.tgz` 虽然从内网市场秒下，但 `prepare.py` 首次运行必须联网从公网 `pypi.org` 下载安装 `cryptography>=44`、`tomlkit>=0.13`、`keyring>=25`。在内网隔离环境或仅放行了市场域名的 Agent 沙箱中必定失败；在慢速网络下 `pip install --quiet` 静默无输出数分钟，极易被 Agent 的命令超时机制强杀。
  3. **错误原因被 `agpm.cjs` 一刀切掩盖（已实测复现）**：无论是沙箱拦截 `~/.local/state/agpm` 报 `PermissionError`、Ubuntu 缺少 `python3-venv`（`ensurepip`），还是无网连不上 PyPI，`agpm.cjs` 第 12 行都会在末尾追加报错 `agpm 需要 Python 3.11+、venv 和 pip，可通过 AGPM_PYTHON 指定解释器`，误导 Agent 反复折腾 Python 版本。
- **解决方案**：
  1. **自动探测高版本 Python**：在 `bin/agpm.cjs` 中当未显式指定 `AGPM_PYTHON` 时，依次探测 `["python3", "python3.13", "python3.12", "python3.11", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"]`，自动选取首个满足 `sys.version_info >= (3, 11)` 且含 `venv` 的解释器。
  2. **细分引导失败诊断码**：在 `prepare.py` 中分别捕获 `PermissionError`（提示放行 Agent 沙箱状态目录）、`ensurepip` 缺失（提示 Debian/Ubuntu 安装 `python3-venv`）、`pip install` 失败（提示检查网络代理或设置内网镜像 `PIP_INDEX_URL`），`agpm.cjs` 仅在确实找不到 Python 3.11+ 时才打印解释器提示；同时去掉 `pip install` 的 `--quiet`（保留精简进度输出到 stderr）防止 Agent 判定假死超时。
  3. **支持企业内网 PyPI 镜像下发**：允许服务端通过环境变量 `AGPM_PIP_INDEX_URL` 在 `/api/client` 及 `setupPrompt` 中下发团队内网 PyPI 镜像地址（或可选离线 wheelhouse 包），彻底打通纯内网无外网机器的首次客户端初始化。

---

### B-05：`integrationPrompt`（「复制 Agent 接入提示语」）被引用的文档资源无法被 Agent 读取，且 MCP 验证漏 `--yes`（P0）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 727–743 行；[agpm/server.py](../agpm/server.py) 第 886–890 行；[agpm/cli.py](../agpm/cli.py) 第 585–586 行
- **实测复现与根因**：
  1. 当 `agent`、`workflow` 或 `team` 引用了团队内的 `role`、`prompt`、`rule` 等文档资源时，`integrationPrompt()` 第 730 行生成指令：
     `读取 coding-rule@1.0.0（https://hub.test/?resource=data%2Fcoding-rule%401.0.0），按项目约定放置 RULE.md。`
  2. **实测 Agent 没有任何合法途径读取该文档**：
     - 直接请求 `/?resource=...` 只会拿到 27 行静态前端 HTML 空壳（无浏览器 `HttpOnly` 会话 Cookie，不含任何文档正文）；
     - 即使已装好并登录 `agpm` CLI，服务端 `/api/t/{tenant}/releases/{name}/{version}/document` 第 889 行强制要求 `actor(db, request, web=True)`，CLI Bearer 令牌请求直接返回 **`403 请使用浏览器`**；
     - `agpm install` 对文档类型直接拒绝（`安装仅支持 Skill 和 MCP`），CLI 也没有 `agpm export` / `agpm cat` 命令；且 `scanLimits` 严禁 Agent 读取 `agpm/sessions` 里的令牌去自行拼 `curl` 下载 `/artifact`。
     - 此外，当组合资源**仅引用了文档资源、未引用 Skill/MCP** 时（`plugins.length === 0`），第 737 行甚至不会生成 `setupPrompt` 客户端准备指引。
  3. **引用插件步骤缺失细节**（第 732 行）：
     - 对引用的 `mcp`，生成的命令为 `agpm verify ${args}`（**漏了 `--yes`**，对比 `installPrompt` 第 724 行有 `--yes`），非交互执行必定报错失败；
     - 对引用的 `skill`，缺少路径检查与 `agpm adapt` 说明。
- **解决方案**：
  1. **新增 `agpm export <plugin> [--output FILE]` 命令**：在客户端复用 `resolve()` 完成 **Ed25519 签名校验**并下载 `/artifact` 校验 `sha256` 后，安全提取文档资源正文输出到指定路径或标准输出（既无需放开 `web=True` 接口，又让文档资源同样享受端到端签名校验！）。
  2. 在 `integrationPrompt()` 中：只要 `refs.length > 0` 即包含 `setupPrompt(tenant())`；对文档类引用生成 `agpm export ${tenant()}/${ref} --tenant ${tenant()} --market ${location.origin}`；对 MCP 引用的 `agpm verify` 补齐 `--yes`，对 Skill 引用补齐路径检查提示。

---

### B-06：含 `secret` 的 MCP 安装后，Agent 无法用 `agpm configure --set` 更新非敏感路径，且交互运行会清空已存密钥（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 425–454、900–921 行；[agpm/web/market.js](../agpm/web/market.js) 第 711 行
- **实测复现与根因**：
  典型业务 MCP（如 `examples/plugin.json`）往往同时包含 `secret`（如 `token`）与非敏感输入（如 `folder` 或 `environment`）。
  1. 用户先在本机终端交互跑完 `agpm install`，密钥已安全存入系统钥匙串（`entry["secret_scope"]`）。
  2. 到第 3 步路径适配时，Agent 按提示语执行 `agpm configure ${args} --set folder=/real/path --yes`，实测在 `input_settings()` 第 444 行直接抛错：`token 为秘密字段，请在本机交互终端运行`——即便此次根本不需要修改 `token`！
  3. 更糟的是，当用户切回自己的交互终端执行 `agpm configure ... --set folder=/real/path` 时，`maintain()` 第 906–920 行会新建 `secret_scope`、并在 `cleanup()` 中**把钥匙串里原有的全部密钥删掉**，迫使用户为了改一个目录路径重新翻找并输入所有 API Token（若某个可选密钥直接回车跳过还会静默丢失）。
- **解决方案**：
  当 `agpm configure` 传入了 `--set` 参数时（仅定向更新部分非敏感输入项）：
  - 若已有绑定 `entry["env"]` 中已存在全部必填 `secret` 的钥匙串引用（`{"secret": key}`），在 `input_settings` 与 `input_values` 中**直接复用原 `secret_scope` 与已保存的 `secret_keys`**，既不删除钥匙串旧密钥，也允许 Agent 在非交互模式下安全执行 `agpm configure --set folder=/real/path --yes` 完成路径适配；
  - 仅在未传 `--set`（完整重新配置）或显式传入 `--reset-secrets` 时，才要求在交互终端重新输入秘密字段并轮换 `secret_scope`。

---

### B-07：命令模板 `--agent` 占位符、`agpm adapt` 新增本地配置文件限制与子目录脚本权限细节（P2）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 693、710、717–718 行；[agpm/cli.py](../agpm/cli.py) 第 810–811 行；[agpm/package.py](../agpm/package.py) 第 73 行
- **问题与优化建议**：
  1. **命令行缺少显式 `--agent` 占位标记**：`installPrompt` 顶部用文字叮嘱“请为下方每条插件命令补上对应的 `--agent codex` 或 `--agent zcode`”，但下方代码块写的是 `agpm install one/demo@1.2.3 --tenant one --market ... --scope user`（无 `--agent`）。部分模型容易原样复制代码块执行，第一次必然触发 `非交互模式须明确指定 --agent`；此外若用户在 Claude Code / Cursor 中粘贴提示语并要求装给当前 Agent，文字未提前说明当前客户端仅支持 `codex` 和 `zcode` 两种目标。建议在说明中写明“当前客户端支持写入 codex 和 zcode”。
  2. **`agpm adapt` 不允许在 Skill 目录内新建本地配置文件**：提示语第 3 步建议“优先通过本地配置或环境变量修复”，但若 Agent 在 `.agents/skills/<name>/` 下新建了一个本地配置文件（如 `local.json`），`adapt_skill()` 第 810 行 `actual.keys() != entry["files"].keys()` 会报错 `本地适配不能新增或删除文件`，同时 `agpm verify` 也会失败。建议在提示语中明确“不要在 Skill 目录内增删文件”，或在受控文件数与大小上限内允许 `agpm adapt` 登记新增的非链接常规文件（并在 `--reset` 时一并清理）。
  3. **多目录仓库 `select_folder` 服务端归档的脚本权限**：`package.py:73` 的 `item.filename.startswith(("scripts/", "bin/"))` 对子目录插件（如 `my-skill/scripts/run.sh`）在服务端 `select_folder()` 重打包时不命中，导致服务端落库的 ZIP 内 `scripts/run.sh` 权限为 `0o600`（客户端 `agpm install` 时虽能二次按 shebang 恢复为 `0o700`，但用户直接点“下载 ZIP”拿到的归档无执行位）。在 `select_folder()` 中对重映射后的相对路径 `path` 判断 `scripts/`、`bin/` + `#!` 即可一致保留。

---

## 4. 建议修复优先级

1. **P0 必做（保障无客户端首次安装与组合资源接入 100% 闭环）**：
   - `B-01` + `B-02`：服务端支持动态生成/缓存客户端 `.tgz` 消除 404，提供 `.tgz` 后缀下载路径并在 `setupPrompt` 给出精确 `curl`（含 Tailnet `--noproxy` 与临时 npm cache）命令；
   - `B-03`：将 `--no-save` 改为初始化 `package.json` 正式安装防止被 npm 误删，并在发给用户的命令块中内联 `export PATH=...`（及可选软链 `~/.local/bin/agpm`）；
   - `B-04`：`bin/agpm.cjs` 自动探测 `python3.13/3.12/3.11` 及 Homebrew 路径，`prepare.py` 拆分权限/ensurepip/PyPI 网络报错并支持 `AGPM_PIP_INDEX_URL` 镜像下发；
   - `B-05`：新增验签导出命令 `agpm export` 替换 `integrationPrompt` 中不可读的 `/?resource=` 网页链接，并为引用 MCP 的 `verify` 补上 `--yes`。
2. **P1 / P2 体验打磨**：
   - `B-06`：`agpm configure --set` 保留钥匙串已有 `secret` 绑定，支持安装后非交互调整非敏感路径参数；
   - `B-07`：明确 `agpm adapt` 不增删文件约束、支持的 Agent 列表及 `select_folder` 子目录脚本权限。
