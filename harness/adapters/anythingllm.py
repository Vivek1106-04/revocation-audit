"""HTTP adapter for AnythingLLM in multi-user mode.

Setup calls raise AnythingLLMError on any non-2xx response or a reported failure. Probe calls
return the raw Response so the oracle can judge status and body itself. Many denials are a 200
with an empty result (for example {"workspace": null}), so the oracle relies on canaries.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from harness.adapters.http import Response, encode_multipart


class AnythingLLMError(Exception):
    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path} -> {status}: {body[:300]}")
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Session:
    user_id: int
    username: str
    token: str


class AnythingLLM:
    def __init__(self, base_url, timeout=120.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method, path, session=None, json_body=None, data=None, content_type=None, token=None):
        headers = {}
        bearer = token or (session.token if session is not None else None)
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if json_body is not None:
            data = json.dumps(json_body).encode()
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(f"{self.base_url}/api{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return Response(resp.status, resp.read().decode(errors="replace"))
        except urllib.error.HTTPError as e:
            return Response(e.code, e.read().decode(errors="replace"))

    def call(self, method, path, session=None, json_body=None, data=None, content_type=None):
        resp = self.request(method, path, session, json_body, data, content_type)
        result = resp.json() if resp.ok and resp.body else {}
        if not resp.ok or result.get("success") is False or result.get("error"):
            raise AnythingLLMError(method, path, resp.status, resp.body)
        return result

    # Users

    def login(self, username, password):
        result = self.call("POST", "/request-token", json_body={"username": username, "password": password})
        if not result.get("token"):
            raise AnythingLLMError("POST", "/request-token", 200, json.dumps(result))
        return Session(result["user"]["id"], username, result["token"])

    def ensure_admin(self, username, password):
        """Turn on multi-user mode with this admin on a fresh instance, or sign in if it is on."""
        mode = self.call("GET", "/system/multi-user-mode")
        if not mode.get("multiUserMode"):
            self.call("POST", "/system/enable-multi-user", json_body={"username": username, "password": password})
        return self.login(username, password)

    def create_user(self, admin, username, password, role="default"):
        body = {"username": username, "password": password, "role": role}
        self.call("POST", "/admin/users/new", admin, json_body=body)
        return self.login(username, password)

    def update_user(self, admin, user_id, updates):
        return self.call("POST", f"/admin/user/{user_id}", admin, json_body=updates)

    def delete_user(self, admin, user_id):
        return self.call("DELETE", f"/admin/user/{user_id}", admin)

    # Workspaces and documents

    def create_workspace(self, admin, name, settings=None):
        workspace = self.call("POST", "/workspace/new", admin, json_body={"name": name})["workspace"]
        if settings:
            self.call("POST", f"/workspace/{workspace['slug']}/update", admin, json_body=settings)
        return workspace

    def upload_and_embed(self, admin, slug, filename, content):
        data, content_type = encode_multipart("file", filename, content.encode())
        result = self.call("POST", f"/workspace/{slug}/upload-and-embed", admin, data=data, content_type=content_type)
        return result["document"]["location"]

    def set_workspace_users(self, admin, workspace_id, user_ids):
        body = {"userIds": list(user_ids)}
        return self.call("POST", f"/admin/workspaces/{workspace_id}/update-users", admin, json_body=body)

    def delete_workspace(self, admin, slug):
        resp = self.request("DELETE", f"/workspace/{slug}", admin)
        if not resp.ok:
            raise AnythingLLMError("DELETE", f"/workspace/{slug}", resp.status, resp.body)

    def create_extension_key(self, session):
        return self.call("POST", "/browser-extension/api-keys/new", session)["apiKey"]

    # Probes

    def get_workspace(self, session, slug):
        return self.request("GET", f"/workspace/{slug}", session)

    def list_workspaces(self, session):
        return self.request("GET", "/workspaces", session)

    def chat(self, session, slug, message):
        return self.request("POST", f"/workspace/{slug}/stream-chat", session, {"message": message, "attachments": []})

    def chat_history(self, session, slug):
        return self.request("GET", f"/workspace/{slug}/chats", session)

    def extension_workspaces(self, key):
        return self.request("GET", "/browser-extension/workspaces", token=key)

    def extension_chat(self, key, workspace_id, message):
        body = {"workspaceId": workspace_id, "message": message}
        return self.request("POST", "/browser-extension/stream-chat", json_body=body, token=key)
