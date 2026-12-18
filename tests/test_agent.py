# -*- coding: utf-8 -*-
"""DesktopAgent 端到端闭环测试（Mock 模型 + 临时记忆库）。"""
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.brain.agent import DesktopAgent
from workingpet.brain.llm_client import LLMClient
from workingpet.memory.store import MemoryStore
import run_demo


def main():
    run_demo.reset_demo_data()  # 隔离、可重复

    tmp = Path(tempfile.mkdtemp())
    store = MemoryStore(tmp / "agent.db")
    agent = DesktopAgent(llm=LLMClient(use_mock=True), memory=store)
    instr = "把桌面所有PDF整理到论文资料文件夹并重命名"

    # 1) 桌面任务 -> 需要确认
    r1 = agent.receive(instr)
    assert r1["type"] == "confirm_required", r1
    assert "create_folder" in r1["preview"] or "创建文件夹" in r1["preview"]

    # 2) 确认执行 -> 成功并提炼记忆
    r2 = agent.proceed(True)
    assert r2["type"] == "task_result" and r2["success"], r2
    assert r2["consolidated"]["saved"] >= 1, r2["consolidated"]

    # 3) 记忆列表应出现归档习惯
    r3 = agent.receive("你记住了什么")
    assert r3["type"] == "memory_list"
    assert any("论文资料" in f["content"] for f in r3["facts"]), r3["reply"]

    # 4) 再做一次同类任务：不新增、只强化
    before = len(store.list_facts())
    r4 = agent.receive(instr)
    assert r4["type"] == "confirm_required"
    r5 = agent.proceed(True)
    assert r5["success"]
    assert len(store.list_facts()) == before, "同类任务不应新增重复记忆"
    assert r5["consolidated"]["reinforced"] >= 1

    # 5) 闲聊意图不操作桌面
    r6 = agent.receive("你好，你能做什么")
    assert r6["type"] == "chat" and r6["reply"]

    # 6) 遗忘
    r7 = agent.receive("忘掉论文文件夹")
    assert r7["type"] == "memory_forget" and "忘掉" in r7["reply"], r7
    r8 = agent.receive("你记住了什么")
    assert not any("论文资料" in f["content"] for f in r8["facts"])

    # 7) 取消流程
    r9 = agent.receive(instr)
    assert r9["type"] == "confirm_required"
    r10 = agent.proceed(False)
    assert r10["type"] == "task_canceled"

    store.close()
    print("[PASS] test_agent：路由/确认/执行/记忆提炼/强化/闲聊/遗忘/取消 闭环全部通过")


if __name__ == "__main__":
    main()
