# 问题排查与解决方案 · v0.2.5 ~ v0.2.9 新增功能专项审计报告

本文针对近期及今日连续新增的五大功能模块——**自定义 Agent 目标与 `--skills-dir`（v0.2.5）**、**三平台独立原生客户端打包与分发（v0.2.6）**、**Skill/MCP 共同维护与 `base_version` 乐观锁（v0.2.7）**、**Linux 在线签名升级器（v0.2.8）**，以及当前工作区未提交的**浏览器本地回环登录、所有者自主发布与整资源隐藏治理改造（v0.2.9）**——通过全量代码走读、独立子 Agent 交叉审查及 4 组自动化复现探测脚本核实，整理出 **15 项真实问题**（3 项 P0、8 项 P1、4 项 P2），并给出可直接落地的修复方案与回归测试要点。

> 历史审计报告见 [issues.md](issues.md)（v0.2.1）、[issues-agent-install.md](issues-agent-install.md)（v0.2.2）与 [issues-v0.2.3.md](issues-v0.2.3.md)（v0.2.3）。

---

## 1. 问题总览与优先级矩阵

| 编号 | 级别 | 类别 | 涉及模块 | 问题简述 |
| --- | --- | --- | --- | --- |
| E-01 | P0 | 权限治理死锁 | `agpm/server.py`、`agpm/web/market.js` | 移除管理员转让权且禁止管理员驳回待审项后，原所有者离职/移出租户/降为审阅者会导致资源变成无人能过户、发版或审批的永久孤儿（`D-01` 回归） |
| E-02 | P0 | 跨插件全局 DoS | `agpm/server.py` | 租户全局 50 条 `pending` 上限与“仅所有者可驳回”冲突：单用户可塞满 50 条待确认版本锁死全租户共同维护，管理员即便隐藏该资源或移除成员也无权清理该队列 |
| E-03 | P0 | 升级恢复死循环 | `deploy/supervisor.py` | `recover()` 原地 `sqlite3.connect(self.db)` 回写备份，若试运行崩溃破坏了数据库头将抛 `DatabaseError` 进入 systemd 无限重启死循环；且缺少 `SIGTERM` 信号处理 |
| E-04 | P1 | 权限收回绕过 | `agpm/server.py` | `publisher` 被管理员撤权降级为普通 `member` 后，仍可调用市场私钥免审直接签名上线历史资源新版（含二进制 MCP）并管理/批准共同维护者 |
| E-05 | P1 | 安全应急缺陷 | `agpm/server.py`、`agpm/web/market.js` | 资源被管理员紧急隐藏（`status='hidden'`）期间，禁止对单个高危版本执行 `revoke`/`withdraw`（409），被迫先“带毒恢复上线”才能撤销 |
| E-06 | P1 | 回环登录挂死与空转 | `agpm/cli.py`、`agpm/server.py`、`agpm/web/market.js` | 容器/远程/浏览器代理下 `127.0.0.1` 回调不可达时设备码已消费且锁死 `proof`，CLI 挂死 300 秒；无桌面 Linux 易被 `w3m`/`lynx` 劫持终端；`proof` 被本地提前置值会触发 0ms 无休眠 100% CPU 请求风暴 |
| E-07 | P1 | 设备码隐藏与断链 | `agpm/cli.py`、`agpm/web/market.js` | 回环模式终端隐藏 8 位设备码（丧失防钓鱼核对与手动兜底）；前端打开弹窗即删除 `sessionStorage.agpmDevice` 且未渲染顶栏菜单，换号/刷新/COOP OAuth 跳转/401 重登后授权链直接断裂 |
| E-08 | P1 | 独立客户端运行态 | `agpm/cli.py`、`agpm/web/market.js` | PyInstaller `--onefile` 在 `agpm verify` 超时直接 `SIGKILL`/`taskkill /F` 导致每次泄漏 ~40 MB `_MEI` 临时目录；Windows 运行 MCP 剥离 `APPDATA`/`COMSPEC` 等关键系统变量；原生客户端无稳定 `current` 路径；本机 `127.0.0.1` 请求未绕过 `HTTP_PROXY` |
| E-09 | P1 | Linux 升级器故障 | `deploy/install.sh`、`deploy/supervisor.py`、`agpm/updates.py`、`agpm/web/market.js` | root `umask 0077` 下 `install.sh` 导致 `agenthub` 无权限启动；`pip --isolated` 清空环境致内网镜像/代理/CA 失效且吞掉报错日志；`Stale target` 报错锁死升级按钮；回退缺 `latest` 抛 `KeyError` 及双按钮歧义；跨盘空间检查与失败备份泄漏 |
| E-10 | P1 | 健康检查假阴性 | `agpm/server.py` | `/api/health` 硬编码要求三平台原生客户端同时齐全，导致源码、`pip install '.[server]'` 或单平台部署永久返回 `"ready": false` |
| E-11 | P1 | 客户端下载完整性 | `agpm/server.py`、`agpm/web/market.js` | 独立二进制已具备签名描述与 SHA-256 校验，但 `/api/client` 与 `clientInstall()` 对 npm `.tgz` 安装包仍无 SHA-256 摘要校验（含 Tailnet HTTP 场景） |
| E-12 | P2 | 共同维护交互 409 | `agpm/web/market.js`、`agpm/server.py` | 顶部「发布资源」更新共同维护插件漏传 `base_version` 致 409；从历史版本分享链接点「从此版本更新」带过期 `base_version` 必报 409；列表多行重复显示「更新版本」及前任维护者 `current_version` 失真 |
| E-13 | P2 | 浏览器平台误判 | `agpm/web/market.js` | Safari / Firefox 无 `userAgentData`，`detectClient()` 将 Intel Mac 一律误判为 `darwin-arm64`，安装提示语在 `uname -m` 处直接报错退出而未回退 `npm` |
| E-14 | P2 | Windows 路径兼容 | `agpm/cli.py` | 自定义 Agent 项目级 MCP 启动器路径哈希未做 `normcase`，Windows 盘符/路径大小写差异导致绑定丢失；`--skills-dir` 传反斜杠 `\` 时报错提示不明确 |
| E-15 | P2 | 接入提示语边界 | `agpm/web/market.js`、`agpm/cli.py`、`agpm/web/guide.html` | `integrationPrompt` 中 MCP 的 `verify --yes` 与 `install` 同块连续输出缺少显式停顿边界；多同类型引用落位同名 `.md` 冲突；嵌套组合资源 `export` 未提示子引用；文档仍有“文档链接”旧表述 |

---

## 2. P0 级问题详细分析与解决方案

### E-01：移除管理员过户与驳回权后，原所有者离职/移出/降级导致资源永久孤儿死锁（P0）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 85–87、445–481、494–498、949–954 行；[agpm/web/market.js](../agpm/web/market.js) 第 1329–1371 行
- **实测复现与根因**：
  1. `v0.2.9` 将 `PUT /api/t/{tenant}/plugins/{name}/owner`（`transfer()`，第 475–477 行）由“租户管理员可转让”改为严格限制 `old["owner"] != user` 即抛 `403 只有所有者可以转让资源`，同时在 `review()`（第 952 行）将 `publish` 与 `reject` 均限制为仅原所有者本人可操作。
  2. 但 `plugin_owners.owner` 外键仅指向 `users(name)`，不指向 `members(tenant, user)`；且 `change_member()`（第 445–465 行）在移除成员（`role="remove"`）或改为只读审阅者（`role="reviewer"`）时未检查该用户名下是否仍持有资源。
  3. **实测验证**：当原所有者离职（SSO 停用无法登录）或被移出租户后：原所有者调用 `transfer` 返回 `404`，租户管理员调用 `transfer` 返回 `403`，超级管理员调用 `transfer` 返回 `403`，租户管理员尝试批准或驳回共同维护者的 `pending` 版本也全部返回 `403`。该插件标识在本租户永久作废，只能手工连服务器改 SQLite（历史问题 `D-01` 回归）。
- **解决方案**：
  1. **保留租户管理员治理过户能力**：在 `transfer()` 中允许 `old["owner"] == user` **或** `membership == "admin"`（管理员过户时强制要求填写 `note` 原因并记入 `audit` 表 `transfer_owner`），前端在 `owner || admin` 时均渲染所有权转让表单。
  2. **成员移除/降级前置校验**：在 `change_member()` 中，若 `new_role not in ("admin", "publisher")` 且目标用户在当前租户仍是 `plugin_owners` 的所有者，返回 `409 请先将该成员名下的资源转让给其他发布者或管理员`（或提示管理员先完成过户）。

---

### E-02：租户全局 50 条 `pending` 上限可被单用户塞满，且管理员隐藏资源后仍无法释放配额（P0）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 586、694、834–837、845–848、928–934、952–953 行
- **实测复现与根因**：
  1. `submit()` 第 834–837 行沿用了集中审批时代的**全租户总计上限**：`SELECT count(*) FROM releases WHERE tenant=? AND status='pending'` ≥ 50 即返回 `429`。
  2. 任何拥有 1 个自建（未开启 `shared`）插件的用户，只要使用 `direct=False` 的发布会话（`POST /api/device/approve` 传 `direct: false` 或旧版 `cli-publish` 令牌），第 847 行 `any(row["status"] == "pending" and (shared or row["base_version"]) ...)` 不会限制单插件待确认数，单人可连续推送 50 个版本填满全租户配额。
  3. **实测验证**：配额满后，租户内**所有其他正常插件**的共同维护者提交全部报 `429 待确认版本已达 50 个`；管理员将该违规插件设为隐藏（`visibility(hidden=True)`，仅将 `published` 改为 `hidden`，`pending` 行不变）并将违规用户移出租户后，因管理员在 `review()` 第 952 行无 `reject` 权限（报 `403`），这 50 条 `pending` 在系统内彻底无人能清理，全租户共同维护永久锁死。
- **解决方案**：
  1. **收敛单插件待确认上限**：将第 847 行改为对任何插件同一时刻最多允许 **1 个** `status == "pending"` 版本（`if any(row["status"] == "pending" for row in existing):`），同时按插件独立限额而非让单一插件耗尽全租户其他团队成员的提交配额（全局配额查询亦应排除 `plugin_hides` 已隐藏插件）。
  2. **赋予管理员清理违规待审项能力**：在 `review()` 中允许租户 `admin` 执行 `decision == "reject"`（仅 `decision == "publish"` 严格保留给所有者），或在 `visibility(hidden=True)` 隐藏整个资源时联动将未决 `pending` 版本置为 `rejected`。

---

### E-03：`Supervisor.recover()` 原地回写损坏数据库触发崩溃死循环，且缺少 `SIGTERM` 优雅停机（P0）
- **代码位置**：[deploy/supervisor.py](../deploy/supervisor.py) 第 55–61、173–181、256–285 行
- **实测复现与根因**：
  1. **数据库损坏时无法自愈（已实测复现）**：`recover()` 第 177 行直接调用 `snapshot(self.root / backup, self.db)`，其内部执行 `sqlite3.connect(self.db)` 后调用 `src.backup(dest)`。若新版本试运行期间因断电、OOM、`SIGKILL` 或不兼容写入导致 `market.sqlite3`（或 `-wal` 头）损坏，`sqlite3.connect(self.db)` 会直接抛出 `sqlite3.DatabaseError: file is not a database`（或 `database disk image is malformed`）。由于 `self.guard` 未删除，`systemd`（`Restart=always`）每 5 秒重启一次都会在 `recover()` 同一行再次崩溃，完好的 `backup-*.sqlite3` 永远无法恢复到位。
  2. **缺少 `SIGTERM` / `SIGINT` 信号处理**：`supervisor.py` 未注册信号处理器。执行 `systemctl stop/restart agent-hub` 时，`supervisor.py` 进程被默认 `SIGTERM` 立即终止，既不会执行 `self.stop()` 等待子进程 `uvicorn` 排空请求，在升级 `prepare()`/`switch()` 途中被重启时也不会运行 `finally` 清理逻辑。
- **解决方案**：
  1. **原子替换恢复数据库**：新增 `restore_db(backup_file, db_path)`，先将 `backup_file` 通过 `snapshot()` 写入同目录全新临时文件 `market.sqlite3.recover-tmp` 并校验 `PRAGMA quick_check == 'ok'`，随后清理旧 `market.sqlite3-wal` / `market.sqlite3-shm`，最后通过 `os.replace(tmp, self.db)` 原子替换，确保原库即使彻底损坏也能 100% 恢复。
  2. **注册 `SIGTERM` / `SIGINT` 处理器**：在 `Supervisor.run()` 中捕获终止信号设置退出标志，循环退出后在 `finally:` 中调用 `self.stop()` 优雅关闭 `uvicorn` 子进程并退出 `0`。

---

## 3. P1 级问题详细分析与解决方案

### E-04：`publisher` 被撤权降级为普通 `member` 后仍可免审直接签名发版（P1）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 457–463、484–488、493、683–695、950–975 行
- **实测复现与根因**：
  - 按产品角色模型（[docs/product.md](../docs/product.md) 及 `transfer()` 第 474 行、`authorize_submission()` 第 688 行），仅 `publisher` 和 `admin` 拥有资源所有权与自主签名发布权，`member` 仅可浏览、安装或作为共同维护者提交待确认版本。
  - 但在 `v0.2.9` 改为所有者免审直接签名上线后，`authorize_submission()`（第 683、694 行）、`review()`（第 950 行）和 `maintainer_list()`（第 493 行）对既有资源仅调用 `publication_role()`（只拦截 `reviewer`，放行 `member`）。**实测将某所有者从 `publisher` 降级为 `member` 后，该账号仍可直接调用市场签名私钥免审发布新版 MCP 二进制，并继续添加/批准其他 `member` 的提交。**
- **解决方案**：
  - 在 `authorize_submission()` 中将 `direct` 条件收紧为 `membership in ("admin", "publisher") and (owner is None or owner["owner"] == user) ...`；在 `review()`（`decision in ("publish", "reject")`）与 `maintainer_list()` 中同样要求所有者当前具备 `("admin", "publisher")` 角色，并与 `E-01` 联动在降级前提示转移所有权。

---

### E-05：资源处于 `hidden` 隐藏状态期间无法撤销/下架单个高危版本（P1）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 932–934、943–944、957–958 行；[agpm/web/market.js](../agpm/web/market.js) 第 1336–1339 行
- **实测复现与根因**：
  - 当某插件存在安全的 `1.0.0` 和含漏洞/泄露密钥的 `1.1.0` 时，管理员第一时间点击「隐藏整个资源」止血，此时两个在架版本状态均由 `published` 变为 `hidden`。
  - 随后管理员或所有者欲将 `1.1.0` 永久设为 `revoked`（撤销）并恢复 `1.0.0` 时，`server.py:944` 硬编码 `withdraw`/`revoke` 仅接受 `expected = "published"`（**实测返回 `409 版本状态已改变`**），前端第 1336 行也隐藏了下架/撤销按钮。管理员被迫先点「恢复整个资源」让恶意版本 `1.1.0` 重新公开上线，再抢点撤销，造成二次暴露窗口。
- **解决方案**：
  - `review()` 中对 `withdraw` 与 `revoke` 允许 `item["status"] in ("published", "hidden")`，前端 `market.js:1336` 放宽为 `["published", "hidden"].includes(item.status)`。因 `visibility(hidden=False)` 仅将 `status='hidden'` 恢复为 `published`，在隐藏期间被设为 `revoked`/`withdrawn` 的版本在恢复时不会重新上线。

---

### E-06：CLI 本地回环登录在回调不可达时挂死 300 秒、无桌面 Linux 劫持终端及 `proof` 置值触发 100% CPU 空转（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 244–321 行；[agpm/server.py](../agpm/server.py) 第 588–591、605–608 行；[agpm/web/market.js](../agpm/web/market.js) 第 1080–1089 行
- **实测复现与根因**：
  1. **回调不可达导致单次授权死锁 5 分钟（已实测复现）**：在 DevContainer / Docker / Codespaces / WSL2 / 未带 `SSH_CONNECTION` 的 `tmux` 或宿主机浏览器开启了未排除 `127.0.0.1` 的代理、Firefox HTTPS-Only 模式时，`webbrowser.open()` 可通过转发在宿主机打开网页，但宿主机浏览器无法访问 CLI 所在的 `http://127.0.0.1:<port>`。用户点击「确认授权」时前端发送 `loopback: true`，服务端立即写入 `devices.user` 与 `devices.proof`（设备码已被消费无法再次确认），随后浏览器跳转 `127.0.0.1` 失败报错 `ERR_CONNECTION_REFUSED`，而 CLI 轮询 `/device/token` 因缺少 `proof` 被服务端（第 605 行）持续返回 `pending`，死等 300 秒超时退出。
  2. **`listener.proof` 提前非空触发 0ms 紧循环请求风暴（已实测复现）**：`cli.py:299-308` 中，当 `listener` 存在且 `listener.proof` 一旦被置为非空（例如多用户 Linux 上其他本地用户通过全局可读的 `/proc/<pid>/cmdline` 读取浏览器启动参数 `#device=CODE.PORT.STATE` 后抢先访问 `127.0.0.1:<PORT>/agpm/<STATE>/<43位字符>`），在合法用户尚未点击网页批准前服务端 `row["proof"]` 仍为 `NULL` 并返回 `{"status": "pending"}`。下一轮循环因 `not listener.proof` 为假**不再进入 `handle_request()` 等待，同时因 `if listener:` 分支不走 `else: time.sleep(interval)`，产生 0 毫秒休眠的 100% CPU 紧循环**（实测 0.001 秒内狂发 50 次 `/device/token` 请求），且合法用户后续批准时立即报 `403 本机授权校验失败`。
  3. **无桌面 Linux 文本浏览器同步劫持终端**：`cli.py:295` 仅判断 `not os.getenv("SSH_CONNECTION")`。在无 `DISPLAY` / `WAYLAND_DISPLAY` 的 Linux 容器或服务器终端（预装 `w3m`/`lynx`/`www-browser`）中，Python `webbrowser` 会前台同步阻塞启动不支持 JS 的文本浏览器，卡死整个终端。
