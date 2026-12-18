# -*- coding: utf-8 -*-
"""本轮（本地内功增强）离线测试：
1. 记忆纠错更新：store.update_fact 改内容/分类/重要度并重算归一化，空内容拒绝；
2. agent.update_fact 转发；
3. TTS 语速钳制与非法值回退；
4. 视觉/ASR 配置缺省回退到主配置或本地默认。
"""
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.core.config as config
from workingpet.brain.agent import DesktopAgent
from workingpet.brain.llm_client import LLMClient
from workingpet.memory.store import MemoryStore, _norm
from pet_shell.tts import Speaker
import workingpet.channels.vision as vision
def _make_agent():
    tmp = Path(tempfile.mkdtemp())
    store = MemoryStore(tmp / "feat4.db")
    agent = DesktopAgent(llm=LLMClient(use_mock=True), memory=store)
    return agent, store


def test_update_fact_store():
    _, store = _make_agent()
    fid = store.add_fact("论文资料文件夹在 D 盘", category="习惯", importance=1)
    ok = store.update_fact(fid, "论文资料文件夹放在 E 盘", "偏好", 2)
    assert ok, "更新应成功"
    f = store.list_facts()[0]
    assert f["content"] == "论文资料文件夹放在 E 盘"
    assert f["category"] == "偏好"
    assert f["importance"] == 2
    # 归一化已按新内容重算，可被新内容命中
    assert store.find_fact_by_norm(_norm("论文资料文件夹放在 E 盘")) is not None
    # 空内容拒绝更新
    assert store.update_fact(fid, "   ", "偏好", 2) is False
    f2 = store.list_facts()[0]
    assert f2["content"] == "论文资料文件夹放在 E 盘", "空内容不应覆盖原记忆"
    print("[OK] 记忆纠错：内容/分类/重要度可改，空内容拒绝，norm 重算")


def test_update_fact_agent():
    agent, store = _make_agent()
    fid = store.add_fact("常用下载目录", category="习惯", importance=1)
    assert agent.update_fact(fid, "常用下载目录已改到 E 盘", "事实", 2)
    f = next(x for x in store.list_facts() if x["id"] == fid)
    assert f["content"] == "常用下载目录已改到 E 盘" and f["importance"] == 2
    print("[OK] agent 层纠错转发正常")


def test_tts_rate_clamp():
    sp = Speaker()
    try:
        sp.set_rate(99)
        assert sp._rate == 10, "越界正数应钳到 10"
        sp.set_rate(-99)
        assert sp._rate == -10, "越界负数应钳到 -10"
        sp.set_rate("abc")
        assert sp._rate == 0, "非法值应回退 0"
        sp.set_rate(3)
        assert sp._rate == 3
        print("[OK] TTS 语速：-10~10 钳制，非法值回退 0")
    finally:
        sp.shutdown()


def test_vision_asr_fallback():
    cfg = config.load_llm_config()
    base, key, model = vision._vision_settings()
    # 未配置视觉专属项时，URL/Key 回退主配置，模型回退默认视觉模型
    expect_model = cfg.get("vision_model") or vision.DEFAULT_VISION_MODEL
    assert model == expect_model
    expect_base = cfg.get("vision_base_url") or config.LLM_BASE_URL
    assert base == expect_base
    expect_key = cfg.get("vision_api_key") or config.LLM_API_KEY
    assert key == expect_key
    # ASR 语言缺省 zh-CN
    asr = cfg.get("asr_language", "zh-CN") or "zh-CN"
    assert asr in ("zh-CN", "en-US")
    print("[OK] 视觉/ASR 配置：未填覆盖项时回退主配置与本地默认")


def main():
    test_update_fact_store()
    test_update_fact_agent()
    test_tts_rate_clamp()
    test_vision_asr_fallback()
    print("ALL PASS")


if __name__ == "__main__":
    main()
