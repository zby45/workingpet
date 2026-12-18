# -*- coding: utf-8 -*-
"""出行查询辅助动作测试：浏览器打开与剪贴板预填全部 mock，不真实联网/下单。

边界约束：search_train / search_hotel 只打开查询页并预填条件，
不登录、不代下单、不支付。
"""
import sys
import unittest.mock as mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.execution.actions as actions
from workingpet.execution.runner import run_steps
from workingpet.brain.schema import SUPPORTED_ACTIONS, ACTION_PARAMS, validate_plan
from workingpet.brain.router import IntentRouter


NEW_ACTIONS = ["search_train", "search_hotel"]


def t_schema_registered():
    for a in NEW_ACTIONS:
        assert a in SUPPORTED_ACTIONS, f"{a} 未注册到 SUPPORTED_ACTIONS"
        assert a in ACTION_PARAMS, f"{a} 未注册到 ACTION_PARAMS"
    # 缺必填参数应被拦截
    errs = validate_plan({"steps": [{"action": "search_train", "params": {}}]})
    assert errs, "search_train 缺出发/到达城市应报错"
    errs = validate_plan({"steps": [{"action": "search_hotel", "params": {}}]})
    assert errs, "search_hotel 缺城市应报错"
    # 合法步骤通过
    ok = validate_plan({"steps": [
        {"action": "search_train",
         "params": {"from_city": "济南", "to_city": "北京", "date": "2026-12-20"}},
        {"action": "search_hotel",
         "params": {"city": "济南", "check_in": "2026-12-20", "keyword": "泉城广场"}},
    ]})
    assert not ok, ok


def t_router_travel_words():
    router = IntentRouter()
    for text in ["帮我查一下济南到北京的高铁", "订一张去上海的火车票",
                 "找济南泉城广场附近的酒店", "订个民宿住一晚"]:
        kind, _ = router.classify(text)
        assert kind == "desktop_task", f"「{text}」应分到桌面任务，实际 {kind}"


def t_search_train():
    opened = []
    with mock.patch("webbrowser.open", side_effect=lambda u: opened.append(u)):
        res = actions.exec_search_train(
            {"from_city": "济南", "to_city": "北京", "date": "2026-12-20"})
    assert res["ok"], res
    assert opened and "12306" in opened[0], opened
    assert "济南 → 北京" in res["detail"]
    # 边界提示必须出现：不登录、不代下单、不支付
    for word in ("不登录", "不支付"):
        assert word in res["detail"], res["detail"]
    # 剪贴板预填带回滚记录
    assert res["undo"] and res["undo"][0]["kind"] == "clipboard"

    # 缺城市 -> 失败
    bad = actions.exec_search_train({"from_city": "", "to_city": "北京"})
    assert bad["ok"] is False


def t_train_deep_link():
    import datetime as dt
    import workingpet.integrations.rail_codes as rail_codes
    assert rail_codes.normalize_date("明天", today=dt.date(2026, 12, 16)) == "2026-12-17"
    assert rail_codes.normalize_date("2026/12/20") == "2026-12-20"
    assert rail_codes.normalize_date("12月20日", today=dt.date(2026, 12, 16)) == "2026-12-20"
    # 仅月日且今年已过 -> 顺延一年
    assert rail_codes.normalize_date("1月5日", today=dt.date(2026, 12, 20)) == "2027-01-05"
    # 无法可靠解析的相对表述不猜
    assert rail_codes.normalize_date("下周三左右") is None

    # 带“市”后缀 + 深链关键参数
    built = rail_codes.build_train_url("济南市", "北京市", "2026-12-20")
    assert built and built["date"] == "2026-12-20"
    url = built["url"]
    for token in ("leftTicket/init", "linktypeid=dc", "fs=", "ts=",
                  "JNK", "BJP", "date=2026-12-20", "flag=N,N,Y"):
        assert token in url, (token, url)

    # exec 走深链并保留剪贴板回滚
    opened = []
    with mock.patch("webbrowser.open", side_effect=lambda u: opened.append(u)):
        res = actions.exec_search_train(
            {"from_city": "济南", "to_city": "北京", "date": "2026-12-20"})
    assert res["ok"], res
    assert "leftTicket/init" in opened[0], opened
    assert res["url"] == opened[0]
    assert res["undo"] and res["undo"][0]["kind"] == "clipboard"

    # 日期无法识别：仍打开深链但不带 date，并明确提示手选
    opened.clear()
    with mock.patch("webbrowser.open", side_effect=lambda u: opened.append(u)):
        res_unknown_date = actions.exec_search_train(
            {"from_city": "济南", "to_city": "北京", "date": "下周三"})
    assert res_unknown_date["ok"], res_unknown_date
    assert "date=" not in opened[0], opened[0]
    assert "未能自动识别" in res_unknown_date["detail"]

    # 车站无法解析：回退官网首页 + 剪贴板（mock 构造失败，避免依赖生僻站名）
    opened.clear()
    with mock.patch("workingpet.integrations.rail_codes.build_train_url", return_value=None):
        with mock.patch("webbrowser.open", side_effect=lambda u: opened.append(u)):
            res_fallback = actions.exec_search_train(
                {"from_city": "某未知城", "to_city": "北京"})
    assert res_fallback["ok"], res_fallback
    assert "www.12306.cn/index" in opened[0], opened
    assert "剪贴板" in res_fallback["detail"]
    for word in ("不登录", "不支付"):
        assert word in res_fallback["detail"]


def t_search_hotel():
    opened = []
    with mock.patch("webbrowser.open", side_effect=lambda u: opened.append(u)):
        res = actions.exec_search_hotel(
            {"city": "济南", "check_in": "2026-12-20",
             "check_out": "2026-12-22", "keyword": "泉城广场"})
    assert res["ok"], res
    assert opened and "ctrip" in opened[0], opened
    assert "济南" in res["detail"] and "泉城广场" in res["detail"]
    for word in ("不登录", "不支付"):
        assert word in res["detail"], res["detail"]
    assert res["undo"] and res["undo"][0]["kind"] == "clipboard"

    bad = actions.exec_search_hotel({"city": ""})
    assert bad["ok"] is False


def t_runner_passes_payload():
    """runner 应把动作返回的附加载荷（papers/analysis 类）透传到结果条目。"""
    def fake_exec(_params):
        return {"ok": True, "detail": "完成", "undo": [],
                "papers": [{"title": "T1"}], "analysis": "报告正文"}

    actions.ACTIONS["_test_payload"] = {
        "exec": fake_exec,
        "verify": lambda p, r: (True, "ok"),
    }
    try:
        rr = run_steps([{"action": "_test_payload", "params": {}}])
        assert rr[0]["status"] == "ok", rr
        assert rr[0]["papers"] == [{"title": "T1"}], rr[0]
        assert rr[0]["analysis"] == "报告正文", rr[0]
    finally:
        actions.ACTIONS.pop("_test_payload", None)


if __name__ == "__main__":
    t_schema_registered()
    print("[PASS] 出行动作 schema 注册与参数校验")
    t_router_travel_words()
    print("[PASS] 出行意图词路由到桌面任务")
    t_search_train()
    print("[PASS] search_train 打开 12306 + 剪贴板预填 + 边界提示")
    t_train_deep_link()
    print("[PASS] search_train 深链预填/日期归一化/未知车站回退")
    t_search_hotel()
    print("[PASS] search_hotel 打开酒店页 + 剪贴板预填 + 边界提示")
    t_runner_passes_payload()
    print("[PASS] runner 透传附加载荷")
    print("ALL PASS")