- **解决方案**：
  1. **修复轮询节流与无效 `proof` 复位**：在 `cli.login()` 中，若发送了 `listener.proof` 但服务端仍返回 `"pending"` / `"slow_down"` 或 `403`，立即重置 `listener.proof = None` 并按剩余 `poll - time.monotonic()` 正常等待，杜绝紧循环与单次本地伪造请求锁死。
  2. **收敛自动开浏览器条件**：Linux 下仅在存在 `DISPLAY` 或 `WAYLAND_DISPLAY` 且非容器环境（不存在 `/.dockerenv`、`REMOTE_CONTAINERS`、`CODESPACES`）时默认启用 `auto` 回环模式。
  3. **前端回环可达性探测或优雅降级**：网页点击「确认授权」前（或 `device()` 加载 `pending` 时）可先用 `fetch("http://127.0.0.1:${port}/agpm/ping", {mode: "no-cors"})` 快速探测本机回环端口是否可达；若不可达则自动以 `loopback: false` 提交批准，让 CLI 通过常规轮询在 3 秒内直接完成登录而不跳转到 `ERR_CONNECTION_REFUSED`。

---

### E-07：回环模式终端隐藏 8 位设备码，且前端过早销毁 `agpmDevice` 导致换号/刷新/COOP OAuth 后断链（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 281–284 行；[agpm/web/market.js](../agpm/web/market.js) 第 19–21、212、276–300、1054–1098 行
- **问题分析**：
  1. **终端不显示 8 位设备码**：当 `listener and opened` 为真时，`cli.py:282` 只打印“请在浏览器核对账号和设备并确认授权”，未打印 `code`。一方面 `/api/device/start` 匿名可调，用户无法核对网页弹窗上的设备码是否来自本人终端（防钓鱼缺失）；另一方面一旦网页回退到手动输入模式，用户终端无码可填。
  2. **前端在确认前即销毁上下文**：`market.js:291-293` 在打开弹窗前立刻执行 `sessionStorage.removeItem("agpmDevice")` 和 `history.replaceState(..., location.pathname)`，且第 300 行提前 `return` 未渲染顶栏头像菜单（`$("tools")`）。以下 4 种高频场景都会丢失 `pending`：
     - 浏览器当前登录的是账号 A，用户想切到发布者账号 B 授权 CLI（弹窗内无切换账号按钮，关弹窗退出重登后 `agpmDevice` 已被删光）；
     - 企业 SSO / OAuth 提供方返回 `Cross-Origin-Opener-Policy: same-origin` 响应头，跨源跳转切换 Browsing Context Group 清空 `sessionStorage`；
     - `/device/approve` `inspect` 遇到瞬时错误（如 429/503）时，`<form id="approve" hidden>` 保持隐藏，弹窗内既无输入框也无重试按钮，刷新页面后 `agpmDevice` 已丢失；
     - 页面停留在弹窗期间原 Web 会话过期触发 401 `showLogin()`，此时 `location.hash` 已被清空。
