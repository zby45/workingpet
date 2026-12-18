# -*- coding: utf-8 -*-
"""测试真实 LLM 连通性：不执行任何桌面操作，只验证指令解析。"""
import sys
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workingpet.core.config as config
from workingpet.brain.llm_client import LLMClient
from workingpet.brain.schema import validate_plan, steps_to_text

print(f"BASE_URL: {config.LLM_BASE_URL}")
print(f"MODEL:    {config.LLM_MODEL}")
print(f"API_KEY:  {config.LLM_API_KEY[:8]}...{config.LLM_API_KEY[-4:]}")
print()

client = LLMClient()
print(f"运行模式: {'Mock（未检测到 Key）' if client.use_mock else '真实 LLM'}")
print("=" * 60)

tests = [
    "把桌面所有PDF整理到论文资料文件夹并重命名",
    "填写 学生信息.xlsx A2=李四 B2=软件工程 C2=2026020202",
    "根据 学生信息.xlsx 生成一份学生个人简介 Word 文档",
]

for i, instruction in enumerate(tests, 1):
    print(f"\n【测试 {i}】指令：{instruction}")
    plan = client.parse(instruction)

    if plan.get("_fallback_reason"):
        print(f"  [警告] LLM 调用失败，已回退 Mock：{plan['_fallback_reason']}")

    if plan.get("missing_info"):
        print(f"  缺少信息：{plan['missing_info']}")
        continue

    errors = validate_plan(plan)
    if errors:
        print(f"  [校验失败] {errors}")
        print(f"  原始返回：{plan}")
    else:
        print(f"  [校验通过]")
        for line in steps_to_text(plan["steps"]).splitlines():
            print(f"    {line}")
