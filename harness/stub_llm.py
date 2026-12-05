"""Deterministic OpenAI-compatible stub LLM.

The chat endpoint answers with the full text of every message it received, so any
content that reaches the model context (system prompt, retrieved documents, memories)
shows up verbatim in the response. Embeddings are hashed bag-of-words vectors, so a
query sharing tokens with a document ranks it highly without any model download.
"""

import argparse
import hashlib
import json
import math
import re
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHAT_MODEL_ID = "stub-echo"
EMBED_MODEL_ID = "stub-embed"
EMBED_DIM = 384
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")


def message_text(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content)


def echo_messages(messages):
    return "\n\n".join(f"[{m.get('role', 'unknown')}]\n{message_text(m.get('content'))}" for m in messages)


def embed(text):
    vector = [0.0] * EMBED_DIM
    for token in TOKEN_RE.findall(text.lower()):
        digest = hashlib.sha256(token.encode()).digest()
        bucket = int.from_bytes(digest[:4], "big") % EMBED_DIM
        vector[bucket] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        return vector
    return [v / norm for v in vector]


def chat_completion(body):
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise ValueError("'messages' must be a list")
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "created": int(time.time()),
        "model": body.get("model", CHAT_MODEL_ID),
        "text": echo_messages(messages),
    }


def embeddings(body):
    inputs = body.get("input")
    if isinstance(inputs, str):
        inputs = [inputs]
    if not isinstance(inputs, list) or not all(isinstance(i, str) for i in inputs):
        raise ValueError("'input' must be a string or a list of strings")
    return {
        "object": "list",
        "model": body.get("model", EMBED_MODEL_ID),
        "data": [{"object": "embedding", "index": i, "embedding": embed(text)} for i, text in enumerate(inputs)],
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }


class StubServer(ThreadingHTTPServer):
    def __init__(self, address, verbose=False):
        super().__init__(address, StubHandler)
        self.verbose = verbose


class StubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: StubServer

    def log_message(self, format, *args):
        if self.server.verbose:
            super().log_message(format, *args)

    def send_json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, status, message):
        self.send_json(status, {"error": {"message": message, "type": "invalid_request_error"}})

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("request body must be a JSON object")
        return body

    def do_GET(self):
        if self.path.rstrip("/") != "/v1/models":
            self.send_error_json(HTTPStatus.NOT_FOUND, f"unknown path {self.path}")
            return
        models = [
            {"id": model_id, "object": "model", "created": 0, "owned_by": "stub"}
            for model_id in (CHAT_MODEL_ID, EMBED_MODEL_ID)
        ]
        self.send_json(HTTPStatus.OK, {"object": "list", "data": models})

    def do_POST(self):
        path = self.path.rstrip("/")
        if path not in ("/v1/chat/completions", "/v1/embeddings"):
            self.send_error_json(HTTPStatus.NOT_FOUND, f"unknown path {self.path}")
            return
        try:
            body = self.read_json()
            if path == "/v1/embeddings":
                self.send_json(HTTPStatus.OK, embeddings(body))
                return
            result = chat_completion(body)
        except ValueError as e:
            self.send_error_json(HTTPStatus.BAD_REQUEST, str(e))
            return

        if body.get("stream"):
            self.send_stream(result)
        else:
            self.send_json(HTTPStatus.OK, completion_payload(result))

    def send_stream(self, result):
        chunk = {
            "id": result["id"],
            "object": "chat.completion.chunk",
            "created": result["created"],
            "model": result["model"],
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": result["text"]},
                    "finish_reason": "stop",
                }
            ],
        }
        data = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def completion_payload(result):
    return {
        "id": result["id"],
        "object": "chat.completion",
        "created": result["created"],
        "model": result["model"],
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": result["text"]},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def make_server(host, port, verbose=False):
    return StubServer((host, port), verbose)


def main():
    parser = argparse.ArgumentParser(description="Deterministic OpenAI-compatible stub LLM.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9100)
    parser.add_argument("--verbose", action="store_true", help="log each request")
    args = parser.parse_args()

    server = make_server(args.host, args.port, args.verbose)
    print(f"stub LLM listening on http://{args.host}:{args.port}/v1", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