- **解决方案**：
  1. **终端始终输出设备码与兜底地址**：`cli.py:282` 改为同时打印设备码 `code` 与 `${SERVER}/#device`。
  2. **延后清理并支持弹窗内切换账号与失败回退**：仅在用户完成 `approve`/`deny` 后再清理 `sessionStorage.agpmDevice`；若 `pending` 模式下 `inspect` 失败，自动取消 `form.hidden = false` 允许手动重试；在授权弹窗内增加「切换账号」按钮（退出当前 Web 会话并保留 `agpmDevice` 进入登录页）。

---

### E-08：PyInstaller 独立客户端 `_MEI` 临时目录泄漏、Windows 环境变量剥离、无稳定启动器路径与本机代理拦截（P1）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 85–90、626–637、893–916、972–985 行；[agpm/web/market.js](../agpm/web/market.js) 第 784–832 行
- **实测复现与根因**：
  1. **`agpm verify` 每次泄漏 35~45 MB `_MEIxxxxxx` 目录**：PyInstaller `--onefile` 启动 `agpm run` 时由父进程 bootloader 解压至 `/tmp/_MEIxxxxxx` 并等待子进程退出后清理。`verify_local()` 第 972–985 行在关闭 stdin 0.5 秒超时后直接对进程组发 **`SIGKILL`**（Windows 为 **`taskkill /F /T`**），bootloader 被强杀无法执行清理钩子，导致未在 0.5s 内自退的 MCP 每次 `verify` 都在 `/tmp` 或 `%TEMP%` 永久残留 ~40 MB 目录。
  2. **Windows `prepare_run()` 剥离关键系统变量**：第 893–895 行在 Windows 下仅保留 `PATH/HOME/LANG/TMPDIR/SYSTEMROOT/TEMP/TMP/USERPROFILE`，剥离了 `APPDATA`、`LOCALAPPDATA`、`PROGRAMDATA`、`COMSPEC`、`PATHEXT`、`WINDIR`（例如 Go 标准库 `os.UserConfigDir()` 缺 `APPDATA` 直接报错退出）。
  3. **独立客户端缺少稳定启动路径**：`nativeInstall()` 将二进制安装到带版本号与哈希的 `$HOME/.local/share/agent-hub/bin/${version}-${sha12}/agpm`，而 `agpm install` 将该绝对路径直接写死进 `.codex/config.toml` / `.zcode/cli/config.json`。市场每次发版升级客户端后，用户持久化到 `~/.zshrc` 的 `PATH` 立即过期，所有已装 MCP 仍绑定旧版二进制（对比 `npm` 模式已通过 `python/current` 软链解决）。
  4. **本机 `127.0.0.1` / `localhost` 市场被系统 `HTTP_PROXY` 劫持（已实测复现）**：`cli.api()` 第 85 行仅对 Tailnet `100.64.0.0/10` 使用 `ProxyHandler({})` 绕过代理；当本机开启 Clash/Mihomo 等系统代理且未配 `NO_PROXY` 时，访问 `http://127.0.0.1:8000` 会走代理失败（`tests/browser_login.py:76` 为此专门手工注入了 `NO_PROXY="127.0.0.1"`）。
