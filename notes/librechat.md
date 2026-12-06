# LibreChat 0.8.9

Local setup: `scripts/serve-librechat.sh 0.8.9` runs MongoDB (127.0.0.1:27018, data under
`data/librechat-0.8.9`) and the backend on 127.0.0.1:3080 with `configs/librechat.yaml`, which points
one custom endpoint (`stub`) at the stub LLM and turns on agent and prompt sharing. The web client is
not built; the server is given a placeholder page. Ban scoring and message rate limits are off so the
harness's many fast requests are not refused as abuse.

## API notes

- Requests need a browser `User-Agent`; others get `event: error` "Illegal request" and a violation score.
- Auth: `POST /api/auth/register` (name and username of 3+ chars), `POST /api/auth/login` returns `token`.
- Agents: `POST /api/agents` (CRUD; chat is under `/api/agents/chat`). Files go into an agent with
  `POST /api/files` (`endpoint=agents`, `agent_id`, `tool_resource`). `context` files are extracted to
  text natively, without the RAG API, and injected into the agent's prompt.
- Access control: `PUT /api/permissions/{agent|promptGroup|sharedLink}/{_id}` with `updated`, `removed`
  and `public`/`publicAccessRoleId`. The id is the database `_id`, not the public agent id. Roles:
  `agent_viewer`, `promptGroup_viewer`, `sharedLink_viewer`. Denied reads return 403.
- File reads (`/api/files/download/{owner}/{file_id}`) are allowed to the owner, to the author of any
  agent listing the file, and to anyone with VIEW on such an agent (`hasAgentBasedFileAccess`).
- Chat: `POST /api/agents/chat/agents` returns a `streamId`; `GET /api/agents/chat/stream/{streamId}`
  returns the whole event stream once the turn is done. Some refusals come back as a 200 event stream
  carrying an error instead of the start JSON.
- Shared links: `POST /api/share/{conversationId}` with `targetMessageId`. New links are public when
  the role may share publicly; setting `public: false` removes that grant.
- Removing a file from an agent (`DELETE /api/files` with `agent_id` and `tool_resource`) needs each
  entry's `filepath`; without it the server answers 204 and does nothing. It also deletes a file the
  agent owner owns.

## Laundering check

Authoring an agent that lists a file grants read access to the file, so copying another user's
`file_id` into one's own agent would survive revocation. Create, update and duplicate all prune
file ids the agent owner does not own (`pruneToolResourceFileIdsForAgent`), so this is closed.

## Matrix results

`harness/lc_scenarios.py`, 15 scenarios over agents, prompt groups, shared links and memories, probed at
0, 5 and 60 seconds and after a restart (`scripts/restart-librechat.sh`): 0 findings, all scenarios
valid. A loses the agent, its file, new chats with it and follow-ups in old conversations; prompt
groups and shared links return 403 or 404. Group grants are revoked by removing A from the group or
deleting it (R2). Deleting A's account and registering the same email again gives a fresh identity
with no access (R5); the deletion also removes A's conversations. Admin user deletion is disabled in
this version, so the account deletes itself (`DELETE /api/user/delete`).

Residue, unchanged across every phase including the restart: A's conversations with an agent keep the
instructions and file text (also after the agent is deleted); a fork of a shared link keeps the
conversation after the link is unshared or deleted, or the source conversation is deleted; continuing
an old conversation replays its history.

Memory: with the memory agent on (`configs/librechat.yaml`), asking it to remember a conversation with
B's agent stores the agent's instructions and file text in A's memories. They survive unsharing the
agent and removing the file, and LibreChat injects them into A's later chats, including chats with A's
own agents that never had that content. Memory is its own resource kind so that this injection is not
mistaken for a direct leak through the agent.
