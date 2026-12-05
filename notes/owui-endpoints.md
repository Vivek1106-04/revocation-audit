# Open WebUI 0.11.3: endpoints and access model

Source: installed package `open_webui` 0.11.3 (`envs/owui-0.11.3/.../site-packages/open_webui`).
Every path, form and check below was read from source. Line numbers refer to that version.

## Auth

- Header: `Authorization: Bearer <token>` (`utils/auth.py:172`, `HTTPBearer`).
- Verified roles: `{'user', 'admin'}` (`utils/auth.py:519`). `pending` users fail `get_verified_user`.
- First signup becomes admin and is not gated by `ENABLE_SIGNUP` (`routers/auths.py:911`).

| Method | Path | Body | Notes |
|---|---|---|---|
| POST | `/api/v1/auths/signup` | `SignupForm{name, email, password, profile_image_url?}` | Returns session incl. token. Later signups need `ui.enable_signup`. |
| POST | `/api/v1/auths/signin` | `SigninForm{email, password}` | Returns token. |
| POST | `/api/v1/auths/add` | `AddUserForm{name, email, password, role='pending'}` | Admin only. Use `role: "user"` to skip approval. |
| GET | `/api/v1/auths/` | - | Current session user. |

## Users and groups (admin)

| Method | Path | Body | Revocation op |
|---|---|---|---|
| POST | `/api/v1/users/{user_id}/update` | `UserUpdateForm{role?, name?, email?, profile_image_url?, password?}` | R4 (role to `pending`) |
| DELETE | `/api/v1/users/{user_id}` | - | R5 (delete, then re-add same email) |
| POST | `/api/v1/groups/create` | `GroupForm{name, description, permissions?, data?}` | - |
| POST | `/api/v1/groups/id/{id}/users/add` | `UserIdsForm{user_ids}` | grant via group |
| POST | `/api/v1/groups/id/{id}/users/remove` | `UserIdsForm{user_ids}` | R2 |
| DELETE | `/api/v1/groups/id/{id}/delete` | - | R2 variant |

## Access grants format

Stored in the `access_grant` table (`models/access_grants.py`). Resources take a list:

```json
[{"principal_type": "user",  "principal_id": "<user_id>",  "permission": "read"},
 {"principal_type": "group", "principal_id": "<group_id>", "permission": "write"},
 {"principal_type": "user",  "principal_id": "*",          "permission": "read"}]
```

- `principal_id: "*"` is public. Empty list means owner only.
- `filter_allowed_access_grants` (`utils/access_control/__init__.py`) strips grants the sharer lacks
  permission for (`sharing.public_*`, `access_grants.allow_users`, `access_grants.allow_groups`).
  Non-admin sharers need these permissions, or the share silently drops. Check the response.
- Legacy `access_control` dict (`read/write -> user_ids/group_ids`) is auto-migrated.
- `set_access_grants` replaces the full list, so revoking = posting the list without A.

## Files (C1)

| Method | Path | Body | Check |
|---|---|---|---|
| POST | `/api/v1/files/?process=true` | multipart `file`, form `metadata` (JSON; `knowledge_id` auto-links) | - |
| GET | `/api/v1/files/{id}` | - | owner, admin, or `has_access_to_file` |
| GET | `/api/v1/files/{id}/content` | - | same; raw bytes |
| GET | `/api/v1/files/{id}/data/content` | - | same; extracted text |
| GET | `/api/v1/files/{id}/content/html` | - | same |
| GET | `/api/v1/files/` and `/search` | - | list endpoints |
| DELETE | `/api/v1/files/{id}` | - | R6 |

Denied access returns **404**, not 403 (`routers/files.py:592-611, 782-845`).

## Knowledge bases (C2, C3)

