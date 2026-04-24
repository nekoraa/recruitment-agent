import json
from collections.abc import Callable
from typing import Any

from openai import OpenAI

from weekly_bot.rubric import LINK_RULE, PARTICIPATION_RULE, SCORE_ITEMS, TEXT_QUALITY_RULE
from weekly_bot.settings import DASHSCOPE_MODEL_FOLLOWUP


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


def analyze_report_quality(
    client: OpenAI,
    *,
    person_name: str,
    week_label: str,
    records: list[dict[str, Any]],
    stream_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    rubric_payload = [
        {
            "field_name": item.field_name,
            "max_score": item.max_score,
            "prompt_hint": item.prompt_hint,
        }
        for item in SCORE_ITEMS
    ]

    system_prompt = (
        "你是培训周报提醒助理。"
        "你的任务不是正式打分，而是参考既有周报评分规则，判断这份本周周报是否已经达到无需提醒修改的标准。"
        "请严格基于提供的周报记录判断，不要虚构事实。"
        "请参考文本质量规则、参与规则、链接规则和各评分项提示。"
        "请特别关注日期、收获、是否参与、备注原因、文件链接以及内容是否具体真实。"
        "你必须返回适合飞书消息卡片展示的规范 JSON，不要输出多余字段。"
    )

    user_prompt = {
        "person_name": person_name,
        "week_label": week_label,
        "records": records,
        "rubric": rubric_payload,
        "text_quality_rule": TEXT_QUALITY_RULE,
        "participation_rule": PARTICIPATION_RULE,
        "link_rule": LINK_RULE,
        "extra_instruction": (
            "如果内容空泛、关键字段缺失、无法体现本周真实推进情况，应判定为 need_improvement。"
            "如果内容整体真实、具体、关键字段完整，则判定为 ok。"
            "请把以下情况优先判为 need_improvement：缺少日期、缺少收获、课程型项目参与但内容空泛、未参与却没写原因、简历优化或自我介绍优化参与了但没有文件链接。"
            "headline 必须是非常短的标题，适合做卡片小标题。"
            "summary 必须是一句规范结论，适合直接展示在卡片正文中。"
            "suggestions 必须是可以直接照着补写的建议，最多 3 条，每条一句。"
        ),
        "output_schema": {
            "status": "ok 或 need_improvement",
            "headline": "简短标题，不超过 12 字",
            "summary": "一句结论，不超过 50 字",
            "suggestions": ["最多 3 条具体建议"],
        },
    }

    kwargs = {
        "model": DASHSCOPE_MODEL_FOLLOWUP,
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
                extra_body={"enable_thinking": True, "thinking_budget": 2000},
                **kwargs,
            )
        except Exception:
            stream = client.chat.completions.create(
                stream=True,
                extra_body={"enable_thinking": True, "thinking_budget": 2000},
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
                extra_body={"enable_thinking": True, "thinking_budget": 2000},
                **kwargs,
            )
        except Exception:
            completion = client.chat.completions.create(
                extra_body={"enable_thinking": True, "thinking_budget": 2000},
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
