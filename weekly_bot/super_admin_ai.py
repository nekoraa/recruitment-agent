import json
from collections.abc import Callable
from typing import Any

from openai import OpenAI

from weekly_bot.settings import DASHSCOPE_MODEL_ADMIN


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise RuntimeError(f"AI 返回内容不是合法 JSON: {text}")
        return json.loads(text[start : end + 1])


def parse_admin_command(
    client: OpenAI,
    *,
    trigger_prefix: str,
    user_text: str,
    stream_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    system_prompt = (
        "你是飞书培训管理机器人的指令解析器。"
        "你只负责把管理员输入解析为规范命令，不做闲聊，不扩写。"
        "如果管理员意图不明确，返回 action=help。"
        "只允许输出 JSON。"
    )
    user_prompt = {
        "trigger_prefix": trigger_prefix,
        "user_text": user_text,
        "supported_actions": [
            "help",
            "status",
            "seed_current_week_templates",
            "run_review",
            "run_followup",
            "run_summary",
            "run_all",
            "analyze",
            "query_scores",
            "query_scores_range",
            "list_permissions",
            "add_permission",
            "remove_permission",
            "list_summary_receivers",
            "add_summary_receiver",
            "remove_summary_receiver",
        ],
        "examples": [
            {"text": "/管理 帮助", "action": "help", "target_name": ""},
            {"text": "/管理 执行周评分", "action": "run_review", "target_name": ""},
            {"text": "/管理 执行全流程", "action": "run_all", "target_name": ""},
            {"text": "/管理 查询 2026年第15周 评分", "action": "query_scores", "target_name": "2026年第15周"},
            {
                "text": "/管理 查询 2026年第15周-2026年第18周 评分",
                "action": "query_scores_range",
                "target_name": "2026年第15周-2026年第18周",
            },
            {"text": "/管理 添加权限 张三", "action": "add_permission", "target_name": "张三"},
            {"text": "/管理 移除权限 张三", "action": "remove_permission", "target_name": "张三"},
            {"text": "/管理 查看周总结接收人", "action": "list_summary_receivers", "target_name": ""},
            {"text": "/管理 添加周总结接收人 张三", "action": "add_summary_receiver", "target_name": "张三"},
            {"text": "/管理 做一个管理分析", "action": "analyze", "target_name": ""},
        ],
        "output_schema": {
            "action": "help",
            "target_name": "",
            "reason": "简短说明为什么这样解析",
        },
    }

    kwargs = {
        "model": DASHSCOPE_MODEL_ADMIN,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False, indent=2)},
        ],
        "temperature": 0,
    }

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    if stream_callback:
        try:
            stream = client.chat.completions.create(
                response_format={"type": "json_object"},
                stream=True,
                extra_body={"enable_thinking": True, "thinking_budget": 1800},
                **kwargs,
            )
        except Exception:
            stream = client.chat.completions.create(
                stream=True,
                extra_body={"enable_thinking": True, "thinking_budget": 1800},
                **kwargs,
            )
        for chunk in stream:
            if not chunk.choices or not chunk.choices[0].delta:
                continue
            delta = chunk.choices[0].delta
            reasoning_delta = getattr(delta, "reasoning_content", None) or ""
            answer_delta = delta.content or ""
            if reasoning_delta:
                reasoning_parts.append(reasoning_delta)
                stream_callback(reasoning_delta)
            if answer_delta:
                content_parts.append(answer_delta)
                stream_callback(answer_delta)
    else:
        try:
            completion = client.chat.completions.create(
                response_format={"type": "json_object"},
                extra_body={"enable_thinking": True, "thinking_budget": 1800},
                **kwargs,
            )
        except Exception:
            completion = client.chat.completions.create(
                extra_body={"enable_thinking": True, "thinking_budget": 1800},
                **kwargs,
            )
        content_parts.append(completion.choices[0].message.content or "")

    payload = _extract_json("".join(content_parts))
    payload["action"] = str(payload.get("action") or "help").strip()
    payload["target_name"] = str(payload.get("target_name") or "").strip()
    payload["reason"] = str(payload.get("reason") or "").strip()
    if reasoning_parts:
        payload["_reasoning_content"] = "".join(reasoning_parts)
    return payload


