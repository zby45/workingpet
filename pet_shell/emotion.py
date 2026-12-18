# -*- coding: utf-8 -*-
"""情绪状态机 + 文本情绪感知（纯 Python，无 Qt 依赖，便于离线单测）。

两层情绪来源：
1. 任务事件（run_started / step_* / 结果）驱动“干活情绪”；
2. 用户输入文本里的情绪，驱动“共情表情 + 回应语气提示”。

情绪取值：IDLE 待机 / THINKING 思考 / WAITING 等待确认 /
          WORKING 忙碌 / HAPPY 开心 / SAD 沮丧（也用于愧疚、安慰）。
"""
import re

IDLE = "idle"
THINKING = "thinking"
WAITING = "waiting"
WORKING = "working"
HAPPY = "happy"
SAD = "sad"

EMOTIONS = (IDLE, THINKING, WAITING, WORKING, HAPPY, SAD)

# 执行事件 -> 情绪（run_finished 的最终成败由结果层决定，不在此映射）
EVENT_EMOTION = {
    "run_started": WORKING,
    "step_started": WORKING,
    "step_attempt": WORKING,
    "step_retry": WORKING,
    "step_succeeded": WORKING,
    "step_failed": SAD,
    "replanning": THINKING,
    "replanned": WORKING,
    "rollback_started": SAD,
    "rollback_finished": SAD,
}


def emotion_for_event(name, payload=None):
    """执行事件映射到情绪；无关事件返回 None（保持当前情绪）。"""
    return EVENT_EMOTION.get(name)


# 用户情绪关键词（顺序即优先级：生气 > 着急 > 难过 > 开心）
_ANGRY_WORDS = (
    "笨", "蠢", "垃圾", "废物", "气死", "烦死", "讨厌", "差评", "什么破",
    "烂", "怎么搞的", "搞什么", "会不会", "没用", "智障", "无语", "服了",
)
_URGENT_WORDS = (
    "快点", "赶紧", "赶快", "马上", "立刻", "来不及", "速速", "快一点",
    "快快", "很急", "着急", "急着",
)
_SAD_WORDS = (
    "难过", "伤心", "郁闷", "崩溃", "心累", "沮丧", "不开心", "难受",
    "emo", "哭了", "想哭", "委屈",
)
_HAPPY_WORDS = (
    "谢谢", "感谢", "太棒", "好棒", "厉害", "赞", "太好了", "好耶",
    "哈哈", "好评", "不错", "喜欢", "开心", "比心", "爱你",
)

_STRONG_PUNCT = re.compile(r"[!！?？]{2,}")  # 连续感叹/问号，情绪强烈信号


def detect_user_emotion(text: str) -> dict:
    """判断用户输入情绪。

    返回 dict: {
        "kind": angry/urgent/sad/happy/None,
        "emotion": 宠物应呈现的表情（SAD/THINKING/HAPPY）,
        "label": 中文标签,
        "tone": 注入对话的语气提示（空字符串表示不注入）,
    }
    """
    t = (text or "").strip()
    if not t:
        return {"kind": None, "emotion": None, "label": "", "tone": ""}
    strong = bool(_STRONG_PUNCT.search(t))

    def hit(words):
        return next((w for w in words if w in t), None)

    if hit(_ANGRY_WORDS) or (strong and ("错" in t or "不对" in t or "怎么" in t)):
        return {
            "kind": "angry", "emotion": SAD, "label": "用户不满",
            "tone": "用户现在看起来有些不满或着急。请先用一句话诚恳安抚、承认问题，"
                    "再简短给出解决办法，不要辩解、不要重复套话、不要啰嗦。",
        }
    if hit(_URGENT_WORDS):
        return {
            "kind": "urgent", "emotion": THINKING, "label": "用户着急",
            "tone": "用户现在比较赶时间。请先给结论、回答简短直接，省略寒暄和展开，"
                    "能立刻执行的就明确告诉用户你马上做。",
        }
    if hit(_SAD_WORDS):
        return {
            "kind": "sad", "emotion": SAD, "label": "用户低落",
            "tone": "用户看起来情绪有些低落。请温和共情、给予鼓励，语气柔软，"
                    "先回应情绪再谈事情，不要讲大道理、不要说教。",
        }
    if hit(_HAPPY_WORDS):
        return {
            "kind": "happy", "emotion": HAPPY, "label": "用户愉快",
            "tone": "用户心情不错。回复可以轻松愉快一点，用一两句话回应这份开心，"
                    "但不要过度夸张。",
        }
    return {"kind": None, "emotion": None, "label": "", "tone": ""}