- **解决方案**：
  1. `verify_local()` 超时清理先发 `SIGTERM` 等待 1~1.5 秒让 bootloader 完成 `_MEI` 回收，仍未退出再发 `SIGKILL`。
  2. Windows `prepare_run()` 补充保留 `APPDATA, LOCALAPPDATA, PROGRAMDATA, COMSPEC, PATHEXT, WINDIR`（全平台可选保留 `SSL_CERT_FILE, SSL_CERT_DIR`）。
  3. `nativeInstall()` 在校验成功后同步原子更新稳定入口 `$HOME/.local/share/agent-hub/bin/current/agpm`（Unix 软链、Windows 硬链或原子复制），`PATH` 与 MCP `config.command` 优先指向稳定路径。
  4. `cli.api()` 对 `urlsplit(SERVER).hostname in ("127.0.0.1", "localhost", "::1")` 同样使用 `ProxyHandler({})` 直连。

---

### E-09：Linux 在线升级器 `Supervisor` 与 `install.sh` 的 5 项生产部署缺陷（P1）
- **代码位置**：[deploy/install.sh](../deploy/install.sh) 第 13–14 行；[deploy/supervisor.py](../deploy/supervisor.py) 第 89、123–128、182–186、216–231、248–250、276 行；[agpm/updates.py](../agpm/updates.py) 第 38 行；[agpm/web/market.js](../agpm/web/market.js) 第 1444–1445 行
- **实测复现与根因**：
  1. **加固系统 `umask 0077` 权限阻断**：`install.sh` 以 root 创建 `/opt/agent-hub/runner` 虚拟环境时未设置 `umask 022`。在 root 默认 `umask 0077` 的加固 Linux 主机上，`runner/` 权限为 `0700 root:root`，`systemd` 以 `User=agenthub` 启动时直接报 `Permission denied`。
  2. **`pip --isolated` 清空环境致内网/代理服务器无法升级（已实测复现）**：`Supervisor.prepare()` 第 123–128 行清空环境变量并使用 `pip --isolated`（实测强制忽略 `PIP_INDEX_URL`、`HTTPS_PROXY`、`SSL_CERT_FILE` 及 `/etc/pip.conf`），且将 `stdout`/`stderr` 全丢入 `DEVNULL`，一旦网络受限或缺少对应架构 wheel，`journalctl` 无任何具体原因可查。
  3. **`Stale target` 锁死「立即升级」按钮（已实测复现）**：点击升级时若 GitHub 恰好发布了更新的构建，`handle()` 第 244 行虽已将 `state["latest"]` 刷新为最新构建，但第 249 行抛 `ValueError("Stale target")` 后被第 276 行写入 `state["error"]`；而 `updates.enqueue()` 第 38 行与前端 `market.js:1444` 在 `error` 非空时**禁止升级并隐藏「立即升级」按钮**，管理员按 `deploy/README.md` 刷新页面后无法确认升级，必须先点一次「检查更新」清掉 `error`。
  4. **回退缺少 `latest` 抛 `KeyError` 与双按钮歧义（已实测复现）**：`switch()` 第 217 行在健康检查已通过后无条件访问 `self.state["latest"]`（若初始状态未写入 `latest` 会抛 `KeyError` 误杀健康实例并回滚数据库）；且从新版本回退到旧版本后，`previous` 与 `latest` 同时指向刚退出的新版本，页面并排出现指向同一版本的「立即升级」和「切换回」两个按钮。
  5. **跨挂载盘空间漏检与失败备份残留**：`check_space()` 仅检查 `self.root`（`AGPM_UPDATE_DIR`）所在分区，未检查独立挂载的 `self.data`（`AGPM_DATA`）恢复空间；且 `switch()` 失败进入 `except` 分支时跳过了第 230 行的 `backup-*.sqlite3` 数量裁剪，反复失败会不断堆积完整数据库备份。
