from __future__ import annotations

import threading

import pytest
from mock_llm_server import MockServer, make_api

from selectgo.config import ApiConfig, RuleConfig, default_config
from selectgo.features import prepare_request
from selectgo.llm import (
    LLMError,
    RequestCancelled,
    chat_completion,
    is_local_url,
    normalize_chat_url,
    test_connection as check_connection,
)


# --------------------------------------------------------------------- URL 规范化
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1/chat/completions"),
        ("https://api.deepseek.com/v1/", "https://api.deepseek.com/v1/chat/completions"),
        ("https://api.deepseek.com", "https://api.deepseek.com/v1/chat/completions"),
        ("https://api.openai.com/v1/chat/completions", "https://api.openai.com/v1/chat/completions"),
        (
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        ),
        ("http://localhost:11434/v1", "http://localhost:11434/v1/chat/completions"),
        ("https://open.bigmodel.cn/api/paas/v4", "https://open.bigmodel.cn/api/paas/v4/chat/completions"),
    ],
)
def test_normalize_chat_url(raw, expected) -> None:
    assert normalize_chat_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "api.deepseek.com/v1", "ftp://x/v1", "http://"])
def test_normalize_chat_url_invalid(raw) -> None:
    with pytest.raises(LLMError) as info:
        normalize_chat_url(raw)
    assert info.value.code == "config"


def test_is_local_url() -> None:
    assert is_local_url("http://localhost:11434/v1")
    assert is_local_url("http://127.0.0.1:8080/v1")
    assert not is_local_url("https://api.deepseek.com/v1")


# --------------------------------------------------------------------- 基本请求
def test_streaming_chat_completion(server) -> None:
    api = make_api(server)
    server.scripts.append(["你好", "，世界", "！"])
    deltas: list[str] = []
    text = chat_completion(api, [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}], on_delta=deltas.append)
    assert text == "你好，世界！"
    assert deltas == ["你好", "，世界", "！"]
    req = server.requests[-1]
    assert req["path"] == "/v1/chat/completions"
    assert req["auth"] == "Bearer test-key"
    assert req["body"]["stream"] is True
    assert req["body"]["model"] == "demo-model"
    assert req["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert "event-stream" in req["headers"].get("Accept", "")


def test_non_stream_json_response(server) -> None:
    api = make_api(server)
    text = chat_completion(api, [{"role": "user", "content": "hello"}], stream=False)
    assert text == "sync:hello"


def test_server_ignoring_stream_flag_still_works(server) -> None:
    api = make_api(server, model="json-only")
    deltas: list[str] = []
    text = chat_completion(api, [{"role": "user", "content": "hello"}], stream=True, on_delta=deltas.append)
    assert text == "json:hello"
    assert deltas == ["json:hello"]


def test_reasoning_content_is_ignored(server) -> None:
    api = make_api(server, model="reasoner")
    server.scripts.append(["答案"])
    text = chat_completion(api, [{"role": "user", "content": "q"}])
    assert text == "答案"


def test_local_server_without_key(server) -> None:
    api = make_api(server, api_key="", model="local-noauth")
    text = chat_completion(api, [{"role": "user", "content": "hi"}], stream=False)
    assert text == "sync:hi"
    assert "Authorization" not in server.requests[-1]["headers"] or not server.requests[-1]["auth"]


def test_missing_key_for_remote_is_config_error() -> None:
    api = ApiConfig(base_url="https://api.example.com/v1", api_key="", model="m")
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}])
    assert info.value.code == "config"
    assert "API Key" in info.value.message


# --------------------------------------------------------------------- 错误映射
def test_http_401_maps_to_key_message(server) -> None:
    api = make_api(server, api_key="wrong")
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}])
    assert info.value.status == 401
    assert "API Key 无效" in info.value.message


def test_http_400_includes_server_detail(server) -> None:
    api = make_api(server, model="bad-400")
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}])
    assert info.value.status == 400
    assert "does not exist" in info.value.message


def test_http_404_unknown_endpoint(server) -> None:
    port = server.server_address[1]
    api = ApiConfig(base_url=f"http://127.0.0.1:{port}/wrong", api_key="test-key", model="demo-model")
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}])
    assert info.value.status == 404
    assert "404" in info.value.message


def test_sse_error_payload(server) -> None:
    api = make_api(server, model="sse-error")
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}])
    assert "quota exceeded" in info.value.message


def test_empty_content_raises(server) -> None:
    api = make_api(server, model="empty-json")
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}], stream=False)
    assert info.value.code == "empty"


def test_connection_refused_is_friendly() -> None:
    api = ApiConfig(base_url="http://127.0.0.1:9/v1", api_key="k", model="m", timeout=5)
    with pytest.raises(LLMError) as info:
        chat_completion(api, [{"role": "user", "content": "hi"}])
    assert info.value.code == "network"
    assert "无法连接" in info.value.message


