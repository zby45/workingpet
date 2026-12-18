# -*- coding: utf-8 -*-
"""本轮（对照 AAGENT 第三批）离线测试：
1. 唤醒词开关与前缀剥除：关闭透传；开启后命中剥除停顿标点；仅唤起回问候；未命中透传；
2. 本地模型通道判定：无 base_url/Key 走 Mock；有本地 base_url 无 Key 也走在线兼容通道；
3. 网页后台：/api/data 返回规整结构，不含 API Key 明文，无 agent 时不崩。
"""
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.core.config as config
import workingpet.channels.wake as wake
import workingpet.interface.web_dashboard as web_dashboard
from workingpet.brain.agent import DesktopAgent
from workingpet.brain.llm_client import LLMClient
from workingpet.memory.store import MemoryStore


def _make_agent():
    tmp = Path(tempfile.mkdtemp())
    store = MemoryStore(tmp / "feat5.db")
    return DesktopAgent(llm=LLMClient(use_mock=True), memory=store)


def test_wake_strip():
    # 关闭唤醒词：任何文本透传
    orig_en, orig_w = config.WAKE_ENABLED, config.WAKE_WORD
    try:
        config.WAKE_ENABLED, config.WAKE_WORD = False, "小助"
        hit, cleaned = wake.detect_and_strip("小助，整理下载文件夹")
        assert hit is False and cleaned == "小助，整理下载文件夹"

        # 开启：前缀命中并剥除唤醒词与停顿标点
        config.WAKE_ENABLED, config.WAKE_WORD = True, "小助"
        hit, cleaned = wake.detect_and_strip("小助，整理下载文件夹")
        assert hit is True and cleaned == "整理下载文件夹"
        hit, cleaned = wake.detect_and_strip("小助 帮我关机")
        assert hit is True and cleaned == "帮我关机"
        # 未命中：透传原文
        hit, cleaned = wake.detect_and_strip("把桌面 PDF 整理一下")
        assert hit is False and cleaned == "把桌面 PDF 整理一下"
        # 唤醒词在句中不当作前缀，不剥除
        hit, cleaned = wake.detect_and_strip("提到小助的故事")
        assert hit is False and cleaned == "提到小助的故事"
        print("[OK] 唤醒词：关闭透传，前缀命中剥除，句中不误删")
    finally:
        config.WAKE_ENABLED, config.WAKE_WORD = orig_en, orig_w


def test_wake_only_greet():
    orig_en, orig_w = config.WAKE_ENABLED, config.WAKE_WORD
    try:
        config.WAKE_ENABLED, config.WAKE_WORD = True, "小助"
        agent = _make_agent()
        resp = agent.receive("小助")
        assert resp["type"] == "chat"
        assert "我在呢" in resp["reply"]
        # 命中后带指令正常进入处理
        resp2 = agent.receive("小助，你记住了什么")
        assert resp2["type"] == "memory_list"
        print("[OK] 仅唤起回问候，带指令正常处理")
    finally:
        config.WAKE_ENABLED, config.WAKE_WORD = orig_en, orig_w


def test_channel_decision():
    orig_base, orig_key = config.LLM_BASE_URL, config.LLM_API_KEY
    try:
        config.LLM_BASE_URL, config.LLM_API_KEY = "", ""
        c = LLMClient(use_mock=None)
        assert c.use_mock is True, "无接入信息应走 Mock"

        config.LLM_BASE_URL, config.LLM_API_KEY = "http://127.0.0.1:11434/v1", ""
        c = LLMClient(use_mock=None)
        assert c.use_mock is False, "配了本地兼容 base_url（Ollama）即使无 Key 也应走在线通道"

        config.LLM_BASE_URL, config.LLM_API_KEY = "", "sk-xxx"
        c = LLMClient(use_mock=None)
        assert c.use_mock is False, "有 Key 应走在线通道"
        print("[OK] 通道判定：无配置 Mock，本地 base_url / Key 走在线")
    finally:
        config.LLM_BASE_URL, config.LLM_API_KEY = orig_base, orig_key


def test_dashboard_api():
    url = web_dashboard.start_dashboard(None, open_browser=False)
    with urllib.request.urlopen(url + "api/data", timeout=3) as r:
        data = json.loads(r.read().decode("utf-8"))
    for key in ("facts", "recalled", "emotions", "tasks", "config"):
        assert key in data, f"后台应返回 {key}"
    cfg = data["config"]
    assert "api_key" not in cfg and "has_key" in cfg, "后台不得回传 Key 明文"
    assert cfg["wake_word"] == config.WAKE_WORD
    assert isinstance(data["emotions"], list) and isinstance(data["tasks"], list)
    print("[OK] 后台 /api/data：结构规整，不泄露 Key，空数据不崩")


def main():
    test_wake_strip()
    test_wake_only_greet()
    test_channel_decision()
    test_dashboard_api()
    print("ALL PASS")


if __name__ == "__main__":
    main()
