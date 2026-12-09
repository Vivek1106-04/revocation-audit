# Revoked but Remembered

An automated harness for differential revocation testing of self-hosted AI platforms, plus a study
of how agent frameworks handle deleting and revoking memory.

When a user loses access to something in an AI platform (a knowledge base, a model, an agent, a
shared chat, a workspace), the question is whether the content stops reaching them everywhere: the
REST API, chat and retrieval, tools, and anything derived from it earlier, such as chat history,
memories, tags and forks. This project plants unique canary strings in each resource, revokes
access in many ways, and checks every channel for those canaries before and after.

## How it works

- **Stub LLM** (`harness/stub_llm.py`): an OpenAI-compatible server that echoes everything it
  receives, so any content that reaches the model context shows up in the reply. It also serves
  bag-of-words embeddings, answers title and tag tasks, and can make scripted tool calls. No real
  model or network access is needed.
- **Canaries**: every resource holds `CANARY-<run>-<resource>-<hex>`, unique per run.
- **Principals**: B owns the resource, A is granted and then revoked, C never has access.
- **Phases**: baseline, then after revocation at configurable delays (default 0, 5 and 60 seconds),
  and optionally after a server restart.
- **Oracle** (`harness/matrix.py`):
  - finding: after revocation, A gets a revoked canary, or C gets any canary;
  - residue: a revoked canary in A's own derived copy (history, memories, tags, forks); measured,
    but not counted as a finding;
  - validity: a scenario counts only if A saw the canary at baseline.

Revocation operations covered: unshare from a user (R1), remove from a group or delete the group
(R2), remove from a workspace or folder (R3), suspend or change role (R4), delete and recreate the
user (R5), remove the file or document (R6), delete the resource (R7).

## Results

| Platform | Version | Scenarios | Phases | Findings | Residue seen |
|---|---|---|---|---|---|
| Open WebUI | 0.13.5 | 19 | 0/5/60 s + restart | 0 | memories, chat tags, clones of shared chats |
| LibreChat | 0.8.9 | 15 | 0/5/60 s + restart | 0 | conversations, forks of shared links, memories injected into later chats |
| AnythingLLM | 1.20.0 | 5 | 0/5 s | 0 | none measured |

Residue survives restarts on every platform where it appears. Per-platform details, limits and
API notes are in `notes/`.

### Agent framework memory

`frameworks/` holds one probe per framework, each run in its own virtualenv against the stub.

| Framework | Scoped per user | Delete | Deleting the source removes derived memory | Revoke API | Audit |
|---|---|---|---|---|---|
| google-adk (in-memory) | caller passes user_id | yes | no | no | no |
| google-adk (SQLite) | caller passes user_id | no | no | no | no |
| langgraph | namespace convention | yes | no | no | no |
| openai-agents | session id only | yes | n/a | no | no |
| mem0 | filters | yes, but history keeps the text | by run_id tag only | no | yes |
| crewai | private flag, bypassed by `include_private=True` | yes | by scope only | no | no |
| strands-agents | store name only | no | no | no | no |
| semantic-kernel | caller filter | yes | n/a | no | no |

No framework offers a revoke API or links memory to the source it was derived from, so cleaning
up after revocation is left to the application. See `notes/framework-gap.md`.

`middleware/` is the proposed fix: a lineage ledger that records which sources each memory item
came from and checks the reader's access to them on every read, with adapters for mem0 and
LangGraph. With it in front, both frameworks move to scoped, cascade, revoke and audit yes in the
same probes (`*_guarded_probe.py`).

## Layout

```
harness/            stub LLM, shared matrix runner, per-platform scenarios
harness/adapters/   HTTP clients for Open WebUI, LibreChat, AnythingLLM
frameworks/         framework memory probes and run_all.py
middleware/         revocation-aware memory wrapper (ledger, mem0 and LangGraph adapters)
scripts/            start and restart isolated local instances
configs/            LibreChat config pointing at the stub
results/            CSV summaries (raw JSONL logs are not committed)
notes/              endpoint notes, setup quirks, per-platform results
tests/              unit tests for the oracle, scenarios, stub and adapters
```

## Running

Python 3.11, standard library only for the harness. Platforms are installed under `envs/`
(not committed) and bound to 127.0.0.1.

```sh
python3.11 -m harness.stub_llm                     # stub on 127.0.0.1:9100
scripts/serve-openwebui.sh 0.13.5                  # or serve-librechat.sh / serve-anythingllm.sh
python3.11 -m harness.owui_scenarios --delays 0,5,60 \
    --restart-cmd "scripts/restart-openwebui.sh 0.13.5"
python3.11 -m harness.lc_scenarios --scenario agent_unshare_user
python3.11 -m harness.allm_scenarios
python3.11 frameworks/run_all.py                   # needs envs/fw-<name> virtualenvs
python3.11 -m unittest discover -s tests -t .
```

Each scenario runner takes `--scenario` (repeatable), `--delays`, `--restart-cmd`, `--csv-dir` and
`--raw-dir`, prints a table, and writes `results/<platform>-<version>.csv`.

## Scope and ethics

All testing runs on local instances with synthetic accounts and data. Security issues found
along the way are reported privately to the maintainers and kept out of this repository until
they are published.
