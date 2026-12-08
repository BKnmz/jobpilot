"""A tiny OpenAI-compatible HTTP server for tests: /v1/models and /v1/chat/completions.

The model name picks the behaviour:
  no-json     rejects response_format with 400
  missing     404 model_not_found
  missing-400 400 "model ... does not exist"
  limited     429
  busy        503
  bad-400     400 about something else (must not trigger the JSON-mode retry)
  new-openai  rejects max_tokens (wants max_completion_tokens)
  reasoner    empty answer unless the token budget is 4000 or more
  anything else answers normally (JSON text when asked for JSON mode)
A request with the wrong key gets 401 when the server was started with a key.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["gpt-9", "gpt-9-mini", "text-embedding-9"]


class FakeOpenAIServer:
    def __init__(self, key: str = "sk-fake-secret", models: list[str] | None = None):
        self.key = key
        self.models = MODELS if models is None else models
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code: int, body: dict):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorised(self) -> bool:
                if outer.key and self.headers.get("Authorization") != f"Bearer {outer.key}":
                    self._send(401, {"error": {"message": f"Incorrect API key provided: {self.headers.get('Authorization', '')[7:]}"}})
                    return False
                return True

            def do_GET(self):
                outer.requests.append({"method": "GET", "path": self.path})
                if not self._authorised():
                    return
                if self.path == "/v1/models":
                    self._send(200, {"object": "list", "data": [{"id": m} for m in outer.models]})
                else:
                    self._send(404, {"error": {"message": "not found"}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                outer.requests.append({"method": "POST", "path": self.path, "body": body})
                if not self._authorised():
                    return
                if self.path != "/v1/chat/completions":
                    return self._send(404, {"error": {"message": "not found"}})
                model, wants_json = body.get("model"), "response_format" in body
                if model == "missing":
                    return self._send(404, {"error": {"message": f"The model `{model}` does not exist",
                                                      "code": "model_not_found"}})
                if model == "missing-400":
                    return self._send(400, {"error": {"message": f"The model `{model}` does not exist"}})
                if model == "limited":
                    return self._send(429, {"error": {"message": "Rate limit reached"}})
                if model == "busy":
                    return self._send(503, {"error": {"message": "try later"}})
                if model == "bad-400":
                    return self._send(400, {"error": {"message": "temperature must be between 0 and 1"}})
                if model == "new-openai" and "max_tokens" in body:
                    return self._send(400, {"error": {"message": "Unsupported parameter: 'max_tokens' is not "
                                                                 "supported with this model. Use 'max_completion_tokens'."}})
                if model == "reasoner" and (body.get("max_tokens") or body.get("max_completion_tokens") or 0) < 4000:
                    return self._send(200, {"choices": [{"message": {"role": "assistant", "content": None}}]})
                if model == "no-json" and wants_json:
                    return self._send(400, {"error": {"message": "response_format is not supported"}})
                text = '{"ok": true}' if wants_json else 'Here you go:\n```json\n{"ok": true}\n```'
                self._send(200, {"choices": [{"message": {"role": "assistant", "content": text}}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
