# -*- coding: utf-8 -*-
"""llm_http 零依赖客户端离线测试（不打真实网络，urlopen 全部 mock）。"""
import io
import json
import sys
import urllib.error
from pathlib import Path
from unittest import mock

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workingpet.core.config as config
from workingpet.brain.llm_http import chat_completions, LLMHttpError

BASE = "https://api.deepseek.com"
KEY = "sk-test-key"
MODEL = "deepseek-chat"
MSG = [{"role": "user", "content": "ping"}]


def _fake_open(body: dict, status: int = 200):
    """构造一个伪造的 urlopen 返回上下文。"""
    resp = mock.MagicMock()
    resp.read.return_value = json.dumps(body, ensure_ascii=False).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


# ---- 1. 未配置 Key / 地址 / 模型 -> 可识别异常 ----
try:
    chat_completions(base_url=BASE, api_key="", model=MODEL, messages=MSG)
    raise AssertionError("缺 Key 应抛 LLMHttpError")
except LLMHttpError as e:
    assert "API Key" in str(e), str(e)

try:
    chat_completions(base_url="", api_key=KEY, model=MODEL, messages=MSG)
    raise AssertionError("缺地址应抛 LLMHttpError")
except LLMHttpError as e:
    assert "接口地址" in str(e), str(e)

try:
    chat_completions(base_url=BASE, api_key=KEY, model="", messages=MSG)
    raise AssertionError("缺模型应抛 LLMHttpError")
except LLMHttpError as e:
    assert "模型名称" in str(e), str(e)

# ---- 2. 正常路径：请求体/头正确，返回 content ----
ok_body = {"choices": [{"message": {"content": "你好，正常"}}]}
with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen",
                return_value=_fake_open(ok_body)) as m_open:
    content = chat_completions(base_url=BASE, api_key=KEY, model=MODEL,
                               messages=MSG, temperature=0.2, json_object=True)
assert content == "你好，正常", content
req = m_open.call_args.args[0]
assert req.method == "POST"
assert req.full_url == BASE + "/chat/completions"
assert req.headers.get("Authorization") == "Bearer " + KEY
sent = json.loads(req.data.decode("utf-8"))
assert sent["model"] == MODEL and sent["messages"] == MSG
assert sent["response_format"] == {"type": "json_object"}

# ---- 3. HTTP 401 / 429 -> 对应中文异常 ----
def _http_error(code: int, body: str = ""):
    return urllib.error.HTTPError(BASE + "/chat/completions", code, "",
                                  {}, io.BytesIO(body.encode("utf-8")))

with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", side_effect=_http_error(401)):
    try:
        chat_completions(base_url=BASE, api_key=KEY, model=MODEL, messages=MSG)
        raise AssertionError("401 应抛 LLMHttpError")
    except LLMHttpError as e:
        assert "401" in str(e) and "无效" in str(e), str(e)

with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", side_effect=_http_error(429)):
    try:
        chat_completions(base_url=BASE, api_key=KEY, model=MODEL, messages=MSG)
        raise AssertionError("429 应抛 LLMHttpError")
    except LLMHttpError as e:
        assert "429" in str(e) and "限流" in str(e), str(e)

# ---- 4. 返回非法 JSON / 缺 choices -> 解析异常 ----
bad = mock.MagicMock()
bad.read.return_value = "not-json".encode("utf-8")
bad.__enter__.return_value = bad
with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", return_value=bad):
    try:
        chat_completions(base_url=BASE, api_key=KEY, model=MODEL, messages=MSG)
        raise AssertionError("非法 JSON 应抛 LLMHttpError")
    except LLMHttpError as e:
        assert "无法解析" in str(e), str(e)

# ---- 5. llm_client 离线兜底：use_mock=True 不触网 ----
from workingpet.brain.llm_client import LLMClient
offline = LLMClient(use_mock=True)
reply = offline.chat("你好")
assert "离线" in reply, reply

print("test_llm_http 全部断言通过")
