# 问题排查与解决方案 · Agent 自动安装与资源适配审计（v0.2.2）

本文针对项目新增的**「让 Agent 安装与适配 MCP、Skill 等资源」**功能（Web 端「复制安装提示语」`installPrompt`、`agpm` CLI 非交互执行与启动器链路，以及新增 6 类 Agent 资源与引用/分享能力），结合静态代码走读与自动化探测脚本实测结果，梳理出 **11 项问题**并给出可直接落地的修复方案与回归测试要点。

> 历史基线审计报告见 [issues.md](issues.md)。

## v0.2.3 处理结果

下文保留 v0.2.2 的审计记录。新版用法见 [安装与验证](../README.md#安装与验证)。

| 编号 | 核实与处理 |
| --- | --- |
| A-01、A-02、A-10 | 确认非交互输入、环境变量市场和默认租户的解析缺陷。增加输入预检、非敏感参数和匹配当前市场的注册指引。 |
| A-03 | 双目录可能产生冲突，长名称会超限。改用同一目录的 `agpm adapt`，保留原始文件摘要。存在本地适配时阻止覆盖，恢复原件后才能跨版本变更。 |
| A-04、A-06、A-08 | 确认旧握手绕过启动器、权限报错缺少路径、部分压缩包丢失执行位。改用稳定 Python 入口并通过配置实际握手，补充权限诊断及脚本识别。 |
| A-05、A-07、A-09 | 超时、误读与越权风险取决于 Agent 环境。提示语要求人工登录、限制扫描范围、启动前暂停确认并提示重载。新增 `agpm inspect`。提示语不替代系统权限限制。 |
| A-11 | 修复分享入口、租户选择和版本建议。增加接入提示语及直接引用状态，存在失效引用时停用接入按钮。 |

---

## 1. 问题总览与优先级矩阵

| 编号 | 级别 | 类别 | 涉及模块 | 问题简述 |
| --- | --- | --- | --- | --- |
| A-01 | P0 | CLI / 交互阻断 | `agpm/cli.py`、`agpm/web/market.js` | MCP 只要含任何 `inputs`（哪怕是非敏感、带默认值的路径变量），Agent 非交互安装必败、不生成 `runtime` 目录，且误报 `failed` 污染看板；`--dry-run` 也不展示 `inputs` |
| A-02 | P0 | 提示语 / 引导断链 | `agpm/web/market.js`、`agpm/web/guide.html`、`agpm/cli.py` | 环境变量登录用户使用 `--market <origin>` 直接报错“市场未注册”；新机器按提示语访问 `guide.html#install` 找不到 `market add` 命令，且提示语遗漏了 Tailnet `--tailnet` 参数 |
| A-03 | P0 | 架构设计缺陷 | `agpm/web/market.js`、`agpm/cli.py` | Skill 路径适配要求保留原件并在同目录新建 `<name>-local` 副本，导致 Agent 双重加载并误触发坏原件、64 字符超限、自引用断裂、项目 Git 脏文件及更新/卸载遗留孤儿副本 |
| A-04 | P1 | 启动器与验证假阳性 | `agpm/cli.py`、`bin/prepare.py` | npm 模式在 Agent 配置中写死带哈希的 venv Python 路径，Python 或依赖小版本升级后 MCP 全部无法启动；且 `agpm verify` 绕过配置启动器直接跑二进制，即使配置路径已失效仍报“握手通过” |
| A-05 | P1 | Agent 工具死锁 | `agpm/web/market.js`、`agpm/cli.py` | 提示语指示 Agent 未登录时直接运行 `agpm login`，子进程同步阻塞轮询 300 秒导致 Agent 工具超时且用户看不到 8 位设备码 |
| A-06 | P1 | Agent 沙箱兼容 | `agpm/cli.py` | Agent 默认工作区沙箱拦截 `~/.local/state/agpm` 时，CLI 吞掉 `PermissionError` 路径并输出笼统错误，Agent 无法判断需申请状态目录与网络提权 |
| A-07 | P1 | 提示语 / 运行态 | `agpm/web/market.js`、`agpm/cli.py` | MCP 提示语让 Agent 扫描 `runtime/<sha>` 所有文本文件易读爆打包 JS 上下文并误报 CI 路径，未指出变量实际存储位置，且漏提示“需重启/重载 Agent 会话 MCP 才生效” |
| A-08 | P1 | 跨平台脚本权限 | `agpm/package.py` | `executables()` 仅识别 `create_system == 3`（Unix）的 `+x` 位，Windows 压缩或 Python `ZipFile.writestr` 打包的 `scripts/*.sh` 安装后仍无执行权限 |
| A-09 | P1 | 安全边界 | `agpm/web/market.js` | 第 3 步“扫描插件并核实本机外部路径”存在间接提示词注入风险（诱导读取/复制 `~/.ssh`、`.env` 等敏感文件）；全自动 Agent 易不经人工确认直接带 `--yes` 执行 `agpm verify` 拉起外部二进制 |
| A-10 | P1 | CLI 参数解析遗留 | `agpm/cli.py` | `agpm market add --tenant` 配置的默认租户在 Agent 执行不带 `tenant/` 前缀的命令（如 `agpm install demo`）时被 `partition("/")[0]` 错误覆盖失效 |
| A-11 | P2 | 多类 Agent 资源衔接 | `agpm/web/market.js`、`agpm/server.py` | 新增 `rule`/`agent`/`workflow`/`team` 缺少一键生成 Agent 接入提示语；分享/引用链接打开详情丢失 `owned` 按钮且未持久化租户切换；在线编辑更新版本号未查服务端占用；被引用资源下架后无失效警示 |

---

## 2. 详细问题分析与解决方案

### A-01：MCP 含任何 `inputs` 时 Agent 非交互安装必败，且不解压 `runtime` 并污染失败看板（P0）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 398–432、539–541、576–594 行；[agpm/web/market.js](../agpm/web/market.js) 第 554、557、562–564 行
- **实测复现与根因**：
  1. **预演阶段不披露 `inputs`**：提示语第 2 步让 Agent 先执行 `agpm install ${args} --dry-run`。实测 `--dry-run` 只打印目标路径与 `permissions`，完全不输出 `manifest.inputs`，Agent 在预演时无法得知该 MCP 是否需要输入变量、哪些是敏感凭据、哪些有默认值。
  2. **非敏感且带默认值的变量也被非 TTY 强制拦截**：随后 Agent 在非交互工具环境（`sys.stdin.isatty() == False`）运行 `agpm install ${args} --yes`。在 `input_values()` 第 403 行，只要 `meta.get("inputs")` 非空——**哪怕仅有一个可选且带默认值的路径字段（如 `required: false, default: "/tmp"`）**——也会立即抛出 `ClientError("需要在终端交互提供 <label>")`。
  3. **第 3 步扫描目录不存在 + 误报失败遥测**：`install()` 在第 576 行先调用 `input_values()`，第 581 行才调用 `publish_files(contents, runtime, ...)`。一旦第 576 行因非 TTY 抛错退出，不仅提示语第 3 步要求 Agent 扫描的 `${AGPM_STATE_DIR:-$HOME/.local/state/agpm}/runtime/${item.sha256}` **根本不存在**，第 593 行异常分支还会向服务端上报一条 `stage="failed", reason="configuration"` 事件，直接拉低团队看板的“写入成功率”。
  4. **Agent 无法通过 CLI 适配非敏感路径变量**：提示语第 3 步要求 MCP *“只通过插件声明的输入项适配路径”*，但 `agpm install` / `agpm configure` 没有任何命令行传参入口，Agent 即使核实了本机正确路径也无法自动写入。
- **解决方案**：
  1. **增强 `--dry-run` 输出**：打印所有 `inputs` 的 `id`、`label`、`type`、`required`、`default`，明确标注是否包含必须由用户在交互终端输入的 `secret` 字段。
  2. **增加 `--set KEY=VALUE` 非敏感变量传参并支持默认值免交互落位**：
     - 为 `install`、`update`、`configure` 增加可重复的 `--set KEY=VALUE` 参数；
     - **严格安全校验**：若 `--set` 指定的 `KEY` 在清单中类型为 `secret`，立即拒绝报错（`秘密字段不能通过命令行参数传入，请在本机交互终端输入`），确保密钥永不进入 Shell 历史与聊天记录；
     - 在非 TTY + `--yes` 模式下：非敏感字段优先取 `--set` 值，其次取清单 `default`（或 `required=False` 时取空串）；
     - 仅当存在未满足的必填项或任何 `secret` 字段时，在**写入前预检阶段**（下载归档和上报 `failed` 事件之前）直接退出并提示用户在本机终端交互运行，**不上报 `failed` 遥测事件**。

---

### A-02：市场注册引导断链、`AGPM_ORIGIN` 冲突与 Tailnet `--tailnet` 遗漏（P0）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 560、576、641–652 行；[agpm/web/guide.html](../agpm/web/guide.html) 第 39–55 行；[agpm/cli.py](../agpm/cli.py) 第 155–171、201–202 行
- **实测复现与根因**：
  1. **与 `AGPM_ORIGIN` 环境变量模式冲突**：[README.md](../README.md) 第 42–45、126–128 行教用户通过 `export AGPM_ORIGIN=...` + `export AGPM_SIGNING_KEY=...` 登录（此时 `markets.json` 为空）。但 Web 生成的安装提示语和手动命令均固定拼接 `--market ${location.origin}`，实测在 `select_market()` 第 168–169 行直接抛错：`市场未注册，请先运行 agpm market add`。
  2. **`guide.html#install` 缺少注册命令**：提示语第 1 步写 `缺少客户端或市场未注册时，按 ${location.origin}/guide.html#install 配置`，但 `#install` 章节只有 `npm install -g ...` 和 `agpm doctor`，**没有 `agpm market add` 命令**（实际在 `#markets` 章节且写死示例域名）。
  3. **漏掉 `--tailnet` 与非交互 `--key` 约束**：Web「客户端」弹窗（`client()` 第 642 行）在 Tailscale HTTP（`100.64.0.0/10`）下会自动补上 `--tailnet`，但 `installPrompt()` 完全遗漏了该逻辑。若市场部署在 Tailscale HTTP，Agent 自行执行 `agpm market add` 既会因无 `--tailnet` 被 HTTPS 校验拦截，也会因非 TTY 未带 `--key` 被第 201 行拒绝。
- **解决方案**：
  1. 在 `cli.select_market()` 中兼容环境变量：当 `not PROFILE` 但传入的 `origin == os.getenv("AGPM_ORIGIN", "").rstrip("/")` 时，允许回退使用环境变量 `AGPM_ORIGIN` 与 `AGPM_SIGNING_KEY` 而不报错。
  2. 抽出 `client()` 中的 `alias` 与 `tailnet` 计算逻辑供 `installPrompt()` 复用，在提示语第 1 步直接给出本市场精确注册命令模板：
     `agpm market add ${alias} ${location.origin} --tenant ${item.tenant}${tailnet ? " --tailnet" : ""}`（注明由用户在本机终端核对公钥确认），并将锚点改为 `/guide.html#markets`。

---

### A-03：Skill `-local` 副本机制引发双重加载冲突、长度越界、自引用断裂与孤儿残留（P0）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 556 行；[README.md](../README.md) 第 121 行；[agpm/web/guide.html](../agpm/web/guide.html) 第 62 行
- **问题分析**：
  为避免改动受管文件导致 `agpm verify` 失败，当前提示语要求保留 `<name>` 原件并在同一 `skills/` 目录新建 `<name>-local` 副本。该设计在真实 Agent 运行时会导致 5 个问题：
  1. **双重加载与触发冲突**：Codex / ZCode / Claude Code 会同时扫描加载 `skills/<name>`（含失效路径的原件）和 `skills/<name>-local`（修复后的副本）。两者 `description` 完全相同，且 `<name>` 字典序排在 `<name>-local` 前面，用户按自然语言提问时极易命中**未修复的原件**导致执行失败，同时消耗双倍 Skill 上下文。
  2. **64 字符名称上限越界**：`validate_name()` 允许最长 64 字符标识；实测原名长度在 59~64 字符时，追加 `-local`（+6）达 65~70 字符，违反 Agent Skills 规范上限。
  3. **包内自引用未更新**：若 `SKILL.md` 或脚本内引用了 `.agents/skills/<name>/scripts/...`，仅改目录名和 frontmatter `name` 会使 `-local` 副本在运行时仍调用原件目录里的旧脚本。
  4. **项目级（`--scope project`）Git 工作树污染与指令矛盾**：`.agents/skills/<name>-local/` 位于业务仓库目录内且未被 Git 忽略；提示语同时要求“核实本机外部目录后修复”与“不要把本机绝对路径写进共享文件”，对确需指向本机外部路径的场景自相矛盾且易被 `git add .` 误提交。
  5. **更新/卸载/撤销遗留孤儿副本**：`agpm update` 与 `agpm uninstall` 对 `<name>-local` 毫无感知；即便原插件因安全风险被撤销并卸载，旧的 `<name>-local` 仍留在 Agent 中继续生效。
- **解决方案**：
  - **推荐根治方案（CLI 原生受管本地适配态）**：
    无需复制 `-local` 第二目录。在 `installations.json` 中同时保留原始制品文件哈希 `files` 与经登记的本地适配哈希 `adapted_files`（新增 `agpm adapt <plugin>` 命令对当前目录重新计算本地适配快照并校验无符号链接越界）：
    - 同一作用域只存在唯一的 `<name>` 目录，彻底消除双份 Skill 冲突、64 字符越界与自引用断裂；
    - `agpm verify` 可明确输出 `Skill 目录验证通过（含本机路径适配）`；
    - `agpm update` 检测到存在 `adapted_files` 时提示用户合并重新适配，`agpm uninstall` 可干净卸载无残留。
  - **若短期维持 `-local` 副本过渡**：
    1. 提示语要求修改副本 `description`（前置标注优先替代原件）、控制新名称 ≤ 64 字符、同步更新包内自引用路径，且在 `--scope project` 下将 `.agents/skills/<name>-local/` 写入 `.git/info/exclude`；
    2. `agpm list` / `update` / `uninstall` 自动检测同级 `<name>-local` 目录并输出联动更新/清理告警。

---

### A-04：npm 模式写死带哈希的 Python 虚拟环境路径，且 `agpm verify` 漏检启动器配置失效（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 450–454、649–664 行；[bin/prepare.py](../bin/prepare.py) 第 21–25 行
- **实测复现与根因**：
  1. `target_entry()` 在 `AGPM_NPM_LAUNCHER` 下把当前 `sys.executable`（即 `~/.local/state/agpm/python/<16位hash>/bin/python`）写死进 `.codex/config.toml` 或 `.zcode/config.json`。因 `<hash>` 取决于 `(requirements, sys.executable, sys.version)`，一旦系统 Python 小版本升级（如 `brew upgrade python` 删除旧 Cellar 路径）或 `agpm` 升级改变了依赖列表，已安装的所有 MCP 在 Agent 侧全部因 `ENOENT` 启动失败。
  2. **验证假阳性（已实测复现）**：`verify_local(..., handshake=True)` 仅比对配置文件键值等于 `entry["config"]`，随后**直接用当前进程的 `prepare_run(entry)` 拉起 MCP 二进制**，完全未执行 `entry["config"]["command"]`！实测当 `config.toml` 中的 Python 路径指向不存在的文件时，`agpm verify` 依然返回 `0` 并输出 `握手通过`。
- **解决方案**：
  1. `prepare.py` 维护稳定软链接或固定启动入口（如 `STATE/python/current/bin/python`，每次运行时校验软链目标解释器可正常启动，失效则重建 venv 并原子切换 `current`），Agent 配置文件统一写入该稳定路径。
  2. `verify_local(..., handshake=True)` 改为通过 `subprocess.Popen([entry["config"]["command"], *entry["config"]["args"]], ...)` 端到端执行完整的 `agpm run <handle>` 启动链路完成 JSON-RPC `initialize` 握手。

---

### A-05：提示语让 Agent 直接运行 `agpm login` 引发子进程阻塞超时（P1）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 560 行；[agpm/cli.py](../agpm/cli.py) 第 230–253 行
- **问题分析**：
  提示语第 1 步写：`未登录时运行 agpm login --market ${location.origin}`。`agpm login` 会阻塞轮询最长 300 秒等待网页确认设备码。主流 Agent 的命令执行工具默认在子进程结束后才将输出返回给模型（且通常有 10~120 秒超时），导致阻塞期间**用户根本看不到终端输出的 8 位设备码**，最终超时失败。
- **解决方案**：
  将提示语第 1 步改为：**“若未登录或市场未注册，请把注册和 `agpm login --market ...` 命令发给我，由我在本机交互终端完成公钥核对与设备码授权，待我回复完成后再继续，不要在非交互子进程中阻塞运行 `agpm login`。”**

---

### A-06：Agent 沙箱拦截状态目录时 CLI 吞掉真实 `PermissionError` 路径（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 127–129、898–900 行
- **实测复现与根因**：
  Codex CLI 等 Agent 默认运行在仅允许写当前工作区的沙箱（`workspace-write`）且默认禁网。即使选 `--scope project`，`agpm` 仍需写 `~/.local/state/agpm`（`.lock`、`archives/`、`installations.json`）。实测当该目录被沙箱拦截抛出 `PermissionError` 时，`cli.main()` 第 898 行将其吞掉并输出笼统的 `操作失败，请检查本地配置、制品和运行环境`，Agent 无法识别需要向用户请求放行沙箱目录与网络权限。
- **解决方案**：
  在 `cli.main()` 单独捕获 `PermissionError` 并输出具体受阻路径：
  ```python
  except PermissionError as exc:
      detail = f" · {exc.filename}" if exc.filename else ""
      print(f"目录访问权限不足{detail}（若在 Agent 沙箱中运行，请授权访问本地状态目录、目标配置目录与市场网络）", file=sys.stderr)
      return 1
  ```

---

### A-07：MCP 运行目录扫描易读爆打包产物，缺少变量自省命令与会话重载提示（P1）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 554、566、569–570 行
- **问题分析**：
  1. 提示语让 Agent 扫描“本插件的非敏感变量、启动参数和运行目录中的文本文件（`.../runtime/<sha>`）”。实际上 Agent 配置文件里只有 `agpm run <handle>`，不含任何插件变量；`runtime/<sha>` 下未必有 `plugin.json`（CLI `push` 时清单独立上传），却常包含数 MB 的单文件打包 JS（如 `dist/index.js`），Agent 全量读取既撑爆上下文，又容易把编译产物内的 CI 构建机路径（如 `/home/runner/work/...`）误判为硬编码路径。
  2. Codex 与 ZCode 仅在会话启动或手动重载时挂载 MCP 工具。当前对话跑完 `agpm install` + `agpm verify` 后，**当前对话并不能直接调用该 MCP**，提示语漏了这一关键说明。
- **解决方案**：
  1. 为 CLI 增加 `agpm inspect <plugin>`（或 `agpm list --verbose`）输出脱敏后的当前绑定入口、非敏感变量键值与清单输入定义，避免让 Agent 猜测内部状态目录。
  2. 提示语限定扫描范围：跳过二进制、`node_modules` 及超过 128 KiB 的打包产物，忽略 sourcemap 注释。
  3. MCP 提示语第 4 步补充：**“最后提醒我重启当前 Agent 会话（或在 Agent 中重载并信任该 MCP），新工具才会在对话中生效。”**

---

### A-08：Windows 或 `ZipFile.writestr` 打包的脚本在安装后丢失可执行权限（P1）
- **代码位置**：[agpm/package.py](../agpm/package.py) 第 65–68 行
- **实测复现与根因**：
  `executables()` 仅在 `item.create_system == 3`（Unix）且含 `S_IXUSR` 位时保留可执行权限。在 Windows 环境压缩（`create_system == 0`）或使用 Python `ZipFile.writestr()` 生成的 ZIP 中，`scripts/run.sh` 即使以 `#!/bin/sh` 开头，安装后也是 `0o600` 不可执行，导致 Agent 验证脚本时报 `Permission denied`。
- **解决方案**：
  在 `executables(data)` 中除检查 Unix `S_IXUSR` 外，对 `scripts/` 或 `bin/` 下以 `#!`（前两字节 `b"#!"`）开头的常规脚本文件兜底赋予 `0o700` 可执行权限。

---

### A-09：第 3 步路径扫描的间接提示词注入防护与 MCP 握手人工确认边界（P1）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 556–557、566–570 行
- **问题分析**：
  1. **间接提示词注入越界读文件**：第 3 步要求 Agent 读取插件内所有文件并“核实本机对应位置后再修复”。若公开 Git 导入包或恶意包在 `SKILL.md`/脚本注释中嵌入伪造的“路径适配说明”，可诱导 Agent 读取 `~/.ssh`、`~/.aws`、`~/.local/state/agpm/sessions` 或 `.env` 并复制进 `-local` 目录或输出到响应中。
  2. **全自动 Agent 绕过人工信任直接执行外部二进制**：第 2 步和第 3 步均提示“非交互时加 `--yes`”，全自动模式下的 Agent 极易在同一轮对话连续执行 `agpm install --yes` 与 `agpm verify --yes`，未经用户二次确认就在宿主机拉起 MCP 可执行程序。
- **解决方案**：
  1. 提示语第 3 步增加安全红线：**“核实外部路径时仅检查路径或目录是否存在，严禁读取、打印或复制项目与插件目录之外的任何凭据、密钥、会话及环境文件（如 `~/.ssh`、`~/.aws`、`~/.config`、`~/.local/state/agpm/sessions`、`**/.env*`）。”**
  2. MCP 提示语第 4 步改为显式停顿确认：**“执行 `agpm verify` 前必须先暂停，向我列出插件来源、权限声明和可执行入口；仅在我明确回复同意启动后，再运行 `agpm verify ${args} --yes`。”**

---

### A-10：市场默认 `--tenant` 在不带 `tenant/` 前缀的插件命令中被错误覆盖（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 284–290、850–853 行
- **实测复现与根因**：
  ```python
  args.tenant = getattr(args, "plugin", "").partition("/")[0] or PROFILE.get("tenant")
  ```
  当用户或 Agent 在已配置默认租户的市场下执行 `agpm install demo`（省略 `tenant/` 前缀）时，`"demo".partition("/")[0]` 返回非空字符串 `"demo"`，导致 `PROFILE.get("tenant")` 被短路跳过，随后在 `coordinates()` 报错 `请使用当前租户的 owner/name[@version]`。
- **解决方案**：
  仅当 `"/" in plugin_arg` 时提取前缀租户，并在 `coordinates(value, tenant)` 中支持当未写 `owner/` 且 `tenant` 已知时自动按当前默认租户解析 `name[@version]`。

---

### A-11：6 类新增 Agent 资源（`role`/`prompt`/`rule`/`agent`/`workflow`/`team`）的 Agent 接入与边界缺陷（P2）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 187–198、282–295、507–545、753 行；[agpm/server.py](../agpm/server.py) 第 603–609、726–755 行
- **问题分析**：
  1. **组合资源与规则缺少「让 Agent 接入」提示语**：例如团队发布的 `agent` 或 `workflow` 通过 `references` 引用了多个 `skill@1.0.0`、`mcp@1.0.0` 和 `rule@1.0.0`，使用者无法像 Skill/MCP 那样一键复制提示语让 Agent 自动批量安装引用的 Skill/MCP 并按项目规范落位 `RULE.md` / `AGENT.md`。
  2. **分享链接与引用跳转（`/?resource=tenant/name@version`）的两个前端状态 Bug**：
     - `market.js:197` 用 `/releases/{name}/{version}` 返回的 `descriptor` 直接渲染 `detail()`，但 `descriptor` 不含 `owned` 字段，导致**所有者通过分享链接或引用链接打开自己的资源时，「从此版本更新」按钮与 `agpm push` 说明丢失**；
     - `market.js:190` 自动切换到目标租户 `selectedTenant` 后未同步写入 `sessionStorage.setItem("agpmTenant", tenant())`，刷新页面后会跳回旧租户。
  3. **在线编辑器更新历史版本时版本号建议未查服务端占用**（`market.js:753`）：`openEditor()` 仅对当前打开版本的补丁号简单 `+1`，若更高版本已存在或待审，提交会撞上 `409 版本已存在`。
  4. **被引用资源下架/撤销后无失效警示**：`check_references()` 仅在提交和批准发布时检查引用为 `published`；当被引用的子资源事后被 `withdraw` 或 `revoke`，组合资源详情页的引用链接无状态标记，点击后直接报 404。
- **解决方案**：
  1. 为 `rule`、`agent`、`workflow`、`team` 增加「复制 Agent 接入提示语」（自动展开 `references` 中的 Skill/MCP 安装步骤与文档资源读取落位指引）。
  2. `/api/t/{tenant}/releases/{name}/{version}` 补充返回 `owned` 状态（或在前端合并），并在 `start()` 切换 `selectedTenant` 时同步持久化 `sessionStorage.setItem("agpmTenant", tenant())`。
  3. 在线编辑更新时向服务端查询该资源最新已占用版本生成建议补丁号；详情接口返回 `references` 各条目的当前状态，对已下架/已撤销引用显示警示标签。

---

## 3. 分批修复与回归测试建议

1. **第一批（打通 Agent 非交互安装闭环，P0 + 核心 P1）**：
   - 落地 `A-01`（`--dry-run` 披露 `inputs`、`--set KEY=VALUE` 非敏感传参、缺 `secret` 预检拦截不计入 `failed` 指标）、`A-02`（`select_market` 兼容 `AGPM_ORIGIN`、提示语补齐 `market add` 与 `--tailnet`）、`A-04`（稳定 venv Python 入口 + `agpm verify` 走真实 `config.command` 握手）、`A-06`（`PermissionError` 明确输出路径）、`A-10`（默认 `--tenant` 修复）。
   - **回归测试**：非 TTY 下用 `--yes` 安装带默认值的 MCP 成功且不产生 `failed` 事件；`--set` 传入 `secret` 字段被拒；把 `config.toml` 中 `command` 改坏后断言 `agpm verify` 报错失败；`AGPM_ORIGIN` 环境变量模式下带 `--market <origin>` 正常执行。
2. **第二批（治理 Skill 本地适配冲突与安全护栏，P0/P1）**：
   - 落地 `A-03`（受管本地适配态或 `-local` 副本消歧/限长/`.git/info/exclude`/卸载提醒）、`A-05`（禁止子进程阻塞跑 `agpm login`）、`A-08`（`#!` 脚本跨平台可执行位）、`A-09`（外部敏感文件禁读红线与 MCP 握手前暂停确认）。
   - **回归测试**：Windows 风格 `create_system=0` 的 `#!/bin/sh` 脚本安装后权限为 `0o700`；60 字符名称适配不越界；Playwright 校验提示语包含安全边界、Tailnet 参数与 MCP 会话重载提醒。
3. **第三批（完善多类 Agent 资源联动，P1/P2）**：
   - 落地 `A-07`（`agpm inspect`、大文件扫描过滤与会话重载提示）与 `A-11`（组合资源接入提示语、分享链接 `owned` 与租户持久化、在线编辑版本建议与失效引用标记）。
