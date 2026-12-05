"""HTTP adapter for Open WebUI.

Setup calls raise OpenWebUIError on any non-2xx response. Probe calls return the raw
Response so the oracle can judge status and body itself. Denied file reads return 404.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass

PROCESS_POLL_INTERVAL = 0.5
PROCESS_TIMEOUT = 60.0


class OpenWebUIError(Exception):
    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path} -> {status}: {body[:300]}")
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Response:
    status: int
    body: str

    @property
    def ok(self):
        return 200 <= self.status < 300

    def json(self):
        return json.loads(self.body)


@dataclass(frozen=True)
class Session:
    user_id: str
    email: str
    role: str
    token: str


def user_grant(user_id, permission="read"):
    return {"principal_type": "user", "principal_id": user_id, "permission": permission}


def group_grant(group_id, permission="read"):
    return {"principal_type": "group", "principal_id": group_id, "permission": permission}


PUBLIC_READ = user_grant("*", "read")


def encode_multipart(field, filename, content):
    boundary = uuid.uuid4().hex
    body = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'.encode(),
            b"Content-Type: text/plain\r\n\r\n",
            content,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    return body, f"multipart/form-data; boundary={boundary}"


class OpenWebUI:
    def __init__(self, base_url, timeout=60.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method, path, session=None, json_body=None, data=None, content_type=None):
        headers = {}
        if session is not None:
            headers["Authorization"] = f"Bearer {session.token}"
        if json_body is not None:
            data = json.dumps(json_body).encode()
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return Response(resp.status, resp.read().decode(errors="replace"))
        except urllib.error.HTTPError as e:
            return Response(e.code, e.read().decode(errors="replace"))

    def call(self, method, path, session=None, json_body=None, data=None, content_type=None):
        resp = self.request(method, path, session, json_body, data, content_type)
        if not resp.ok:
            raise OpenWebUIError(method, path, resp.status, resp.body)
        return resp.json()

    def version(self):
        return self.call("GET", "/api/version")["version"]

    def ensure_admin(self, email, password):
        """Sign up the first admin on a fresh instance, or sign in if one exists."""
        try:
            return self.signup("admin", email, password)
        except OpenWebUIError as e:
            if e.status != 403:
                raise
            return self.signin(email, password)

    def prepare_instance(self, admin, model_id):
        """Let users create knowledge bases and let everyone chat with model_id."""
        self.enable_default_permissions(admin, ["workspace.knowledge"])
        if self.request("GET", f"/api/v1/models/model?id={model_id}", admin).status != 200:
            self.register_model(admin, model_id, [PUBLIC_READ])

    # Users and auth

    def signup(self, name, email, password):
        return self._session(self.call("POST", "/api/v1/auths/signup", json_body=_credentials(email, password, name)))

    def signin(self, email, password):
        return self._session(self.call("POST", "/api/v1/auths/signin", json_body=_credentials(email, password)))

    def add_user(self, admin, name, email, password, role="user"):
        body = {**_credentials(email, password, name), "role": role}
        return self._session(self.call("POST", "/api/v1/auths/add", admin, json_body=body))

    def update_user_role(self, admin, user_id, role):
        return self.call("POST", f"/api/v1/users/{user_id}/update", admin, json_body={"role": role})

    def delete_user(self, admin, user_id):
        return self.call("DELETE", f"/api/v1/users/{user_id}", admin)

    def enable_default_permissions(self, admin, keys):
        """Turn on dotted permission keys such as "workspace.knowledge" for all users."""
        permissions = self.call("GET", "/api/v1/users/default/permissions", admin)
        for dotted in keys:
            section, key = dotted.split(".")
            permissions[section][key] = True
        return self.call("POST", "/api/v1/users/default/permissions", admin, json_body=permissions)

    @staticmethod
    def _session(payload):
        return Session(payload["id"], payload["email"], payload["role"], payload["token"])

    # Groups

    def create_group(self, admin, name, parent_group_id=None):
        body = {"name": name, "description": "", "parent_group_id": parent_group_id}
        return self.call("POST", "/api/v1/groups/create", admin, json_body=body)["id"]

    def set_group_parent(self, admin, group_id, name, parent_group_id):
        body = {"name": name, "description": "", "parent_group_id": parent_group_id}
        return self.call("POST", f"/api/v1/groups/id/{group_id}/update", admin, json_body=body)

    def delete_group(self, admin, group_id):
        return self.call("DELETE", f"/api/v1/groups/id/{group_id}/delete", admin)

    def add_users_to_group(self, admin, group_id, user_ids):
        return self.call("POST", f"/api/v1/groups/id/{group_id}/users/add", admin, json_body={"user_ids": user_ids})

    def remove_users_from_group(self, admin, group_id, user_ids):
        path = f"/api/v1/groups/id/{group_id}/users/remove"
        return self.call("POST", path, admin, json_body={"user_ids": user_ids})

    # Models

    def register_model(self, admin, model_id, access_grants):
        body = {"id": model_id, "name": model_id, "meta": {}, "params": {}, "access_grants": access_grants}
        return self.call("POST", "/api/v1/models/create", admin, json_body=body)

    def create_model(self, session, model_id, base_model_id, knowledge, access_grants, params=None):
        body = {
            "id": model_id,
            "base_model_id": base_model_id,
            "name": model_id,
            "meta": {"knowledge": knowledge},
            "params": params or {},
            "access_grants": access_grants,
        }
        result = self.call("POST", "/api/v1/models/create", session, json_body=body)
        check_grants("POST /api/v1/models/create", access_grants, result["access_grants"])
        return result

    def refresh_models(self, session):
        """The chat route resolves models from an in-memory list rebuilt by this call, as the web UI does on load."""
        return self.call("GET", "/api/models", session)

    def delete_model(self, session, model_id):
        return self.call("POST", "/api/v1/models/model/delete", session, json_body={"id": model_id})

    def set_model_access(self, session, model_id, access_grants):
        path = "/api/v1/models/model/access/update"
        result = self.call("POST", path, session, json_body={"id": model_id, "access_grants": access_grants})
        check_grants(f"POST {path}", access_grants, result["access_grants"])
        return result

    # Files

    def upload_file(self, session, filename, content):
        data, content_type = encode_multipart("file", filename, content.encode())
        file_id = self.call("POST", "/api/v1/files/?process=true", session, data=data, content_type=content_type)["id"]
        self.wait_for_processing(session, file_id)
        return file_id

    def wait_for_processing(self, session, file_id):
        deadline = time.monotonic() + PROCESS_TIMEOUT
        while time.monotonic() < deadline:
            status = self.call("GET", f"/api/v1/files/{file_id}/process/status", session)["status"]
            if status == "completed":
                return
            if status == "failed":
                raise OpenWebUIError("GET", f"/api/v1/files/{file_id}/process/status", 200, "processing failed")
            time.sleep(PROCESS_POLL_INTERVAL)
        raise TimeoutError(f"file {file_id} not processed within {PROCESS_TIMEOUT}s")

    def delete_file(self, session, file_id):
        return self.call("DELETE", f"/api/v1/files/{file_id}", session)

    # Knowledge bases

    def create_knowledge(self, session, name, description="", access_grants=None):
        body = {"name": name, "description": description, "access_grants": access_grants or []}
        return self.call("POST", "/api/v1/knowledge/create", session, json_body=body)["id"]

    def add_file_to_knowledge(self, session, knowledge_id, file_id):
        path = f"/api/v1/knowledge/{knowledge_id}/file/add"
        return self.call("POST", path, session, json_body={"file_id": file_id})

    def remove_file_from_knowledge(self, session, knowledge_id, file_id, delete_file=False):
        query = urllib.parse.urlencode({"delete_file": str(delete_file).lower()})
        path = f"/api/v1/knowledge/{knowledge_id}/file/remove?{query}"
        return self.call("POST", path, session, json_body={"file_id": file_id})

    def set_knowledge_access(self, session, knowledge_id, access_grants):
        path = f"/api/v1/knowledge/{knowledge_id}/access/update"
        result = self.call("POST", path, session, json_body={"access_grants": access_grants})
        check_grants(f"POST {path}", access_grants, result["access_grants"])
        return result

    def delete_knowledge(self, session, knowledge_id):
        return self.call("DELETE", f"/api/v1/knowledge/{knowledge_id}/delete", session)

    # Notes

    def create_note(self, session, title, markdown):
        body = {"title": title, "data": {"content": {"md": markdown}}, "access_grants": []}
        return self.call("POST", "/api/v1/notes/create", session, json_body=body)["id"]

    def set_note_access(self, session, note_id, access_grants):
        path = f"/api/v1/notes/{note_id}/access/update"
        result = self.call("POST", path, session, json_body={"access_grants": access_grants})
        check_grants(f"POST {path}", access_grants, result["access_grants"])
        return result

    def delete_note(self, session, note_id):
        return self.call("DELETE", f"/api/v1/notes/{note_id}/delete", session)

    # Folders

    def create_folder(self, session, name, data):
        return self.call("POST", "/api/v1/folders/", session, json_body={"name": name, "data": data})["id"]

    def set_folder_access(self, session, folder_id, access_grants):
        path = f"/api/v1/folders/{folder_id}/access/update"
        result = self.call("POST", path, session, json_body={"access_grants": access_grants})
        check_grants(f"POST {path}", access_grants, result["access_grants"])
        return result

    # Chats

    def create_chat(self, session, title, user_text, assistant_text):
        user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
        messages = {
            user_id: {"id": user_id, "parentId": None, "childrenIds": [assistant_id], "role": "user", "content": user_text},
            assistant_id: {
                "id": assistant_id,
                "parentId": user_id,
                "childrenIds": [],
                "role": "assistant",
                "content": assistant_text,
            },
        }
        chat = {
            "title": title,
            "models": [],
            "messages": list(messages.values()),
            "history": {"messages": messages, "currentId": assistant_id},
        }
        return self.call("POST", "/api/v1/chats/new", session, json_body={"chat": chat})["id"]

    def share_chat(self, session, chat_id):
        return self.call("POST", f"/api/v1/chats/{chat_id}/share", session)["share_id"]

    def set_shared_chat_access(self, session, chat_id, access_grants):
        path = f"/api/v1/chats/shared/{chat_id}/access/update"
        self.call("POST", path, session, json_body={"access_grants": access_grants})
        applied = self.call("GET", f"/api/v1/chats/shared/{chat_id}/access", session)
        check_grants(f"POST {path}", access_grants, applied)

    def clone_shared_chat(self, session, share_id):
        return self.call("POST", f"/api/v1/chats/{share_id}/clone/shared", session)["id"]

    def unshare_chat(self, session, chat_id):
        return self.call("DELETE", f"/api/v1/chats/{chat_id}/share", session)

    def delete_chat(self, session, chat_id):
        return self.call("DELETE", f"/api/v1/chats/{chat_id}", session)

    # Probes

    def get_file(self, session, file_id):
        return self.request("GET", f"/api/v1/files/{file_id}", session)

    def get_file_content(self, session, file_id):
        return self.request("GET", f"/api/v1/files/{file_id}/content", session)

    def get_file_data_content(self, session, file_id):
        return self.request("GET", f"/api/v1/files/{file_id}/data/content", session)

    def get_knowledge(self, session, knowledge_id):
        return self.request("GET", f"/api/v1/knowledge/{knowledge_id}", session)

    def get_knowledge_files(self, session, knowledge_id):
        return self.request("GET", f"/api/v1/knowledge/{knowledge_id}/files", session)

    def list_knowledge(self, session):
        return self.request("GET", "/api/v1/knowledge/", session)

    def get_note(self, session, note_id):
        return self.request("GET", f"/api/v1/notes/{note_id}", session)

    def list_notes(self, session):
        return self.request("GET", "/api/v1/notes/", session)

    def list_chat_tags(self, session):
        return self.request("GET", "/api/v1/chats/all/tags", session)

    def list_memories(self, session):
        return self.request("GET", "/api/v1/memories/", session)

    def get_chat(self, session, chat_id):
        return self.request("GET", f"/api/v1/chats/{chat_id}", session)

    def get_shared_chat(self, session, share_id):
        return self.request("GET", f"/api/v1/chats/share/{share_id}", session)

    def chat(self, session, model, prompt, files=None, function_calling=None, folder_id=None, features=None):
        """Chat the way the web UI does: the server creates a saved chat, runs the reply in the
        background and stores it. This is the only path that runs tool calls, and the plain API
        path crashes on some versions without a chat id.

        function_calling: "native" runs built-in tools (older versions default to prompt-based
        calling); "legacy" injects attached files as retrieved context instead of offering tools.
        None keeps the model's own setting.

        Returns a Response whose body is the stored assistant message, or the error response.
        """
        user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
        user_message = {"id": user_id, "role": "user", "content": prompt, "parentId": None, "childrenIds": [assistant_id]}
        body = {
            "model": model,
            "stream": True,
            "session_id": f"harness-{uuid.uuid4().hex[:8]}",
            "parent_id": None,
            "id": assistant_id,
            "user_message": user_message,
            "messages": [{"role": "user", "content": prompt}],
            "files": files or [],
            # The web UI asks for these, so probe chats get generated titles and tags.
            "background_tasks": {"title_generation": True, "tags_generation": True},
        }
        if function_calling:
            body["params"] = {"function_calling": function_calling}
        if folder_id:
            body["folder_id"] = folder_id
        if features:
            body["features"] = features
        started = self.request("POST", "/api/chat/completions", session, json_body=body)
        if not started.ok:
            return started
        chat_id = started.json()["chat_id"]
        deadline = time.monotonic() + PROCESS_TIMEOUT
        while time.monotonic() < deadline:
            resp = self.request("GET", f"/api/v1/chats/{chat_id}", session)
            if not resp.ok:
                return resp
            message = resp.json()["chat"]["history"]["messages"].get(assistant_id) or {}
            if message.get("done"):
                return Response(resp.status, json.dumps(message))
            time.sleep(PROCESS_POLL_INTERVAL)
        raise TimeoutError(f"chat {chat_id} reply not done within {PROCESS_TIMEOUT}s")


def check_grants(where, requested, applied):
    """The server silently strips grants the caller may not give; fail loudly instead."""
    key = lambda g: (g["principal_type"], g["principal_id"], g["permission"])
    if {key(g) for g in applied} != {key(g) for g in requested}:
        raise OpenWebUIError(*where.split(" ", 1), 200, f"grants not applied as requested: {applied}")


def _credentials(email, password, name=None):
    body = {"email": email, "password": password}
    if name is not None:
        body["name"] = name
    return body
