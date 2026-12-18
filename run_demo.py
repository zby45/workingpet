# -*- coding: utf-8 -*-
"""一键演示脚本：python run_demo.py

自动完成：重置演示数据 -> 解析指令(Mock模式) -> 预览 -> 执行 -> 报告 -> 展示工作区。
可重复运行（每次先重置 demo_data）。
"""
import shutil
from pathlib import Path

import workingpet.core.config as config
from workingpet.brain.planner import Planner
from workingpet.execution.runner import run_steps
from workingpet.brain.schema import steps_to_text
from workingpet.interface.ui import print_report


def reset_demo_data() -> None:
    """重建 demo_data：只允许删除程序目录下名为 demo_data 的演示目录。

    真实文件系统模式下 WORK_ROOT 可能指向用户目录，此处必须拒绝 rmtree，
    避免演示/测试脚本误删真实文件。
    """
    root = config.WORK_ROOT.resolve()
    expected = (config.APP_DIR / "demo_data").resolve()
    if root != expected or root.name != "demo_data":
        raise RuntimeError(
            f"拒绝重置非演示目录：{root}（仅允许删除 {expected}）。"
            "如需运行演示，请设置环境变量 WORKPET_FS_MODE=sandbox。"
        )
    if root.exists():
        shutil.rmtree(root)
    desktop = root / "桌面"
    desktop.mkdir(parents=True)
    (desktop / "论文草稿.pdf").write_text("draft", encoding="utf-8")
    (desktop / "课程大纲.pdf").write_text("syllabus", encoding="utf-8")
    (desktop / "笔记.txt").write_text("notes", encoding="utf-8")
    (desktop / "实验报告.docx").write_text("report", encoding="utf-8")
    (root / "论文资料").mkdir(parents=True)
    print("已重置演示数据 ->", root)


def show_tree(root: Path, indent: str = "") -> None:
    for p in sorted(root.iterdir()):
        if p.is_dir():
            print(f"{indent}📁 {p.name}/")
            show_tree(p, indent + "    ")
        else:
            print(f"{indent}📄 {p.name}")


def main():
    reset_demo_data()

    planner = Planner()
    text = "把桌面所有PDF整理到论文资料文件夹并重命名"
    print(f"\n>>> 用户指令：{text}")

    plan, errors = planner.plan(text)
    if errors:
        print("规划失败：", errors)
        return

    print("【规划结果】")
    print(steps_to_text(plan["steps"]))

    print("\n>>> 开始执行（演示模式自动确认）...\n")
    results = run_steps(plan["steps"])
    print_report(results)

    print("\n【工作区现状】")
    show_tree(config.WORK_ROOT)


if __name__ == "__main__":
    main()
