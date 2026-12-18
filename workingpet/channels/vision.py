# -*- coding: utf-8 -*-
"""屏幕识别（云端多模态视觉）：截图 -> 视觉大模型 -> 描述 / 定位，再由 pyautogui 操作。

视觉模型默认复用主配置的 base_url 与 api_key，仅模型名改为 deepseek-flash；
也可在 llm_config.json 用 vision_base_url / vision_api_key / vision_model 覆盖。
"""
import base64
import io
import json
import re

import workingpet.core.config as config
from workingpet.brain.llm_http import chat_completions

DEFAULT_VISION_MODEL = "deepseek-flash"


def _vision_settings():
    cfg = config.load_llm_config()
    base = cfg.get("vision_base_url") or config.LLM_BASE_URL
    key = cfg.get("vision_api_key") or config.LLM_API_KEY
    model = cfg.get("vision_model") or DEFAULT_VISION_MODEL
    return base, key, model


def capture_screen(region=None):
    import pyautogui
    return pyautogui.screenshot(region=region)


def _encode_data_url(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/png;base64," + b64


def describe_screen(prompt="请简要描述当前屏幕上有什么，重点说明窗口、按钮和文字。"):
    base, key, model = _vision_settings()
    if not key:
        return "未配置 API Key，无法进行屏幕识别。"
    img = capture_screen()
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": _encode_data_url(img)}},
    ]}]
    content = chat_completions(
        base_url=base, api_key=key, model=model,
        messages=messages, temperature=0.3)
    return (content or "").strip()


def locate(description):
    """返回元素中心像素坐标 (x, y) 与说明；找不到时坐标为 None。"""
    base, key, model = _vision_settings()
    if not key:
        return None, "未配置 API Key。"
    img = capture_screen()
    w, h = img.size
    prompt = (
        "在这张屏幕截图中找到用户描述的元素（按钮 / 图标 / 输入框等），"
        "给出它中心点的位置。只输出 JSON，不要其他文字，格式："
        '{"found": true, "x": 0到1的小数, "y": 0到1的小数, "label": "元素名称"}；'
        '找不到就输出 {"found": false}。用户描述：' + description)
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": _encode_data_url(img)}},
    ]}]
    text = chat_completions(
        base_url=base, api_key=key, model=model,
        messages=messages, temperature=0.0, json_object=True)
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        data = json.loads(text)
    except Exception:
        return None, "视觉模型返回无法解析。"
    if not data.get("found"):
        return None, "屏幕上没找到：" + description
    x = int(float(data["x"]) * w)
    y = int(float(data["y"]) * h)
    return (x, y), data.get("label", description)
