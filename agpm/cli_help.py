"""Build human and machine-readable help from the same command tree."""
import argparse
import json

from . import __version__
from .package import RESOURCE_TYPES


def describe(parser):
    arguments = []
    commands = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            commands = {name: describe(child) for name, child in action.choices.items()}
            continue
        arguments.append(dict(name=action.dest, flags=action.option_strings,
                              required=action.required and not (not action.option_strings and action.nargs == "*"), choices=action.choices,
                              default=None if action.default == argparse.SUPPRESS else action.default,
                              nargs=action.nargs if action.nargs is not None else 1,
                              repeatable=isinstance(action, argparse._AppendAction), help=action.help))
    return dict(schema_version=1, version=__version__, command=parser.prog,
                description=parser.description, examples=parser.examples, notes=parser.notes,
                arguments=arguments, commands=commands)


def show_help(parser, args):
    target = parser
    for name in args.topic:
        if name not in target.topics:
            parser.error(f"未知帮助主题 {name}，请运行 agpm help 查看命令")
        target = target.topics[name]
    if args.json:
        print(json.dumps(describe(target), ensure_ascii=False))
    else:
        target.print_help()
    parser.exit()


def document(parser, examples, notes=""):
    parser.topics = {}
    parser.examples = ["agpm " + example for example in examples]
    parser.notes = notes
    parser.epilog = "示例\n  " + "\n  ".join(parser.examples)
    if notes:
        parser.epilog += "\n\n" + notes


def subcommands(parent, dest):
    group = parent.add_subparsers(dest=dest, required=True)

    def command(name, description, example, notes="", **kwargs):
        child = group.add_parser(name, help=description, description=description,
                                 formatter_class=argparse.RawDescriptionHelpFormatter, **kwargs)
        document(child, [example], notes)
        parent.topics[name] = child
        return child
    return command


