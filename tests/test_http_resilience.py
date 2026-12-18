# -*- coding: utf-8 -*-
"""llm_http 韧性策略离线测试：可重试错误退避重试、超时不重试且提示可操作。

运行：
    D:\\Anaconda\\python.exe test_http_resilience.py
不发起任何真实网络请求（urlopen 全部被 mock）。
"""
import io
import os
import socket
import sys
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import workingpet.brain.llm_http as llm_http

URL = "https://example.com/v1/chat/completions"


class _FakeResp:
    def __init__(self, payload=b'{"choices":[{"message":{"content":"ok"}}]}'):
        self._payload = payload
        self.status = 200

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        URL, code, "err", {}, io.BytesIO(b'{"error":"x"}'))


def _call(max_retries=1, timeout=60):
    return llm_http.chat_completions(
        base_url="https://example.com/v1", api_key="sk-test",
        model="m", messages=[{"role": "user", "content": "hi"}],
        timeout=timeout, max_retries=max_retries)


def test_retry_on_503_then_success():
    calls = []

    def fake_urlopen(req, timeout=20):
        calls.append(req)
        if len(calls) == 1:
            raise _http_error(503)
        return _FakeResp()

    with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", fake_urlopen), \
            mock.patch("workingpet.brain.llm_http.time.sleep", lambda *_: None):
        out = _call(max_retries=2)
    assert out == "ok", out
    assert len(calls) == 2, f"503 后应重试一次，实际请求 {len(calls)} 次"
    print("[PASS] 503 临时故障自动重试并成功")


def test_retry_on_connection_reset_then_success():
    calls = []

    def fake_urlopen(req, timeout=20):
        calls.append(req)
        if len(calls) == 1:
            raise urllib.error.URLError(ConnectionResetError("reset by peer"))
        return _FakeResp()

    with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", fake_urlopen), \
            mock.patch("workingpet.brain.llm_http.time.sleep", lambda *_: None):
        out = _call(max_retries=1)
    assert out == "ok", out
    assert len(calls) == 2
    print("[PASS] 连接重置类抖动自动重试并成功")


def test_rate_limit_exhausted():
    calls = []

    def fake_urlopen(req, timeout=20):
        calls.append(req)
        raise _http_error(429)

    with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", fake_urlopen), \
            mock.patch("workingpet.brain.llm_http.time.sleep", lambda *_: None):
        try:
            _call(max_retries=1)
        except llm_http.LLMHttpError as e:
            assert "429" in str(e), str(e)
        else:
            raise AssertionError("429 重试耗尽后应抛出 LLMHttpError")
    assert len(calls) == 2, f"max_retries=1 应共请求 2 次，实际 {len(calls)}"
    print("[PASS] 429 限流重试耗尽后给出中文错误")


def test_timeout_not_retried_with_actionable_message():
    calls = []

    def fake_urlopen(req, timeout=20):
        calls.append(req)
        raise urllib.error.URLError(socket.timeout("timed out"))

    with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", fake_urlopen), \
            mock.patch("workingpet.brain.llm_http.time.sleep", lambda *_: None):
        try:
            _call(max_retries=3, timeout=60)
        except llm_http.LLMHttpError as e:
            msg = str(e)
            assert "响应超时" in msg, msg
            assert "60" in msg, f"错误应回显超时秒数，实际：{msg}"
            assert "plan_timeout" in msg, f"应提示可调大 plan_timeout：{msg}"
        else:
            raise AssertionError("超时应抛出 LLMHttpError")
    # 关键：读取超时不重试，避免最坏等待 = timeout * (retries+1) 翻倍
    assert len(calls) == 1, f"超时不应重试，实际请求 {len(calls)} 次"
    print("[PASS] 响应超时不重试且提示调大超时配置")


def test_auth_error_not_retried():
    calls = []

    def fake_urlopen(req, timeout=20):
        calls.append(req)
        raise _http_error(401)

    with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", fake_urlopen), \
            mock.patch("workingpet.brain.llm_http.time.sleep", lambda *_: None):
        try:
            _call(max_retries=3)
        except llm_http.LLMHttpError as e:
            assert "401" in str(e), str(e)
        else:
            raise AssertionError("401 应立即抛出")
    assert len(calls) == 1, "鉴权错误不应重试"
    print("[PASS] 401 鉴权错误立即失败不重试")


if __name__ == "__main__":
    test_retry_on_503_then_success()
    test_retry_on_connection_reset_then_success()
    test_rate_limit_exhausted()
    test_timeout_not_retried_with_actionable_message()
    test_auth_error_not_retried()
    print("\nALL PASS: llm_http 重试/超时策略符合预期")
