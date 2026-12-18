# -*- coding: utf-8 -*-
"""交互入口：python main.py

工作流（由 DesktopAgent 编排）：
  输入指令 -> 意图路由 -> (闲聊/记忆管理 直接回答 | 桌面任务 规划->预览->确认->执行->记忆)
说明：默认在工作区 demo_data 内演示，不会触碰真实桌面文件。
"""
from workingpet.brain.agent import DesktopAgent
from workingpet.interface.ui import ask_confirm, print_report


def _print_resp(resp: dict, agent: DesktopAgent):
    t = resp.get("type")
    if t == "chat" or t == "memory_list" or t == "memory_forget":
        print(resp.get("reply", ""))
    elif t == "need_info":
        if resp.get("warning"):
            print("⚠️", resp["warning"])
        print(resp.get("question", "信息不足"))
    elif t == "error":
        if resp.get("warning"):
            print("⚠️", resp["warning"])
        print(resp.get("message", "出错了"))
    elif t == "confirm_required":
        if resp.get("warning"):
            print("⚠️", resp["warning"])
        if resp.get("memory_used"):
            print("（已参考长期记忆）")
        print("=" * 60)
        print("【执行计划预览】", resp.get("task", ""))
        print(resp.get("preview", ""))
        print("=" * 60)
        if ask_confirm():
            _print_resp(agent.proceed(True), agent)
        else:
            _print_resp(agent.proceed(False), agent)
    elif t == "task_canceled":
        print(resp.get("message", "已取消。"))
    elif t == "task_result":
        print_report(resp["results"])
        c = resp.get("consolidated") or {}
        if c.get("saved") or c.get("reinforced"):
            print(f"（已记住 {c.get('saved', 0)} 条新习惯，"
                  f"强化 {c.get('reinforced', 0)} 条已有记忆）")
        if not resp.get("success"):
            print(">>> 任务失败")
        else:
            print(">>> 全部步骤执行成功")


def main():
    agent = DesktopAgent()
    print("自然语言桌面助手（核心版：意图路由 + 分层记忆 + 安全执行）")
    print("示例：『把桌面所有PDF整理到论文资料文件夹并重命名』")
    print("其他：直接闲聊；问『你记住了什么』；说『忘掉论文文件夹』。输入 exit 退出。\n")

    while True:
        try:
            text = input(">>> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            break
        if not text:
            continue
        if text.lower() in ("exit", "quit", "q"):
            print("再见。")
            break
        try:
            resp = agent.receive(text)
            _print_resp(resp, agent)
        except Exception as e:  # noqa: BLE001
            print(f"处理出错：{e}")


if __name__ == "__main__":
    main()
