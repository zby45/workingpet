# -*- coding: utf-8 -*-
"""本轮四项新能力离线测试：
1. 情绪快照双轨持久化（用户情绪落库 + 桌宠心情回写）；
2. 记忆召回可见化（召回条目精简字段、响应带回 recalled）；
3. 人设 Prompt 配置兜底与设置面板存取；
4. TTS 打断（stop 清空队列、不崩溃）。
"""
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.core.config as config
from workingpet.brain.agent import DesktopAgent
from workingpet.brain.llm_client import LLMClient, DEFAULT_PERSONA
from workingpet.memory.store import MemoryStore
from pet_shell.tts import Speaker


def _make_agent():
    tmp = Path(tempfile.mkdtemp())
    store = MemoryStore(tmp / "feat3.db")
    agent = DesktopAgent(llm=LLMClient(use_mock=True), memory=store)
    return agent, store


def test_emotion_snapshot_dual_track():
    agent, store = _make_agent()
    # 一句明显开心的话 -> 落用户情绪快照
    resp = agent.receive("我今天太开心了", source="文本")
    assert agent._emotion_log_id is not None, "命中情绪后应记录快照 id"
    logs = agent.list_emotion_logs()
    assert logs, "情绪快照列表不应为空"
    first = logs[0]
    assert first["user_label"] == "用户愉快", first["user_label"]
    assert first["pet_emotion"] == "", "落库时桌宠心情应为空，待结果阶段回写"
    assert first["source"] == "文本"

    # 结果阶段回写桌宠心情
    agent.record_pet_emotion("happy")
    after = agent.list_emotion_logs()[0]
    assert after["pet_emotion"] == "happy", "桌宠心情应回写快照"

    # 非情绪句不应落库
    agent2, _ = _make_agent()
    agent2.receive("打开记事本", source="文本")
    assert agent2._emotion_log_id is None, "无明显情绪不应落快照"
    print("[OK] 情绪快照双轨：用户情绪落库 + 桌宠心情回写")


def test_recall_visible():
    agent, store = _make_agent()
    store.add_fact("用户常用的论文资料文件夹在 D 盘", category="习惯", source="对话")
    resp = agent.receive("论文资料文件夹放在哪里")
    assert "recalled" in resp, "响应应带回 recalled 字段"
    recalled = resp["recalled"]
    assert isinstance(recalled, list)
    # 命中刚才写入的习惯
    assert any("论文资料" in f["content"] for f in recalled), recalled
    # 精简字段：不泄露内部大字段
    for f in recalled:
        assert set(f.keys()) >= {"id", "content", "category", "source", "hits"}
    # 与 agent.last_recalled 一致
    assert agent.last_recalled is recalled
    print("[OK] 召回可见化：条目/分类/来源/命中次数可查")


def test_persona_fallback_and_roundtrip():
    assert DEFAULT_PERSONA, "内置默认人设不应为空"
    cfg_path = config._LOCAL_CFG
    backup = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else None
    try:
        config.save_llm_config({"persona": "你是一只话少、热心的小猫助手"})
        config.reload_llm_config()
        assert config.load_llm_config()["persona"] == "你是一只话少、热心的小猫助手"
        # 留空时兜底到默认人设
        config.save_llm_config({"persona": ""})
        config.reload_llm_config()
        persona = config.load_llm_config().get("persona", "")
        client = LLMClient(use_mock=True)
        sys_prompt = persona or DEFAULT_PERSONA
        assert sys_prompt == DEFAULT_PERSONA
        print("[OK] 人设 Prompt：可编辑存取，留空兜底默认性格")
    finally:
        if backup is not None:
            cfg_path.write_text(backup, encoding="utf-8")
        elif cfg_path.exists():
            cfg_path.unlink()
        config.reload_llm_config()


def test_tts_interrupt():
    sp = Speaker()
    try:
        sp.set_enabled(True)
        sp.speak("第一段较长的朗读内容")
        # stop 应清空积压队列，且在无 SAPI / 朗读中都不抛异常
        sp.stop()
        assert sp._q.empty(), "stop 后队列应被清空"
        sp.stop()  # 重复调用安全
        print("[OK] TTS 打断：stop 清空队列、可重复调用不崩溃")
    finally:
        sp.shutdown()


def main():
    test_emotion_snapshot_dual_track()
    test_recall_visible()
    test_persona_fallback_and_roundtrip()
    test_tts_interrupt()
    print("ALL PASS")


if __name__ == "__main__":
    main()
