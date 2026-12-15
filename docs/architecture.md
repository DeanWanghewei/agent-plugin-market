# 系统设计 · v0.1

设计状态为待评审。路径和协议参考现有代码与官方文档，实际客户端兼容性需要按版本和系统验证。本文所有域名、命令、容量和时效均为建议或示例。

## 1. 部署与信任边界

建议使用 Next.js + TypeScript 和 FastAPI + SQLAlchemy，首期用一个模块化后端、一个独立隔离的导入 Worker 和 PostgreSQL 任务表。制品使用内网 S3 兼容存储，客户端用 Go 构建签名单文件。先用数据库按名称、中文描述、标签匹配与日聚合，有查询瓶颈再引入专用搜索或分析库。CLI 无常驻服务。

```mermaid
flowchart LR
  W[市场和管理 Web] --> A[市场 API]
  C[agpm CLI] --> A
  A --> I[公司 SSO]
  A --> D[(PostgreSQL)]
  A -->|鉴权后流式下载| O[(只读发布区)]
  R[Git / 上传 / 服务器源] --> Q[隔离导入 Worker]
  Q --> T[(暂存与扫描区)]
  Q --> D
  T --> P[所有者发布时签名]
  P --> O
  P --> D
  C --> K[本机密钥库]
  C --> F[Agent 配置和 Skill 目录]
  F -->|按需启动| L[agpm run]
  L --> K
  L --> M[本机 MCP 子进程]
```

API 划分认证、租户、目录、版本与发布、分发、统计模块。导入器只读特定源、写暂存区，不能签名或改已发布对象。发布任务以独立身份核验所有者确认的摘要，调用受管签名密钥。市场不托管 MCP 执行，也不代理用户业务请求。内网部署可用反向代理统一 TLS 域名。备份数据库、制品与签名公钥历史并做恢复演练，私钥留在独立密钥服务。生产禁用测试账号，应用日志对登录、回传和下载关闭请求体记录。

## 2. 企业登录协议

实际接入方式见 [认证适配器](../agpm/auth.py) 和 [部署说明](../README.md)。

| 环节 | 现有认证流程 | 市场实现建议 |
| --- | --- | --- |
| 认证 | `POST /api/auth/login` 接收 username、password，后端向 `https://{sso.server_url}/api/login` POST 同名 JSON，超时 10 秒 | 相同适配器协议。域名固定、验证 TLS、限制频率，凭据仅在该次认证中转，禁止落库、入队或追踪。失败用统一提示，区分 401 和上游不可用 503。 |
| 身份 | 成功要求 `code == "0"`，result 中读取 username、cnName/name、email、role 等，以 username 关联 IdentitySso 和 PlatformUser | 仅取必要字段。优先使用公司确认的稳定员工 ID，否则暂用 provider + 规范用户名，缺少可信用户名时拒绝建号。改名或回收需人工核对。忽略上游 token，SSO 角色不直接授予市场权限。 |
| 会话 | 自签 JWT，sub 为平台用户 ID，`GET /api/auth/me` 返回身份，`app.super_admins` 配置超管 | 独立签名、issuer、audience 和用户表，复用认证方式。Web 同站 HttpOnly、Secure、SameSite Cookie，变更请求校验 Origin 和 CSRF。CLI 用 Bearer。每次重新查 active、成员与当前超管名单。 |

这是账号密码校验接口，没有证据表明可直接复用 其他应用的浏览器会话。若公司要求免输密码或 MFA，需向认证团队获取相应跳转协议和应用注册。新用户首登创建个人身份，默认无租户和管理权限。禁止沿用调试模式自动提权。超管配置走受控变更，移除后立即失权。成员离职时应及时移除租户权限。会话续期不替代成员资格检查。

**CLI 设备登录**

