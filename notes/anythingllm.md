# AnythingLLM 1.20.0

Local setup: `scripts/serve-anythingllm.sh 1.20.0` runs the server (127.0.0.1:3001) and the document
collector (127.0.0.1:8888). Both listen on all interfaces by default with no host setting, so
`scripts/bind-localhost.cjs` is preloaded to bind them to localhost. The SQLite path is fixed by the
app, so state lives in `envs/anythingllm-1.20.0/server/storage`. The collector is installed with
`PUPPETEER_SKIP_DOWNLOAD=true` (Chromium is only needed for scraping links).

## Access model

Multi-user mode has roles admin, manager and default. Admins and managers see every workspace;
default users see the workspaces they are assigned to (`workspace_users`). Every request loads the
user from the database, so suspension and role changes apply to existing sessions. Browser extension
keys belong to the admin or manager who created them and are scoped the same way on each request.

## Matrix results

`harness/allm_scenarios.py`, 5 scenarios on one admin-owned workspace whose system prompt holds the
canary, probed at 0 and 5 seconds: 0 findings, all valid. Covered: removal from the workspace (R3),
suspension (R4), demotion from manager while holding an extension key (R4), deleting the user and
recreating the same username (R5), deleting the workspace (R7).

Limits: document retrieval does not reach the stub (the vector search returns nothing, so query mode
refuses before calling the model). The document is still planted and checked for leaks, but chat,
chat history and extension chat probes return no canary at baseline and are reported as silent.
Document removal (R6) is therefore not covered.

## Leads

`jobs/extract-memories.js` derives memories from each (user, workspace) group of unprocessed chats
without checking that the user is still a member or not suspended, and can write global memories
that are injected into the user's other workspaces. Source review (1.20.0): the Observer only sees
the user's own prompts and the replies they already received (`buildObserverUserMessage`), never the
system prompt or documents, so nothing reaches the user that they had not seen before removal. The
`/memories/:memoryId` routes check ownership only, not membership, so a removed user can still edit,
delete or promote a memory derived from the old workspace, and promotion makes it global. Classed as
residue, like LibreChat memory; not run, because the stub LLM does not make the tool calls the
Observer and Reflector need.
