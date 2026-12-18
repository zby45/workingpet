# -*- coding: utf-8 -*-
"""扩展动作测试：write_text_file / clipboard_set / launch_app + 安全拦截。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workingpet.execution.actions import ACTIONS
from workingpet.execution.runner import run_steps, _unsafe_paths
from workingpet.core.safety import BackupJournal, check_path_safety
from workingpet.core.events import CallbackListener

WORK = ROOT / "demo_data" / "ext_test"


def setup():
    import shutil
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)


def t_write_overwrite():
    f = WORK / "note.txt"
    steps = [{"action": "write_text_file",
              "params": {"file": str(f), "content": "第一版内容"}}]
    journal = BackupJournal()
    results = run_steps(steps, journal=journal)
    assert results[0]["status"] == "ok", results
    assert f.read_text(encoding="utf-8") == "第一版内容"

    # 回滚 → 文件原本不存在，应删除
    errors = journal.rollback()
    assert not errors, errors
    assert not f.exists(), "覆盖写入回滚应删除新文件"


def t_write_append_rollback():
    f = WORK / "append.txt"
    f.write_text("旧", encoding="utf-8")
    steps = [{"action": "write_text_file",
              "params": {"file": str(f), "content": "新", "mode": "append"}}]
    journal = BackupJournal()
    results = run_steps(steps, journal=journal)
    assert results[0]["status"] == "ok", results
    assert f.read_text(encoding="utf-8") == "旧新"
    errors = journal.rollback()
    assert not errors, errors
    assert f.read_text(encoding="utf-8") == "旧", "追加回滚应恢复原文"


def t_clipboard():
    import win32clipboard

    # 记录执行前内容
    win32clipboard.OpenClipboard()
    try:
        before = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) if \
            win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT) else ""
    finally:
        win32clipboard.CloseClipboard()

    steps = [{"action": "clipboard_set", "params": {"content": "WorkingPet测试文本"}}]
    journal = BackupJournal()
    results = run_steps(steps, journal=journal)
    assert results[0]["status"] == "ok", results

    win32clipboard.OpenClipboard()
    try:
        now = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    assert now == "WorkingPet测试文本", f"剪贴板写入校验失败: {now}"

    errors = journal.rollback()
    assert not errors, errors
    win32clipboard.OpenClipboard()
    try:
        after = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) if \
            win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT) else ""
    finally:
        win32clipboard.CloseClipboard()
    assert after == before, "剪贴板回滚应恢复原内容"


def t_launch():
    steps = [{"action": "launch_app", "params": {"target": "notepad.exe"}}]
    results = run_steps(steps)
    assert results[0]["status"] == "ok", results


def t_safety_block():
    # 危险路径：系统目录必须被拦截，且不会真的执行
    steps = [{"action": "create_folder", "params": {"path": "C:\\Windows\\evil"}}]
    results = run_steps(steps)
    assert results[0]["status"] == "failed", results
    assert "安全拦截" in results[0]["detail"], results[0]["detail"]
    assert not Path("C:/Windows/evil").exists()

    # 磁盘根目录
    assert check_path_safety(["C:\\"]) == ["C:\\"]
    assert check_path_safety(["C:\\Windows\\System32"])  # 命中前缀
    assert check_path_safety([str(WORK)]) == []           # 工作区安全


def t_schema_actions():
    from workingpet.brain.schema import SUPPORTED_ACTIONS, ACTION_PARAMS, validate_plan
    for a in ("write_text_file", "clipboard_set", "launch_app"):
        assert a in SUPPORTED_ACTIONS
        assert a in ACTION_PARAMS
    # 缺参数拦截
    errs = validate_plan({"steps": [{"action": "clipboard_set", "params": {}}]})
    assert errs, "缺少 content 参数应报错"


if __name__ == "__main__":
    setup()
    t_write_overwrite()
    print("[PASS] write_text_file 覆盖写入 + 回滚")
    t_write_append_rollback()
    print("[PASS] write_text_file 追加 + 回滚恢复原文")
    t_clipboard()
    print("[PASS] clipboard_set 写入 + 校验 + 回滚恢复原剪贴板")
    t_launch()
    print("[PASS] launch_app 启动应用")
    t_safety_block()
    print("[PASS] 危险路径安全拦截")
    t_schema_actions()
    print("[PASS] schema 新动作注册与参数校验")
    print("ALL PASS")
