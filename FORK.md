# 关于这个 fork

基于 [zhuobichen/weflow-cli](https://github.com/zhuobichen/weflow-cli)（MIT）v1.24.1。
目标：把**导出聊天记录**这条路修对，修上游里能在 TS / Python 层修的 bug。
Windows 上取密钥的 `wx_key.dll` 和读库的 `wcdb_api.dll` 只有二进制、没有源码，这里不改。

## 改了什么

### 1. 非文本消息的原文在读取时被丢掉（`scripts/nt_decrypt.py`）

4.x 里非文本消息（合并转发、表情、链接、文件……）的 `message_content` 是 zstd 压缩的 BLOB。
`_message_dict` 只对文本消息解压，其他类型的 BLOB 一律置成空串，`rawContent` 跟着变空。
合并转发里的每一条内容、表情的 md5 都在这一步丢了，下游再怎么解析也拿不回来。

现在 `rawContent` 一律保存解压后的原文（只收 XML，不把解不出的二进制塞进去）。
`content` 的语义不变。

### 2. 合并转发展开成结构化数据（`scripts/nt_common.py`）

新增 `parse_merged_forward`，JSON 导出里每条合并转发多一个 `forward` 字段：

```json
{
  "title": "群聊的聊天记录",
  "desc": "...",
  "items": [
    {"type": 1, "label": "文本", "sender": "某人", "time": "2026-11-01 10:00",
     "createTime": 1793500000, "text": "正文"},
    {"type": 2, "label": "图片", "sender": "某人", "md5": "..."},
    {"type": 17, "label": "聊天记录", "forward": { "...嵌套转发，同样结构..." }}
  ]
}
```

`parsedContent` 改为展开后的多行文本（`发送人: 正文`），不再截成 200 字的标签：
合并转发装的是真实聊天内容，截掉就等于没导出。

真实结构以 2026-12 在 4.2.0.53 上实测为准：`<recorditem>` 里是**转义后的** `<recordinfo>`，
条目正文在 `<datadesc>`，发送人在 `<sourcename>`。

### 3. HTML 导出的合并转发从来没有展开过（`scripts/export_chat_html.py`）

旧实现在 `<dataitem>` 里找 `<title>`（上游写它时没有真实样本），真实数据一条也取不到，
转发只剩一个标题卡片。现在复用同一个解析器，渲染成可折叠的列表，嵌套转发也会展开。
另外 HTML 导出器会先把 `&lt;` 反转义两次，导致正文里的 `&` 变成裸字符、严格 XML 解析失败，
所以加了正则兜底（实测一天 4 条转发里原本有 2 条因此退化成卡片）。

### 4. 表情的元数据（`scripts/nt_common.py`）

新增 `parse_emoji`，表情消息多一个 `emoji` 字段（md5、宽高，以及有的话 cdnurl / encrypturl / aeskey）。
注意：较新的消息里，表情 XML 往往只有 md5 没有 cdnurl，图片要靠本地缓存按 md5 找。

### 5. `key-status` / `check` 检查的不是配置里的数据目录（`scripts/nt_decrypt.py`）

`find_nt_databases()` 不传路径时直接猜 `%USERPROFILE%\Documents\xwechat_files`。
数据目录迁到别处、而 Documents 下还留着旧账号数据的机器上，`key-status` 会拿当前口令去开旧库，
报“0/N 口令可能不对”，劝人重抓密钥，而实际读取一切正常。现在先用配置里的 `dbPath`。

`key-status` 也按真实读库的顺序验证（按盐的库密钥 → 口令派生 → 配置密钥），并分别报出每种方法打开了几个库。
原来只要配置里有口令，它就只试口令。

### 6. `weflow-v1` 契约里 appmsg 全被标成 `other`（`src/services/messageContract.ts`）

4.x 把 appmsg 子类型编在高 32 位（合并转发 = `19 * 2**32 + 49`），按原值查表会全部落空。
现在按低 32 位归族，引用（57）单独标为 `quote`。

### 7. 文档死链测试的误报（`test/doc-links.test.ts`）

代码块和行内代码里的 `[x](./y)` 是示例，不该当成链接检查。

## 验证

- TS 测试与 Python 测试全量运行（结果见提交说明）。
- 用真实 4.2.0.53 数据导出一个会话一个月的记录：27/27 条合并转发展开（共 620 条内部消息），
  发送人无缺失；HTML 导出某天 4/4 条转发展开；11/11 个表情带出 md5。
  修复后 `key-status` 在配置的数据目录下报 17/17。

## 没做的

- 两个 DLL 内部的问题（没有源码）。
- 合并转发里的图片：条目里只有 md5，没有对接本地缓存去取图。
- 裁剪不用的模块（日报、公众号、悬浮球等）：先列清单，确认后再删。
