# 周报机器人设计说明

## 1. 文档目的

本文档用于说明当前“飞书全自动培训管理机器人”里两个核心功能的实现架构，方便后续继续开发、排查问题和扩展自动化能力。

当前两个核心功能为：

1. 周报评分与下周模板生成  
   入口文件：[weekly_review_pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_review_pipeline.py)

2. 周报质量提醒与飞书私聊通知  
   入口文件：[weekly_report_followup.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_report_followup.py)


## 2. 总体架构

系统当前采用“脚本入口 + 业务模块”模式，没有引入 Web 服务、数据库或消息队列。

整体分层如下：

- `feishu_api/`
  - 负责基础飞书鉴权与 HTTP 请求
  - 为更底层的飞书 OpenAPI 访问提供统一入口

- `weekly_bot/`
  - 负责周报评分、提醒、AI 调用、多维表格访问、员工搜索、消息发送
  - 是当前业务核心模块

- 顶层入口脚本
  - [weekly_review_pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_review_pipeline.py)
  - [weekly_report_followup.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_report_followup.py)

- `tests/`
  - 放置飞书接口测试脚本、模拟数据写入脚本、员工搜索测试脚本


## 3. 配置与依赖

### 3.1 配置来源

当前系统通过项目根目录的 `.env` 读取配置。

主要配置包括：

- 飞书应用凭证
  - `FEISHU_APP_ID`
  - `FEISHU_APP_SECRET`

- 周报与评分相关 app token
  - `REPORT_APP_TOKEN`
  - `SCORE_APP_TOKEN`
  - `SCORE_TEMPLATE_TABLE_ID`

- DashScope 兼容 OpenAI 接口配置
  - `DASHSCOPE_API_KEY`
  - `DASHSCOPE_BASE_URL`
  - `DASHSCOPE_MODEL`

配置解析文件：
- [config.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/feishu_api/config.py)
- [settings.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/settings.py)

### 3.2 关键第三方依赖

- `lark_oapi`
  - 用于飞书 Bitable 与 IM SDK 调用

- `openai`
  - 用于调用 DashScope 兼容 OpenAI 接口


## 4. 周报评分功能设计

### 4.1 功能目标

该功能的目标是：

- 读取所有人的本周周报
- 根据预设评分规则调用 AI 进行基础评分
- 将评分结果写入评分表
- 自动为每个人创建下周周报模板

入口：
- [weekly_review_pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_review_pipeline.py)

核心实现：
- [pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/pipeline.py)

### 4.2 模块划分

- [feishu_bitable.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/feishu_bitable.py)
  - 负责多维表格读写、字段查询、单选项维护、评分表复制创建

- [rubric.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/rubric.py)
  - 定义评分口径、参与规则、链接规则、评分项配置、等级规则

- [scoring.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/scoring.py)
  - 负责周次计算、记录归属判断、AI 结果归一化、硬规则兜底、评分字段生成、下周模板生成

- [ai_client.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/ai_client.py)
  - 负责调用 AI 进行评分判断，并支持流式输出 reasoning 与最终 JSON

- [pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/pipeline.py)
  - 串联完整主流程

### 4.3 数据流

评分流程的数据流如下：

1. 读取当前时间并计算本周 / 下周周次
2. 列出周报 app 内所有个人表
3. 对每个人表读取全部记录
4. 过滤出属于本周的记录
5. 将本周记录送入 AI 评分
6. 再由本地规则做二次归一化与硬规则修正
7. 生成评分表记录字段
8. 写入或更新评分表
9. 确保周报状态字段存在下周选项
10. 为每个人创建下周周报模板

### 4.4 关键规则

当前评分功能的关键规则包括：

- 课程型项目
  - `面试培训`
  - `日语培训`
  - `学习任务`

规则：
- 若 `是否参与=否` 且备注没有说明原因，则按 `0 分`
- 若 `是否参与=否` 且备注明确写明原因，则按 `N/A`

- 非课程型项目
  - `简历优化`
  - `自我介绍优化`
  - `签证任务`

规则：
- 若本周没有该任务或 `是否参与=否`，按 `N/A`

- 文件链接要求
  - `简历优化`
  - `自我介绍优化`

规则：
- 若参与了但没有 `文件链接`，则明显降分

- 文本类评分
  - 有真实内容但较简单，尽量给基础分
  - 未提交、空白、敷衍、无关内容才给 `0 分`

### 4.5 模板生成

当前下周模板固定生成 6 个条目：

- 面试培训
- 日语培训
- 学习任务
- 简历优化
- 自我介绍优化
- 签证任务

其中：
- 前 3 项默认 `是否参与=是`
- 后 3 项默认 `是否参与=否`


## 5. 周报提醒功能设计

### 5.1 功能目标

该功能的目标是：

- 检查所有人的本周周报是否有效填写
- 对已写但质量不达标的周报给出修改建议
- 自动通过飞书私聊发送提醒