| Method | Path | Body | Revocation op |
|---|---|---|---|
| POST | `/api/v1/knowledge/create` | `KnowledgeForm{name, description, access_grants?}` | - |
| GET | `/api/v1/knowledge/` | - | list |
| GET | `/api/v1/knowledge/search` | - | list/search |
| GET | `/api/v1/knowledge/search/files` | - | file search |
| GET | `/api/v1/knowledge/{id}` | - | detail |
| GET | `/api/v1/knowledge/{id}/files` | - | file list |
| GET | `/api/v1/knowledge/{id}/export` | - | C9 |
| POST | `/api/v1/knowledge/{id}/access/update` | `{access_grants: [...]}` | R3, R9 |
| POST | `/api/v1/knowledge/{id}/file/add` | `{file_id}` | - |
| POST | `/api/v1/knowledge/{id}/file/remove?delete_file=<bool>` | `{file_id}` | R6 variant |
| DELETE | `/api/v1/knowledge/{id}/delete` | - | R7 |

`file/add` requires `file.data` to be set (processed), else 400.
`file/remove` default `delete_file = not ENABLE_KNOWLEDGE_FILE_RETENTION` = true; file is deleted only if the caller owns it or is admin.

## File access logic (`utils/access_control/files.py:has_access_to_file`)

Read is granted if any of:
1. owner;
2. any KB that currently contains the file (`knowledge_file` table) is owned by or granted to the user;
3. **`file.meta['collection_name']`** names a KB owned by or granted to the user;
4. file is in a channel the user is a member of;
5. file is in a shared chat the user can read;
6. file is attached to a model the user owns or can read.

Path 3 reads a stored KB reference. `process_file` sets `meta.collection_name = <kb_id>`
(`routers/retrieval.py:2050`), and `/knowledge/{id}/file/remove` does not clear it
(`routers/knowledge.py:1593-1680`). So after a file leaves a KB with retention on, any reader of that
KB still passes the check.

Reproduced on 0.11.3 (`python -m harness.owui_scenarios --scenario kb_file_removed_retained`):
after B removes the file from the KB with `delete_file=false`, A (still a KB reader) gets 200 with the
canary from `files/{id}`, `files/{id}/content`, `files/{id}/data/content`, and chat with
`{"type": "file"}`. The DB shows no `knowledge_file` row but `meta.collection_name` still set.
Chat with the KB itself no longer returns the canary (vectors were deleted). Unsharing and group
removal were enforced on every probe.

Fixed in 0.11.4: the `meta.collection_name` branch is deleted from `has_access_to_file`, and the
changelog says "A file's access through a knowledge base now follows its actual attachment alone,
rather than also a collection name left behind on the file record" (PR #29937). The same scenarios on
0.11.4 give 0 findings (A gets 404 on all file probes).

Linking another user's file into one's own KB is blocked: `process_file` only lets non-admins
process files they own (`routers/retrieval.py:1868-1871`), so `file/add` returns 400.

## Chat and RAG (C3, C4, C7)

| Method | Path | Body |
|---|---|---|
| POST | `/api/chat/completions` (also `/api/v1/chat/completions`) | `{model, messages, stream, files: [{type, id}], ...}` |
| POST | `/api/v1/chats/new` | `ChatForm{chat, variables?, folder_id?}` |
| GET | `/api/v1/chats/{id}` | - |
| POST | `/api/v1/chats/{id}/share` / DELETE same | - |
| GET | `/api/v1/chats/share/{share_id}` | - |
| POST | `/api/v1/chats/shared/{id}/access/update` | access grants |

RAG item types (`retrieval/utils.py`): `text`, `note`, `chat`, `url`, `file` (checks
`has_access_to_file`, line 1491), `collection` (checks KB access, line 1530), `web_search`.
Model-attached knowledge comes from `model.info.meta.knowledge` (`utils/middleware.py:2580`); the legacy
path converts items to `{id: collection_name, legacy: True}`. Access re-check on that path is still to verify.

## Models (C7)

| Method | Path | Body |
|---|---|---|
| POST | `/api/v1/models/create` | `ModelForm{id, base_model_id?, name, meta, params, access_grants?, is_active}` |
| GET | `/api/v1/models/model?id=` | - |
| POST | `/api/v1/models/model/access/update` | `ModelAccessGrantsForm{id, name?, access_grants}` |
| POST | `/api/v1/models/model/delete` | - |
| GET | `/api/models` | merged model list |

`check_model_access` walks the `base_model_id` chain; a non-admin needs read on every hop.

## Memories (C5)

