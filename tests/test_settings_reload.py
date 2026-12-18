# -*- coding: utf-8 -*-
"""测试设置保存 + config 热重载 + agent.reload_llm（不打开窗口）。"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import workingpet.core.config as config
import shutil

cfg_path = config._LOCAL_CFG
backup = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else None

try:
    real_key = config.LLM_API_KEY
    print(f"原始 key 已配置: {bool(real_key)}")

    # 1. 模拟设置面板保存（空 key -> 离线）
    config.save_llm_config({
        "base_url": "https://api.deepseek.com",
        "api_key": "",
        "model": "deepseek-chat",
        "hotkey_enabled": True,
        "hotkey_mods": "Ctrl + Alt",
        "hotkey_key": "P",
    })
    config.reload_llm_config()
    assert config.LLM_API_KEY == "", "空 key 未生效"
    print("[OK] 保存空 key 后热重载 -> 应走 Mock")

    from workingpet.brain.agent import DesktopAgent
    from workingpet.core.events import CallbackListener
    agent = DesktopAgent(listener=CallbackListener())
    client = agent.reload_llm()
    assert client.use_mock is True, "应为 Mock 模式"
    assert agent.planner.llm is client, "planner 未同步新 client"
    assert agent.consolidator.llm is client, "consolidator 未同步新 client"
    print("[OK] agent.reload_llm 后 planner/consolidator 已同步, use_mock=True")

    # 2. 恢复真实 key
    if backup is not None:
        cfg_path.write_text(backup, encoding="utf-8")
    config.reload_llm_config()
    client2 = agent.reload_llm()
    print(f"[OK] 恢复配置后 use_mock={client2.use_mock}（应为 False）")

    # 3. Mock 模式下新动作仍可解析（离线演示不被破坏）
    plan = client.parse('打开记事本')
    assert plan["steps"] and plan["steps"][0]["action"] == "launch_app"
    print("[OK] Mock 离线解析 launch_app 正常")

    print("ALL PASS")
finally:
    if backup is not None:
        cfg_path.write_text(backup, encoding="utf-8")
    elif cfg_path.exists():
        cfg_path.unlink()
