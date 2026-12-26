"""OpenAI Chat Completions 兼容客户端（支持 SSE 流式输出）。

兼容 DeepSeek、OpenAI、通义千问、智谱、Kimi、硅基流动、Ollama 等所有
遵循 /chat/completions 协议的服务；只依赖 requests。
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

import requests

from .config import ApiConfig


class LLMError(Exception):
    """可以直接展示给用户的错误。"""

    def __init__(self, message: str, *, code: str = "error", status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


class RequestCancelled(Exception):
    pass


def normalize_chat_url(base_url: str) -> str:
    """把用户填写的 Base URL 规范化为 chat/completions 完整地址。

    - https://api.deepseek.com/v1        -> .../v1/chat/completions
    - https://api.deepseek.com           -> https://api.deepseek.com/v1/chat/completions
    - https://xxx/v1/chat/completions    -> 原样使用
    - https://dashscope.../compatible-mode/v1 -> .../v1/chat/completions
    """
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise LLMError("还没有填写 API 地址，请打开设置 → 模型 API 完成配置。", code="config")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise LLMError("API 地址格式不正确，请填写以 http:// 或 https:// 开头的地址。", code="config")
    if url.lower().endswith("/chat/completions"):
        return url
    if parsed.path in ("", "/"):
        return f"{parsed.scheme}://{parsed.netloc}/v1/chat/completions"
    return f"{url}/chat/completions"


def is_local_url(base_url: str) -> bool:
    """是否指向本机服务（Ollama 等通常无需 API Key）。"""
    try:
        host = (urlparse((base_url or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


_is_local_url = is_local_url


def _build_headers(api: ApiConfig, stream: bool) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
        "User-Agent": "SelectGo/1.0",
    }
    key = (api.api_key or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _prepare(api: ApiConfig) -> str:
    url = normalize_chat_url(api.base_url)
    if not (api.model or "").strip():
        raise LLMError("还没有填写模型名称，请打开设置 → 模型 API 完成配置。", code="config")
    if not (api.api_key or "").strip() and not _is_local_url(url):
        raise LLMError("尚未配置 API Key。请打开设置 → 模型 API 填写密钥。", code="config")
    return url


def _server_detail(resp: requests.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return (resp.text or "").strip()[:240]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or "").strip()[:240]
        if isinstance(err, str):
            return err.strip()[:240]
        if isinstance(data.get("message"), str):
            return str(data["message"]).strip()[:240]
    return ""


def _raise_http_error(resp: requests.Response) -> None:
    status = resp.status_code
    detail = _server_detail(resp)
    if status in (401, 403):
        msg = "API Key 无效或没有访问权限，请在设置中检查密钥。"
    elif status == 404:
        msg = "接口地址或模型名称不存在（404），请检查 API 地址与模型名。"
    elif status == 429:
        msg = "请求过于频繁或账户额度不足（429），请稍后再试。"
    elif status == 400:
        msg = f"模型拒绝了请求（400）：{detail}" if detail else "模型拒绝了请求（400），请检查模型名与提示词。"
    elif status >= 500:
        msg = f"模型服务暂时不可用（HTTP {status}），请稍后再试。"
    else:
        msg = f"请求失败（HTTP {status}）"
        if detail:
            msg += f"：{detail}"
    raise LLMError(msg, code="http", status=status)


def _ensure_payload_ok(data: Any) -> None:
    if isinstance(data, dict) and data.get("error") and not data.get("choices"):
        err = data["error"]
        if isinstance(err, dict):
            detail = err.get("message") or err.get("code") or str(err)
        else:
            detail = str(err)
        raise LLMError(f"模型服务返回错误：{detail}", code="api")


def _extract_message_content(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return ""


def _extract_delta(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    _ensure_payload_ok(obj)
    choices = obj.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    choice = choices[0] if isinstance(choices[0], dict) else {}
    delta = choice.get("delta")
    if isinstance(delta, dict):
        piece = _extract_message_content(delta)
        if piece:
            return piece
    # 少数兼容服务在流式响应里直接给 message 或 text
    piece = _extract_message_content(choice.get("message"))
    if piece:
        return piece
    text = choice.get("text")
    return text if isinstance(text, str) else ""


def _parse_full(data: Any) -> tuple[str, str]:
    _ensure_payload_ok(data)
    if not isinstance(data, dict):
        raise LLMError("模型服务返回了无法解析的响应。", code="api")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMError("模型服务返回的响应缺少 choices。", code="api")
    choice = choices[0] if isinstance(choices[0], dict) else {}
    content = _extract_message_content(choice.get("message"))
    if not content and isinstance(choice.get("text"), str):
        content = choice["text"]
    finish = str(choice.get("finish_reason") or "")
    return content, finish


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RequestCancelled()


def _timeout_for(api: ApiConfig, timeout: float | None) -> tuple[float, float]:
    total = float(timeout if timeout is not None else api.timeout)
    total = max(3.0, min(300.0, total))
    return (min(10.0, total), total)


_SESSION_LOCK = threading.Lock()
_SESSION: requests.Session | None = None


def shared_session() -> requests.Session:
    """进程级共享 HTTP 会话：复用 TCP/TLS 长连接（keep-alive），避免每次请求重新握手。

    requests.post 每次调用都会新建一个 Session，进而新建连接并做 DNS + TCP + TLS 握手
    （跨境 HTTPS 服务通常要 100~400ms）。改用共享 Session 搭配连接池后，同一主机
    的后续请求直接复用已建立的长连接，只有首个请求需要握手。
    """
    global _SESSION
    if _SESSION is None:
        with _SESSION_LOCK:
            if _SESSION is None:
                session = requests.Session()
                adapter = requests.adapters.HTTPAdapter(
                    pool_connections=8,
                    pool_maxsize=32,
                    pool_block=False,
                    max_retries=0,
                )
                session.mount("http://", adapter)
                session.mount("https://", adapter)
                _SESSION = session
    return _SESSION


def reset_session() -> None:
    """关闭并丢弃共享连接池（测试或需要强制重建连接时使用）。"""
    global _SESSION
    with _SESSION_LOCK:
        session, _SESSION = _SESSION, None
    if session is not None:
        try:
            session.close()
        except Exception:
            pass


def _post(url: str, api: ApiConfig, payload: dict[str, Any], *, stream: bool, timeout: float | None) -> requests.Response:
    try:
        return shared_session().post(
            url,
            headers=_build_headers(api, stream),
            json=payload,
            stream=stream,
            timeout=_timeout_for(api, timeout),
        )
    except requests.exceptions.Timeout as exc:
        raise LLMError("请求超时了，请检查网络或稍后重试。", code="timeout") from exc
    except requests.exceptions.SSLError as exc:
        raise LLMError("SSL 证书校验失败，请检查网络代理或 API 地址。", code="network") from exc
    except requests.exceptions.ConnectionError as exc:
        raise LLMError("无法连接到模型服务，请检查网络和 API 地址。", code="network") from exc
    except requests.exceptions.RequestException as exc:
        raise LLMError(f"请求发送失败：{exc}", code="network") from exc


def chat_completion(
    api: ApiConfig,
    messages: Iterable[dict[str, str]],
    *,
    stream: bool = True,
    max_tokens: int | None = None,
    timeout: float | None = None,
    cancel_event: threading.Event | None = None,
    on_delta: Callable[[str], None] | None = None,
) -> str:
    """调用 chat/completions，返回完整文本；流式时通过 on_delta 逐段回调。"""
    url = _prepare(api)
    payload: dict[str, Any] = {
        "model": api.model.strip(),
        "messages": list(messages),
        "stream": bool(stream),
    }
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)
    _check_cancel(cancel_event)

    resp = _post(url, api, payload, stream=stream, timeout=timeout)
    with resp:
        if resp.status_code >= 400:
            _raise_http_error(resp)

        if not stream:
            try:
                data = resp.json()
            except ValueError as exc:
                raise LLMError("模型服务返回了非 JSON 响应，请检查 API 地址是否正确。", code="api") from exc
            content, _ = _parse_full(data)
            if content:
                if on_delta is not None:
                    on_delta(content)
                return content
            raise LLMError("模型返回了空内容，请重试或更换模型。", code="empty")

        content_type = (resp.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type and "event-stream" not in content_type:
            try:
                data = resp.json()
            except ValueError as exc:
                raise LLMError("模型服务返回了无法解析的响应。", code="api") from exc
            content, _ = _parse_full(data)
            if content:
                if on_delta is not None:
                    on_delta(content)
                return content
            raise LLMError("模型返回了空内容，请重试或更换模型。", code="empty")

        chunks: list[str] = []
        saw_sse = False
        raw_json_lines: list[str] = []
        try:
            for raw in resp.iter_lines(chunk_size=64, decode_unicode=False):
                _check_cancel(cancel_event)
                if raw is None:
                    continue
                line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, bytes) else str(raw).strip()
                if not line or line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    saw_sse = True
                    data_text = line[5:].strip()
                    if data_text == "[DONE]":
                        # 不立即 break：继续读到响应体自然结束，连接才能完整归还连接池复用
                        continue
                    if not data_text:
                        continue
                    try:
                        obj = json.loads(data_text)
                    except ValueError:
                        continue
                    piece = _extract_delta(obj)
                    if piece:
                        chunks.append(piece)
                        if on_delta is not None:
                            on_delta(piece)
                elif line.startswith(("event:", "id:", "retry:")):
                    continue
                elif line.startswith("{"):
                    raw_json_lines.append(line)
        except RequestCancelled:
            raise
        except LLMError:
            raise
        except requests.exceptions.Timeout as exc:
            raise LLMError("模型响应超时，请稍后重试。", code="timeout") from exc
        except requests.exceptions.RequestException as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise RequestCancelled() from exc
            raise LLMError(f"读取模型响应失败：{exc}", code="network") from exc

        if saw_sse:
            content = "".join(chunks)
        elif raw_json_lines:
            # 服务忽略了 stream=true，直接返回完整 JSON
            try:
                data = json.loads("\n".join(raw_json_lines))
            except ValueError as exc:
                raise LLMError("模型服务返回了无法解析的响应。", code="api") from exc
            content, _ = _parse_full(data)
            if content:
                chunks = [content]
                if on_delta is not None:
                    on_delta(content)
        else:
            content = ""

        _check_cancel(cancel_event)
        if not content.strip():
            raise LLMError("模型返回了空内容，请重试或更换模型。", code="empty")
        return content


def test_connection(api: ApiConfig, timeout: float | None = None) -> tuple[bool, str]:
    """发送一个最小请求验证地址、密钥、模型是否可用。"""
    try:
        url = _prepare(api)
    except LLMError as exc:
        return False, exc.message

    payload: dict[str, Any] = {
        "model": api.model.strip(),
        "messages": [{"role": "user", "content": "ping"}],
        "stream": False,
        "max_tokens": 16,
    }
    started = time.perf_counter()
    try:
        resp = _post(url, api, payload, stream=False, timeout=timeout if timeout is not None else min(20, max(8, api.timeout)))
    except LLMError as exc:
        return False, exc.message
    with resp:
        if resp.status_code >= 400:
            try:
                _raise_http_error(resp)
            except LLMError as exc:
                return False, exc.message
        try:
            data = resp.json()
        except ValueError:
            return False, "服务返回了非 JSON 响应，请检查 API 地址是否填写正确。"
        try:
            _parse_full(data)
        except LLMError as exc:
            return False, exc.message
    elapsed = int((time.perf_counter() - started) * 1000)
    return True, f"连接成功 · {api.model.strip()} · {elapsed} ms"
