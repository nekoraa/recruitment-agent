import json
from collections.abc import Callable
from typing import Any

from openai import OpenAI

from weekly_bot.settings import DASHSCOPE_MODEL_SUMMARY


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


def summarize_training_week(
    client: OpenAI,
    *,
    week_label: str,
    people: list[dict[str, Any]],
    metrics: dict[str, Any],
    stream_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    system_prompt = (
        "你是一名赴日培训项目的管理周总结助手。"
        "你要基于已有的周评分、等级和评分表中的建议，生成给管理者和领导看的简洁周总结。"
        "不要虚构事实，不要输出技术说明，不要改动已有分数。"
        "输出必须是稳定、规范、适合飞书卡片排版的 JSON。"
        "如果某个人没有评分，也要如实说明未评分或待补充，不要乱编。"
    )

    user_prompt = {
        "week_label": week_label,
        "metrics": metrics,
        "people": people,
        "requirements": [
            "优先依据每个人的 score、grade、score_advice 做总结",
            "不要展开解释周报明细，因为这里的输入以评分表结果为主",
            "headline 固定写成“{week_label}培训周总结”风格",
            "summary 只写一句总体判断",
            "overall_status 只能从 良好、稳定、波动、需关注 中选择一个",
            "highlights 输出 2 到 4 条",
            "risks 输出 1 到 4 条",
            "manager_actions 输出 1 到 3 条",
            "people 输出每个人一条简洁判断",
            "people 中每项必须包含 name、score、grade、status、note",
            "status 只能从 积极、稳定、需关注、未评分 中选择一个",
            "note 必须是一句面向管理者的简洁概括",
        ],
        "output_schema": {
            "headline": f"{week_label}培训周总结",
            "summary": "一句总体判断",
            "overall_status": "良好",
            "highlights": ["亮点1", "亮点2"],
            "risks": ["风险1"],
            "manager_actions": ["建议1"],
            "people": [
                {
                    "name": "张三",
                    "score": "88.0（未计人工加分/扣分）",
                    "grade": "积极（A）",
                    "status": "稳定",
                    "note": "本周完成度较好，整体状态稳定。",
                }
            ],
        },
    }

    kwargs = {
        "model": DASHSCOPE_MODEL_SUMMARY,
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

    content = "".join(content_parts).strip()
    if not content:
        raise RuntimeError("AI 没有返回可用内容。")

    payload = _extract_json(content)
    payload["_raw_content"] = content
    if reasoning_parts:
        payload["_reasoning_content"] = "".join(reasoning_parts)
    return payload
