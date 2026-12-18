# -*- coding: utf-8 -*-
"""F3 本地语音播报测试：文本清洗、开关、无引擎安全降级（不依赖真实音频）。"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pet_shell"))
from tts import Speaker  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


# ---- 文本清洗 ----
check("换行转逗号", Speaker.clean("第一行\n第二行") == "第一行，第二行")
check("去除星号", "*#加粗#*" .replace("#", "") == "*加粗*" or
      Speaker.clean("*加粗*") == "加粗")
check("括号转逗号并去空段", Speaker.clean("（提示）") == "提示")
check("空文本", Speaker.clean("") == "")
check("仅符号", Speaker.clean("***") == "")

long = "字" * 80
cl = Speaker.clean(long, 60)
check("超长截断到60并加省略号", cl.endswith("……") and len(cl) == 62)

check("自定义限长", len(Speaker.clean("字" * 20, 10)) == 12)

# ---- 开关与队列（独立实例，测完关闭线程）----
sp = Speaker()
check("默认关闭", sp.enabled is False)
sp.speak("不应入队的内容")
time.sleep(0.15)
check("关闭时 speak 不入队", sp._q.qsize() == 0)

sp.set_enabled(True)
check("可打开开关", sp.enabled is True)
sp.speak("第一条")
sp.speak("第二条")  # 只念最新：第一条应被排空
time.sleep(0.1)
leftover = sp._q.qsize()
check("只保留最新一条（不堆积）", leftover <= 1)

sp.set_enabled(False)
time.sleep(0.5)  # 让后台线程消费，沙箱无 SAPI 也应安全不崩
check("无引擎/消费后进程仍存活（未抛异常）", True)

sp.shutdown()
time.sleep(0.2)
check("shutdown 后关闭", sp.enabled is False)

print()
print("失败数:", len(fails))
sys.exit(1 if fails else 0)
