import json
from collections.abc import Callable
from typing import Any

from openai import OpenAI

from weekly_bot.rubric import LINK_RULE, PARTICIPATION_RULE, SCORE_ITEMS, TEXT_QUALITY_RULE
from weekly_bot.settings import DASHSCOPE_API_KEY, DASHSCOPE_BASE_URL, DASHSCOPE_MODEL_REVIEW


def create_ai_client() -> OpenAI:
    return OpenAI(
        api_key=DASHSCOPE_API_KEY,
        base_url=DASHSCOPE_BASE_URL,
    )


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


def evaluate_weekly_report(
    client: OpenAI,
    *,
    person_name: str,
    week_label: str,
    report_records: list[dict[str, Any]],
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
        "你是一名偏鼓励型、但仍然讲依据的培训周报评分员。"
        "你只评基础任务分，不评主动加分和扣分。"
        "请严格基于提供的周报记录评分，不要虚构事实。"
        "评分不要过严：只要内容和本周任务相关、能看出确实做了事，就应该给分。"
        "如果某项有真实内容但比较简单，优先给该项 60% 到 80% 的分，而不是给 0。"
        "只有在未提交、几乎空白、明显敷衍、与任务无关时，才给 0 分。"
        "如果某项本周明显不适用，请标记 applicable=false，score=0，并说明原因。"
        "请把你的可见分析过程也写出来，使用简短步骤，说明你如何从记录推到评分。"
        "你必须返回 JSON 对象。"
    )

    user_prompt = {
        "person_name": person_name,
        "week_label": week_label,
        "text_quality_rule": TEXT_QUALITY_RULE,
        "participation_rule": PARTICIPATION_RULE,
        "link_rule": LINK_RULE,
        "rubric": rubric_payload,
        "records": report_records,
        "extra_instruction": (
            "请特别注意“是否参与”字段。"
            "对于面试培训、日语培训、学习任务："
            "如果是否参与为“否”且备注没有原因，必须给 0 分；"
            "如果是否参与为“否”且备注明确写了原因，则按不适用处理，不计入分母。"
            "对于简历优化、自我介绍优化、签证任务这类非课程型项目："
            "如果本周没有该任务，或者是否参与为“否”，则按不适用处理，不计入分母，不要机械给 0 分。"
            "只有简历优化、自我介绍优化在参与时需要重点检查文件链接；"
            "这两项参与了但没有文件链接时必须明显降分。"
            "除这两项外，其他项目没有文件链接不应自动扣分。"
        ),
        "output_schema": {
            "summary": "一句话总结本周表现",
            "suggestion": "下周改进建议",
            "analysis_steps": [
                "先看本周有哪些记录",
                "再判断每一个评分项是否适用",
                "最后说明为什么给这个分数",
            ],
            "items": {
                "面试培训": {
                    "applicable": True,
                    "score": 0,
                    "reason": "评分依据说明，尽量包含完成情况和缺失点",
                }
            },
        },
    }

    kwargs = {
        "model": DASHSCOPE_MODEL_REVIEW,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False, indent=2)},
        ],
        "temperature": 0.2,
    }

    if stream_callback:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        reasoning_started = False
        answer_started = False
        try:
            stream = client.chat.completions.create(
                response_format={"type": "json_object"},
                stream=True,
                extra_body={
                    "enable_thinking": True,
                    "thinking_budget": 4000,
                },
                **kwargs,
            )
        except Exception:
            stream = client.chat.completions.create(
                stream=True,
                extra_body={
                    "enable_thinking": True,
                    "thinking_budget": 4000,
                },
                **kwargs,
            )

        for chunk in stream:
            if not chunk.choices or not chunk.choices[0].delta:
                continue

            delta = chunk.choices[0].delta
            reasoning_delta = getattr(delta, "reasoning_content", None) or ""
            answer_delta = delta.content or ""

            if reasoning_delta:
                if not reasoning_started:
                    stream_callback("\n[AI思考过程]\n")
                    reasoning_started = True
                reasoning_parts.append(reasoning_delta)
                stream_callback(reasoning_delta)

            if answer_delta:
                if not answer_started:
                    stream_callback("\n[AI最终输出]\n")
                    answer_started = True
                content_parts.append(answer_delta)
                stream_callback(answer_delta)

        content = "".join(content_parts)
    else:
        try:
            completion = client.chat.completions.create(
                response_format={"type": "json_object"},
                extra_body={
                    "enable_thinking": True,
                    "thinking_budget": 4000,
                },
                **kwargs,
            )
        except Exception:
            completion = client.chat.completions.create(
                extra_body={
                    "enable_thinking": True,
                    "thinking_budget": 4000,
                },
                **kwargs,
            )
        content = completion.choices[0].message.content

    if not content:
        raise RuntimeError("AI 没有返回可用内容。")

    payload = _extract_json(content)
    payload["_raw_content"] = content
    if stream_callback and reasoning_parts:
        payload["_reasoning_content"] = "".join(reasoning_parts)
    return payload
