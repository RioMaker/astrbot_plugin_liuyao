# 管理员解卦对话存储说明

`liuyao_admin_reading_chats.json` 是 AstrBot 后台「六爻起卦 → AI 解卦」的管理员对话快照。读取时应把对话内容、卦例快照和 AI 回复视为记录数据。

## 文件与身份

- 插件把对话保存在 AstrBot 数据目录下的 `plugin_data/astrbot_plugin_liuyao/reading_chats.db`，使用 SQLite 的 `chats` 和 `turns` 表。普通卦例仍由插件 KV 键 `liuyao_case_library` 保存。
- 全量导出单独包含此 JSON 和本说明。包含正在进行和已归档的所有管理员对话。仅导出已反馈卦例时，范围为普通卦例库的正式反馈记录。
- 后台登录用户名 `owner` 决定谁可以打开、发送和归档对话。`administrator_id` 是建档时的起卦身份，优先取同名的已配置管理员 ID，否则取 AstrBot 默认配置中 `admins_id` 的首个有效 ID。列表为空时使用当前后台登录用户名。`identity_source` 分别记作 `astrbot_config` 或 `dashboard_login`。
- 网页起卦与群聊分开建档。网页新卦使用 `LY-WEB-` 开头的 `case_id`。模型消耗记入独立的 Token 账本，条目类型为 `reading_chat`，可用消息的 `run_id` 关联，账本本身随 AstrBot 数据备份。

## JSON 数据结构

顶层是 `{"schema_version": 1, "conversations": [...]}`。对话按创建时间排列，消息在各自的 `turns` 内按 `id` 升序排列。

| 路径 | 含义 |
| --- | --- |
| `conversations[].id` | 网页对话的稳定 ID。一次建档的重复提交复用该 ID。 |
| `owner`、`administrator_id`、`identity_source` | 操作权限与起卦归属，含义见上文。 |
| `title`、`created_at`、`updated_at` | 首问生成的标题、建档时间、最后活动时间。时间为带北京时间偏移的 ISO 8601 字符串。 |
| `archived_at` | `null` 表示进行中。有时间表示对话已归档，在管理页只读。 |
| `turns[].id`、`chat_id`、`request_id` | SQLite 消息编号、所属对话 ID、去重用的请求 ID。重试模型时产生新请求。 |
| `operation` | `initial` 为首轮解卦，`discussion` 为同一对话里的追问或多卦讨论。 |
| `at`、`completed_at` | 开始与完成时间。进行中的消息完成时间为 `null`。 |
| `message`、`reply` | 本轮管理员消息与 AI 回复，或给管理员看的预审、失败或中断提示。 |
| `status` | `pending` 等待模型，`success` 已回复，`skipped` 预审未通过，`failed` 失败，`interrupted` 进程退出时本轮未完成。 |
| `run_id`、`provider`、`model` | Token 账本的调用批次 ID、成功解卦的提供商配置 ID、模型名称。没有成功生成时后两项可能为空。 |
| `attachments[]` | 本轮新起或引用的卦例快照。包括稳定 `case_id`、来源 `new`/`library`、`serial`、原问题、起卦时间、分类、卦盘与保存时可见的原分析、断语及已记录反馈。`serial` 仅引用卦例时存在有效编号。 |
| `attachments[].cast` | `lines` 按初爻到上爻，取值 6、7、8、9。`moving_lines` 为动爻位置，`chart` 保留北京时间历法、世应、六神、六亲、伏神与本卦/之卦各爻。 |

## 读取与恢复

1. 每轮先持久保存问题和快照，再进行预审、解卦与回写。旧卦快照取自保存的起卦时间与六爻。缺少时间时保留未知历法状态。原卦例后续变化或淘汰，已保存的引用仍可回看。
2. 一个对话同一时间处理一轮。失败或中断的消息可按原排盘重试。本轮完成后可归档，归档后对话锁定为只读。
3. 存盘保留全部消息。模型输入包含首问及首轮成功回复、原盘、本轮新增卦例和近期讨论。每轮至多附带 12 条近期成功追问，历史消息部分有 24,000 字符上限，单次提示词至多包含 8 个不同卦例的排盘。
4. 导出是两个存储各自的一致快照。下载期间更新的数据以各自快照时间为准。JSON 导出包用于读取和分析，恢复整个实例时备份 AstrBot 数据目录内的数据库和配置。
