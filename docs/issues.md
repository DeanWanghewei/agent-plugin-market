# 问题排查与解决方案 · v0.2.1 审计报告

> **后续更新说明**：本报告中的 29 项基线问题已在 v0.2.2 中修复 24 项；针对 v0.2.2 新增的「让 Agent 安装与适配 MCP / Skill 等资源」功能的专项问题排查与解决方案见新文档 [issues-agent-install.md](issues-agent-install.md)。

本文基于对 `agent-plugin-market`（v0.2.1）全量代码的静态审计、原有单元测试套件验证，以及新增的 **3 组专项探测测试**（服务端状态机与安全探测、CLI 安装/升级/回滚探测、跨模块边界探测）整理而成。报告涵盖已实测复现的实现缺陷、架构与产品设计漏洞、安全与工程化隐患，并给出可直接落地的修复方案与回归测试要点。

---

## 1. 问题总览与优先级矩阵

| 编号 | 级别 | 类别 | 涉及模块 | 问题简述 |
| --- | --- | --- | --- | --- |
| C-01 | P0 | 实现缺陷 | `agpm/cli.py` | MCP `rollback` 未回写 Agent 配置文件且未恢复 `runtime`，回滚后状态损坏 |
| C-02 | P0 | 实现缺陷 | `agpm/cli.py` | `agpm update` 默认 `--scope user`，更新项目级插件会误装到用户全局目录 |
| C-03 | P1 | 实现缺陷 | `agpm/cli.py` | `agpm market add --tenant` 默认租户在 `install/verify/uninstall` 中被错误覆盖失效 |
| C-04 | P1 | 实现缺陷 | `agpm/cli.py` | 非交互终端（CI/脚本）未传 `--yes` 时静默不执行且退出码返回 `0`（伪成功） |
| C-05 | P1 | 实现缺陷 | `agpm/cli.py` / `agpm/package.py` | Skill 安装强制 `0o600` 权限，压缩包内 `scripts/*.sh` 等可执行位丢失 |
| C-06 | P2 | 实现缺陷 | `agpm/cli.py` | 交互式选择多个 Agent 输入 `"zcode, codex"` 时未 `.strip()` 导致校验报错 |
| C-07 | P1 | 实现缺陷 | `agpm/cli.py` | MCP 握手校验遇 stdout 非 JSON 日志即崩溃，且分块读取重复解析历史行 |
| C-08 | P2 | 实现缺陷 | `agpm/cli.py` | `detect()` 未捕获目录 `PermissionError`，受限环境下 `agpm doctor` 直接崩溃 |
| S-01 | P0 | 实现缺陷 | `agpm/server.py` / `agpm/cli.py` | `/plugins` 列表携带全量 `files` 数组且无分页，约 19 个大包即可撑爆 CLI 2 MiB 读取上限 |
| S-02 | P1 | 性能缺陷 | `agpm/server.py` | `release()` 使用 `SELECT *`，导致 `resolve`、`review`、`/events` 每次加载最大 32 MiB BLOB |
| S-03 | P1 | 实现缺陷 | `agpm/imports.py` / `agpm/web/market.js` | `SKILL.md` 的 `name` 非法时预览放行但前端 `slug` 只读，用户无法修正也无法提交 |
| S-04 | P1 | 实现缺陷 | `agpm/package.py` | `SKILL.md` frontmatter 正则 `\s*` 跨行匹配，空 `name:` 会吞并下一行内容 |
| S-05 | P2 | 实现缺陷 | `agpm/package.py` / `agpm/server.py` | 非 UTF-8 `SKILL.md` 触发 `UnicodeDecodeError`，向客户端暴露原始 Python 异常文本 |
| S-06 | P1 | 实现缺陷 | `agpm/imports.py` | 单仓多插件选择根目录时，`select_folder` 会把子插件目录与无关目录一并打包 |
| S-07 | P2 | 实现缺陷 | `agpm/server.py` | Web 预览自动建议版本号未过滤 `rejected` 状态，被驳回的高版本号会污染后续建议 |
| S-08 | P1 | 实现缺陷 | `agpm/server.py` | 中间件强制要求 `Content-Length` 导致 chunked 请求全部 413；普通 JSON 接口却允许 32 MiB 请求体 |
| D-01 | P0 | 设计缺陷 | `agpm/server.py` | 插件所有权永久锁死首位提交人，无转让机制；原作者移出租户后管理员也无法发版修复 |
| D-02 | P1 | 设计缺陷 | `agpm/server.py` | 版本被驳回（`rejected`）后版本号永久作废，无法修复后同版本重提 |
| D-03 | P0 | 安全设计 | `agpm/server.py` | 撤销（`revoke`）最新风险版本后，市场目录自动回退暴露可能含同一漏洞的旧版本 |
| D-04 | P1 | 权限设计 | `agpm/server.py` / `agpm/web/market.js` | 租户管理员可自提自发、自审本人待审单，缺乏双人复核；`reviewer` 角色仅只读无审批权 |
| D-05 | P1 | 权限设计 | `agpm/server.py` | 超级管理员无法查看或接管未加入的租户，租户唯一管理员离职后无法在系统内恢复 |
| D-06 | P1 | 部署设计 | `agpm/server.py` | 限流仅按直连 `client.host` 计数，反向代理部署下全员共享同一 IP 配额互相锁死 |
| D-07 | P1 | 安全设计 | `agpm/server.py` | `/releases`、`/push` 无提交配额，`/events` 无限流与幂等约束，单用户可撑爆存储或污染看板 |
| D-08 | P2 | 安全设计 | `agpm/server.py` | 设备授权缺少 `deny` 拒绝动作及设备会话列表/吊销接口；过期 `sessions` 永不清理 |
| D-09 | P2 | 契约设计 | `agpm/package.py` / `agpm/cli.py` | Skill 清单允许声明 `inputs`（含 `secret`），Web 展示必填但 CLI 安装时完全忽略 |
| O-01 | P1 | 密钥安全 | `agpm/server.py` | Ed25519 签名私钥明文存储在业务库 `market.sqlite3` 中，数据库备份即泄露签名根信任 |
| O-02 | P2 | 资源治理 | `agpm/cli.py` | `configure` 与 `uninstall` 从不清理系统钥匙串旧条目及本机 `archives/`、`runtime/` 缓存 |
| O-03 | P1 | 运行兼容 | `agpm/cli.py` / `bin/agpm.cjs` | MCP 配置写入 `agpm.cjs`（依赖 `env node`），macOS 桌面端 GUI Agent 因 `PATH` 无 `node` 启动失败 |
| O-04 | P2 | 打包发布 | `agpm/web/market.js` / `package.json` | Web 客户端下载链接默认 404；版本号硬编码在 5 处且已漂移；前端 Tailnet 网段判断过宽 |