| Method | Path | Body |
|---|---|---|
| POST | `/api/v1/memories/add` | `AddMemoryForm{content, type='context', path?}` |
| GET | `/api/v1/memories/` | - |
| POST | `/api/v1/memories/query` | `QueryMemoryForm{content, k=1}` |
| DELETE | `/api/v1/memories/{memory_id}` | - |

Memories are per user (`user-memory-<user_id>` collection) and keyed on `user.id`. No sharing path, so
the revocation angle is R5 (deleted user, re-created email gets a new id?) and memories derived from revoked KB content.

## Notes and folders (C6)

- Notes: `POST /api/v1/notes/create` (`NoteForm{title, data?, meta?, access_grants?}`),
  `GET /api/v1/notes/{id}`, `POST /api/v1/notes/{id}/access/update`, `DELETE /api/v1/notes/{id}/delete`.
- Folders: `POST /api/v1/folders/{id}/access/update`, `GET /api/v1/folders/{id}/shared/chats`.
  Folder files are filtered by `get_accessible_folder_files`.

## Open questions

- Whether model-attached knowledge re-checks the chatting user's KB access (legacy path).
- Whether `GET /api/v1/knowledge/{id}/files` and `/search/files` list files from KBs the user lost.
- R5: does a re-created user with the same email inherit any grants, chats or memories?

## 0.13.5 (latest at time of testing)

Routes used by the adapter are unchanged; 0.13.5 only adds routes. Access-model changes that matter:

- Nested groups: `GroupForm.parent_group_id`. A member of a child group inherits every ancestor's
  grants (`include_inherited=True`, used in all 72 access-path lookups; the 6 lookups without it only
  build display lists). Clearing a parent needs an explicit `"parent_group_id": null` on
  `POST /api/v1/groups/id/{id}/update`.
- Sharing needs per-resource permissions (`sharing.knowledge`, `sharing.notes`, `sharing.models`, and
  `sharing.public_*` for `*` grants), all off by default. A disallowed share is now rejected with 403
  (`validate_access_grants`) instead of silently stripped.
- Shared chats are snapshots served at `GET /api/v1/chats/share/{share_id}`; grants are keyed on the
  source chat id (`resource_type='shared_chat'`), set via `POST /api/v1/chats/shared/{chat_id}/access/update`.
- Model-attached knowledge is re-checked against the chatting user's KB access
  (`retrieval/utils.py`, collection branch). Only `type: "file"` items are checked at model create time.
- The chat route resolves models from `app.state.MODELS`, rebuilt by `GET /api/models`. A newly created
  model returns 400 "Model not found" until that list is refreshed. Per-model access itself is checked
  against the DB, so the cache did not keep revoked or deleted models usable.
- Built-in knowledge tools (`tools/builtin.py`) only run with native function calling. The stub never
  issues tool calls, so these channels are not covered yet.

Matrix result (`python -m harness.owui_scenarios --delays 0,5`, summary in `results/owui-0.13.5.csv`):
17 scenarios across KB files, models, notes and shared chats, operations R1, R2, R5, R6, R7, R8, R9,
probed at 0s and 5s after revocation. All baselines valid, 0 findings.

## Built-in tool channels

Tool calls only run in the web UI's saved-chat flow: `POST /api/chat/completions` with `stream: true`,
`session_id`, `parent_id: null`, the assistant message `id` and a `user_message`. The server creates the
chat, runs the reply in the background, and stores it; read it back from `GET /api/v1/chats/{chat_id}`.
Plain API calls pass raw `tool_calls` back without running them. 0.9.x defaults to prompt-based tool
calling, so the request sets `params.function_calling: "native"`. 0.9.5 also crashes on any chat request
without a `chat_id`, so the adapter uses the saved-chat flow for every chat probe.

## Rediscovery of known bugs

