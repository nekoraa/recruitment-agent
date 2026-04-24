from dataclasses import dataclass


TEXT_QUALITY_RULE = (
    "文本类内容统一按三档评分：完整=满分；基本=至少 60% 分值；缺失或明显敷衍=0 分。"
    "完整指内容具体，包含事实记录、重点提炼、个人收获或问题反思；"
    "基本指已经提交了与本周任务相关的真实内容，即使内容较短、细节不够充分，也应该给分；"
    "只有在未提交、几乎空白、明显套话、与任务无关时，才给 0 分。"
)

PARTICIPATION_RULE = (
    "面试培训、日语培训、学习任务这三项属于课程型项目，必须关注“是否参与”字段。"
    "如果“是否参与”为“否”且备注没有说明原因，该项按 0 分处理；"
    "如果“是否参与”为“否”且备注中写明了真实原因，则该项按本周不适用处理，不计入分母。"
    "对于简历优化、自我介绍优化、签证任务这类非课程型项目，如果本周明确未参与或本周没有该任务，也按不适用处理，不计入分母。"
)

LINK_RULE = (
    "只有简历优化、自我介绍优化这两项在参与的情况下需要重点检查“文件链接”。"
    "如果参与了但没有提供文件链接，应明显降分，不应按满分或高分处理。"
    "除此之外，其他项目不强制要求文件链接；没有文件链接时，可结合备注、收获和任务事实正常判断。"
)

STRICT_PARTICIPATION_FIELDS = {"面试培训", "日语培训", "学习任务"}
OPTIONAL_PARTICIPATION_FIELDS = {"简历优化", "自我介绍优化", "签证任务"}
LINK_REQUIRED_FIELDS = {"简历优化", "自我介绍优化"}


@dataclass(frozen=True)
class ScoreItem:
    field_name: str
    max_score: int
    prompt_hint: str


SCORE_ITEMS = [
    ScoreItem("面试培训", 15, "结合面试模块相关记录，覆盖参加培训课程、记录重点内容、输出个人收获。"),
    ScoreItem("日语培训", 15, "结合日语模块相关记录，覆盖参加培训课程、记录学习内容、输出个人收获。"),
    ScoreItem("学习任务", 12, "关注每周至少完成 1 个内容模块学习，以及抽出学习收获。"),
    ScoreItem("简历优化", 8, "仅在本周确有简历修改任务且收到修改意见时适用。"),
    ScoreItem("自我介绍优化", 8, "仅在本周确有自我介绍优化任务时适用。"),
    ScoreItem("签证任务", 10, "结合签证材料准备、表单填写、周报中是否说明当前进度。"),
    ScoreItem("周报填写", 22, "覆盖是否按时提交、内容完整性、周报总结质量。"),
]


GRADE_RULES = [
    (90, "非常积极（AA）"),
    (80, "积极（A）"),
    (70, "基本达标（B）"),
    (60, "需改进（C）"),
    (0, "不达标（D）"),
]


def grade_for_score(score: float | None) -> str:
    if score is None:
        return "N/A"

    for threshold, label in GRADE_RULES:
        if score >= threshold:
            return label
    return "N/A"