- **解决方案**：
  1. `deploy/install.sh` 顶部增加 `umask 022`，重装前使用 `venv --clear` 防止系统 Python 升级后残留失效软链。
  2. `Supervisor` 允许从 `/etc/agent-hub/server.env` 显式透传白名单网络配置（`HTTPS_PROXY`、`NO_PROXY`、`SSL_CERT_FILE`、`PIP_INDEX_URL`、`PIP_FIND_LINKS`），捕获失败命令末尾脱敏 stderr 记录到 systemd 日志。
  3. `Stale target` 时提示“检测到更新的发布版本，请再次确认升级”，不锁死新 `latest` 的 `enqueue("install")`；`updates.enqueue("install")` 仅校验 `target == identity(state["latest"])` 并在入队后覆盖旧 `error`。
  4. 第 217 行改为 `bool(self.state.get("latest") and newer(self.state["latest"], target))`；前端当 `previous` 与 `latest` 为同一构建时仅展示免重装的本地「切换至已缓存的 vX.Y.Z」（或隐藏重复下载按钮）；`check_space()` 同时检查 `self.root` 与 `self.data`，并在 `cleanup()` 中统一裁剪 `backup-*.sqlite3` 至最近 3 份。

---

### E-10：`/api/health` 硬编码要求三平台独立客户端齐全，常规部署永久返回 `ready: false`（P1）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 380–386 行
- **实测复现与根因**：
  - `health()` 返回 `"ready": bool(client_package()) and len(native_clients) == len(TARGETS)`。
  - 按 [README.md](../README.md) 采用源码启动、`pip install '.[server]'` 安装或仅构建单平台二进制时，`len(native_clients)` 为 `0` 或 `1`，实测 `/api/health` 永久返回 `"ready": false`，易导致接入了健康探针的反向代理或容器编排器误判服务未就绪。
