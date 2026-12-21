# 发布表单清空资源标签后未生效，旧标签被静默保留

已在 0.11.0（`666d871`）修复。所有者主动清空时发送 `clear_tags`，省略字段仍保留原标签。回归见 [test_publish_can_explicitly_clear_only_on_owner_update](../tests/test_sharing.py)。以下记录对应 0.10.0。

## 问题描述

在 Web 端发布/更新资源页面，资源所有者编辑已有资源并清空「资源标签」输入框后提交，后端不会清除原有标签，而是静默保留旧标签。

## 复现步骤

1. 以资源所有者身份，在 Web 端为一个已有标签（如 `大数据`）的资源发起版本更新（或重新发布）。
2. 在发布表单中将「资源标签」输入框内容全部清空。
3. 填写新版本号和更新说明后提交发布。
4. 查看该资源详情页或市场列表，原标签 `大数据` 依然存在，未被清除。

## 根因分析

1. **前端未发送空标签标识**：在 [`agpm/web/market.js`](../agpm/web/market.js#L2025-L2026) 的 `publish` 函数中：
   ```js
   if (!fields.tags.disabled) {
     for (const tag of splitTags(fields.tags.value)) payload.append("tags", tag);
   }
   ```
   当 `fields.tags.value` 为空时，`splitTags` 返回 `[]`，`FormData` 中不会包含任何 `tags` 字段。

2. **后端将缺省 `tags` 视为“保留原标签”**：在 [`agpm/server.py`](../agpm/server.py#L1011) 的 `upload_v2` 中，`tags: list[str] | None = Form(None)` 在未收到 `tags` 字段时为 `None`；随后 [`submit`](../agpm/server.py#L980-L981) 中 `if tags is not None:` 条件不成立，跳过了 `sharing.save_tags(db, tenant, name, tags)`，导致旧标签被保留。

## 影响范围

- **受影响版本**：`0.10.0`
- **影响**：所有者无法通过 Web 发布/更新表单清空资源标签（只能通过详情页的「编辑标签」按钮单独清空）。

## 修复建议

区分“未传标签（如 CLI 省略 `--tag` 时保留原标签）”与“Web 表单显式清空标签”：
- 可在后端 `upload_v2` / `submit` 中支持显式清空信号（例如前端在 `!fields.tags.disabled` 且标签为空时传入空标记或独立布尔字段 `clear_tags=true`，或在 `tags` 为空字符串时由后端将其视为空列表 `[]` 而非 `None`），同时保持 CLI `agpm upload` 省略 `--tag` 时保留原标签的行为不变。
- 为该场景补充回归测试。
