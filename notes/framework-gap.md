# Framework gap study

`frameworks/run_all.py` runs one probe per framework, each in its own venv (`envs/fw-<name>`), and
writes `results/framework-gap.csv`. Probes run offline: the stub stands in for models and embedders,
and telemetry is turned off where the framework has it (mem0, CrewAI, OpenTelemetry).

Each probe stores a canary for user A and asks:

- scoped: does A's memory stay out of user C's reads, and is that enforced or left to the caller?
- delete: can a single memory item be deleted, and is it gone afterwards?
- cascade: deleting the source (session, thread, run) removes memory derived from it?
- revoke_api: an API to cut a user off from memory without deleting it?
- audit: a record of memory writes and deletes?

## Results (Python, versions in the CSV)

No framework has a revoke API or ties memory to the source it was derived from. Isolation is
always a key the caller supplies (user_id, namespace, store name, filter, source); none checks who
the caller is, so access control after revocation is entirely the host application's job.

- google-adk: memory keyed by (app_name, user_id). Deleting a session leaves the memory built from
  it. `SqliteMemoryService` (the persistent local backend) raises NotImplementedError on
  `delete_memory`, so a memory cannot be removed through the API at all.
- langgraph: store namespaces are a convention; `store.search(())` returns every user's items.
  `delete_thread` removes checkpoints but not store items written during the thread.
- openai-agents: session history only, keyed by session id with no user; no long-term memory.
- mem0: per-user filters, delete by id, and `delete_all(run_id=...)` by tag. `history(id)` keeps the
  text of a deleted memory, so deletion leaves the content in the audit trail. `get(id)` and
  `delete(id)` take no user. Fact extraction (infer=True) was not exercised; the stub cannot produce it.
- crewai: records can be private to a `source`, but `recall(include_private=True)` returns them to
  any caller. `forget` deletes by id or scope; nothing links a record to the session it came from.
- strands-agents: `FileMemoryStore` has no user and no delete; isolation is the store name and
  removal means deleting files through the raw `Storage`. Deleting the session leaves memory.
- semantic-kernel: memory is a generic vector collection; user isolation is a filter the caller
  writes, and an unfiltered search or `get(key)` returns any record. `SemanticTextMemory` is deprecated.

## Not covered yet

ADK Go: `memory.Service` has only `AddSessionToMemory` and `SearchMemory`; no service in `memory/`
can delete an entry (checked on upstream main ba8e3db). No earlier issue covered it; proposed an
optional `Deleter` interface in google/adk-go#2804; a maintainer asked for a PR, opened as
google/adk-go#2822. Derived memories produced by an LLM (mem0
infer, Strands extraction, ADK memory bank) need a model that emits the extraction format.

## Middleware (Phase 5)

`middleware/revocation.py` is a lineage ledger: each memory item records its owner and the sources
it was derived from (document, thread, run), and each source keeps the set of principals granted
on it. A read is allowed only while the reader owns the item and is still granted on every source;
an item the ledger does not know is denied. `revoke` hides derived items at once (checked at read
time, so a regrant restores them), `delete_source` returns the derived items for the store to
delete, and every change goes to an audit log. A write from a source the writer cannot read is
refused.

Adapters: `middleware/mem0_guard.py` wraps `mem0.Memory` (the principal replaces any caller
`user_id` filter, and `get(id)` checks the ledger); `middleware/langgraph_guard.py` is a
`BaseStore` bound to one principal and its sources, built per run inside the node. The guarded
probes rerun the same checks through them; both rows in the CSV move to scoped, cascade, revoke
and audit all yes. Read overhead with the stub: mem0 `get_all` of 100 items is unchanged within
noise (the vector store dominates); LangGraph `search` of 200 items in `InMemoryStore` goes from
about 0.07 to 0.15 ms.

Limits: mem0 `history(id)` still keeps the text of a deleted memory, since the wrapper does not
own that table. LangGraph namespace names pass through `list_namespaces` unguarded. The
application must still call `revoke` and `delete_source` when its own access changes; the ledger
is in memory, so a real deployment would persist it next to the store.
