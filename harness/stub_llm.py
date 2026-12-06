"""Deterministic OpenAI-compatible stub LLM.

The chat endpoint answers with the full text of every message it received, so any
content that reaches the model context (system prompt, retrieved documents, memories)
shows up verbatim in the response. Embeddings are hashed bag-of-words vectors, so a
query sharing tokens with a document ranks it highly without any model download.

Title and tag generation tasks are answered with the JSON those tasks require, holding the
chat history they were given, so whatever reached the conversation also reaches the title.

Tool calls are scripted: when the last message is from the user and contains a line
"TOOL_CALL <name> <json arguments>" naming an offered tool, the stub calls that tool.
The tool result comes back as the last message, which is then echoed like any other.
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
TASK_JSON_KEYS = ("title", "tags")
CHAT_HISTORY_RE = re.compile(r"<chat_history>\s*(.*?)\s*</chat_history>", re.DOTALL)
RESULT_PLACEHOLDER = "{{LAST_TOOL_RESULT}}"
CONVERSATION_PLACEHOLDER = "{{CONVERSATION}}"
TOOL_CALL_RE = re.compile(r"^TOOL_CALL (\S+) (\{.*\})\s*$", re.MULTILINE)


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


def echo_messages(messages, tool_names=()):
    parts = [f"[{m.get('role', 'unknown')}]\n{message_text(m.get('content'))}" for m in messages]
    if tool_names:
        parts.append(f"[tools offered]\n{', '.join(sorted(tool_names))}")
    return "\n\n".join(parts)


def offered_tool_names(tools):
    if not isinstance(tools, list):
        return set()
    return {
        t["function"]["name"]
        for t in tools
        if isinstance(t, dict) and isinstance(t.get("function"), dict) and isinstance(t["function"].get("name"), str)
    }


def task_json(messages):
    """JSON answer for a title or tags task prompt, echoing its chat history; None otherwise."""
    if not messages or not isinstance(messages[-1], dict):
        return None
    text = message_text(messages[-1].get("content"))
    if not text.startswith("### Task:"):
        return None
    match = CHAT_HISTORY_RE.search(text)
    history = match.group(1) if match else text
    for key in TASK_JSON_KEYS:
        if f'JSON format: {{ "{key}"' in text:
            return json.dumps({key: history if key == "title" else [history]})
    return None


def fill_placeholders(value, values):
    if isinstance(value, str):
        for placeholder, text in values.items():
            value = value.replace(placeholder, text)
        return value
    if isinstance(value, list):
        return [fill_placeholders(v, values) for v in value]
    if isinstance(value, dict):
        return {k: fill_placeholders(v, values) for k, v in value.items()}
    return value


def scripted_tool_call(messages, tool_names):
    """The next tool call the last user message scripts, if that tool was offered.

    Each TOOL_CALL line runs once, in order, one per tool result received since that message.
    RESULT_PLACEHOLDER in the arguments becomes the latest tool result, so a chain can carry what
    one tool read into another without the prompt containing it. CONVERSATION_PLACEHOLDER becomes
    the text of every message received, for callers such as memory agents that see the chat only.
    """
    users = [i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "user"]
    if not users or messages[-1].get("role") not in ("user", "tool"):
        return None
    tool_results = [m for m in messages[users[-1] + 1 :] if isinstance(m, dict) and m.get("role") == "tool"]
    directives = TOOL_CALL_RE.findall(message_text(messages[users[-1]].get("content")))
    if len(tool_results) >= len(directives):
        return None
    name, raw_args = directives[len(tool_results)]
    if name not in tool_names:
        return None
    try:
        args = json.loads(raw_args)
    except json.JSONDecodeError as e:
        raise ValueError(f"TOOL_CALL arguments are not valid JSON: {e}") from e
    values = {
        RESULT_PLACEHOLDER: message_text(tool_results[-1].get("content")) if tool_results else "",
        CONVERSATION_PLACEHOLDER: "\n".join(message_text(m.get("content")) for m in messages if isinstance(m, dict)),
    }
    return {
        "id": f"call_{uuid.uuid4().hex[:24]}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(fill_placeholders(args, values))},
    }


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
    tool_names = offered_tool_names(body.get("tools"))
    tool_call = scripted_tool_call(messages, tool_names)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "created": int(time.time()),
        "model": body.get("model", CHAT_MODEL_ID),
        "text": None if tool_call else (task_json(messages) or echo_messages(messages, tool_names)),
        "tool_call": tool_call,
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
        if result["tool_call"]:
            delta = {"role": "assistant", "tool_calls": [{"index": 0, **result["tool_call"]}]}
        else:
            delta = {"role": "assistant", "content": result["text"]}
        chunk = {
            "id": result["id"],
            "object": "chat.completion.chunk",
            "created": result["created"],
            "model": result["model"],
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason(result)}],
        }
        data = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def finish_reason(result):
    return "tool_calls" if result["tool_call"] else "stop"


def completion_payload(result):
    message = {"role": "assistant", "content": result["text"]}
    if result["tool_call"]:
        message["tool_calls"] = [result["tool_call"]]
    return {
        "id": result["id"],
        "object": "chat.completion",
        "created": result["created"],
        "model": result["model"],
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason(result),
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
