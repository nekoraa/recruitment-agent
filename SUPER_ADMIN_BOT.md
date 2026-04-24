# 超级管理机器人

正式入口：
- [super_admin_bot.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/super_admin_bot.py)

核心能力：
- 长连接接入飞书应用机器人
- 权限人校验
- 执行周评分
- 执行周提醒
- 执行管理周总结
- 一键执行全流程
- 维护权限人名单
- 维护周总结接收人名单
- 调用 AI 做管理分析
- 支持自然语言指令
- 内置定时调度（运行中自动触发）

状态持久化：
- [super_admin_state.json](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_data/super_admin_state.json)

配置项：
- `SUPER_ADMIN_BOT_TRIGGER_PREFIX`
- `FEISHU_BOT_ALLOWED_USER_NAMES`
- `FEISHU_BOT_PERMISSION_DENIED_TEXT`
- `WEEKLY_SUMMARY_RECEIVER_NAMES`

运行方式：

```powershell
& C:/Users/huzho/AppData/Local/Programs/Python/Python314/python.exe c:/Users/huzho/Documents/飞书全自动培训管理机器人/super_admin_bot.py
```

推荐指令：
- `/管理 帮助`
- `/管理 状态`
- `/管理 执行周评分`
- `/管理 执行周提醒`
- `/管理 执行周总结`
- `/管理 执行全流程`
- `/管理 管理分析`
- `/管理 查看权限`
- `/管理 添加权限 周文胜`
- `/管理 移除权限 周文胜`
- `/管理 查看周总结接收人`
- `/管理 添加周总结接收人 周文胜`
- `/管理 移除周总结接收人 周文胜`

自然语言示例：
- `帮我跑一下本周评分`
- `把周总结发给周文胜`
- `我想看下系统状态`
- `执行全流程`

自动调度：
- 周提醒：每周三 20:00 自动执行
- 周提醒：每周日 21:00 自动执行
- 周评分：每周日 22:00 自动执行
- 周总结：周评分完成后自动执行

提示：
- 自动调度依赖进程常驻运行
- 手动执行不会影响自动调度