- **解决方案**：
  - `/api/health` 仅在托管升级环境（`bool(updates.directory())` 或显式设置 `AGPM_REQUIRE_NATIVE_CLIENTS=1`）下要求三平台客户端全部内置，或将响应拆分为 `"ready": bool(client_package())` 与 `"nativeClients": list(native_clients)`（`Supervisor.healthy()` 校验 `len(reply["nativeClients"]) == 3`）。

---

### E-11：npm 客户端 `.tgz` 下载缺少签名描述与 SHA-256 校验（P1）
- **代码位置**：[agpm/server.py](../agpm/server.py) 第 1239–1248 行；[agpm/web/market.js](../agpm/web/market.js) 第 764–776、1038–1044 行
- **问题分析**：
  - `v0.2.8` 为三平台原生客户端补充了签名 `descriptor` 并在 `nativeInstall()` 中强制校验 `shasum`/`sha256sum`/`Get-FileHash`，但 `/api/client` 对 npm `.tgz` 仅返回布尔值 `"available": true`，`clientInstall()` 下载 `/api/client/download`（含 Tailnet 明文 HTTP 场景）后未校验任何哈希直接交给 `npm install`，且客户端下载弹窗切到 `npm` 时也不显示 SHA-256。
- **解决方案**：
  - 在 `/api/client` 中对 `client_package()` 同样生成并返回签名 `npm` 描述（含 `sha256`、`size`、`filename`），在 `clientInstall()` 与客户端弹窗中统一补齐 SHA-256 校验与展示。

