# -*- coding: utf-8 -*-
"""记忆召回：关键词相关度 × 重要性 × 时间衰减（半衰期）× 强化次数。

设计参考视频项目 AAAAAGENT 的记忆机制，但用零依赖的本地实现：
- 第一版不引入向量 / embedding，用中文二元组（bigram）+ 英文数字词做关键词相关度；
- 普通事实半衰期 30 天、高重要性 90 天；
- 「淡化」只降低被召回概率，不删除；被用户重提会通过 hits 强化。
"""
import math
import re
import time
from typing import Dict, List, Optional

import workingpet.core.config as config
from workingpet.memory.store import MemoryStore

_CJK = r"\u4e00-\u9fff"
_WORD_RE = re.compile(rf"[{_CJK}]|[A-Za-z0-9_.]+")
# 常见无实义中文单字，bigram 已能承担大部分语义，这里仅做轻量停用
_STOP = set("的了是我你他她它在把到和与及吗呢吧啊请帮我把一个一份")


def tokenize(text: str) -> List[str]:
    """中文按字切分并组 bigram，英文/数字/路径整体成词。"""
    text = (text or "").lower()
    atoms = _WORD_RE.findall(text)
    cjk_chars = [a for a in atoms if len(a) == 1 and re.match(rf"[{_CJK}]", a)]
    words = [a for a in atoms if len(a) > 1]
    bigrams = [
        cjk_chars[i] + cjk_chars[i + 1]
        for i in range(len(cjk_chars) - 1)
        if cjk_chars[i] not in _STOP or cjk_chars[i + 1] not in _STOP
    ]
    # 保留部分有实义的单字（文件夹名、类型词多为 bigram，这里不再加单字噪声）
    return words + bigrams


def _importance_weight(importance: int) -> float:
    return {0: 1.0, 1: 1.2, 2: 1.6}.get(int(importance), 1.2)


class RecallEngine:
    def __init__(self, store: MemoryStore):
        self.store = store

    def score(self, fact: Dict, query_tokens: List[str],
              now: Optional[float] = None) -> float:
        now = now if now is not None else time.time()
        fact_tokens = set(tokenize(fact["content"]))
        qset = set(query_tokens)
        if not qset:
            return 0.0
        overlap = len(fact_tokens & qset)
        if overlap == 0:
            return 0.0
        # 相关度：命中数对查询长度归一，避免长事实天然占优
        relevance = overlap / max(1, len(qset))
        half_life = (config.HALFLIFE_HIGH_DAYS if int(fact["importance"]) >= 2
                     else config.HALFLIFE_NORMAL_DAYS)
        age_days = max(0.0, (now - float(fact["last_hit_at"])) / 86400.0)
        decay = 0.5 ** (age_days / half_life)
        reinforce = 1.0 + 0.15 * int(fact.get("hits", 0))
        return relevance * _importance_weight(int(fact["importance"])) * decay * reinforce

    def recall(self, query: str, top_k: int = config.RECALL_TOP_K,
               now: Optional[float] = None, touch: bool = False) -> List[Dict]:
        qtokens = tokenize(query)
        ranked = []
        for fact in self.store.list_facts(active_only=True):
            s = self.score(fact, qtokens, now=now)
            if s > 0:
                ranked.append((s, fact))
        ranked.sort(key=lambda x: x[0], reverse=True)
        top = [f for _, f in ranked[:top_k]]
        if touch and top:
            self.store.touch([f["id"] for f in top])
        return top

    @staticmethod
    def to_context(facts: List[Dict]) -> str:
        """把召回事实拼成可注入提示词的文本块。"""
        if not facts:
            return ""
        lines = [f"- {f['content']}" for f in facts]
        return "已知的用户习惯 / 长期记忆（供参考，若与本次指令冲突以本次为准）：\n" + "\n".join(lines)