1. `agpm login` 请求 `POST /api/device/start` 获取临时设备凭据、短码与轮询间隔。本机监听 127.0.0.1 随机端口，默认浏览器使用 URL 片段接收短码、端口和随机状态。
2. 浏览器复用市场会话，必要时先完成登录。用户核对账号、设备和权限后确认。服务端签发一次性校验值，经本机回调交给 CLI。远程终端或 `--no-browser` 模式改用手动输入短码。两种方式的授权请求都在 5 分钟后过期。
3. CLI 在 `POST /api/device/token` 用临时设备凭据换取会话。已启用回调的授权还需匹配校验值。服务端原子消费授权，只保存会话令牌摘要。网页和 CLI 分别按 30 天滚动续期，退出或撤销立即失效。使用 `--publish` 需额外确认创建与发布权限，实际操作仍需验证租户角色和资源归属。

## 3. 数据与授权

每次请求的 actor 来自会话，URL 中的 tenant 只是请求目标。对目标租户、对象、权限和动作一起判定。跨租户读取必须有具体版本授权和有效的消费方成员关系。用统一 resolver 服务详情、搜索、安装、下载、更新及看板。缓存键含消费租户、权限版本与查询参数。权限变化同步失效，实际下载重新检查，制品桶无公共读权限。

| 表或表组 | 核心字段与约束 |
| --- | --- |
| users / identities / device_sessions | user_id、active；unique(provider,subject)；session_id、刷新凭证哈希、expires_at、revoked_at |
| tenants / memberships / member_roles | tenant_id、稳定 slug、status；unique(tenant_id,user_id)；多角色与成员状态。保留已删除 slug 避免旧命令指向新主体 |
| sources / import_jobs | owner_tenant、kind、locator、credential_ref、resolved_commit、path、status、diagnostics。凭据引用指向企业密钥服务 |
| plugins / releases / artifacts | unique(owner_tenant,slug)、type、maintainer；unique(plugin_id,semver)、manifest、digest、status、signed_descriptor；私有存储键和各平台包摘要 |
| reviews / grants | release_id、digest、reviewer、decision；release_id、consumer_tenant、双方批准人、有效期、撤销时间 |
| install_attempts / events | consumer_tenant、user_id、release_id、attempt_id、target_id、agent、stage、outcome、error_code、时间；unique(event_id)，每目标每阶段终态幂等 |
| daily_metrics / audit_log | 聚合含日期、租户、维度；审计含操作人、租户、对象、变更摘要、理由、trace_id。只追加，独立访问权限 |

所有租户子表使用含租户的复合外键。PostgreSQL [行级安全](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)作为第二层隔离，事务内设置租户上下文，应用角色无表所有权与 BYPASSRLS。跨租户目录通过受限的授权投影只暴露允许的字段，不能放开来源凭据、审核备注和成员。后台任务明确携带租户。超管排障使用独立有时限的审计上下文。

## 4. 来源到不可变版本

```text
所有者创建或更新 → 校验 → 签名发布 → 下架或撤销单个版本
共同维护者提交 → 校验 → 所有者确认发布或驳回
```

每个资源最多保留一个新待确认版本，每名提交人在每个租户最多积压 50 个待确认版本。管理员可驳回提交或填写原因转让所有权。所有者失去发布者或管理员角色后，立即失去所有者操作权限。管理员可隐藏整个资源，所有在架版本同时停止分发，禁止再发布。隐藏前和隐藏期间下架或撤销的版本都不会随资源恢复。

