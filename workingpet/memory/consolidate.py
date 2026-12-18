# -*- coding: utf-8 -*-
"""记忆提炼：任务结束后，从「指令 + 计划 + 结果」中抽取可长期复用的事实/偏好。

- 真实模型可用时让 LLM 输出结构化事实；失败 / 离线时走中文规则兜底；
- 入库前去重：归一化后相同的事实不重复插入，而是强化（hits+1）；
- 只在任务成功后提炼，避免从失败操作中学习错误习惯；
- 全程异常吞掉并返回原因，绝不阻塞主流程。
"""
import json
import re
from typing import Dict, List, Optional

from workingpet.memory.store import MemoryStore, _norm

# 文件类型中文词 -> 说明
_TYPE_WORDS = {
    "pdf": "PDF", "word": "Word", "docx": "Word", "文档": "Word 文档",
    "excel": "Excel", "xlsx": "Excel", "表格": "Excel 表格",
    "图片": "图片", "txt": "txt 文本",
}

_CONSOLIDATE_PROMPT = """你是记忆整理助手。根据用户刚完成的桌面自动化任务，
抽取值得长期记住的【稳定习惯/偏好/固定路径/固定信息】，不要记录一次性的临时操作。
只输出 JSON：{"facts": [{"content": "一句话事实", "category": "偏好|路径|事实|习惯", "importance": 0|1|2}]}
- 高重要性(2)：用户明确强调、会反复使用的固定路径或偏好；
- 普通(1)：可能复用的习惯；不重要(0)：弱线索。
- 没有值得记的内容就输出 {"facts": []}，不要编造。"""


class Consolidator:
    def __init__(self, llm, store: MemoryStore):
        self.llm = llm
        self.store = store

    # ---------------- 对外入口 ----------------
    def consolidate_task(self, request: str, plan: Dict, results: List[Dict]) -> Dict:
        """任务成功后调用；返回 {saved, reinforced, facts, reason}。"""
        try:
            facts = self._extract_by_llm(request, plan)
            if facts is None:
                facts = self._extract_by_rules(request, plan)
            saved, reinforced = self._save_facts(facts, source=request[:60])
            return {"saved": saved, "reinforced": reinforced,
                    "facts": facts, "reason": ""}
        except Exception as e:  # noqa: BLE001
            return {"saved": 0, "reinforced": 0, "facts": [], "reason": str(e)}

    def record_task(self, request: str, plan: Dict, results: List[Dict],
                    status: str = "success", intent: str = "desktop_task",
                    executor: str = "local") -> int:
        summary = (plan or {}).get("task", "") or request[:40]
        return self.store.add_task(
            summary=summary, request=request, intent=intent, executor=executor,
            status=status, plan=plan, result={"results": results},
        )

    # ---------------- LLM 抽取 ----------------
    def _extract_by_llm(self, request: str, plan: Dict) -> Optional[List[Dict]]:
        if getattr(self.llm, "use_mock", True):
            return None
        try:
            steps_text = json.dumps((plan or {}).get("steps", []),
                                    ensure_ascii=False)
            resp = self.llm.chat_json(_CONSOLIDATE_PROMPT,
                                      f"用户指令：{request}\n执行步骤：{steps_text}")
            data = json.loads(resp)
            facts = data.get("facts") or []
            clean = []
            for f in facts:
                content = str(f.get("content", "")).strip()
                if not content:
                    continue
                clean.append({
                    "content": content,
                    "category": f.get("category", "事实"),
                    "importance": int(f.get("importance", 1)),
                })
            return clean
        except Exception:  # noqa: BLE001
            return None

    # ---------------- 规则兜底 ----------------
    def _extract_by_rules(self, request: str, plan: Dict) -> List[Dict]:
        facts: List[Dict] = []
        text = request or ""

        # 1) 归档/归类文件夹习惯：到/归置到/归类到/放进 XXX 文件夹
        m = re.search(r"(?:归置|归类|整理|归档|放进|放入|移动到|移到|存到|存进)\s*"
                      r"[到至]?\s*[「『]?([^，。,\s」』]+?)[」』]?\s*文件夹", text)
        if m:
            name = m.group(1).strip()
            type_word = self._detect_type(text)
            if type_word:
                facts.append({
                    "content": f"习惯把{type_word}文件归类到「{name}」文件夹",
                    "category": "习惯", "importance": 2})
            else:
                facts.append({
                    "content": f"习惯把文件归类到「{name}」文件夹",
                    "category": "路径", "importance": 2})

        # 2) 重命名规则偏好
        if "重命名" in text or "改名" in text:
            if "原名" in text and "日期" in text and text.index("原名") < text.index("日期"):
                rule = "原名_日期"
            else:
                rule = "日期_原名"
            facts.append({"content": f"批量重命名偏好使用「{rule}」规则",
                          "category": "偏好", "importance": 1})

        # 3) 从成功的 fill_excel 步骤里学习固定信息（如固定学号/专业）
        for step in (plan or {}).get("steps", []):
            if step.get("action") == "fill_excel":
                for e in step.get("params", {}).get("entries", []):
                    val = str(e.get("value", "")).strip()
                    addr = e.get("address", "")
                    if val and len(val) <= 20:
                        facts.append({
                            "content": f"表格 {addr} 常填值为「{val}」",
                            "category": "事实", "importance": 1})
        return facts

    @staticmethod
    def _detect_type(text: str) -> str:
        low = text.lower()
        for k, v in _TYPE_WORDS.items():
            if k in low:
                return v
        return ""

    # ---------------- 去重入库 ----------------
    def _save_facts(self, facts: List[Dict], source: str = ""):
        saved, reinforced = 0, 0
        for f in facts:
            content = f["content"].strip()
            if not content:
                continue
            norm = _norm(content)
            existing = self.store.find_fact_by_norm(norm)
            if existing:
                self.store.reinforce(existing["id"])
                reinforced += 1
            else:
                self.store.add_fact(
                    content, category=f.get("category", "事实"),
                    importance=f.get("importance", 1), source=source)
                saved += 1
        return saved, reinforced