---

## 4. P2 级问题详细分析与解决方案

### E-12：Web 端共同维护与历史版本更新的 4 处交互断链与 `409` 报错（P2）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 326、724、753、1100、1253、1266–1289 行；[agpm/server.py](../agpm/server.py) 第 735–744、844–846、902–911 行
- **问题分析**：
  1. **顶部「发布资源」更新共同维护插件必报 409**：用户点击首页或版本管理顶部的「发布资源」（`previous === null`）上传已有共同维护插件的新版 ZIP/Git 时，`/preview` 能正常识别同名插件并自动建议版本号 `1.0.1`，但 `market.js:1253` 仅在 `if (previous && !inline)` 时附带 `base_version`，导致用户上传完大包点击提交后报 `409 共同维护需要原版本`。
  2. **历史版本分享链接点「从此版本更新」必报 409**：通过分享链接 `/?resource=team/demo@1.0.0`（当前最新已发布为 `1.0.1`）打开旧版详情时，点击「⋯ → 从此版本更新」或复制详情页底部的 `agpm push --base-version 1.0.0` 命令，传入的是旧版本号 `1.0.0`。由于 `server.py:845` 只要传了 `base_version` 就校验 `current == base`，即使该插件没有共同维护者也会必报 `409 原版本已变化（当前 1.0.1）`，且网页表单无法修改原版本。
  3. **列表重复渲染「更新版本」与标题不一致**：`canUpdate()` 对文档资源（第 1268 行）及全部下架资源（`current_version === "none"`，第 1269 行）未限制仅在最新一行显示，导致历史 10 个版本（含 `rejected`/`pending`）每行都出现「更新版本」按钮；普通 `member` 顶栏导航名为「我的提交」（第 326 行），点开后页面 `<h1>` 却硬编码为「版本管理」（第 1277 行）。
  4. **前任维护者 `current_version` 计算失真**：`reviews()`（`server.py:905-910`）先按权限过滤出该用户可见行，再在子集上求 `published_version`，导致被移出维护者名单的用户查看自己历史提交行时 `current_version` 被算成 `"none"`。
- **解决方案**：
  - `/preview` 与 `/releases/{name}/{version}` 返回该插件真实的 `current_version`（及当前用户是否为 `maintainer`/`owned`）；前端在 `previous === null` 命中已有同名插件时自动补齐 `base_version` 与 `proposal` 状态，历史版本详情若 `version !== current_version` 则引导基于最新 `current_version` 更新；列表每个插件仅在最新一条记录展示「更新版本」，`<h1>` 与导航名称保持一致；后端 `reviews()` 从全表 `status='published'` 计算真实的 `current_version`。

---

### E-13：Safari 与 Firefox 在 Intel Mac 上被 `detectClient()` 误判为 `darwin-arm64`（P2）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 249–266、835–844 行
- **实测复现与根因**：
  - Safari 和 Firefox 均不支持 `navigator.userAgentData`，且在 Intel Mac 与 Apple Silicon Mac 上 `navigator.platform` 均固定为 `"MacIntel"`。`detectClient()` 中 `arch` 为 `undefined`，`arch === "x86"` 为假，**实测一律返回 `"darwin-arm64"`**。Intel Mac 用户在 Safari/Firefox 中复制「Agent 安装提示语」后，生成的准备脚本只含 `Darwin-arm64` 原生安装并在 `uname -m` 校验处直接 `Platform mismatch` 报错停止，未能自动回退到 `npm` 客户端安装命令。
- **解决方案**：
  - 当 macOS 浏览器不支持 `userAgentData`（无法在前端区分 `arm64` 与 `x86_64`）且市场同时提供 `darwin-arm64` 与 `npm` 包时，可在 WebGL `UNMASKED_RENDERER_WEBGL`（含 `Apple M`）辅助识别架构，或在 `setupPrompt()` 中生成按 `uname -m` 分支的准备说明（`arm64` 走独立二进制，`x86_64` 自动走 `npm` 客户端或复用本机 `agpm`）。

---

