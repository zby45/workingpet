# -*- coding: utf-8 -*-
"""新增功能测试：系统/读取类/浏览器动作的 schema 注册、执行链路与回滚。

不真实触发锁屏、关机、清空回收站、联网搜索等有副作用/联网动作；
这些动作仅做 schema 注册与参数校验。
"""
import shutil
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.core.config as config
from workingpet.execution.actions import ACTIONS
from workingpet.execution.runner import run_steps
from workingpet.core.safety import BackupJournal
from workingpet.brain.schema import SUPPORTED_ACTIONS, ACTION_PARAMS, validate_plan
from workingpet.brain.router import IntentRouter

WORK = ROOT / "demo_data" / "feat_test"
DESKTOP = config.PLACES["桌面"]

NEW_ACTIONS = [
    "lock_screen", "shutdown_timer", "screenshot", "empty_recycle_bin",
    "open_folder", "create_shortcut", "read_text_file", "read_excel_summary",
    "copy_to_desktop", "read_clipboard", "web_search",
]


def setup():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)


def t_schema_registered():
    for a in NEW_ACTIONS:
        assert a in SUPPORTED_ACTIONS, f"{a} 未注册到 SUPPORTED_ACTIONS"
        assert a in ACTION_PARAMS, f"{a} 未注册到 ACTION_PARAMS"
    # 缺参数拦截
    errs = validate_plan({"steps": [{"action": "screenshot", "params": {}}]})
    assert errs, "screenshot 缺 file 应报错"
    errs = validate_plan({"steps": [{"action": "web_search", "params": {}}]})
    assert errs, "web_search 缺 keywords 应报错"
    # 合法步骤通过校验
    ok = validate_plan({"steps": [
        {"action": "read_text_file", "params": {"file": "x.txt"}}]})
    assert not ok, ok


def t_read_text_file():
    f = WORK / "note.txt"
    f.write_text("项目备忘：明天交报告", encoding="utf-8")
    res = ACTIONS["read_text_file"]["exec"]({"file": str(f)})
    assert res["ok"], res
    assert "项目备忘" in res["content"], res["content"]


def t_read_excel_summary():
    from openpyxl import Workbook
    xlsx = WORK / "scores.xlsx"
    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["B1"] = "姓名", "分数"
    ws["A2"], ws["B2"] = "张三", 90
    wb.save(str(xlsx))

    res = ACTIONS["read_excel_summary"]["exec"]({"file": str(xlsx)})
    assert res["ok"], res
    assert "张三" in res["summary"] and "90" in res["summary"], res["summary"]


def t_read_clipboard():
    ACTIONS["clipboard_set"]["exec"]({"content": "剪贴板待读内容"})
    res = ACTIONS["read_clipboard"]["exec"]({})
    assert res["ok"], res
    assert res["content"] == "剪贴板待读内容", res["content"]


def t_copy_to_desktop():
    src = WORK / "source.txt"
    src.write_text("桌面副本内容", encoding="utf-8")
    journal = BackupJournal()
    steps = [{"action": "copy_to_desktop", "params": {"source": str(src)}}]
    results = run_steps(steps, journal=journal)
    assert results[0]["status"] == "ok", results
    copied = list(DESKTOP.glob("source.txt"))
    assert copied, "副本应已复制到演示桌面"
    # 回滚 → 删除桌面副本
    errors = journal.rollback()
    assert not errors, errors
    assert not copied[0].exists(), "回滚应删除桌面副本"


def t_create_shortcut():
    target = WORK / "app.txt"
    target.write_text("快捷方式目标", encoding="utf-8")
    journal = BackupJournal()
    res = ACTIONS["create_shortcut"]["exec"](
        {"target": str(target), "name": "测试快捷方式"})
    assert res["ok"], res
    links = list(DESKTOP.glob("测试快捷方式.url"))
    assert links, "快捷方式应已创建"
    body = links[0].read_text(encoding="utf-8")
    assert "file:" in body, body
    journal.record("create_shortcut", res)
    errors = journal.rollback()
    assert not errors, errors
    assert not links[0].exists(), "回滚应删除快捷方式"


def t_screenshot_mock():
    """截图动作：mock pyautogui，避免真实截屏与显示依赖。"""
    fake = types.ModuleType("pyautogui")

    class _Img:
        def save(self, path):
            Path(path).write_bytes(b"\x89PNG\r\n")

    fake.screenshot = lambda: _Img()
    sys.modules["pyautogui"] = fake
    try:
        out = WORK / "shot.png"
        journal = BackupJournal()
        steps = [{"action": "screenshot", "params": {"file": str(out)}}]
        results = run_steps(steps, journal=journal)
        assert results[0]["status"] == "ok", results
        assert out.is_file() and out.stat().st_size > 0
        errors = journal.rollback()
        assert not errors, errors
        assert not out.exists(), "回滚应删除截图"
    finally:
        sys.modules.pop("pyautogui", None)


def t_router_keywords():
    router = IntentRouter()
    for text in ["帮我截个屏", "锁定电脑", "清空回收站", "搜索一下今天天气",
                 "把这个文件复制到桌面", "在桌面建个快捷方式"]:
        kind, _ = router.classify(text)
        assert kind == "desktop_task", f"「{text}」应分到桌面任务，实际 {kind}"


if __name__ == "__main__":
    setup()
    t_schema_registered()
    print("[PASS] 新动作 schema 注册与参数校验")
    t_read_text_file()
    print("[PASS] read_text_file 读取文本")
    t_read_excel_summary()
    print("[PASS] read_excel_summary 读取表格汇总")
    t_read_clipboard()
    print("[PASS] read_clipboard 读取剪贴板")
    t_copy_to_desktop()
    print("[PASS] copy_to_desktop 复制到桌面 + 回滚")
    t_create_shortcut()
    print("[PASS] create_shortcut 创建快捷方式 + 回滚")
    t_screenshot_mock()
    print("[PASS] screenshot 截图（mock）+ 回滚")
    t_router_keywords()
    print("[PASS] 新意图词路由到桌面任务")
    print("ALL PASS")
