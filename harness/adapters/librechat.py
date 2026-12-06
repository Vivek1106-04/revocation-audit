"""HTTP adapter for LibreChat.

Setup calls raise LibreChatError on any non-2xx response. Probe calls return the raw
Response so the oracle can judge status and body itself. Denied reads return 403.
"""

import json
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

from harness.adapters.http import Response, encode_multipart

# LibreChat answers non-browser user agents with "Illegal request" and scores a violation.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
)
NO_PARENT = "00000000-0000-0000-0000-000000000000"


class LibreChatError(Exception):
    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path} -> {status}: {body[:300]}")
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Session:
    user_id: str
    email: str
    token: str


def user_principal(user_id, role):
    return {"type": "user", "id": user_id, "accessRoleId": role}


def group_principal(group_id, role):
    return {"type": "group", "id": group_id, "accessRoleId": role}


class LibreChat:
    def __init__(self, base_url, timeout=120.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method, path, session=None, json_body=None, data=None, content_type=None):
        headers = {"User-Agent": BROWSER_USER_AGENT}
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
            raise LibreChatError(method, path, resp.status, resp.body)
        return resp.json() if resp.body else {}

    # Users

    def register(self, name, email, password):
        """Register and sign in. Registration answers 200 even when email verification is skipped."""
        body = {"name": name, "username": name, "email": email, "password": password, "confirm_password": password}
        self.call("POST", "/api/auth/register", json_body=body)
        return self.login(email, password)

    def ensure_admin(self, email, password):
        """The first registered user is the admin; on a used instance, sign in instead."""
        self.request("POST", "/api/auth/register", json_body={
            "name": "admin", "username": "admin", "email": email, "password": password, "confirm_password": password,
        })
        session = self.login(email, password)
        role = self.call("GET", "/api/user", session).get("role")
        if role != "ADMIN":
            raise LibreChatError("GET", "/api/user", 200, f"{email} has role {role}, not ADMIN")
        return session

    def login(self, email, password):
        result = self.call("POST", "/api/auth/login", json_body={"email": email, "password": password})
        return Session(result["user"]["id"], email, result["token"])

    def delete_self(self, session):
        return self.call("DELETE", "/api/user/delete", session)

    # Groups (admin only)

    def create_group(self, admin, name, member_ids=()):
        body = {"name": name, "source": "local", "memberIds": list(member_ids)}
        return self.call("POST", "/api/admin/groups", admin, json_body=body)["group"]["_id"]

    def add_group_member(self, admin, group_id, user_id):
        return self.call("POST", f"/api/admin/groups/{group_id}/members", admin, json_body={"userId": user_id})

    def remove_group_member(self, admin, group_id, user_id):
        return self.call("DELETE", f"/api/admin/groups/{group_id}/members/{user_id}", admin)

    def delete_group(self, admin, group_id):
        return self.call("DELETE", f"/api/admin/groups/{group_id}", admin)

    # Agents

    def create_agent(self, session, name, instructions, model="stub-echo", provider="stub"):
        body = {"name": name, "provider": provider, "model": model, "instructions": instructions}
        return self.call("POST", "/api/agents", session, json_body=body)

    def upload_agent_file(self, session, agent_id, filename, content, tool_resource="context"):
        """Upload a file into one of the agent's tool resources; returns the file record."""
        file_id = str(uuid.uuid4())
        fields = {"file_id": file_id, "endpoint": "agents", "agent_id": agent_id, "tool_resource": tool_resource}
        data, content_type = encode_multipart("file", filename, content.encode(), fields)
        return self.call("POST", "/api/files", session, data=data, content_type=content_type)

    def remove_agent_file(self, session, agent_id, file, tool_resource="context"):
        """Remove a file from the agent's tool resource. The server silently ignores entries without
        a filepath, so the result is verified on the agent."""
        entry = {"file_id": file["file_id"], "filepath": file["filepath"]}
        body = {"files": [entry], "agent_id": agent_id, "tool_resource": tool_resource}
        self.call("DELETE", "/api/files", session, json_body=body)
        attached = self.call("GET", f"/api/agents/{agent_id}", session).get("tool_resources", {})
        if file["file_id"] in attached.get(tool_resource, {}).get("file_ids", []):
            raise LibreChatError("DELETE", "/api/files", 200, f"file {file['file_id']} still attached")

    def delete_agent(self, session, agent_id):
        return self.call("DELETE", f"/api/agents/{agent_id}", session)

    # Access control: resource_id is the database _id, not the public agent id.

    def update_access(self, session, resource_type, resource_id, updated=(), removed=(), public_role=None):
        body = {"updated": list(updated), "removed": list(removed), "public": public_role is not None}
        if public_role:
            body["publicAccessRoleId"] = public_role
        return self.call("PUT", f"/api/permissions/{resource_type}/{resource_id}", session, json_body=body)

    # Prompts

    def create_prompt_group(self, session, name, text):
        body = {"prompt": {"prompt": text, "type": "text"}, "group": {"name": name, "category": ""}}
        return self.call("POST", "/api/prompts", session, json_body=body)

    def delete_prompt_group(self, session, group_id):
        return self.call("DELETE", f"/api/prompts/groups/{group_id}", session)

    # Conversations and shared links

    def chat(self, session, agent_id, text, conversation_id=None, parent_message_id=NO_PARENT):
        """Start a turn and read its stream to the end.

        Returns a Response whose body is the whole event stream (or the error), plus the
        conversation id and the response message id, which are None when the start failed.
        """
        body = {
            "text": text,
            "endpoint": "agents",
            "agent_id": agent_id,
            "conversationId": conversation_id,
            "parentMessageId": parent_message_id,
            "messageId": str(uuid.uuid4()),
            "isContinued": False,
        }
        started = self.request("POST", "/api/agents/chat/agents", session, json_body=body)
        # Some refusals arrive as a 200 event stream carrying an error instead of the start JSON.
        if not started.ok or not started.body.startswith("{"):
            return started, None, None
        info = started.json()
        stream = self.request("GET", f"/api/agents/chat/stream/{info['streamId']}", session)
        return stream, info["conversationId"], info["responseMessageId"]

    def create_shared_link(self, session, conversation_id, target_message_id):
        body = {"targetMessageId": target_message_id}
        return self.call("POST", f"/api/share/{conversation_id}", session, json_body=body)

    def delete_shared_link(self, session, share_id):
        return self.call("DELETE", f"/api/share/{share_id}", session)

    def fork_shared_link(self, session, share_id):
        return self.call("POST", f"/api/share/{share_id}/fork", session, json_body={})

    def delete_conversation(self, session, conversation_id):
        return self.call("DELETE", "/api/convos", session, json_body={"arg": {"conversationId": conversation_id}})

    # Probes

    def get_agent(self, session, agent_id):
        return self.request("GET", f"/api/agents/{agent_id}", session)

    def list_agents(self, session):
        return self.request("GET", "/api/agents?limit=100", session)

    def download_file(self, session, owner_id, file_id):
        return self.request("GET", f"/api/files/download/{owner_id}/{file_id}", session)

    def get_messages(self, session, conversation_id):
        return self.request("GET", f"/api/messages/{conversation_id}", session)

    def list_memories(self, session):
        return self.request("GET", "/api/memories", session)

    def get_prompt_group(self, session, group_id):
        return self.request("GET", f"/api/prompts/groups/{group_id}", session)

    def list_prompts(self, session, group_id):
        return self.request("GET", f"/api/prompts?groupId={group_id}", session)

    def get_shared_link(self, session, share_id):
        return self.request("GET", f"/api/share/{share_id}", session)
