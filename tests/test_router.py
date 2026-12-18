# -*- coding: utf-8 -*-
"""意图路由测试。"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.brain.router import IntentRouter


def main():
    r = IntentRouter()
    cases = [
        ("把桌面所有PDF整理到论文资料文件夹并重命名", "desktop_task"),
        ("帮我把下载里的Word文档归置到报告文件夹", "desktop_task"),
        ("根据学生信息.xlsx生成一份个人简介文档", "desktop_task"),
        ("帮我填一下表格 A2=张三 B2=计算机", "desktop_task"),
        ("把桌面文件移动到备份文件夹", "desktop_task"),
        ("你好呀，今天过得怎么样", "chat"),
        ("什么是Plan-and-Execute模式", "chat"),
        ("你记住了什么", "memory_list"),
        ("你都记住了哪些东西", "memory_list"),
        ("忘掉论文文件夹", "memory_forget"),
        ("以后别再记我的学号了", "memory_forget"),
    ]
    for text, expect in cases:
        intent, meta = r.classify(text)
        assert intent == expect, f"『{text}』期望 {expect}，实际 {intent}"

    # 遗忘目标抽取
    _, meta = r.classify("忘掉论文文件夹")
    assert "论文" in meta["target"], meta
    _, meta = r.classify("忘掉关于学号的记忆")
    assert "学号" in meta["target"], meta

    print("[PASS] test_router：11 条用例意图分类 + 遗忘目标抽取 全部通过")


if __name__ == "__main__":
    main()
