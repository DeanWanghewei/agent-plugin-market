# Linux 单机在线升级

适用于 systemd、Python 3.11+（含 venv 和 pip）、单实例 SQLite、HTTPS 反向代理。升级器使用非 root 账号管理一个监听 127.0.0.1 的 Uvicorn 子进程。已有源码或普通 wheel 部署不会自动联网或更改安装。请先在测试服务器完成一次演练。

## 一次性设置发布源

1. 在可信管理机的 Python 环境安装 cryptography 44+，运行 `python deploy/keygen.py`。终端仅显示发布公钥，私钥写到用户目录的 `.agent-hub-release-key`。离线保管此文件，禁止提交到仓库。使用独立的发布密钥，保留市场原有的插件签名密钥。
2. 在 GitHub 仓库 Actions 配置 Secret `AGPM_RELEASE_KEY` 为该文件内容，以及 Variable `AGPM_RELEASES` 为 `enabled`。保护 main 分支及工作流修改权限。可在可信管理机用 `gh secret set AGPM_RELEASE_KEY < ~/.agent-hub-release-key` 录入。私钥无需复制到服务器。
3. 推送到 main。测试、浏览器和三平台客户端构建全部成功后，CI 将当前分支头发布为 GitHub Release，包含完整 wheel 和签名的 release.json。检查仓库 Releases 中的最新正式发布。此仓库的最新发布通道应专用于 Agent Hub。版本取自 agpm，构建号为 Tests 工作流运行序号，请保持工作流和计数连续。同版本更高构建号也可升级，版本号降低不会触发自动提示。

## 首次接入 Linux

在可信的代码副本根目录执行。系统需要 useradd、Python 3.11+、venv、可访问 GitHub API、Release 下载及 PyPI。脚本安装固定的升级器和 systemd 单元，已有 server.env 会保留。可用 `sudo env PYTHON=python3.13 sh deploy/install.sh` 指定解释器。

```sh
sudo sh deploy/install.sh
sudoedit /etc/agent-hub/server.env
```

- 填写发布公钥、仓库、外部 HTTPS 地址、超管和实际登录配置。保留原 SSO、OAuth、登记源等环境变量。配置文件权限为 root 0600。私有仓库另配 `AGPM_UPDATE_TOKEN_FILE`，指向 agenthub 可读的 0400 文件，仅授予此仓库 Contents 读取权限。不要把令牌放入链接。
- 迁移旧实例时，**先停旧服务，离线备份完整数据目录、密钥和配置**。将原 AGPM_DATA 全部内容（含 WAL 文件和 signing.key）复制到空的 /var/lib/agent-hub/data，确认账号 agenthub 独占，目录 0700、签名密钥 0600。外置密钥继续使用原文件，设置绝对路径并保证 agenthub 可读且是文件所有者。禁止新旧服务共用活动数据库。确认代理继续指向 127.0.0.1:8000。
- 升级目录 /var/lib/agent-hub/releases 须独占且与数据目录分开。不要设置 AGPM_CLIENT_DIR、AGPM_CLIENT_TARBALL 或多进程启动选项。使用绝对路径，登记源放在服务可读的目录，systemd 会隔离 /home 和 /tmp。

```sh
sudo systemctl enable --now agent-hub
sudo systemctl status agent-hub
curl -fsS http://127.0.0.1:8000/api/health
```

初次启动下载最新签名构建，自动创建独立环境并备份已有数据库。确认 ready 为 true，核对登录、原插件和公钥后再放开反向代理。首次接入没有上一托管版本，失败时停止新服务，恢复离线备份和原部署。升级器或 systemd 单元自身有变化时需另行更新，在维护窗口停服务后重新执行安装脚本并启动。

安装脚本在 /opt/agent-hub 下交替准备 runner-a 和 runner-b，依赖安装成功后才切换 runner-current。原有 runner 目录会保留。若使用内网镜像或代理，可在 server.env 显式配置可信的 PIP_INDEX_URL、PIP_FIND_LINKS、HTTPS_PROXY、NO_PROXY、SSL_CERT_FILE 或 PIP_CERT。禁止在 URL 中写入凭据。首次安装脚本单独使用管理员的网络配置。依赖安装失败时，日志显示退出码与可识别的错误类别，避免原始输出泄露敏感信息。

托管升级要求健康检查通过数据库、npm 包与全部三平台独立客户端检查。普通部署默认只检查数据库与 npm 包，可通过 AGPM_REQUIRE_NATIVE_CLIENTS=1 启用同等检查。

