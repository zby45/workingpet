# -*- coding: utf-8 -*-
"""本轮新增四组动作的离线测试：系统状态 / 待办 / 文本处理 / 图片批量处理。

全部本地执行：系统状态只读；待办写入临时 DATA_DIR；文本统计不联网；
文本润色在 mock/离线下降级返回原文；图片用临时目录生成小样图后处理。
"""
import sys
import tempfile
import unittest.mock as mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.execution.actions as actions
import workingpet.core.config as config
import workingpet.storage.todo_store as todo_store
from workingpet.brain.schema import SUPPORTED_ACTIONS, ACTION_PARAMS, validate_plan
from workingpet.brain.router import IntentRouter

NEW_ACTIONS = ["system_status", "todo_add", "todo_list", "todo_done",
               "text_stats", "text_polish", "image_resize", "image_convert"]


def t_schema_registered():
    for a in NEW_ACTIONS:
        assert a in SUPPORTED_ACTIONS, f"{a} 未注册到 SUPPORTED_ACTIONS"
        assert a in ACTION_PARAMS, f"{a} 未注册到 ACTION_PARAMS"
    # 图片动作缺必填目录 / 格式应被拦截
    errs = validate_plan({"steps": [{"action": "image_convert", "params": {}}]})
    assert errs, "image_convert 缺参数应报错"
    errs = validate_plan({"steps": [{"action": "image_resize", "params": {"dest": "x"}}]})
    assert errs, "image_resize 缺 source 应报错"
    ok = validate_plan({"steps": [
        {"action": "system_status", "params": {}},
        {"action": "todo_add", "params": {"content": "交报告", "due": "2026-12-07 10:00"}},
        {"action": "text_stats", "params": {"content": "hello 世界"}},
        {"action": "image_resize", "params": {"source": "src", "dest": "out", "scale": "0.5"}},
        {"action": "image_convert", "params": {"source": "src", "dest": "out", "format": "jpg"}},
    ]})
    assert not ok, ok


def t_router_words():
    router = IntentRouter()
    cases = {
        "电脑现在 CPU 内存占用多少": "desktop_task",
        "提醒我明天上午交报告": "desktop_task",
        "统计一下这段文字多少字多少行": "desktop_task",
        "把这批图片批量缩小一半": "desktop_task",
        "把图片都转成 jpg 格式": "desktop_task",
    }
    for text, expect in cases.items():
        kind, _ = router.classify(text)
        assert kind == expect, f"「{text}」期望 {expect}，实际 {kind}"


def t_system_status():
    res = actions.exec_system_status({})
    assert res["ok"], res
    st = res["status"]
    for key in ("cpu_percent", "mem_percent", "processes"):
        assert key in st, st
    v, _ = actions.verify_system_status({}, res)
    assert v


def _isolated_data_dir():
    tmp = Path(tempfile.mkdtemp())
    config.DATA_DIR = tmp
    return tmp


def t_todo_flow():
    _isolated_data_dir()
    a = actions.exec_todo_add({"content": "买牛奶", "due": ""})
    assert a["ok"], a
    b = actions.exec_todo_add({"content": "复习英语", "due": "2026-12-07 09:00"})
    assert b["ok"], b

    lst = actions.exec_todo_list({})
    assert lst["ok"] and len(lst["todos"]) == 2, lst
    assert "买牛奶" in lst["detail"]

    done = actions.exec_todo_done({"index": "1"})
    assert done["ok"], done
    lst2 = actions.exec_todo_list({})
    assert len(lst2["todos"]) == 1, lst2

    # 到期判断：第二条截止时间已过则应被扫出并标记 notified
    import datetime
    past = datetime.datetime(2026, 12, 7, 10, 0)
    due = todo_store.due_items(past)
    assert len(due) == 1, due
    # 再次扫描不应重复提醒
    assert todo_store.due_items(past) == []


def t_text_stats():
    res = actions.exec_text_stats({"content": "hello 世界\n第二行"})
    assert res["ok"], res
    st = res["stats"]
    assert st["nonempty_lines"] == 2, st
    assert st["nonspace"] >= 5, st

    bad = actions.exec_text_stats({})
    assert bad["ok"] is False


def t_text_polish_offline():
    with mock.patch("workingpet.brain.llm_client.LLMClient") as MC:
        MC.return_value.use_mock = True
        res = actions.exec_text_polish({"content": "待润色文本", "mode": "polish"})
    assert res["ok"], res
    assert "待润色文本" in res["result"], res["result"]
    v, _ = actions.verify_text_polish({}, res)
    assert v


def _make_sample_image(dir_: Path, name="sample.png", size=(40, 30)):
    from PIL import Image
    img = Image.new("RGB", size, color=(120, 160, 200))
    p = dir_ / name
    img.save(str(p))
    return p


def t_image_resize():
    tmp = Path(tempfile.mkdtemp())
    src = tmp / "src"
    out = tmp / "out"
    src.mkdir()
    _make_sample_image(src)
    res = actions.exec_image_resize({"source": str(src), "dest": str(out), "scale": "0.5"})
    assert res["ok"], res
    assert len(res["outputs"]) == 1, res
    from PIL import Image
    with Image.open(res["outputs"][0]) as im:
        assert im.size == (20, 15), im.size
    # 回滚记录指向新生成文件，old=None 表示回滚时删除
    assert res["undo"] and res["undo"][0]["kind"] == "text"
    assert res["undo"][0]["old"] is None
    v, _ = actions.verify_image_batch({}, res)
    assert v


def t_image_convert():
    tmp = Path(tempfile.mkdtemp())
    src = tmp / "src"
    out = tmp / "out"
    src.mkdir()
    _make_sample_image(src)
    res = actions.exec_image_convert(
        {"source": str(src), "dest": str(out), "format": "jpg"})
    assert res["ok"], res
    assert len(res["outputs"]) == 1, res
    assert res["outputs"][0].lower().endswith(".jpg"), res["outputs"]

    bad = actions.exec_image_convert(
        {"source": str(src), "dest": str(out), "format": "gif"})
    assert bad["ok"] is False


if __name__ == "__main__":
    t_schema_registered()
    print("[PASS] 八动作 schema 注册与参数校验")
    t_router_words()
    print("[PASS] 四类新意图路由到桌面任务")
    t_system_status()
    print("[PASS] 系统状态只读汇总")
    t_todo_flow()
    print("[PASS] 待办增列完成与到期提醒")
    t_text_stats()
    print("[PASS] 本地文本统计")
    t_text_polish_offline()
    print("[PASS] 文本润色离线降级")
    t_image_resize()
    print("[PASS] 图片批量缩放")
    t_image_convert()
    print("[PASS] 图片批量格式转换")
    print("ALL PASS")
