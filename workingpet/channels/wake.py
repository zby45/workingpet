# -*- coding: utf-8 -*-
"""唤醒词（关键词兜底，不依赖本地语音唤醒模型）。

- 关闭唤醒词时不做任何匹配，原文透传。
- 仅在句首/称呼位置命中唤醒词并剥除，避免误删句中出现的词。
- 语音转写、文本输入统一走同一入口，由 agent.receive 调用。
"""
import workingpet.core.config as config
_STRIP_PUNCT = "，,。！!？?、：:；;· \t"


def detect_and_strip(text: str):
    """返回 (hit, cleaned)。

    hit: 是否命中唤醒词；cleaned: 剥除唤醒词后的内容（可能为空串，表示仅唤起）。
    未命中或唤醒功能关闭时，hit=False、cleaned=原文。
    """
    text = (text or "").strip()
    if not config.WAKE_ENABLED:
        return False, text
    word = (config.WAKE_WORD or "").strip()
    if not word:
        return False, text

    if text.startswith(word):
        cleaned = text[len(word):].lstrip(_STRIP_PUNCT).strip()
        return True, cleaned
    return False, text
