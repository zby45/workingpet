# -*- coding: utf-8 -*-
"""MVP-2 一键演示：python run_demo_excel.py

流程：清理残留 WPS 进程 -> 创建测试 Excel -> 解析填表指令(Mock)
     -> 预览 -> 真实打开 WPS 表格填写 -> openpyxl 读回校验 -> 报告。

注意：演示会真实启动 WPS 表格并自动填写、保存、关闭（约 20 秒），
     期间请勿操作鼠标键盘。填写的是 demo_data/学生信息.xlsx。
"""
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import workingpet.core.config as config
from workingpet.brain.planner import Planner
from workingpet.execution.runner import run_steps
from workingpet.brain.schema import steps_to_text
from workingpet.interface.ui import print_report

TEST_FILE = config.WORK_ROOT / "学生信息.xlsx"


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


def create_test_excel() -> Path:
    """创建带表头的测试表格：姓名/专业/学号，首行数据留空待填。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "学生信息"
    ws.append(["姓名", "专业", "学号"])
    wb.save(TEST_FILE)
    wb.close()
    print(f"已创建测试表格 -> {TEST_FILE}（表头：姓名/专业/学号，A2:C2 待填）")
    return TEST_FILE


def print_sheet(file_path: Path) -> None:
    """打印表格当前内容（验证用）。"""
    import openpyxl

    wb = openpyxl.load_workbook(file_path)
    ws = wb.active
    print(f"【{ws.title} 表内容】")
    for row in ws.iter_rows(min_row=1, max_row=3, values_only=True):
        print("  ", row)
    wb.close()


def main():
    cleanup_wps()
    create_test_excel()

    student_id = f"{date.today().year}010101"
    instruction = f"填写 学生信息.xlsx A2=张三 B2=计算机科学与技术 C2={student_id}"
    print(f"\n>>> 用户指令：{instruction}")

    planner = Planner()
    plan, errors = planner.plan(instruction)
    if errors:
        print("规划失败：", errors)
        return

    print("【执行计划】")
    print(steps_to_text(plan["steps"]))

    print("\n>>> 开始执行（将真实打开 WPS 表格并填写，请勿操作鼠标/键盘）...\n")
    results = run_steps(plan["steps"])
    print_report(results)

    print("\n【填写结果校验（openpyxl 读回）】")
    print_sheet(TEST_FILE)


if __name__ == "__main__":
    main()
