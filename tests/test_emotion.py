# -*- coding: utf-8 -*-
"""F1/F2 情绪状态机与文本情绪感知离线测试（无 Qt 依赖）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pet_shell"))
from emotion import (  # noqa: E402
    emotion_for_event, detect_user_emotion,
    IDLE, THINKING, WAITING, WORKING, HAPPY, SAD,
)

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


# ---- 事件 -> 情绪 ----
check("run_started->WORKING", emotion_for_event("run_started") == WORKING)
check("step_started->WORKING", emotion_for_event("step_started") == WORKING)
check("step_retry->WORKING", emotion_for_event("step_retry") == WORKING)
check("step_succeeded->WORKING", emotion_for_event("step_succeeded") == WORKING)
check("step_failed->SAD", emotion_for_event("step_failed") == SAD)
check("rollback_started->SAD", emotion_for_event("rollback_started") == SAD)
check("rollback_finished->SAD", emotion_for_event("rollback_finished") == SAD)
check("run_finished 不预设情绪", emotion_for_event("run_finished") is None)
check("info 不预设情绪", emotion_for_event("info") is None)
check("未知事件返回 None", emotion_for_event("whatever") is None)

# ---- 用户文本情绪 ----
angry = detect_user_emotion("你怎么这么笨，搞什么啊！！")
check("生气识别", angry["kind"] == "angry" and angry["emotion"] == SAD)
check("生气有语气提示", bool(angry["tone"]))

angry2 = detect_user_emotion("又错了？？？")
check("强标点+错=不满", angry2["kind"] == "angry")

urgent = detect_user_emotion("快点快点，来不及了，赶紧处理")
check("着急识别", urgent["kind"] == "urgent" and urgent["emotion"] == THINKING)
check("着急有语气提示", bool(urgent["tone"]))

sad = detect_user_emotion("我今天好崩溃，心累")
check("低落识别", sad["kind"] == "sad" and sad["emotion"] == SAD)

happy = detect_user_emotion("太棒了，谢谢你呀哈哈")
check("开心识别", happy["kind"] == "happy" and happy["emotion"] == HAPPY)

neutral = detect_user_emotion("帮我在桌面建一个叫作业的文件夹")
check("中性无情绪", neutral["kind"] is None and neutral["emotion"] is None
      and neutral["tone"] == "")

check("空文本安全", detect_user_emotion("")["kind"] is None)

# 生气优先级高于开心（同句含“谢谢”与强烈不满时应判生气）
mix = detect_user_emotion("真是服了你了，谢谢啊，什么破东西！")
check("生气优先级最高", mix["kind"] == "angry")

print()
print("失败数:", len(fails))
sys.exit(1 if fails else 0)
