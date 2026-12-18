# -*- coding: utf-8 -*-
"""OpenAI 兼容 chat.completions 的零依赖客户端（标准库 urllib）。

供 llm_client / vision / 设置页测连复用，避免引入 openai SDK 及其重依赖，
便于 PyInstaller 打包。所有失败抛出 LLMHttpError（中文可读），由调用方决定降级。
"""
import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional

USER_AGENT = "WorkingPet/1.1"
DEFAULT_TIMEOUT = 20
# 仅对“服务端临时故障/限流”和“连接级网络抖动”重试；读取超时不重试，
# 否则一次慢生成会让最坏等待时间翻倍。
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _is_timeout_reason(reason: object) -> bool:
    """识别被 URLError 包裹的 socket 超时（各 Python 版本类型略有差异）。"""
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return True
    return "timed out" in str(reason).lower()


def _is_local_base(url: str) -> bool:
    """判断是否为本机 OpenAI 兼容地址（Ollama 等），本地服务无需 API Key。"""
    u = (url or "").lower()
    return ("127.0.0.1" in u or "localhost" in u or "0.0.0.0" in u)


class LLMHttpError(Exception):
    """在线模型调用失败的可识别异常，message 为可直接展示给用户的中文说明。"""


def chat_completions(*, base_url: str, api_key: str, model: str,
                     messages: List[Dict], temperature: float = 0.1,
                     json_object: bool = False, max_tokens: Optional[int] = None,
                     timeout: float = DEFAULT_TIMEOUT,
                     max_retries: int = 0) -> str:
    """调用 {base_url}/chat/completions，返回 message.content 文本。

    :param messages: OpenAI 兼容消息列表；文本 content 或多模态 content 数组均可原样透传
    :param json_object: 是否请求 response_format=json_object
    :raises LLMHttpError: 未配置、网络、限流、鉴权或返回解析失败
    """
    if not base_url:
        raise LLMHttpError("未配置模型接口地址")
    if not model:
        raise LLMHttpError("未配置模型名称")
    # 本机兼容地址（Ollama 等）允许空 Key；其余服务商仍强制校验 Key。
    if not api_key and not _is_local_base(base_url):
        raise LLMHttpError("未配置 API Key")

    url = base_url.rstrip("/") + "/chat/completions"
    payload: Dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if json_object:
        payload["response_format"] = {"type": "json_object"}
    if max_tokens:
        payload["max_tokens"] = max_tokens

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    attempts = max(0, int(max_retries)) + 1
    raw = ""
    for attempt in range(attempts):
        # Request 对象每次新建，避免复用时已发送状态带来的兼容问题。
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001
                pass
            # 401/400 等鉴权或参数错误重试无意义；可重试状态在仍有次数时退避重试。
            if e.code not in RETRYABLE_STATUS or attempt >= attempts - 1:
                if e.code == 401:
                    raise LLMHttpError("API Key 无效或已过期（HTTP 401）")
                if e.code == 429:
                    raise LLMHttpError("模型接口限流，请稍后再试（HTTP 429）")
                raise LLMHttpError(f"模型接口返回错误（HTTP {e.code}）{detail}")
            retry_after = 0.0
            try:
                retry_after = float(e.headers.get("Retry-After", 0) or 0)
            except (TypeError, ValueError):
                retry_after = 0.0
            time.sleep(min(3.0, max(retry_after, 0.8 * (attempt + 1))))
            continue
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            if _is_timeout_reason(reason):
                # 读取/生成超时：再重试只会多等一个完整超时，直接给出可操作提示。
                raise LLMHttpError(
                    f"模型在 {timeout:.0f} 秒内未返回完整结果（响应超时）。"
                    "可稍后重试；复杂规划可在 llm_config.json 调大 plan_timeout，"
                    "或检查网络/代理后再试。")
            if attempt >= attempts - 1:
                raise LLMHttpError(
                    f"无法连接模型接口（请检查网络或代理）：{reason}")
            time.sleep(min(3.0, 0.8 * (attempt + 1)))
            continue
        except TimeoutError:
            raise LLMHttpError(
                f"模型在 {timeout:.0f} 秒内未返回完整结果（响应超时），请稍后再试。")
        except ssl.SSLError as e:
            # 多为运行环境 OpenSSL/证书库损坏，或代理/安全软件拦截 HTTPS；
            # 属于稳定的本地握手问题，重试通常无效，直接给出可自查的中文说明。
            raise LLMHttpError(
                "无法建立安全连接（TLS/证书握手失败）。若仅当前 Python 环境出现，"
                "多为该环境 OpenSSL/证书库异常，或代理、安全软件拦截了 HTTPS；"
                f"底层信息：{e}")
        except LLMHttpError:
            raise
        except Exception as e:  # 兜底，避免原始异常穿透到执行层
            raise LLMHttpError(f"模型调用失败：{e}")

    try:
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise LLMHttpError(f"模型返回无法解析：{e}")
    return content or ""