## 直接提供 HTTPS

没有反向代理时，升级器支持原生 HTTPS。将 AGPM_UPDATE_TLS_IP 设为本机的具体 IPv4 地址，AGPM_UPDATE_TLS_CERT 和 AGPM_UPDATE_TLS_KEY 设为证书和私钥的绝对路径。三项一起配置，AGPM_PORT 指定监听端口，AGPM_ORIGIN 保持用户访问的 HTTPS 地址。证书须覆盖监听 IP 和外部访问域名或地址。自签证书可直接使用，使用 CA 签发的证书时需在证书链中包含可信根。更新证书后重启升级器。直接监听会禁用代理头，健康检查校验证书与监听 IP。省略三项时继续使用回环 HTTP。

## 日常操作

用户在市场首页点击「客户端」即可直接下载。独立客户端走本站的 `/api/client/download/{target}`，npm 包走 `/api/client/download`。两者都由当前服务端安装包提供，用户无需访问 GitHub。反向代理需放行这些路径，避免跨版本缓存。只有服务器检查和下载升级包时才需要访问 GitHub。

要在「系统升级」查看详细进度，已有托管实例需按上文步骤在维护窗口更新升级器，并使用支持进度的市场版本。旧升级器只提供忙碌状态。下载百分比仅针对服务安装包，无法获取总大小时显示已下载量。安装依赖期间旧服务仍可使用。重启时页面自动重连，恢复后请核对当前版本和升级历史。若失败，按页面提示排查，再点「检查更新」。

超管进入「系统升级」。每 6 小时自动检查一次，也可手动检查。确认提交号和更新说明后点「立即升级」。下载和安装依赖期间旧服务仍在线，升级器核对仓库、签名、构建、版本和 wheel 摘要，依赖由 pip 从 PyPI 安装。若目标变化，请刷新后再次确认。

下载发布信息、签名或服务安装包遇到网络中断、超时或 HTTP 408、429、500、502、503、504 时，每个文件最多自动重试 4 次，依次等待 2、4、8、16 秒。页面显示重试原因、次数和已下载量。服务安装包会在升级目录保留一个按 SHA-256 命名的 wheel-*.part 文件。重试耗尽后，点击「检查更新」再确认升级同一安装包，即可尝试续传。升级器重启后同样需要重新确认。下载源不支持续传时从头下载，完整摘要验证通过后才安装。此机制不覆盖 pip 依赖。

切换前停止旧进程、备份 SQLite，试运行阶段只允许健康检查。数据库访问、提交号、版本和客户端检查成功后恢复访问。失败或试运行中断会恢复备份及原版本。保留最近三个切换备份和上一运行环境，配置、外部密钥和登记源留在原位。请另做定期离线备份并监控磁盘空间。

**0.2.11 升级前**核对全部登录提供方、存量会话和外部账号。新版网页新建默认平台公开。仅限员工时先收紧登录范围。停止旧实例并备份数据库和对应签名密钥，同时更新 supervisor。迁移后核对每个团队的 plugin_owners 与 plugin_access 数量相等。仅首次迁移补为 team，缺失策略禁止分发，不能通过删除迁移标记重新开放资源。

紧急情况下设置 `AGPM_SHARING=0` 重启，暂停显式授权读取、新邀请、链接生成和领取，仍可撤权。设置 `AGPM_PLATFORM_READ=0` 重启暂停通过平台公开路径读取。开关不会删除存量授权，恢复前请重新核对。禁止用 0.2.10 或更早版本直接读取迁移后的库。确需恢复旧备份时，停写并核对备份之后的停用、收紧范围及撤权记录，确认没有扩大权限后再开放。

从 0.2.10 回退到 0.2.8 或更早版本 之前，请先停止对外写入并备份数据库。旧版本无法完整执行资源隐藏和所有者发布规则。核对隐藏资源、待确认版本及设备授权后，再决定是否恢复匹配的备份。避免在旧版本上直接开放发布。

「切换至已缓存的版本」只切换到上一运行环境，保留当前数据库。在线发布仅适用于前后版本兼容的数据库变更。破坏性迁移应另行停机处理。人工恢复需先停服务、备份当前数据，并核对备份后新增的数据，避免丢失。排查使用 `journalctl -u agent-hub`，勿对外分享敏感日志、数据库或配置。