def test_cancel_before_start(server) -> None:
    api = make_api(server)
    ev = threading.Event()
    ev.set()
    with pytest.raises(RequestCancelled):
        chat_completion(api, [{"role": "user", "content": "hi"}], cancel_event=ev)
    assert server.requests == []


def test_cancel_mid_stream(server) -> None:
    api = make_api(server)
    server.scripts.append(["第一段", "第二段", "第三段"])
    ev = threading.Event()
    received: list[str] = []

    def on_delta(piece: str) -> None:
        received.append(piece)
        ev.set()

    with pytest.raises(RequestCancelled):
        chat_completion(api, [{"role": "user", "content": "hi"}], cancel_event=ev, on_delta=on_delta)
    assert received == ["第一段"]


# --------------------------------------------------------------------- 测试连接
def test_connection_ok(server) -> None:
    ok, msg = check_connection(make_api(server))
    assert ok
    assert "连接成功" in msg and "demo-model" in msg
    assert server.requests[-1]["body"]["stream"] is False
    assert server.requests[-1]["body"]["max_tokens"] == 16


def test_connection_fails_with_bad_key(server) -> None:
    ok, msg = check_connection(make_api(server, api_key="nope"))
    assert not ok
    assert "API Key" in msg


def test_connection_fails_on_bad_url() -> None:
    ok, msg = check_connection(ApiConfig(base_url="not-a-url", api_key="k", model="m"))
    assert not ok
    assert "http" in msg


# --------------------------------------------------------------------- 端到端：屏蔽 + 流式 + 还原
def test_end_to_end_placeholder_roundtrip(server) -> None:
    cfg = default_config()
    cfg.target_language = "English"
    cfg.features["translate"].prompt = "Translate the user's text into {target_language}."
    cfg.rules = [RuleConfig(id="brands", name="brands", pattern="OpenAI|Windows|macOS", enabled=True)]
    req = prepare_request(cfg, "translate", "OpenAI 发布了 Windows 和 macOS 版本。")
    assert req.messages[1]["content"] == "[[K0]] 发布了 [[K1]] 和 [[K2]] 版本。"

    api = make_api(server)
    server.scripts.append(["[[K0]] ", "released ", "[[K1]] and [[K2]] ", "versions."])
    deltas: list[str] = []
    raw = chat_completion(api, req.messages, on_delta=deltas.append)
    sent = server.requests[-1]["body"]
    assert sent["messages"][1]["content"] == "[[K0]] 发布了 [[K1]] 和 [[K2]] 版本。"
    assert "[[K0]]" in sent["messages"][0]["content"]  # 自动追加的占位符保护规则
    assert "English" in sent["messages"][0]["content"]

    restored = req.mask.restore(raw)
    assert restored.complete
    assert restored.text == "OpenAI released Windows and macOS versions."
    assert restored.restored == 3
    assert len(req.mask.occurrences) == 3
    # 流式片段里模型确实“看到”的是占位符
    assert "".join(deltas) == "[[K0]] released [[K1]] and [[K2]] versions."


# --------------------------------------------------------------------- 长连接复用（keep-alive）
def test_shared_session_reuses_tcp_connection_and_streams() -> None:
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from selectgo.llm import reset_session, shared_session

    class KeepAliveServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def __init__(self, addr):
            super().__init__(addr, KeepAliveHandler)
            self.connections = 0
            self.request_count = 0

    class KeepAliveHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # noqa: A003
            return

        def setup(self):
            super().setup()
            self.server.connections += 1

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            self.server.request_count += 1
            if body.get("stream"):
                payload = (
                    b'data: {"choices":[{"delta":{"content":"chunk"}}]}\n\n'
                    b"data: [DONE]\n\n"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(f"{len(payload):x}\r\n".encode("ascii") + payload + b"\r\n0\r\n\r\n")
                self.wfile.flush()
            else:
                raw = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                self.wfile.flush()

    srv = KeepAliveServer(("127.0.0.1", 0))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        reset_session()
        session1 = shared_session()
        session2 = shared_session()
        assert session1 is session2
        api = make_api(srv)
        # 连续 3 次请求（普通 JSON + 流式 SSE）复用同一条 TCP 连接
        assert chat_completion(api, [{"role": "user", "content": "ping"}], stream=False) == "pong"
        chunks: list[str] = []
        assert chat_completion(api, [{"role": "user", "content": "hi"}], on_delta=chunks.append) == "chunk"
        assert chunks == ["chunk"]
        assert chat_completion(api, [{"role": "user", "content": "ping2"}], stream=False) == "pong"
        assert srv.request_count == 3
        assert srv.connections == 1, f"应复用同一条长连接，实际新建了 {srv.connections} 条"
    finally:
        reset_session()
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2)