### E-14：Windows 下自定义 Agent 项目级 MCP 启动器路径大小写敏感与 `--skills-dir` 反斜杠提示（P2）
- **代码位置**：[agpm/cli.py](../agpm/cli.py) 第 402、412–414、423 行
- **问题分析**：
  1. 为自定义 Agent 安装项目级 MCP 时，`location()` 第 423 行用 `digest(str(base).encode())[:16]` 计算启动器目录名。Windows 不同终端对当前路径常有盘符/目录大小写差异（如 VS Code 终端 `c:\work\app` vs PowerShell `C:\Work\App`），直接对原始字符串做 SHA-256 会算出两个不同的绑定路径，导致换终端后 `verify`/`update`/`uninstall` 找不到已安装目标。
  2. Windows 用户习惯输入 `--skills-dir .claude\skills`，第 413 行拦截 `\` 后报错 `--skills-dir 须为用户主目录或项目根目录下的相对路径，不能包含 ..`，未指出不能包含反斜杠 `\`（或未在 CLI 入口自动将平台分隔符规范化）。
- **解决方案**：
  - 第 423 行计算项目路径哈希前统一使用 `os.path.normcase(str(base.resolve()))`；`--skills-dir` 报错文案明确提示“请使用正斜杠 `/` 分隔相对路径”。

---

### E-15：组合资源 `integrationPrompt` 的 MCP 确认边界、同名文档冲突与嵌套引用提示（P2）
- **代码位置**：[agpm/web/market.js](../agpm/web/market.js) 第 877–893 行；[agpm/cli.py](../agpm/cli.py) 第 711–718 行；[agpm/web/guide.html](../agpm/web/guide.html) 第 35 行
- **问题分析**：
  1. `integrationPrompt()` 第 882 行对引用的每个 MCP 在同一代码块内连续输出 `agpm install ...`、`agpm inspect ...`、`agpm verify ... --yes`，缺少像 `installPrompt` 第 4 步那样的显式阻塞分隔语句（“仅在我同意启动后执行以下命令”），全自动 Agent 易不经暂停直接执行 `verify --yes` 拉起外部程序。
  2. 当一个 `team` 或 `workflow` 引用了多个同类型文档（如两个不同的 `role`：`pm-role@1.0.0` 和 `qa-role@1.0.0`）时，第 880 行对两者均提示“放置 `ROLE.md`”，造成文件名冲突；且当引用了另一个含子引用的 `agent`/`workflow` 时，`agpm export` 仅输出其 Markdown 正文，未提示检查被引用组合资源自身的 `references`。
  3. `guide.html` 第 35 行仍描述为“列出直接引用的插件安装命令和**文档链接**”，与当前实际生成 `agpm export` 命令的行为不一致。
- **解决方案**：
  - 在 `integrationPrompt()` 中将 MCP 的 `agpm verify ... --yes` 单独拆到“展示 `agpm inspect` 结果并暂停等待用户明确同意后”的步骤；同一类型存在多个文档引用时按 `<name>-<TYPE>.md` 或子目录区分落位；`agpm export`（或接入提示语）在导出含 `references` 的组合文档时向 `stderr` 提示其包含的子引用清单；同步更新 `guide.html` 第 35 行表述。

---

## 5. 建议修复顺序与回归验证要点

1. **第一优先级（合入 v0.2.9 前必做，消除 P0 死锁与核心 P1 风险）**：
   - 修复 `E-01` + `E-04`（保留管理员带审计过户 + 移除/降级成员前检查 `plugin_owners` + `direct` 发版与审批要求 `admin`/`publisher` 角色）；
   - 修复 `E-02` + `E-05`（单插件最多 1 条 `pending`、允许管理员 `reject` 待审项或隐藏时自动驳回、允许在 `hidden` 状态下执行单版本 `revoke`/`withdraw`）；
   - 修复 `E-06` + `E-07`（修复 `cli.login` `listener.proof` 0ms 空转循环、始终在终端打印 8 位设备码、Linux 无桌面/容器自动回退手动设备码、前端延后清理 `agpmDevice` 并支持失败展示输入框与切换账号）；
   - 修复 `E-03`（`Supervisor.recover()` 改为临时文件校验后 `os.replace` 原子替换并清理 `-wal/-shm`，增加 `SIGTERM` 优雅停子进程）。
2. **第二优先级（保障跨平台客户端与生产升级体验，P1）**：
   - 修复 `E-08`（`verify_local` 先 `SIGTERM` 后 `SIGKILL` 防止 `_MEI` 泄漏、Windows MCP 补齐 `APPDATA`/`COMSPEC` 等系统变量、原生客户端维护 `bin/current` 稳定入口、本机回环地址绕过 `HTTP_PROXY`）；
   - 修复 `E-09` + `E-10` + `E-11`（`install.sh` 设 `umask 022`、`Supervisor` 支持受控镜像/代理环境变量与失败日志、`Stale target` 不锁死新目标升级按钮、`/api/health` 按部署模式区分 `ready`、npm `.tgz` 补齐签名 `sha256` 校验）。
3. **第三优先级（打磨共同维护与跨浏览器细节，P2）**：
   - 修复 `E-12` ~ `E-15`（`/preview` 与详情补齐真实 `current_version`、Intel Mac Safari/Firefox 架构兼容、Windows 自定义 Agent 路径 `normcase` 及 `integrationPrompt` 暂停边界优化）。
4. **配套回归测试清单**：
   - 单元测试：原所有者被移出租户后管理员可带理由接管过户；`publisher` 降级为 `member` 后 `publish_now` 被拒；`hidden` 状态下撤销高危版本后再恢复资源不会重放高危版本；损坏的 `market.sqlite3` 经 `Supervisor.recover()` 能成功恢复；`cli.login` 在 `listener.proof` 提前置值时不产生紧循环且本地 `127.0.0.1` 在设置 `HTTP_PROXY` 时仍可直连。
   - 浏览器测试（Playwright）：回环授权弹窗关闭/报错后仍可手动输入终端设备码或切换账号；`Stale target` 刷新后仍可点击升级最新构建。