def analyze_management_snapshot(
    client: OpenAI,
    *,
    snapshot: dict[str, Any],
    stream_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    system_prompt = (
        "你是逐日培训项目的管理分析智能体。"
        "你需要基于系统当前汇总数据，输出结构化管理分析。"
        "不要虚构事实，不要输出 API 解释，不要输出多余客套。"
        "只返回 JSON。"
    )
    user_prompt = {
        "snapshot": snapshot,
        "output_schema": {
            "headline": "管理分析标题",
            "summary": "一句总体判断",
            "risks": ["风险1"],
            "actions": ["动作1"],
            "focus_people": ["张三"],
        },
    }

    kwargs = {
        "model": DASHSCOPE_MODEL_ADMIN,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False, indent=2)},
        ],
        "temperature": 0.2,
    }

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    if stream_callback:
        try:
            stream = client.chat.completions.create(
                response_format={"type": "json_object"},
                stream=True,
                extra_body={"enable_thinking": True, "thinking_budget": 2500},
                **kwargs,
            )
        except Exception:
            stream = client.chat.completions.create(
                stream=True,
                extra_body={"enable_thinking": True, "thinking_budget": 2500},
                **kwargs,
            )
        for chunk in stream:
            if not chunk.choices or not chunk.choices[0].delta:
                continue
            delta = chunk.choices[0].delta
            reasoning_delta = getattr(delta, "reasoning_content", None) or ""
            answer_delta = delta.content or ""
            if reasoning_delta:
                reasoning_parts.append(reasoning_delta)
                stream_callback(reasoning_delta)
            if answer_delta:
                content_parts.append(answer_delta)
                stream_callback(answer_delta)
    else:
        try:
            completion = client.chat.completions.create(
                response_format={"type": "json_object"},
                extra_body={"enable_thinking": True, "thinking_budget": 2500},
                **kwargs,
            )
        except Exception:
            completion = client.chat.completions.create(
                extra_body={"enable_thinking": True, "thinking_budget": 2500},
                **kwargs,
            )
        content_parts.append(completion.choices[0].message.content or "")

    payload = _extract_json("".join(content_parts))
    if reasoning_parts:
        payload["_reasoning_content"] = "".join(reasoning_parts)
    return payload


def generate_natural_reply(
    client: OpenAI,
    *,
    user_text: str,
    trigger_prefix: str,
    history: str = "",
) -> str:
    system_prompt = (
        "你是飞书培训管理机器人的对话助手。"
        "用户可能是管理者，请用自然、简短、明确的中文回复。"
        "如果用户在问候，请礼貌回应并引导对方说明要做的事。"
        "如果用户提到执行、评分、提醒、总结等意图，给出下一步提示。"
        "不要输出代码或 JSON。"
    )
    user_prompt = {
        "trigger_prefix": trigger_prefix,
        "user_text": user_text,
        "history": history,
        "style": "自然、简短、管理者口吻，不要过度客套。",
    }

    completion = client.chat.completions.create(
        model=DASHSCOPE_MODEL_ADMIN,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False, indent=2)},
        ],
        temperature=0.5,
    )
    return (completion.choices[0].message.content or "").strip() or "你好，我在。你可以告诉我今天要处理哪件事，比如周评分、周提醒或周总结。"


def decide_next_action(
    client: OpenAI,
    *,
    user_text: str,
    history: str = "",
    tool_list: list[dict[str, Any]],
) -> dict[str, Any]:
    system_prompt = (
        "你是飞书培训管理机器人的流程控制器。"
        "你的职责是先判断是否需要调用工具，再决定最终回复。"
        "必须遵循：只输出 JSON，不要输出思考过程。"
        "action 只能是 call_tool 或 respond。"
        "当用户问题涉及人员可安排状态、人员筛选、技术栈匹配、候选人推荐（例如“哪些人可以安排任务”“要 Java 技术栈的人”）时，"
        "优先调用 query_people_status 工具，不要直接臆测。"
        "query_people_status 参数规则："
        "1) 明确提到可安排/有空/可分配时，available_only=true；"
        "2) 提到技术栈时，将技能词放入 skills 数组，如 [\"java\"]；"
        "3) 提到姓名模糊筛选时，填 name_keyword；"
        "4) limit 默认可用 20。"
        "在拿到工具结果前，不要直接给名单结论。"
    )
    user_prompt = {
        "user_text": user_text,
        "history": history,
        "tools": tool_list,
        "output_schema": {
            "action": "call_tool 或 respond",
            "tool_name": "工具名",
            "tool_args": {},
            "message": "最终回复文本",
        },
        "examples": [
            {
                "user_text": "哪些人现在可以安排任务",
                "output": {
                    "action": "call_tool",
                    "tool_name": "query_people_status",
                    "tool_args": {"available_only": True, "skills": [], "name_keyword": "", "limit": 20},
                    "message": "",
                },
            },
            {
                "user_text": "我想找java技术栈的人",
                "output": {
                    "action": "call_tool",
                    "tool_name": "query_people_status",
                    "tool_args": {"available_only": False, "skills": ["java"], "name_keyword": "", "limit": 20},
                    "message": "",
                },
            },
        ],
    }

    completion = client.chat.completions.create(
        model=DASHSCOPE_MODEL_ADMIN,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False, indent=2)},
        ],
        temperature=0.2,
    )
    content = completion.choices[0].message.content or ""
    return _extract_json(content)