def build_parser():
    parser = argparse.ArgumentParser(prog="agpm", description="管理 Agent Hub 市场、Skill、MCP、DSH 插件和文档资源",
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    document(parser, ["help install", "help market add", "help --json", "whoami",
                      "search 摘要 --type skill --json", "install team/demo --agent codex --dry-run",
                      "install team/demo --agent codex", "inspect team/demo --agent codex",
                      "verify team/demo --agent codex"],
             "请替换示例中的团队、资源和 Agent。先用 market list 核对市场，未登录时在本机终端执行 agpm login。\n"
             "先预演再安装。verify 会启动 MCP，须事先获准。用 agpm help 命令名 查看参数和示例。")
    selector = argparse.ArgumentParser(add_help=False)
    for target in (parser, selector):
        target.add_argument("--market", default=None if target is parser else argparse.SUPPRESS,
                            help="使用已注册的市场别名或地址，省略时使用默认市场或环境配置")
    parser.add_argument("--version", action="version", version="agpm " + __version__, help="显示客户端版本")
    command = subcommands(parser, "action")
    help_cmd = command("help", "查看命令用法或导出 JSON", "help install --json")
    help_cmd.add_argument("topic", nargs="*", help="命令路径，如 market add，省略时显示总览")
    help_cmd.add_argument("--json", action="store_true", help="输出所选命令及其子命令的 JSON 定义")

    market = subcommands(command("market", "注册、查看或切换市场", "market list"), "operation")
    market("list", "列出市场、默认团队和本机会话状态", "market list")
    for operation, description in (("use", "切换默认市场"), ("remove", "移除市场和本机会话，须先卸载该市场的插件")):
        market(operation, description, f"market {operation} work").add_argument("name", help="已注册的市场别名")
    add = market("add", "注册市场并信任签名公钥", "market add work https://market.example.org --tenant team",
                 "请在本机终端与管理员核对公钥。非交互注册必须提供已核实的 --key。")
    add.add_argument("name", help="新市场别名，使用小写字母、数字与连字符")
    add.add_argument("url", help="市场服务地址，如 https://market.example.org")
    add.add_argument("--tenant", help="该市场的默认团队标识")
    add.add_argument("--key", help="可信 Ed25519 公钥，64 位十六进制")
    add.add_argument("--tailnet", action="store_true", help="允许该 Tailscale 内网地址使用 HTTP")

    def scoped(name, description, example, notes=""):
        return command(name, description, example, notes, parents=[selector])

    signin = command("login", "在本机终端授权登录", "login --market work",
                     "浏览器无法打开时用 --no-browser 手动授权。登录后用 agpm whoami 核对账号。",
                     parents=[selector], allow_abbrev=False)
    signin.add_argument("--publish", action="store_true", help="申请发布权限，供创建、更新或提交共同维护版本使用")
    signin.add_argument("--manage-access", action="store_true", help="申请管理本人资源范围和撤销分享，可同时指定 --publish")
    signin.add_argument("--delete", action="store_true", help="申请永久删除本人资源或版本，可与发布和范围管理权限组合")
    signin.add_argument("--no-browser", action="store_true", help="使用设备码手动授权")

    delete = command("delete", "从市场永久删除本人资源或指定版本", "delete team/demo@1.0.0",
                     "先运行 agpm login --delete。删除整个资源用 agpm delete team/demo --all。已安装的本地副本保留。",
                     parents=[selector], allow_abbrev=False)
    delete.add_argument("plugin", metavar="tenant/name[@version]", help="明确指定来源团队、资源标识和要删除的版本")
    delete.add_argument("--all", action="store_true", help="删除整个资源、全部版本和分享，不能同时指定版本号")
    delete.add_argument("--yes", action="store_true", help="确认永久删除并跳过交互提示，非交互时必填")

    access = subcommands(scoped("access", "管理本人资源的基础权限", "access get team/demo",
                                "先运行 agpm login --manage-access。范围覆盖所有在架和后续版本。"), "operation")
    get_scope = access("get", "查看范围和分享摘要", "access get team/demo",
                       "需要 agpm login --manage-access。", parents=[selector])
    set_scope = access("set", "修改资源范围", "access set team/demo --scope team",
                       "需要 agpm login --manage-access。影响全部在架及后续版本，默认保留已有分享。",
                       parents=[selector], allow_abbrev=False)
    for cmd in (get_scope, set_scope):
        cmd.add_argument("plugin", metavar="tenant/name", help="来源团队和资源名，不含版本号")
    set_scope.add_argument("--scope", required=True, choices=("restricted", "team", "platform"), help="新的基础范围")
    set_scope.add_argument("--revoke-all", action="store_true", help="同时关闭全部链接，撤销个人授权、团队授权和待接受邀请")
    set_scope.add_argument("--yes", action="store_true", help="跳过交互确认，扩大到平台公开仍需 --confirm-platform")
    set_scope.add_argument("--confirm-platform", action="store_true", help="明确允许所有登录账号下载，包括外部账号")

    plugin = "资源坐标 [tenant/]name[@version]，省略团队时使用 --tenant 或默认团队"
    upload = scoped("push", "创建资源、发布新版本或提交给所有者确认",
                    "push team/demo --access team --manifest plugin.json --bundle plugin.zip",
                    "先用 agpm login --publish 授权。首次创建时，交互默认 team（本团队），非交互须指定 --access。")
    upload.add_argument("plugin", metavar="[tenant/]name[@version]", help=plugin)
    upload.add_argument("--tenant", help="来源团队标识")
    upload.add_argument("--tag", action="append", help="所有者直接发布时设置整项资源的标签，可重复，省略保留原标签")
    upload.add_argument("--access", choices=("platform", "team", "restricted"),
                        help="首次发布范围。已有资源继承范围，平台公开或有分享时须传当前范围确认")
    upload.add_argument("--release-notes", help="本次版本的更新说明，更新已有资源时必填，最多 2000 字")
    upload.add_argument("--base-version", help="本次修改基于的已发布版本，共同维护时必填，无可用版本时填 none")
    upload.add_argument("--manifest", required=True, metavar="plugin.json", help="资源清单路径")
    upload.add_argument("--bundle", required=True, metavar="plugin.zip", help="制品 ZIP 路径")
    scoped("logout", "注销当前市场会话并清除本机登录信息", "logout --market work")
    scoped("doctor", "检查市场地址和内置 Agent 的安装迹象", "doctor")
    scoped("whoami", "查看当前账号、团队和角色", "whoami", "市场未注册时先查看 agpm help market add，未登录时在终端执行 agpm login。")
    scoped("list", "列出本机已安装的插件和路径", "list --all").add_argument(
        "--all", action="store_true", help="包含其他市场的安装记录")
    launcher = command("run", "供 Agent 按绑定启动 MCP 服务", "run BINDING",
                       "使用 agpm inspect 输出的启动配置，不要自行猜测绑定或直接试运行。")
    launcher.add_argument("binding", help="安装时生成的 MCP 绑定标识")
    export = scoped("export", "校验文档并将正文写到标准输出", "export team/guide@1.0.0",
                    "只支持文档资源。引用提示写到标准错误，需逐项核对。")
    export.add_argument("plugin", help=plugin)
    export.add_argument("--tenant", help="来源团队标识")
    search = scoped("search", "搜索当前账号在市场中可使用的在架资源", "search SQL --tag 大数据 --type skill --json",
                    "默认跨团队搜索，包含已领取和已获团队授权的资源。用结果中的 ref 固定来源与版本。\n"
                    "Skill / MCP 用 agpm install REF --agent AGENT --dry-run 预演，文档用 agpm export REF。请沿用同一 --market。")
    search.add_argument("query", nargs="?", default="", help="按来源团队标识、名称、标题、描述或标签搜索，省略时列出所有匹配资源")
    search.add_argument("--tenant", help="仅搜索指定来源团队，省略时搜索所有可用的团队")
    search.add_argument("--type", "--kind", choices=RESOURCE_TYPES, help="仅搜索指定类型的资源")
    search.add_argument("--tag", action="append", help="精确匹配标签，可重复，要求同时具备所有指定标签")
    search.add_argument("--json", action="store_true", help="输出 JSON 数组，包含固定版本的 ref、标签和下一步 action")
    actions = {
        "install": ("安装 Skill、MCP 或 DSH 插件", " --dry-run", "非交互预演和安装都须指定 --agent。核对版本、目标路径和权限，遇到冲突请停止。\n"
                    "正式安装去掉 --dry-run，非交互安装须获授权后加 --yes。涉及密钥请交给用户在本机终端输入。"),
        "update": ("更新已安装插件", " --dry-run", "核对预演后去掉 --dry-run 更新。"),
        "verify": ("校验 Skill 文件、DSH 文件及注册，或启动 MCP 握手", "", "启动 MCP 前须获得用户明确同意。握手成功后仍需在 Agent 中确认已加载。"),
        "uninstall": ("卸载指定插件", "", "先备份本地修改，核对目标路径。"),
        "configure": ("修改 MCP 输入配置", " --set MODE=test", "请按输入声明替换示例键值，密钥仅在本机终端交互输入。"),
        "rollback": ("回退到保留的上一版本", "", "没有历史版本时无法回退。先备份本地适配。"),
        "adapt": ("审阅并登记 Skill 的本地适配", "", "先验证原件，修改后核对全部差异再登记。"),
        "inspect": ("查看安装详情和脱敏配置", "", "检查 MCP 入口时不会启动插件。"),
    }
    for name, (summary, suffix, notes) in actions.items():
        if name != "install":
            notes += "\n找不到唯一目标时用 agpm list 核对 --agent 和 --scope，项目安装需回到原项目根目录。"
        sub = scoped(name, summary, f"{name} team/demo --agent codex --scope user{suffix}", notes)
        if name not in ("adapt", "configure"):
            sub.add_argument("--dsh-profile", choices=("desktop", "web"),
                             help="DSH 插件专用，须指定目标配置。仅支持 --agent dsh --scope user")
            document(sub, [f"{name} team/demo --agent codex --scope user{suffix}",
                           f"{name} team/ai-workflow --agent dsh --scope user --dsh-profile web{suffix}"],
                     notes + "\nDSH 插件可运行宿主代码。确认来源可信并退出目标 DSH 后再变更，重启后在宿主中核对加载。")
        sub.add_argument("plugin", help=plugin)
        sub.add_argument("--tenant", help="来源团队标识")
        sub.add_argument("--agent", help="目标 Agent 标识，如 codex、antigravity、dsh" +
                         ("，多个用逗号分隔" if name == "install" else "，仅指定一个"))
        if name == "install":
            sub.add_argument("--skills-dir", help="Skill 父目录，相对于用户主目录或项目根目录，默认 .agents/skills（ZCode 为 .zcode/skills）")
        sub.add_argument("--scope", choices=("user", "project"), default="user" if name == "install" else None,
                         help="user 为个人，project 为当前项目根目录。" + ("默认 user" if name == "install" else "省略时匹配唯一安装"))
        sub.add_argument("--yes", action="store_true", help="跳过操作确认，非交互时如需确认须先获授权再使用" if name != "inspect" else "兼容参数，查看详情无需确认")
        if name in ("install", "update", "configure"):
            sub.add_argument("--set", dest="settings", action="append", metavar="KEY=VALUE",
                             help="指定非敏感输入项，可重复，禁止传入密钥")
        if name == "adapt":
            sub.add_argument("--reset", action="store_true", help="丢弃已登记适配，恢复安装原件")
        if name in ("install", "update"):
            sub.add_argument("--dry-run", action="store_true", help="仅预演，不写入安装目标，不读取插件密钥，不会启动插件")
    return parser
