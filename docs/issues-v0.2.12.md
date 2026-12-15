# 问题排查 · v0.2.10 ~ v0.2.12 及当前未提交改动（资源级授权）

范围：近期提交（`a8f955f`..`6d01dc7`）与工作区未提交的「资源级授权」改造，含 CLI 帮助、个人通用 Skill、在线升级器。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| Python 单元测试（89 项，Python 3.11，含服务端依赖） | 通过 |
| `node --check` market.js / theme.js、`git diff --check` | 通过 |
| `tests/browser_smoke.py`、`tests/browser_resources.py`（Playwright） | 通过 |
| `tests/browser_login.py`、`upgrade_smoke.py`、真实 systemd/Windows | 未运行 |

说明：默认 `python3` 缺依赖，需用带 fastapi/httpx/cryptography 的环境。httpx 0.24 的 `raise_for_status()` 不返回 response，`test_sharing` 在该版本下会误报，已用补丁绕过。项目声明 `httpx>=0.28`，这属于环境问题，不是缺陷。

标注说明：「已复现」指用脚本在临时库实测。「代码依据」指仅静态分析。

## 总览

| 编号 | 级别 | 状态 | 问题 |
| --- | --- | --- | --- |
| F-01 | P1 | 已复现 | 旧发布接口与未带 `revision` 的 `publish` 审核，使新版对既有外部分享静默生效 |
| F-02 | P1 | 已复现 | 版本管理中增删协作者后，同弹窗的发布/转让/隐藏必报 409 |
| F-03 | P1 | 代码依据 | 升级后未刷新的旧页面：分享面板抛 TypeError，转让/隐藏确认框丢失分享摘要 |
| F-04 | P2 | 已复现 | 顶部「发布资源 → 在线编辑」更新已有文档发送 `intent=create`，必报 409 |
| F-05 | P2 | 已复现 | 已过期的待接受邀请被 `close_grants` 改成 `cancelled`，污染审计并递增来源资源 `revision` |
| F-06 | P2 | 已复现 | 已停用的共同维护者在 `/access` 与 `/maintainers` 中不一致 |
| F-07 | P2 | 已复现 | `agpm help --json` 把可选的 `topic`（`nargs="*"`）标成 `required: true` |
| F-08 | P2 | 已复现 | 撤销/下架的引用在 `reference_states` 中显示为 `unavailable`，前端的「已撤销/已下架」文案永不出现 |
| F-09 | P2 | 代码依据 | 直接 HTTPS 模式的升级器：证书缓存、空路径校验、按 IP 校验 |
| F-10 | P2 | 代码依据 | 已打开页面内粘贴 `#share=` 不触发领取，令牌留在地址栏 |
| F-11 | P2 | 已复现 | 升级器收到 SIGTERM 时错误横幅显示 `InterruptedError` |
| F-12 | P2 | 部分验证 | Windows 项目级路径大小写不同，`binding_id` 不同 |

## F-01 旧接口绕过外部分享确认（P1，已复现）

- 位置：`agpm/server.py:886`（`submit` 仅拦截 `scope=="platform"`）、`1060-1063`（`review` 仅在带 `revision` 或平台范围时校验）；对照 `transfer` 已检查 `any(sharing.summary(...).values())`。`agpm/cli.py:1222` 的 `push` 同样只在平台范围要求确认。
- 复现：`restricted` 资源有一条已被外部账号领取的链接。用旧接口 `POST /api/t/team/releases`（不带 `intent`、`revision`）发布 `1.1.0` 返回 200，外部领取人立即可下载 `1.1.0`。共同维护者提交 `1.2.0` 后，所有者调用 `review(publish)` 不带 `revision` 也返回 200，外部领取人同样可下载。
- 预期：存在有效链接或团队授权时，旧接口和缺 `revision` 的 publish 应返回 409，要求刷新后确认受众。`publication-context` 应返回是否存在额外分享，`agpm push` 在此情况下提示。
- 影响：「受限/本团队」资源的新版脚本在无提示下对外部链接持有人和已接受团队分发。授权改为按整资源后，这个窗口比逐版授权时更大。
- 建议：在 `submit`（无 `publication` 分支）和 `review(publish)` 中，凡存在有效分享，一律要求并校验 `revision`。补充失败后通过的回归测试。

