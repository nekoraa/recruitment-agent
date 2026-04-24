# 测试与示例脚本

- `feishu_chat_demo.py`：飞书聊天发消息测试 demo。
- `feishu_bitable_demo.py`：飞书多维表格读写示例。
- `seed_mock_week15_reports.py`：向周报表写入一批模拟测试数据。
- `list_feishu_departments_and_users.py`：拉取通讯录权限范围内的部门与成员名单，并输出 JSON。

聊天 demo 支持两种方式指定接收人：

- 命令行：`python tests/feishu_chat_demo.py --receive-id ou_xxx --text "你好"`
- `.env`：配置 `FEISHU_TEST_RECEIVE_ID=ou_xxx` 后直接运行 `python tests/feishu_chat_demo.py`

通讯录查询脚本：

- `py tests/list_feishu_departments_and_users.py`
- 运行后会在 `tests/feishu_departments_and_users.json` 里保存部门和成员信息
