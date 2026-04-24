# 飞书机器人长连接自动回复测试

本文档对应飞书开放平台里的：

- `使用长连接接收事件`

对应脚本：

- [feishu_text_reply_longconn_demo.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/tests/feishu_text_reply_longconn_demo.py)

## 适用场景

适合你现在这种情况：

- 不想配置公网回调地址
- 不想依赖内网穿透
- 直接在本地启动一个进程接收飞书事件

## 原理

不是飞书主动请求你的 HTTP 地址，而是：

1. 你的本地脚本主动与飞书建立长连接
2. 飞书把消息事件通过这条长连接推送给你的脚本
3. 脚本收到 `im.message.receive_v1`
4. 脚本调用回复消息接口进行自动回复

## 前置条件

需要确认：

- 飞书应用是“应用机器人”
- 开放平台事件订阅里选择 `使用长连接接收事件`
- 已订阅事件 `im.message.receive_v1`
- 应用具备接收消息和回复消息相关权限
- 当前环境已安装 `lark-oapi`
- `.env` 已配置：

```env
FEISHU_APP_ID=你的应用 app_id
FEISHU_APP_SECRET=你的应用 app_secret

FEISHU_BOT_TRIGGER_COMMAND=
FEISHU_BOT_REPLY_TEXT=收到，我来回复你了。
FEISHU_BOT_REPLY_IN_THREAD=false
```

## 启动方式

运行：

```powershell
& C:/Users/huzho/AppData/Local/Programs/Python/Python314/python.exe c:/Users/huzho/Documents/飞书全自动培训管理机器人/tests/feishu_text_reply_longconn_demo.py
```

成功后会看到类似输出：

```text
飞书长连接机器人已启动
触发指令: 任意文本
回复内容: 收到，我来回复你了。
线程内回复: False
保持此窗口运行，飞书消息事件会通过长连接直接推送到本地进程。
```

## 测试步骤

1. 在飞书开放平台打开应用
2. 事件订阅切到 `使用长连接接收事件`
3. 点击重新验证，确认连接成功
4. 保持本地脚本运行
5. 在飞书里给机器人发一条文本消息
6. 观察终端是否打印：
   - `收到消息: ...`
   - `回复成功`
7. 观察飞书里机器人是否回了消息

## 触发词说明

如果 `.env` 里配置：

```env
FEISHU_BOT_TRIGGER_COMMAND=/回复
```

那么只有消息中包含 `/回复` 时才会回复。

如果想测试最简单链路，建议先改成：

```env
FEISHU_BOT_TRIGGER_COMMAND=
```

表示收到任意文本都回复。

## 常见问题

### 1. 长连接状态失败

检查：

- 应用 `app_id` / `app_secret` 是否正确
- 是否真的选了“长连接接收事件”
- 本地脚本是否正在运行

### 2. 能收到消息但不回复

检查：

- 是否命中了触发词
- 是否是文本消息
- 应用是否具备回复消息权限

### 3. 机器人完全没反应

先看终端有没有：

- `收到消息: ...`

如果没有，说明事件根本没通过长连接推到本地进程。通常是飞书开放平台配置或长连接状态没真正成功。
