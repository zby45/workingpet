# -*- coding: utf-8 -*-
"""MVP-3 一键演示：python run_demo_doc.py

流程：清理残留 WPS 进程 -> 创建带数据的测试 Excel -> 解析文档生成指令(Mock)
     -> 预览 -> 真实打开 WPS 文字输入并格式化 -> 保存关闭 -> 校验文档存在。

注意：演示会真实启动 WPS 文字并自动输入、格式化、保存、关闭（约 25 秒），
     期间请勿操作鼠标键盘。生成的文档在 demo_data/学生个人简介.docx。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import workingpet.core.config as config
from workingpet.brain.planner import Planner
from workingpet.execution.runner import run_steps
from workingpet.brain.schema import steps_to_text
from workingpet.interface.ui import print_report

TEST_FILE = config.WORK_ROOT / "学生信息.xlsx"
OUTPUT_FILE = config.WORK_ROOT / "学生个人简介.docx"


def cleanup_wps() -> None:
    """终止残留的 WPS 测试进程（et.exe/wps.exe），避免文件句柄占用。
    只终止没有可见窗口的后台残留进程，不影响用户正在编辑的文档。
    """
    try:
        import psutil
        from pywinauto import Desktop

        visible_pids = set()
        for w in Desktop(backend="uia").windows():
            try:
                t = w.window_text() or ""
                if "WPS" in t or "wps" in t:
                    visible_pids.add(w.process_id())
            except Exception:
                pass

        killed = []
        for p in psutil.process_iter(["pid", "name"]):
            try:
                n = (p.info["name"] or "").lower()
                if n in ("et.exe", "wps.exe") and p.info["pid"] not in visible_pids:
                    p.terminate()
                    killed.append(p.info["pid"])
            except Exception:
                pass
        if killed:
            print(f"已清理残留 WPS 进程: {killed}")
            time.sleep(2)
    except Exception:
        pass


def create_test_excel_with_data() -> Path:
    """创建带表头和数据的测试表格（文档生成场景需要读取第2行数据）。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "学生信息"
    ws.append(["姓名", "专业", "学号"])
    ws.append(["张三", "计算机科学与技术", "2026010101"])
    wb.save(TEST_FILE)
    wb.close()
    print(f"已创建测试表格 -> {TEST_FILE}（含表头和第2行数据）")
    return TEST_FILE


def main():
    cleanup_wps()
    create_test_excel_with_data()

    # 若输出文档已存在，先删除（避免 WPS 打开旧文件）
    if OUTPUT_FILE.exists():
        try:
            OUTPUT_FILE.unlink()
            print(f"已删除旧输出文件: {OUTPUT_FILE}")
        except Exception:
            pass

    instruction = "根据 学生信息.xlsx 生成一份学生个人简介 Word 文档"
    print(f"\n>>> 用户指令：{instruction}")

    planner = Planner()
    plan, errors = planner.plan(instruction)
    if errors:
        print("规划失败：", errors)
        return

    print("【执行计划】")
    print(steps_to_text(plan["steps"]))

    print("\n>>> 开始执行（将真实打开 WPS 文字并输入格式化，请勿操作鼠标/键盘）...\n")
    results = run_steps(plan["steps"])
    print_report(results)

    # 校验
    if OUTPUT_FILE.exists():
        size = OUTPUT_FILE.stat().st_size
        print(f"\n【生成结果校验】文档已生成：{OUTPUT_FILE}（{size} 字节）")
    else:
        print(f"\n【生成结果校验】文档未生成：{OUTPUT_FILE}")


if __name__ == "__main__":
    main()