---

## 2. CLI 客户端实现缺陷与解决方案

### C-01：MCP `rollback` 未回写配置文件且未恢复 `runtime`（P0）
- **代码位置**：`agpm/cli.py`
- **解决方案**：在 `rollback` 分支校验并恢复 `previous["runtime"]` 目录，当 `entry["config"] != previous["config"]` 时调用 `config_write` 原子回写 Agent 配置。

### C-02：`agpm update` 默认 `--scope user` 导致项目级插件误装到全局（P0）
- **代码位置**：`agpm/cli.py`
- **解决方案**：将 `update` 的 `--scope` 默认值改为 `None`，先通过 `existing(index, args)` 查找唯一匹配的已安装目标并沿用其 `agent` 与 `scope`。

### C-03：市场默认 `--tenant` 在插件命令中被错误覆盖（P1）
- **代码位置**：`agpm/cli.py`
- **解决方案**：仅当 `args.plugin` 包含 `"/"` 时才从坐标前缀提取租户，否则回退 `PROFILE.get("tenant")`。

### C-04：非交互终端未传 `--yes` 时静默退出且返回码为 `0`（P1）
- **代码位置**：`agpm/cli.py`
- **解决方案**：`confirm()` 在 `not sys.stdin.isatty()` 时直接抛出 `ClientError`，返回非零退出码。

### C-05：Skill 压缩包内脚本可执行权限被剥离（P1）
- **代码位置**：`agpm/package.py`、`agpm/cli.py`
- **解决方案**：提取归档内可执行条目集合，在 `publish_files()` 中按路径恢复 `0o700`。

### C-06：交互式输入多个目标 Agent 未去除首尾空格（P2）
- **代码位置**：`agpm/cli.py`
- **解决方案**：对 `choice.split(",")` 每项执行 `.strip()` 并过滤空项。

### C-07：MCP 握手校验对非 JSON 行脆弱且重复解析缓冲区（P1）
- **代码位置**：`agpm/cli.py`
- **解决方案**：按 `\n` 增量消费缓冲区，跳过非 JSON 启动日志行，匹配 `id == 1` 的 JSON-RPC 响应。

### C-08：`detect()` 未捕获文件系统权限错误（P2）
- **代码位置**：`agpm/cli.py`
- **解决方案**：捕获 `OSError`，不可访问的目录按未发现处理。

---

## 3. 服务端与包校验缺陷与解决方案

- **S-01（P0）**：`/plugins` 列表剔除 `files` 大数组、增加分页参数并提供 `/plugins/{name}/latest` 轻量解析接口。
- **S-02（P1）**：`release()` 默认不查 `artifact` BLOB，仅下载接口显式传入 `with_artifact=True`。
- **S-03（P1）**：`candidates()` 在预览阶段即校验 `name` 符合 `SLUG` 规则。
- **S-04（P1）**：统一 `SKILL.md` frontmatter 解析，用水平空白 `[ \t]*` 替代跨行的 `\s*`。
- **S-05（P2）**：捕获 `UnicodeDecodeError` 并返回可读的 UTF-8 编码提示。
- **S-06（P1）**：单仓多插件按嵌套候选前缀排除子插件目录文件。
- **S-07（P2）**：预览自动版本号建议跳过 `rejected` 状态并避开已占用版本号。
- **S-08（P1）**：通过 ASGI 流式中间件按上传接口（32 MiB+）与普通接口（64 KiB）分级限制请求体字节数，兼容 chunked 传输。

---

## 4. 架构、安全与打包治理方案

- **D-01（P0）**：支持租户管理员转让插件所有权（`PUT /api/t/{tenant}/plugins/{name}/owner`）并记录审计。
- **D-02 ~ D-04（P1/P0）**：明确驳回版本处理规范；撤销高危版本时支持联动下架旧版本；生产环境可开启双人复核约束。
- **D-05（P1）**：提供超管补充租户管理员接口（`POST /api/admin/tenants/{tenant}/admins`）及理由审计。
- **D-06 ~ D-08（P1/P2）**：反代配置可信转发头；对提交（30/min + 50 待审上限）与事件（120/min）限流；设备授权支持 `deny` 及个人菜单会话查看与撤销（`/api/sessions`）。
- **D-09（P2）**：禁止在 `skill` 清单中声明无效的 `inputs`。
- **O-01 ~ O-04（P1/P2）**：签名私钥独立存储于 `signing.key`（或 `AGPM_SIGNING_KEY_FILE`）并迁移清理数据库旧字段；`uninstall`/`configure` 自动回收未引用的钥匙串凭据与缓存；桌面端 MCP 启动脱离 `node` `PATH` 依赖；版本号收敛至 `agpm.__version__` 并由 `/api/client` 提供客户端包探测下载。