## F-02 协作者变更后 revision 过期（P1，已复现）

- 位置：`agpm/web/market.js:1504-1538`（`manageMaintainers` 只重绘 `#maintainers`）、`1540-1604`（`review(item)` 复用旧 `item.revision`）、`agpm/server.py:544-546`（每次增删都 `bump`）。
- 复现：所有者打开某版本的「管理版本」，取得 `revision=3`。在弹窗内添加协作者后，用旧 `revision=3` 调用 `publish` 与 `PUT /owner`，均返回 409。
- 影响：关闭弹窗后再点「查看」仍用列表里的旧值，持续 409，只能切换导航重载。`browser_resources.py:227-236` 修改协作者后直接关闭弹窗，未覆盖这一步。
- 建议：`PUT /maintainers` 返回新 `revision`，前端同步 `item.revision`；`review()` 遇 409 时重新读取列表。

## F-03 升级后旧页面不兼容（P1，代码依据）

- 位置：`agpm/sharing.py:77-95`（`versions[].link/grants` 迁到 `sharingState`）、`agpm/server.py:999-1002`（`shares` 改名为 `sharingState`）。
- 影响：升级窗口内未刷新的 0.2.11 页面，「分享与权限」访问 `v.grants.map` 抛原始 TypeError。「版本管理」的 `item.shares` 变为空，转让、隐藏的确认框漏掉全部分享风险摘要，用户确认后因 `revision` 匹配而成功执行。
- 建议：`/access` 与 `/reviews` 暂时同时返回旧字段（空或兼容值）；写接口要求客户端声明协议版本，旧版返回 409「请刷新页面」。同时给 `market.js` 加缓存校验。
- 未运行浏览器复现，结论来自对比 `HEAD` 与当前代码。

## F-04 在线编辑更新已有文档报 409（P2，已复现）

- 位置：`agpm/web/market.js:1256`（`previous===null` 时不取 `publication-context`）、`1362`（仅 Skill/MCP 路径在预览后填 context）、`1439`（`context?.intent || "create"`）。
- 复现：资源 `guide@1.0.0` 已存在，用顶部「发布资源 → 在线编辑」填入同名 `1.0.1`，请求 `intent=create`，服务端返回 409「资源已变化，请重新确认创建或更新」。
- 影响：用户只能改走版本管理页的「更新版本」，错误提示没有给出出路。同名更新在编辑模式下没有 `base_version` 与 `revision`。
- 建议：编辑器模式提交前，按标识调用 `publication-context` 获取 `intent` 和 `revision`。

## F-05 过期邀请被改为 cancelled（P2，已复现）

- 位置：`agpm/access.py:125-135`（`close_grants` 的 `WHERE status IN ('active','pending')` 未排除过期记录）、`56-68`（`backfill` 跳过过期记录，但不将其置为 `expired`）、`agpm/teams.py:58-59`。
- 复现：邀请 `pending` 且 `expires_at` 已过 10 天，接收团队关闭「接收共享邀请」。`team/demo` 的 `revision` 从 3 变为 4，并产生 2 条 `grant:cancelled` 审计，操作人为接收团队管理员。
- 建议：`close_grants` 先将过期的 `pending` 置为 `expired`，不写取消审计，也不调用 `bump`。

## F-06 已停用的协作者展示不一致（P2，已复现）

- 位置：`agpm/sharing.py:91`（`/access` 过滤 `disabled_users`）与 `agpm/server.py:547-548`（`/maintainers` 不过滤）。`/api/t/{tenant}/members` 也不返回停用状态。
- 复现：停用协作者 `dev` 后，`/access` 返回 `[]`，`/maintainers` 返回 `["dev"]`，成员列表无停用标识。
- 影响：所有者在不同面板看到不同名单，无法判断是否还需移除。
- 建议：统一口径（返回但标注「已停用」更便于移除）。

## F-07 `help --json` 可选参数标为必填（P2，已复现）

- 位置：`agpm/cli_help.py:15-19`。`topic` 为 `nargs="*"`，argparse 对位置参数设置 `required=True`，输出 `required: true`，与实际省略后显示总览的行为矛盾。
- 影响：Agent 按 JSON 命令树推断参数时会误判必填；`search` 的 `query`（`nargs="?"`）输出为 `false`，两者不一致。
- 建议：对 `nargs in ("*", "?")` 输出 `required: false`，并补单元测试。

