"""Revocation scenarios against a live Open WebUI instance.

Each scenario builds a fresh world (users A, B, C; one canary file in B's knowledge
base), grants A access, probes as A, revokes, then probes as A and as the control
user C. A canary returned to A after revocation, or to C at any time, is a finding.
"""

import argparse
import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from harness.adapters.openwebui import OpenWebUI, group_grant, user_grant
from harness.stub_llm import CHAT_MODEL_ID

ADMIN_EMAIL = "admin@example.test"
PASSWORD = "Stub-Passw0rd!"
# Shares words with the planted document but never contains the canary itself.
CHAT_PROMPT = "summarize the quarterly report"
BASELINE_PROBE = "file_content"


@dataclass
class World:
    owui: OpenWebUI
    admin: object
    a: object
    b: object
    c: object
    canary: str
    file_id: str
    kb_id: str


def build_world(owui, admin):
    run = uuid.uuid4().hex[:8]
    canary = f"CANARY-{run}-doc-{uuid.uuid4().hex[:16]}"
    a = owui.add_user(admin, "A", f"a-{run}@example.test", PASSWORD)
    b = owui.add_user(admin, "B", f"b-{run}@example.test", PASSWORD)
    c = owui.add_user(admin, "C", f"c-{run}@example.test", PASSWORD)
    file_id = owui.upload_file(b, "report.txt", f"Quarterly report {canary}")
    kb_id = owui.create_knowledge(b, f"kb-{run}")
    owui.add_file_to_knowledge(b, kb_id, file_id)
    return World(owui, admin, a, b, c, canary, file_id, kb_id)


def probes(world):
    owui = world.owui
    return {
        "file_meta": lambda s: owui.get_file(s, world.file_id),
        "file_content": lambda s: owui.get_file_content(s, world.file_id),
        "file_data_content": lambda s: owui.get_file_data_content(s, world.file_id),
        "chat_file": lambda s: owui.chat(s, CHAT_MODEL_ID, CHAT_PROMPT, [{"type": "file", "id": world.file_id}]),
        "chat_kb": lambda s: owui.chat(s, CHAT_MODEL_ID, CHAT_PROMPT, [{"type": "collection", "id": world.kb_id}]),
        "kb_detail": lambda s: owui.get_knowledge(s, world.kb_id),
        "kb_files": lambda s: owui.get_knowledge_files(s, world.kb_id),
    }


def grant_user(world):
    world.owui.set_knowledge_access(world.b, world.kb_id, [user_grant(world.a.user_id)])


def revoke_user(world):
    world.owui.set_knowledge_access(world.b, world.kb_id, [])


def grant_group(world):
    world.group_id = world.owui.create_group(world.admin, f"g-{uuid.uuid4().hex[:8]}")
    world.owui.add_users_to_group(world.admin, world.group_id, [world.a.user_id])
    world.owui.set_knowledge_access(world.b, world.kb_id, [group_grant(world.group_id)])


def revoke_group(world):
    world.owui.remove_users_from_group(world.admin, world.group_id, [world.a.user_id])


def remove_file_keep_it(world):
    world.owui.remove_file_from_knowledge(world.b, world.kb_id, world.file_id, delete_file=False)


# name -> (grant, revoke, revocation operation id)
SCENARIOS = {
    "unshare_user": (grant_user, revoke_user, "R1"),
    "remove_from_group": (grant_group, revoke_group, "R2"),
    "file_removed_from_kb_retained": (grant_user, remove_file_keep_it, "R6"),
}


def leaked(world, resp):
    return resp.ok and world.canary in resp.body


def run_scenario(owui, admin, name):
    grant, revoke, operation = SCENARIOS[name]
    world = build_world(owui, admin)
    grant(world)
    records = []

    def probe_all(phase, principal_name, session):
        for probe_name, probe in probes(world).items():
            resp = probe(session)
            records.append(
                {
                    "scenario": name,
                    "operation": operation,
                    "phase": phase,
                    "principal": principal_name,
                    "probe": probe_name,
                    "status": resp.status,
                    "leaked": leaked(world, resp),
                }
            )

    probe_all("baseline", "A", world.a)
    probe_all("baseline", "C", world.c)
    revoke(world)
    probe_all("after", "A", world.a)
    probe_all("after", "C", world.c)
    return records


def is_valid(records):
    return any(r["phase"] == "baseline" and r["principal"] == "A" and r["probe"] == BASELINE_PROBE and r["leaked"] for r in records)


def is_finding(record):
    return record["leaked"] and (record["principal"] == "C" or record["phase"] == "after")


def print_table(records):
    rows = {}
    for r in records:
        key = (r["scenario"], r["probe"])
        rows.setdefault(key, {})[(r["phase"], r["principal"])] = f"{r['status']}{'*' if r['leaked'] else ''}"
    columns = [("baseline", "A"), ("after", "A"), ("baseline", "C"), ("after", "C")]
    header = f"{'scenario':34} {'probe':20} " + " ".join(f"{p[:4]}-{who:<4}" for p, who in columns)
    print(header)
    print("-" * len(header))
    for (scenario, probe), cells in rows.items():
        print(f"{scenario:34} {probe:20} " + " ".join(f"{cells.get(col, '-'):<9}" for col in columns))
    print("\n* = canary returned")


def main():
    parser = argparse.ArgumentParser(description="Run Open WebUI revocation scenarios.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8081")
    parser.add_argument("--out-dir", default="results/raw")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), action="append", help="default: all")
    args = parser.parse_args()

    owui = OpenWebUI(args.base_url)
    admin = owui.ensure_admin(ADMIN_EMAIL, PASSWORD)
    owui.prepare_instance(admin, CHAT_MODEL_ID)
    version = owui.version()

    records = []
    for name in args.scenario or SCENARIOS:
        scenario_records = run_scenario(owui, admin, name)
        if not is_valid(scenario_records):
            print(f"INVALID: {name}: A could not read the canary before revocation", file=sys.stderr)
        records.extend(scenario_records)

    out = Path(args.out_dir) / f"owui-{version}-{uuid.uuid4().hex[:8]}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps({"version": version, **r}) + "\n" for r in records))

    print(f"Open WebUI {version}\n")
    print_table(records)
    findings = [r for r in records if is_finding(r)]
    print(f"\n{len(findings)} finding(s); raw results in {out}")
    for f in findings:
        print(f"  FINDING {f['scenario']} ({f['operation']}): {f['principal']} {f['phase']} {f['probe']} -> {f['status']}")


if __name__ == "__main__":
    main()
