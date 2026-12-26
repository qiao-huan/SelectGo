"""测试用的本地 OpenAI 兼容 Mock 服务（支持 SSE 流式、错误模拟与脚本化分片）。"""

from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from selectgo.config import ApiConfig, ApiProfile


class MockServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr):
        super().__init__(addr, _Handler)
        self.requests: list[dict] = []
        self.scripts: list[list[str]] = []
        self.chunk_delay = 0.0


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        return

    def _json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _sse(self, data: str) -> None:
        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
        self.wfile.flush()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append(
            {"path": self.path, "auth": self.headers.get("Authorization", ""), "body": body, "headers": dict(self.headers)}
        )
        if self.path.startswith("/wrong") or not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": {"message": "unknown path"}})
            return

        model = body.get("model", "")
        auth = self.headers.get("Authorization", "")
        if model != "local-noauth" and auth != "Bearer test-key":
            self._json(401, {"error": {"message": "invalid api key"}})
            return
        if model == "bad-400":
            self._json(400, {"error": {"message": "model `bad-400` does not exist"}})
            return
        if model == "forbidden-403":
            self._json(403, {"error": {"message": "forbidden"}})
            return

        messages = body.get("messages") or []
        user = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user = msg.get("content") or ""
                break

        if model == "json-only":
            self._json(
                200,
                {"choices": [{"message": {"role": "assistant", "content": f"json:{user}"}, "finish_reason": "stop"}]},
            )
            return

        if not body.get("stream"):
            content = "" if model == "empty-json" else f"sync:{user}"
            self._json(
                200,
                {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]},
            )
            return

        # ---- SSE 流式响应
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self._sse(json.dumps({"choices": [{"delta": {"role": "assistant"}}]}))
        self._sse(json.dumps({"choices": [{"delta": {"reasoning_content": "internal thinking..."}}]}))
        if model == "sse-error":
            self._sse(json.dumps({"error": {"message": "quota exceeded"}}))
            self.wfile.write(b"data: [DONE]\n\n")
            return

        chunks = self.server.scripts.pop(0) if self.server.scripts else [f"echo:{user}"]
        for chunk in chunks:
            if self.server.chunk_delay:
                time.sleep(self.server.chunk_delay)
            self._sse(json.dumps({"choices": [{"delta": {"content": chunk}}]}, ensure_ascii=False))
        self._sse(json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def make_api(server: MockServer, **overrides) -> ApiConfig:
    port = server.server_address[1]
    api = ApiConfig(
        base_url=f"http://127.0.0.1:{port}/v1",
        api_key="test-key",
        model="demo-model",
        timeout=10,
    )
    for key, value in overrides.items():
        setattr(api, key, value)
    return api


def make_profile(server: MockServer, *, profile_id: str = "default", name: str = "测试配置", **overrides) -> ApiProfile:
    api = make_api(server, **overrides)
    return ApiProfile(
        id=profile_id,
        name=name,
        base_url=api.base_url,
        api_key=api.api_key,
        model=api.model,
        timeout=api.timeout,
    )