- Git 使用管理员登记的连接及最小只读授权。分支、标签解析为 commit，单仓多包记录子目录。Webhook 校验签名、防重放，按源、commit、路径幂等。禁用未批准的子模块、外部过滤器和安装钩子。服务器源由只读挂载或受限同步程序提供，拒绝随意填写绝对路径。
- 参考 OWASP [上传](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html)及[服务端请求限制](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)。出站仅允许登记的主机与地址段，校验解析结果，禁跨域重定向和元数据地址。上传先隔离，限制压缩与展开大小、文件数、层数，拒绝越界路径、符号链接、设备文件和大小写冲突。扫描凭据、恶意文件、脚本、可疑指令及许可证，README 消毒并禁外链跟踪。导入不执行仓库代码。
- Skill 按 [Agent Skills 规范](https://agentskills.io/specification)校验目录与 frontmatter，资源和脚本一并审查。MCP 参考 [Registry schema](https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json)映射 packages、remotes、环境变量及秘密标记，转换为[市场内部清单样例](../examples/plugin.json)。未知类型、缺少入口文件、未声明输入、秘密默认值或动态 shell 字符串拒绝发布。权限声明仅作披露，实际权限还依赖服务端令牌范围和系统隔离。
- 本地 MCP 首期仅接收预构建的指定系统及架构产物，入口必须在包内，需解释依赖和网络目标。远程 MCP 只分发固定 HTTPS 端点、授权策略和工具清单，无本地二进制。运行时下载依赖、从源码构建留给后续隔离构建服务。
- 对标准包计算 SHA-256。签名覆盖所有者、名称、版本、清单、平台摘要、来源快照和签名密钥 ID。所有者确认共同维护者的提交时核对摘要和原版本。发布任务先写私有对象并校验，再事务切换可见状态。相同版本不得覆写。CLI 用预置信任根验签并二次安全解包。分支移动、上游删除都不会改变已发布包。
- 下架从默认解析中移除并拒绝新下载，撤销另触发风险提示。已撤销版本禁止安装和回退。客户端联网时刷新撤销列表，受管启动器拦截已知撤销项。直接复制、离线 Skill 与已运行进程无法强制收回。紧急处置还应撤销业务服务授权。远端工具、权限或地址漂移时标记待复核，连接清单签名无法保证远端逻辑不变。

## 5. 客户端契约

```sh
agpm login
agpm doctor
agpm search 血缘 --tenant data
agpm install data/lineage@1.4.2 --tenant data
agpm install data/lineage@1.4.2 --tenant data --agent zcode,codex --scope project --dry-run
agpm list
agpm verify data/lineage --agent zcode
agpm configure data/lineage --agent zcode
agpm update data/lineage --agent zcode
agpm rollback data/lineage --agent zcode
agpm uninstall data/lineage --agent zcode
agpm logout
```

`owner/name@version` 固定来源，`--tenant` 指定消费方。省略版本解析当前允许的最新稳定版，写入本地状态时锁定具体版本和摘要。管理命令遇到多个租户或范围必须消歧。非交互模式需给定目标、租户、范围和凭据引用，缺项返回结构化错误。禁用命令行秘密参数。Web 拼接命令前校验资源和 Agent 标识，对用户填写的 Skill 相对路径做 shell 引用。

### 能力适配器

从 0.2.5 开始，CLI 和事件接口接受最长 64 字符的 Agent 标识，沿用市场 slug 格式。内置探测和原生配置适配覆盖 Codex、ZCode。其他 Agent 先核实自身能力和范围，Skill 可用 `--skills-dir` 指定相对目录，默认使用 `.agents/skills`。本地 stdio MCP 由客户端在自身状态目录中按范围、目录和标识隔离启动配置，目标 Agent 按自身方式注册或移除启动器。安装事件表示客户端完成本机写入，验证事件只覆盖目录或握手。下面列出进一步自动适配的设计目标。

每个适配器实现 detect、capabilities、plan、apply、verify、remove。按 Agent 版本、系统、类型、传输、认证和范围判断“可自动 / 需引导 / 不兼容”。优先探测已知可执行入口、应用安装和配置证据，区分“仅发现旧配置”。不执行项目目录中的同名程序。下表列出默认位置，实际还要识别自定义配置目录、托管策略及项目受信任状态。

| Agent 与文档 | Skill 用户 / 项目 | MCP 接入和限制 |
| --- | --- | --- |
| [ZCode Skill](https://zcode.z.ai/cn/docs/skill) · [MCP](https://zcode.z.ai/cn/docs/mcp-services) | `~/.zcode/skills` / `.zcode/skills` | `~/.zcode/cli/config.json` / `.zcode/config.json` 的 `mcp.servers`。项目需本机信任。若新增原生配置将遮蔽已有 `.agents/mcp.json`，停止并说明迁移影响。 |
| [Codex Skill](https://developers.openai.com/codex/skills/) · [MCP](https://developers.openai.com/codex/mcp/) | `~/.agents/skills` / `.agents/skills` | `~/.codex/config.toml` / `.codex/config.toml` 的 `mcp_servers`。保留注释和其他段。 |
| [Claude Code Skill](https://code.claude.com/docs/en/skills) · [MCP](https://code.claude.com/docs/en/mcp) | `~/.claude/skills` / `.claude/skills` | 优先官方 `claude mcp` 接口。明确区分 user、local 和项目共享 `.mcp.json`，不默认提交项目配置。 |
| [Gemini CLI Skill](https://geminicli.com/docs/cli/skills/) · [MCP](https://geminicli.com/docs/tools/mcp-server/) | `~/.gemini/skills` / `.gemini/skills` | 用户或项目 `.gemini/settings.json` 的 `mcpServers`。检查同名 `.agents/skills` 优先级。 |
| [ChatGPT Skill](https://learn.chatgpt.com/docs/build-skills) · [远程 MCP](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt) | 按产品入口提供官方导入或插件分发说明 | 远程连接须确认可达性、工作区权限和授权方式。仅本地 stdio 无直接连接。首期不自动写 ChatGPT 配置。 |

**共享目录不是隔离机制。** Codex 的 `.agents/skills` 也可能被 Gemini CLI、ZCode 发现。计划按规范化路径和配置键去重，预览所有潜在消费者，可取消。要求严格单 Agent 隔离且目标无独占目录时拒绝自动写入。相同目录同摘要可复用，引用计数归零且内容未改动才移除。不同租户、非受管同名 Skill 或 MCP 冲突时停止，提供手动处理说明，不能依赖改目录名解决 Skill 内部同名。

### 变更与验证

1. **规划**　校验身份、授权、版本、平台、剩余空间和运行依赖，解析目标路径，展示脱敏差异、现有文件影响和实际执行入口。`--dry-run` 不读秘密、不写 Agent 配置、不启动插件。
2. **准备**　下载、验签、暂存、收集必填参数和确认授权。配置仅写受管启动器 `agpm run <binding-id>` 或原生安全引用。项目级 binding-id 是可移植的非秘密标识，其他成员需在自己机器绑定。没有本地可信绑定时拒绝启动，项目配置不能自行指定任意可执行路径、秘密或目标地址。
3. **提交**　按实际路径加锁、重新比对原始哈希。结构化合并单个键或替换受管目录。先做本地受限备份（含既有密钥的整文件需加密），同文件系统临时文件原子改名并记恢复日志。中断后按日志恢复。单目标失败恢复该目标，其他成功目标保留，返回逐项结果和非零退出码。共享同一物理写入的目标同成同败。
4. **验证**　Skill 核查目录、摘要及可用的发现命令。MCP 经同意后限时 initialize 和 tools/list，不执行写操作。区分配置校验、握手、Agent 已发现、待授权。握手失败可重配、重试或撤回。无法验证时不标通过。
5. **维护**　本地索引按市场实例、用户、消费租户、包、Agent、范围、项目和配置键记录摘要、前版、引用与写入哈希。重复安装同版本且无漂移返回 no_change。升级重新鉴权，展示新增权限和变量。卸载和回滚只反向修改受管部分，目标有人工编辑则停下展示差异。回滚也需版本仍获授权。卸载询问清理未引用凭据。

### 凭据如何到达 MCP

参考 [OWASP 秘密管理](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)。按市场实例、用户、消费租户、插件、授权目标、环境与输入 ID 隔离系统钥匙串条目。受管启动器只准运行本机已确认且验签通过的版本，按绑定读取**该插件**的必要字段，通过最小化子进程环境传递，禁 shell 拼接。启动器不把自己的市场令牌传给 MCP。MCP 程序本身会接触业务令牌，需最小只读授权、来源审核与可撤销凭据。无可用钥匙串时仅允许显式会话方式或停止，不能静默降级为明文。

远端优先 Agent 自管 OAuth。需要静态 Header 时仅在目标支持安全引用并能访问相应环境时启用，否则提供受限引导或标不兼容。禁止把本地秘密发往市场生成配置。修改服务地址、扩大授权或切换生产需再次确认绑定，旧令牌不能自动转发。

## 6. 核心 API 与统计

认证见第 2 节。下表的 `T` 表示 `/api/v1/tenants/{consumer}`，维护操作要求当前租户为所有者。

| 方法与路径 | 合约 |
| --- | --- |
| GET /api/v1/tenants，POST /api/v1/admin/tenants | 本人可用租户；超管建租户并指定管理员 |
| GET T/plugins，GET T/plugins/{owner}/{name} | q、type、agent、mode、cursor 过滤；返回获准版本、兼容性、示例与脱敏变量定义 |
| POST T/imports，GET T/imports/{id} | 绑定暂存上传 ID 或已登记源，202 返回任务，轮询扫描与字段错误 |
| POST T/releases/{id}/submit、/review、/withdraw、/revoke | 带预期摘要、状态版本及理由，冲突 409，全部审计 |
| POST T/resolve，GET T/releases/{id}/artifact | 传包坐标与目标能力，返回签名描述、依赖、输入定义、授权状态；下载再次鉴权 |
| POST T/events/batch，GET T/metrics | 幂等追加脱敏事件，查询时间、Agent、版本、失败码与覆盖率 |
| PUT T/members/{id}/roles，POST T/grants | 角色变更、共享申请，消费方独立接受；不能越租户授予角色 |

例：收到 `install_started` 后，按同一目标记录 `write_succeeded` 或 `install_failed`，然后可有 `verify_pending`、`verify_passed`、`verify_failed`。重试写入使用新 attempt，重复验证按最新有效序号取状态。共享物理写入另记 operation_id。事件乱序按序号重算，日任务补算迟到数据。用户和租户由服务端按认证与授权校验。仅收枚举、版本、随机 ID、耗时等白名单字段，不采集路径、仓库正文、提示词、配置值或原始 stderr。离线事件限量重试，切换用户禁止串发。客户端上报不作为审计或计费依据。统计口径见[产品设计](product.md)。

## 7. 首轮必须验证的风险

- 用伪造响应测试 SSO 错误码、超时、缺字段、重复首登、禁用用户、超管名单删除、设备码重放与租户切换。联调仅用测试环境。
- 在两个租户使用同一 slug，覆盖绕过列表直接取包、搜索缓存、共享撤销、成员移除、跨租户任务和榜单泄漏。
- 准备异常压缩包、同版换包、摘要不符、错误架构、已撤销旧版本和变更中的分支，验证拒绝发生在执行前。
- 用临时 HOME 和项目夹具验证注释保留、并发写入、中断恢复、旧配置遮蔽、跨 Agent 共享、升级撤回和卸载后用户文件未变。再在隔离机器用实际 Agent 验证识别与信任流程。
- 用标记字符串模拟秘密，断言命令、项目文件、日志、异常、事件和 Web 响应中均未出现。核对乱序、重复、多目标及缺失回报的指标。

**开源参考**　[vercel-labs/skills](https://github.com/vercel-labs/skills) 用于比较多 Agent 选择与 Skill 分发体验；[MCP Registry](https://github.com/modelcontextprotocol/registry) 用于比较服务描述与发现接口。市场保留独立的租户授权、审核、制品和恢复机制。当前未引入上述项目代码。