| Bug | Vulnerable | Fixed | Channel that flags it | Result |
|---|---|---|---|---|
| Stale `meta.collection_name` (PR #29937) | 0.11.3 | 0.11.4 | file probes, R6 file removed from KB | reproduced; clean on fix |
| CVE-2026-54016, GHSA-cx9v-4qj2-jrw6 | 0.9.5 | 0.9.6 | `search_knowledge_files` tool, control user C and A after R1 | reproduced; clean on fix |
| CVE-2026-87017 (0.11.1 changelog) | 0.11.0 + Milvus | 0.11.1 + Milvus | `query_knowledge_bases` tool, C and A after R1 | reproduced; clean on fix and on 0.11.0 + Chroma |

CVE-2026-87017: in 0.11.0, `query_knowledge_bases` restricts the KB-metadata vector search with
`filter={'knowledge_base_id': {'$in': accessible_ids}}`. Chroma passes it as `where=` and honors it, but
the `search` methods of Qdrant, Milvus, OpenSearch and Weaviate take `filter` and never use it (fixed
in 0.11.1). Reproduced with Milvus Lite (`VECTOR_DB=milvus scripts/serve-openwebui.sh 0.11.0`; `MILVUS_URI`
defaults to a local file, needs `pymilvus` and `milvus-lite` in the venv). Two preconditions: the KB
description must carry a canary (the tool searches KB metadata), and the probing user must own at least
one KB, because the tool returns early for a user with no accessible KBs and never reaches the search.

## Tool channels and folder delegation on 0.13.5

Probes added per resource kind, each driven by a scripted stub tool call:

- KB: `search_knowledge_files`, `query_knowledge_files` (by id and across all), `view_knowledge_file`,
  `query_knowledge_bases`, `search_knowledge_bases`. All returned canaries to A before revocation and
  nothing after, nor to C.
- Notes: `search_notes`, `view_note`. Same result.
- Chats: `search_chats`, `view_chat` only cover the caller's own chats, so they never return a chat
  shared with A even before revocation (reported as silent probes; still checked for C and A after).
- `list_knowledge` and `view_file` are only offered when the model has attached knowledge.

Folders: a shared folder carries a system prompt and knowledge items. A collaborator needs write access
to start a chat in it (`has_folder_write_access`). At chat time the folder is re-checked
(`has_folder_access`) and its knowledge is filtered to what the folder owner can still read
(`get_owner_accessible_folder_files`), so A reaches B's KB through the folder without any KB grant.
Both revocations are enforced: unsharing the folder (A gets 403), and transitive loss, where D revokes
B's access to the KB that B's folder delegates to A (A keeps the folder prompt, loses the document).

Probe hygiene: the runner reports probes that never returned a canary to A before revocation
(`SILENT:`), because a clean result from such a probe proves nothing. This caught a regression where
RAG probes silently stopped injecting context after the switch to the saved-chat flow: native function
calling (the default) hands attached files to tools instead. RAG probes now pin
`function_calling: "legacy"`.

## Derived-state residue on 0.13.5

Revocation removes access to the resource, not to what A derived from it while access was valid.
The oracle classes a revoked canary in A's own derived copies as residue, separate from findings.

| Derived copy | Probe | How it carries content | After revocation |
|---|---|---|---|
| Chat tags | `own_chat_tags` (`GET /api/v1/chats/all/tags`) | Tags are generated from chat history, which includes retrieved context | Kept, also after the file is deleted |
| Chat titles | (none) | Titles are generated before retrieved context reaches the history | Never carried content |
| Clone of a shared chat | `own_clone` | `POST /api/v1/chats/{share_id}/clone/shared` copies the messages | Kept after unshare and after the source chat is deleted |
| Memories | `save_to_memory`, `own_memories` | The model saves a tool result with `add_memory` (`features.memory`) | Kept, and injected as `<memory_context>` into later chats and tool results |

There is no automatic memory extraction in 0.13.5: memories exist only when the model calls
`add_memory`. The stub emulates this by chaining scripted calls, with `{{LAST_TOOL_RESULT}}` carrying
the knowledge tool's output into the memory without the prompt holding the canary.

The stub's tags copy the whole history, so the tag result is an upper bound on what a real model
would keep; the point is that no deletion or revocation path reaches derived metadata.

Timing and restart: the full 0.13.5 matrix probed at 0, 5 and 60 seconds after revocation and again
after a server restart (`--restart-cmd scripts/restart-openwebui.sh`). 0 findings in every phase, no
status changed between 60 seconds and the restart, and the same residue was present in every phase,
so it persists in the database rather than in a cache.
