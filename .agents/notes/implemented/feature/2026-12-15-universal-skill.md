# Agent Note: 个人通用 Skill 共用一份安装记录

Status: implemented

## Problem

个人全局安装由当前 Agent 决定目录。ZCode 默认使用专属目录，其他 Agent 分别安装到同一路径又会触发归属冲突。

## Decision

Skill 详情提供「个人通用」。手动命令和提示语统一使用 `--scope user --agent universal`，借用已有自定义标识和默认路径，将一份 Skill 放在 `~/.agents/skills/<技能名>`。预演、安装、适配和验证沿用同一标识。通用模式忽略手动输入，切回原范围保留输入。MCP 仍按各自的注册方式接入。

## Alternatives considered

使用当前 Agent 标识加自定义目录也能共享文件，但后续维护必须记住第一次安装用的 Agent。统一默认目录可以省去选择，却会改变 ZCode 原有行为。

## Consequences

已有记录继续用原标识维护，遇到同名目录不接管。统计中的 universal 仅代表安装目标，实际加载取决于各 Agent 是否读取该目录。浏览器测试核对复制内容和范围切换，隔离主目录测试覆盖预演、重复安装、冲突、验证与卸载。

## 历史核对

资源分享、市场升级、交付流程和 CLI 帮助笔记分别约束授权、升级、协作和命令发现，均不规定 Skill 的本地安装归属。