## F-08 撤销引用的状态文案无法到达（P2，已复现）

- 位置：`agpm/server.py:790-796`（`reference_states` 在无 `access.paths` 时把状态改为 `unavailable`）、`agpm/web/market.js:480-483`（有 `已下架/已撤销` 映射）。
- 复现：所有者发布引用 `sdk@2.0.0` 的工作流，撤销 `sdk@2.0.0` 后，`/document` 与 `/releases` 均返回 `unavailable`。原因是 `access.paths` 只对 `published` 版本返回路径，撤销版本无路径。
- 影响：工作流所有者看不到引用被撤销，只看到「不可用」；与设计文档「未授权引用仅显示不可用」一致，但已授权的撤销引用也被一并隐藏。
- 建议：先判断调用方对该引用的资源级权限，再决定是否展示 `withdrawn/revoked`，或确认这是有意取舍后删除前端的无效分支。

## F-09 直接 HTTPS 升级器（P2，代码依据）

- 位置：`deploy/supervisor.py:140-153`、`359-374`。
- 问题：
  1. 证书上下文仅在构造时读取一次，磁盘证书续期后在线升级的健康检查仍用旧证书，触发误回滚。
  2. `Path("").resolve(strict=True)` 返回当前目录（已验证），`AGPM_UPDATE_TLS_KEY=""` 不会在配置阶段报错，要到启动 uvicorn 才失败。
  3. 健康检查直接请求 `https://<监听 IP>`。公共 CA 证书不含私网 IP SAN，与 `deploy/README.md:38` 所称可使用 CA 证书不一致。
- 影响：仅用于直接 HTTPS 部署，不影响默认回环 HTTP。
- 建议：每次检查前重新加载证书；校验路径必须是非空文件；按 `AGPM_ORIGIN` 主机名设置 SNI 或在文档中说明限制。

## F-10 已打开页面内的 `#share=` 不触发（P2，代码依据）

- 位置：`agpm/web/market.js:22-25`（仅脚本首次加载时解析）、`299-354`（无 `hashchange`）。
- 影响：在已登录标签页粘贴领取链接无反应，令牌留在地址栏直到刷新。
- 建议：监听 `hashchange`，读取后立即 `replaceState` 并触发领取流程。

## F-11 SIGTERM 时错误横幅显示异常类名（P2，已复现）

- 位置：`deploy/supervisor.py:70`（兜底文案）、`198-199`、`281-282`（`InterruptedError`）。
- 复现：`failure_reason(InterruptedError())` 返回「InterruptedError，请查看升级器日志」。
- 影响：下载中重启服务时，系统升级页和历史显示英文异常类名，且绕过了「上次操作中断」的恢复提示。
- 建议：`serve()` 中单独处理 `InterruptedError`，写入「升级被服务停止中断，已保留安装包片段」。

## F-12 Windows 项目级路径大小写（P2，部分验证）

- 位置：`agpm/cli.py:636-637`（`binding_id` 使用原始路径字符串）、`416-445`（`location` 仅对 MCP 启动器做 `normcase`）。
- 验证：在 Python 中构造两个大小写不同的 `PureWindowsPath`，二者相等但 `binding_id` 不同。未在真实 Windows 上跑。
- 影响：同一项目从不同终端进入，可能找不到已有绑定，维护命令报「未找到唯一目标」。
- 建议：在真实 Windows 验证后，对 `binding_id` 的路径做 `normcase`。

## 已核查无缺陷

- 个人通用 Skill（`--scope user --agent universal`）：安装、预演、验证、适配、更新、回退、卸载、列表、统计上报，以及与 `codex/dsh` 同目录冲突的拦截均正常。
- `agpm help` 在选择市场前退出，子命令递归与未知主题的退出码正常。
- 断点续传：跨域重定向不带 `Authorization`，拒绝压缩编码，`200` 时清空片段，`206/416` 区间校验，安装前全量摘要校验。

## 遗留未验证

真实 Linux systemd、Windows、真实 SSO 登录、`browser_login.py`、`tests/upgrade_smoke.py`（需要完整 CI wheel）、F-03/F-09/F-10 的浏览器与部署复现。

附：复现脚本在会话临时目录 `scratch/probe_bugs.py`、`scratch/probe_more.py`，未加入仓库。