入口：
- [weekly_report_followup.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_report_followup.py)

核心实现：
- [followup_pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/followup_pipeline.py)

### 5.2 模块划分

- [followup_pipeline.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/followup_pipeline.py)
  - 主提醒流程

- [followup_ai.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/followup_ai.py)
  - 基于评分规则构建提醒判断提示词
  - 输出 `status / summary / suggestions`

- [feishu_contacts.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/feishu_contacts.py)
  - 通过 `directory/v1/employees/search` 按名字搜索员工
  - 返回唯一 `open_id`

- [feishu_messenger.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/feishu_messenger.py)
  - 通过飞书 IM 接口发送文本消息

### 5.3 数据流

提醒流程的数据流如下：

1. 计算本周周次
2. 列出周报 app 内所有个人表
3. 逐人读取本周周报记录
4. 判断记录是否属于“有效填写”
5. 检查关键字段是否缺失
   - 日期
   - 收获
6. 若完全没有有效填写，则生成“未写提醒”
7. 若有填写，则调用 AI 做质量判断
8. 若 AI 判断 `need_improvement`，或本地规则发现缺关键项，则生成“修改建议提醒”
9. 用表名作为人名，通过员工搜索接口查唯一 `open_id`
10. 通过飞书私聊发消息

### 5.4 当前提醒判断标准

提醒功能虽然不做正式评分，但已经参考评分规则构建判断标准。

当前重点检查：

- 是否有真实内容
- 是否填写日期
- 是否填写收获
- 是否存在空泛、敷衍、模板化描述
- `是否参与` 是否填写合理
- 课程项未参与时是否说明原因
- 简历优化 / 自我介绍优化在参与时是否附文件链接

其中，当前本地硬规则已经明确要求：

- `日期` 必填
- `收获` 必填

若参与了某条任务却缺少这两项中的任一项，系统会将该周报强制视为需要修改。

### 5.5 AI 输出策略

当前提醒链路中的 AI 输出不是完整评分表，而是简化输出：

- `status`
  - `ok`
  - `need_improvement`

- `summary`
  - 一句简洁结论

- `suggestions`
  - 最多 3 条具体补写建议

同时保留了流式 reasoning 打印，用于开发阶段观察模型分析过程。


## 6. 人员识别与消息发送设计

### 6.1 当前识别方式

人员识别不再依赖“先拉全员通讯录再本地匹配”，而是直接按名字调用：

- `POST /directory/v1/employees/search?department_id_type=open_department_id&employee_id_type=open_id`

当前封装位置：
- [feishu_contacts.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/feishu_contacts.py)

识别规则：

- 若返回唯一 `open_id`，则认为该人可确认
- 若返回 0 个或多个 `open_id`，则视为无法确认，不发送消息

### 6.2 消息发送

发送方式为飞书 IM 文本消息：

- `receive_id_type = open_id`
- `msg_type = text`

实现位置：
- [feishu_messenger.py](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_bot/feishu_messenger.py)


## 7. 输出物

当前系统会产出以下文件：

- 周报评分汇总输出
  - [weekly_outputs](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_outputs)

- 每周提醒汇总输出
  - [weekly_outputs](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/weekly_outputs)

- 测试与调试数据
  - [tests](/c:/Users/huzho/Documents/飞书全自动培训管理机器人/tests)


## 8. 当前实现特点

### 8.1 优点

- 结构清晰，模块边界明确
- 脚本式运行，部署简单
- 已支持飞书多维表格读写
- 已支持飞书员工搜索与 IM 私聊
- 已支持 AI 流式分析输出
- 已有本地硬规则兜底，不完全依赖 AI

### 8.2 当前限制

- 仍是脚本触发，不是常驻服务
- 没有任务调度器内置逻辑
- 没有数据库，状态依赖飞书表和本地输出文件
- 人员识别依赖员工搜索接口返回唯一结果
- 某些飞书字段权限不足时，返回内容可能不完整


## 9. 后续可扩展方向

后续推荐扩展方向：

1. 接入定时执行
   - Windows 任务计划
   - 或独立调度器

2. 增加 dry-run 模式
   - 先只打印将发送给谁
   - 不真实发消息

3. 增加失败重试
   - 飞书接口超时
   - AI 接口超时

4. 增加结构化日志
   - 每个人一份日志
   - 每次运行一份总日志

5. 增加人工确认节点
   - 先生成建议
   - 确认后再批量发送

6. 将提醒标准进一步与评分项逐项对齐
   - 不只是“是否要提醒”
   - 还能指出具体是哪一评分项不达标


## 10. 当前结论

当前系统已经形成两条可运行主链路：

- 一条负责“评分 + 写评分表 + 建下周模板”
- 一条负责“检查本周周报 + 找人 + 发提醒”

这两条链路共享同一套飞书鉴权能力、周次判断能力、周报规则体系和 AI 调用基础设施。  
整体已经具备继续扩展为“每周自动运行的培训管理机器人”的基础条件。
