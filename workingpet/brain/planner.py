# -*- coding: utf-8 -*-
"""规划层：指令 -> 结构化步骤序列（解析 + Schema 校验）。"""
from typing import Dict, List, Tuple

from workingpet.execution.actions import ACTIONS
from workingpet.brain.llm_client import LLMClient
from workingpet.brain.schema import validate_plan


class Planner:
    """把自然语言指令加工成可执行的 steps，并暴露「缺信息追问」能力。"""

    def __init__(self, llm: LLMClient = None):
        self.llm = llm or LLMClient()

    def plan(self, text: str, memory_hint: str = "") -> Tuple[Dict, List[str]]:
        """返回 (plan, errors)。

        plan: {"task", "missing_info", "steps"}
        errors: Schema 校验错误列表；非空表示规划结果不可执行。
        memory_hint: 召回的长期记忆文本块，规划时作为参考注入。
        """
        plan = self.llm.parse(text, extra_context=memory_hint)
        errors = validate_plan(plan)
        if errors:
            plan["missing_info"] = plan.get("missing_info", []) + ["规划结果校验失败"]
        return plan, errors

    def replan(self, request: str, completed: List[Dict],
               failed_step: Dict, error: str) -> List[Dict]:
        """失败后重规划：返回可从断点继续的剩余 steps；无法重规划返回 []。"""
        lines = [f"- 第{r.get('index')}步 {r.get('action')}：{r.get('detail','')}"
                 for r in completed]
        completed_text = "\n".join(lines) if lines else "（无）"
        plan = self.llm.replan_steps(request, completed_text, failed_step, error)
        if not plan:
            return []
        errors = validate_plan(plan)
        if errors:
            return []
        valid = set(ACTIONS.keys())
        return [s for s in (plan.get("steps") or [])
                if isinstance(s, dict) and s.get("action") in valid]

    def ask_for_missing(self, plan: Dict) -> str:
        """把缺失信息转成一句追问（用于交互层）。"""
        missing = plan.get("missing_info") or []
        if not missing:
            return ""
        return "请补充以下信息：" + "、".join(missing)
