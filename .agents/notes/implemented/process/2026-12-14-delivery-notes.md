# Agent Note: 每次交付都报告决策笔记结果

Status: implemented

## Problem

交付说明只要求报告审查和验证结果。用户看不到笔记链接时，无法判断 Agent 是漏写了笔记，还是按规则免写。

## Decision

仓库根目录的 AGENTS.md 要求每次最终回复都报告决策笔记结果。Agent 按 write-notes-like-deepseek 的规则维护笔记，免写时解释原因，遇到阻塞时说明未完成项。

## Alternatives considered

每次任务都新建文件便于按任务查阅，但只读查询也会改动工作区，纯排版等操作还会产生大量重复记录。

## Consequences

用户能直接查阅决策和校验结果。简单任务的回复也会多一行说明，执行完整校验依赖本机安装的技能和脚本。
