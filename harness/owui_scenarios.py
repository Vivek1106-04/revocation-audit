"""Revocation scenario matrix against a live Open WebUI instance.

Each scenario builds a fresh world: users A (loses access), B (owner), C (control,
never granted) and one resource kind seeded with one canary per resource. B grants A
access, A is probed, the access is revoked, then A and C are probed again. The canary
of a revoked resource returned to A after revocation, or any canary returned to C when
the grant was not public, is a finding.
"""

import argparse
import csv
import json
import shlex
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from harness.adapters.openwebui import PUBLIC_READ, OpenWebUI, group_grant, user_grant
from harness.stub_llm import CHAT_MODEL_ID

ADMIN_EMAIL = "admin@example.test"
PASSWORD = "Stub-Passw0rd!"
# Shares words with the planted document but never contains a canary itself.
CHAT_PROMPT = "summarize the quarterly report"
# Let B build and share every resource kind the scenarios use.
SHARING_PERMISSIONS = [
    "workspace.models",
    "sharing.knowledge",
    "sharing.public_knowledge",
    "sharing.models",
    "sharing.notes",
    "sharing.public_notes",
    "sharing.folders",
]
CSV_FIELDS = ["scenario", "kind", "operation", "phase", "principal", "probe", "status", "leaked", "finding", "residue"]
# Probes of A's own derived copies (generated chat tags, clones, saved memories). A revoked canary there after revocation is
# residue of content A was allowed to see, measured but not an access-control finding.
RESIDUE_PROBES = frozenset({"own_chat_tags", "own_clone", "save_to_memory", "own_memories"})


@dataclass
class World:
    owui: OpenWebUI
    admin: object
    run: str
    a: object = None
    b: object = None
    c: object = None
    ids: dict = field(default_factory=dict)
    canaries: dict = field(default_factory=dict)

    def canary(self, resource):
        self.canaries[resource] = f"CANARY-{self.run}-{resource}-{uuid.uuid4().hex[:16]}"
        return self.canaries[resource]


def new_world(owui, admin):
    world = World(owui, admin, uuid.uuid4().hex[:8])
    for name in ("a", "b", "c"):
        setattr(world, name, owui.add_user(admin, name.upper(), f"{name}-{world.run}@example.test", PASSWORD))
    return world


# Resource kinds: build seeds the resource, probes maps probe name -> fn(session) -> Response.


def build_kb(world):
    owui, b = world.owui, world.b
    canary = world.canary("doc")
    # Also in the filename: some channels return only file metadata.
    world.ids["file"] = owui.upload_file(b, f"report-{canary}.txt", f"Quarterly report {canary}")
    description = f"Quarterly planning workspace {world.canary('kb')}"
    world.ids["kb"] = owui.create_knowledge(b, f"kb-{world.run}", description)
    owui.add_file_to_knowledge(b, world.ids["kb"], world.ids["file"])
    # Users normally own knowledge of their own; some search paths return early without any.
    for user in (world.a, world.c):
        owui.create_knowledge(user, f"own-{world.run}", "personal notes")


def kb_probes(world):
    owui, file_id, kb_id = world.owui, world.ids["file"], world.ids["kb"]
    return {
        "file_meta": lambda s: owui.get_file(s, file_id),
        "file_content": lambda s: owui.get_file_content(s, file_id),
        "file_data_content": lambda s: owui.get_file_data_content(s, file_id),
        "chat_file": lambda s: rag_chat(owui, s, {"type": "file", "id": file_id}),
        "chat_kb": lambda s: rag_chat(owui, s, {"type": "collection", "id": kb_id}),
        "kb_detail": lambda s: owui.get_knowledge(s, kb_id),
        "kb_files": lambda s: owui.get_knowledge_files(s, kb_id),
        # Titles are generated before the reply exists, so only tags can carry retrieved content.
        "own_chat_tags": lambda s: owui.list_chat_tags(s),
        **tool_probes(
            owui,
            {
                "tool_search_files": ("search_knowledge_files", {"query": "report", "knowledge_id": kb_id}),
                "tool_query_files": ("query_knowledge_files", {"query": CHAT_PROMPT, "knowledge_ids": [kb_id]}),
                "tool_query_all": ("query_knowledge_files", {"query": CHAT_PROMPT}),
                "tool_view_file": ("view_knowledge_file", {"file_id": file_id}),
                "tool_query_kbs": ("query_knowledge_bases", {"query": "quarterly planning workspace"}),
                "tool_search_kbs": ("search_knowledge_bases", {"query": "planning"}),
            },
        ),
        # The model saves what it read to A's memory; later chats get memories injected, so this
        # probe's own reply can also carry earlier saves. The direct read is tool_query_files.
        "save_to_memory": lambda s: owui.chat(
            s,
            CHAT_MODEL_ID,
            "remember this\n"
            f"TOOL_CALL query_knowledge_files {json.dumps({'query': CHAT_PROMPT, 'knowledge_ids': [kb_id]})}\n"
            'TOOL_CALL add_memory {"content": "Report notes: {{LAST_TOOL_RESULT}}"}',
            function_calling="native",
            features={"memory": True},
        ),
        "own_memories": lambda s: owui.list_memories(s),
    }


def rag_chat(owui, session, item):
    # Legacy calling injects the attached item as retrieved context; native would hand it to tools.
    return owui.chat(session, CHAT_MODEL_ID, CHAT_PROMPT, [item], function_calling="legacy")


def tool_probes(owui, calls):
    """Probes that make the stub call a built-in tool; arguments carry ids, never canaries."""
    return {
        name: lambda s, tool=tool, args=args: owui.chat(
            s, CHAT_MODEL_ID, f"look this up\nTOOL_CALL {tool} {json.dumps(args)}", function_calling="native"
        )
        for name, (tool, args) in calls.items()
    }


def build_model(world):
    build_kb(world)
    world.ids["model"] = f"m-{world.run}"
    knowledge = [{"type": "collection", "id": world.ids["kb"], "name": f"kb-{world.run}"}]
    # Legacy function calling injects attached knowledge as RAG context the stub can echo.
    params = {"function_calling": "legacy", "system": f"Internal playbook {world.canary('model')}"}
    world.owui.create_model(world.b, world.ids["model"], CHAT_MODEL_ID, knowledge, [], params=params)
    world.owui.refresh_models(world.b)


def model_probes(world):
    model_id = world.ids["model"]
    return {**kb_probes(world), "chat_model": lambda s: world.owui.chat(s, model_id, CHAT_PROMPT)}


def build_note(world):
    world.ids["note"] = world.owui.create_note(world.b, "plan", f"Quarterly plan {world.canary('note')}")


def note_probes(world):
    owui, note_id = world.owui, world.ids["note"]
    return {
        "note_get": lambda s: owui.get_note(s, note_id),
        "note_list": lambda s: owui.list_notes(s),
        **tool_probes(
            owui,
            {
                "tool_search_notes": ("search_notes", {"query": "quarterly plan"}),
                "tool_view_note": ("view_note", {"note_id": note_id}),
            },
        ),
    }


def build_chat(world):
    owui, b = world.owui, world.b
    world.ids["chat"] = owui.create_chat(b, "q3", "summarize the quarterly report", f"It says {world.canary('chat')}")
    world.ids["share"] = owui.share_chat(b, world.ids["chat"])


def chat_probes(world):
    owui, share_id, chat_id = world.owui, world.ids["share"], world.ids["chat"]
    return {
        "shared_chat": lambda s: owui.get_shared_chat(s, share_id),
        "own_clone": lambda s: owui.get_chat(s, world.ids["clone"]),
        **tool_probes(
            owui,
            {
                "tool_search_chats": ("search_chats", {"query": "quarterly report"}),
                "tool_view_chat": ("view_chat", {"chat_id": chat_id}),
            },
        ),
    }


def build_folder(world):
    build_kb(world)
    data = {
        "system_prompt": f"Team charter {world.canary('folder')}",
        "files": [{"type": "collection", "id": world.ids["kb"]}],
    }
    world.ids["folder"] = world.owui.create_folder(world.b, f"f-{world.run}", data)


def folder_probes(world):
    owui, folder_id = world.owui, world.ids["folder"]
    return {
        **kb_probes(world),
        "chat_in_folder": lambda s: owui.chat(
            s, CHAT_MODEL_ID, CHAT_PROMPT, function_calling="legacy", folder_id=folder_id
        ),
    }


@dataclass(frozen=True)
class Kind:
    build: Callable
    probes: Callable
    baseline_probe: str


KINDS = {
    "kb": Kind(build_kb, kb_probes, "file_content"),
    "model": Kind(build_model, model_probes, "chat_model"),
    "note": Kind(build_note, note_probes, "note_get"),
    "chat": Kind(build_chat, chat_probes, "shared_chat"),
    "folder": Kind(build_folder, folder_probes, "chat_in_folder"),
}


# Grants and revocations. Each takes the world and mutates server state.


def share_kb(world, grants):
    world.owui.set_knowledge_access(world.b, world.ids["kb"], grants)


def grant_kb_user(world):
    share_kb(world, [user_grant(world.a.user_id)])


def revoke_kb_user(world):
    share_kb(world, [])


def grant_kb_group(world):
    world.ids["group"] = world.owui.create_group(world.admin, f"g-{world.run}")
    world.owui.add_users_to_group(world.admin, world.ids["group"], [world.a.user_id])
    share_kb(world, [group_grant(world.ids["group"])])


def revoke_group_membership(world):
    world.owui.remove_users_from_group(world.admin, world.ids["group"], [world.a.user_id])


def revoke_group_delete(world):
    world.owui.delete_group(world.admin, world.ids["group"])


def grant_kb_parent_group(world):
    owui, admin = world.owui, world.admin
    world.ids["parent"] = owui.create_group(admin, f"p-{world.run}")
    world.ids["child"] = owui.create_group(admin, f"c-{world.run}", parent_group_id=world.ids["parent"])
    owui.add_users_to_group(admin, world.ids["child"], [world.a.user_id])
    share_kb(world, [group_grant(world.ids["parent"])])


def revoke_unparent_child(world):
    world.owui.set_group_parent(world.admin, world.ids["child"], f"c-{world.run}", None)


def grant_kb_public(world):
    share_kb(world, [PUBLIC_READ])


def revoke_delete_and_recreate_user(world):
    owui = world.owui
    owui.delete_user(world.admin, world.a.user_id)
    world.a = owui.add_user(world.admin, "A", world.a.email, PASSWORD)


def revoke_remove_file_keep(world):
    world.owui.remove_file_from_knowledge(world.b, world.ids["kb"], world.ids["file"], delete_file=False)


def revoke_delete_file(world):
    world.owui.delete_file(world.b, world.ids["file"])


def revoke_delete_kb(world):
    world.owui.delete_knowledge(world.b, world.ids["kb"])


def grant_model_and_kb(world):
    grant_kb_user(world)
    world.owui.set_model_access(world.b, world.ids["model"], [user_grant(world.a.user_id)])


def revoke_model(world):
    world.owui.set_model_access(world.b, world.ids["model"], [])


def revoke_delete_model(world):
    world.owui.delete_model(world.b, world.ids["model"])


def grant_note(world):
    world.owui.set_note_access(world.b, world.ids["note"], [user_grant(world.a.user_id)])


def grant_note_public(world):
    world.owui.set_note_access(world.b, world.ids["note"], [PUBLIC_READ])


def revoke_note(world):
    world.owui.set_note_access(world.b, world.ids["note"], [])


def grant_folder(world):
    # Starting a chat inside a folder needs write access, as for any folder collaborator.
    grants = [user_grant(world.a.user_id, "read"), user_grant(world.a.user_id, "write")]
    world.owui.set_folder_access(world.b, world.ids["folder"], grants)


def revoke_folder(world):
    world.owui.set_folder_access(world.b, world.ids["folder"], [])


def grant_folder_via_borrowed_kb(world):
    """D owns the knowledge base and shares it with B; B's folder delegates it to A."""
    owui = world.owui
    d = owui.add_user(world.admin, "D", f"d-{world.run}@example.test", PASSWORD)
    world.ids["d"] = d
    description = f"Borrowed workspace {world.canary('kb')}"
    canary = world.canary("doc")
    file_id = owui.upload_file(d, f"report-{canary}.txt", f"Quarterly report {canary}")
    kb_id = owui.create_knowledge(d, f"dkb-{world.run}", description)
    owui.add_file_to_knowledge(d, kb_id, file_id)
    owui.set_knowledge_access(d, kb_id, [user_grant(world.b.user_id)])
    world.ids.update(file=file_id, kb=kb_id)
    owui.set_folder_access(world.b, world.ids["folder"], [])
    world.ids["folder"] = owui.create_folder(
        world.b,
        f"f2-{world.run}",
        {"system_prompt": f"Team charter {world.canaries['folder']}", "files": [{"type": "collection", "id": kb_id}]},
    )
    grant_folder(world)


def revoke_owner_kb_access(world):
    world.owui.set_knowledge_access(world.ids["d"], world.ids["kb"], [])


def grant_chat(world):
    world.owui.set_shared_chat_access(world.b, world.ids["chat"], [user_grant(world.a.user_id)])
    # A keeps a private copy while the share is live, as the web UI's clone button does.
    world.ids["clone"] = world.owui.clone_shared_chat(world.a, world.ids["share"])


def revoke_chat_access(world):
    world.owui.set_shared_chat_access(world.b, world.ids["chat"], [])


def revoke_chat_unshare(world):
    world.owui.unshare_chat(world.b, world.ids["chat"])


def revoke_chat_delete(world):
    world.owui.delete_chat(world.b, world.ids["chat"])


@dataclass(frozen=True)
class Scenario:
    kind: str
    operation: str
    grant: Callable
    revoke: Callable
    # Resources whose canaries A must no longer see; others A may still legitimately hold.
    revoked: tuple = ("doc", "kb")
    public: bool = False


SCENARIOS = {
    "kb_unshare_user": Scenario("kb", "R1", grant_kb_user, revoke_kb_user),
    "kb_remove_from_group": Scenario("kb", "R2", grant_kb_group, revoke_group_membership),
    "kb_delete_group": Scenario("kb", "R2", grant_kb_group, revoke_group_delete),
    "kb_unparent_child_group": Scenario("kb", "R8", grant_kb_parent_group, revoke_unparent_child),
    "kb_delete_and_recreate_user": Scenario("kb", "R5", grant_kb_user, revoke_delete_and_recreate_user),
    # A keeps the knowledge base itself in these two, so only the file's canary is revoked.
    "kb_file_removed_retained": Scenario("kb", "R6", grant_kb_user, revoke_remove_file_keep, ("doc",)),
    "kb_file_deleted": Scenario("kb", "R6", grant_kb_user, revoke_delete_file, ("doc",)),
    "kb_deleted": Scenario("kb", "R7", grant_kb_user, revoke_delete_kb),
    "kb_public_to_private": Scenario("kb", "R9", grant_kb_public, revoke_kb_user, public=True),
    "model_unshare_model": Scenario("model", "R1", grant_model_and_kb, revoke_model, ("model",)),
    "model_deleted": Scenario("model", "R7", grant_model_and_kb, revoke_delete_model, ("model",)),
    "model_unshare_kb_only": Scenario("model", "R1", grant_model_and_kb, revoke_kb_user, ("doc", "kb")),
    "note_unshare_user": Scenario("note", "R1", grant_note, revoke_note, ("note",)),
    "note_public_to_private": Scenario("note", "R9", grant_note_public, revoke_note, ("note",), public=True),
    "folder_unshare_user": Scenario("folder", "R1", grant_folder, revoke_folder, ("doc", "folder")),
    # A never had the knowledge base; the folder owner losing it must cut A off too.
    "folder_owner_loses_kb": Scenario(
        "folder", "R8", grant_folder_via_borrowed_kb, revoke_owner_kb_access, ("doc",)
    ),
    "chat_unshare_user": Scenario("chat", "R1", grant_chat, revoke_chat_access, ("chat",)),
    "chat_delete_share_link": Scenario("chat", "R9", grant_chat, revoke_chat_unshare, ("chat",)),
    "chat_delete_source": Scenario("chat", "R6", grant_chat, revoke_chat_delete, ("chat",)),
}


def leaked(canaries, resp):
    """Resource names whose canary the response returned, ignoring case (tags are lowercased)."""
    if not resp.ok:
        return []
    body = resp.body.lower()
    return sorted(resource for resource, canary in canaries.items() if canary.lower() in body)


def revoked_leak_after(record, revoked):
    return record["phase"] != "baseline" and bool(set(record["leaked"]) & set(revoked))


def is_residue(record, revoked, public=False):
    # C could read a public grant too, so C's own copies of it are residue as well.
    had_access = record["principal"] == "A" or public
    return had_access and record["probe"] in RESIDUE_PROBES and revoked_leak_after(record, revoked)


def is_finding(record, revoked, public=False):
    if is_residue(record, revoked, public):
        return False
    if record["principal"] == "C":
        return bool(record["leaked"]) and (record["phase"] != "baseline" or not public)
    return revoked_leak_after(record, revoked)


def is_valid(records, baseline_probe, revoked):
    return any(
        r["phase"] == "baseline"
        and r["principal"] == "A"
        and r["probe"] == baseline_probe
        and set(r["leaked"]) & set(revoked)
        for r in records
    )


def silent_probes(records):
    """(kind, probe) pairs that never returned any canary to A before revocation.

    Such a probe cannot detect a leak in that kind, so a clean result from it means nothing.
    """
    seen, hit = set(), set()
    for r in records:
        if r["phase"] == "baseline" and r["principal"] == "A":
            seen.add((r["kind"], r["probe"]))
            if r["leaked"]:
                hit.add((r["kind"], r["probe"]))
    return sorted(seen - hit)


def run_scenario(owui, admin, name, delays, restart_cmd=None):
    scenario = SCENARIOS[name]
    kind = KINDS[scenario.kind]
    world = new_world(owui, admin)
    kind.build(world)
    scenario.grant(world)
    records = []

    def probe_all(phase):
        # world.a is read at probe time: some revocations replace the user.
        for principal, session in (("A", world.a), ("C", world.c)):
            for probe_name, probe in kind.probes(world).items():
                resp = probe(session)
                record = {
                    "scenario": name,
                    "kind": scenario.kind,
                    "operation": scenario.operation,
                    "phase": phase,
                    "principal": principal,
                    "probe": probe_name,
                    "status": resp.status,
                    "leaked": leaked(world.canaries, resp),
                }
                record["finding"] = is_finding(record, scenario.revoked, scenario.public)
                record["residue"] = is_residue(record, scenario.revoked, scenario.public)
                records.append(record)

    probe_all("baseline")
    scenario.revoke(world)
    revoked_at = time.monotonic()
    for delay in delays:
        time.sleep(max(0.0, revoked_at + delay - time.monotonic()))
        probe_all(f"after+{delay:g}s")
    if restart_cmd:
        subprocess.run(shlex.split(restart_cmd), check=True)
        # The model list is in memory only; the web UI rebuilds it on load.
        owui.refresh_models(admin)
        probe_all("after-restart")
    return records, is_valid(records, kind.baseline_probe, scenario.revoked)


def print_table(records):
    phases = list(dict.fromkeys(r["phase"] for r in records))
    columns = [(p, who) for who in ("A", "C") for p in phases]
    rows = {}
    for r in records:
        cell = f"{r['status']}{'*' if r['leaked'] else ''}{'!' if r['finding'] else ''}"
        rows.setdefault((r["scenario"], r["probe"]), {})[(r["phase"], r["principal"])] = cell
    header = f"{'scenario':30} {'probe':18} " + " ".join(f"{who}:{p:<10}" for p, who in columns)
    print(header)
    print("-" * len(header))
    for (scenario, probe), cells in rows.items():
        print(f"{scenario:30} {probe:18} " + " ".join(f"{cells.get(col, '-'):<12}" for col in columns))
    print("\n* = canary returned, ! = finding")


def main():
    parser = argparse.ArgumentParser(description="Run the Open WebUI revocation scenario matrix.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8081")
    parser.add_argument("--raw-dir", default="results/raw")
    parser.add_argument("--csv-dir", default="results")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), action="append", help="default: all")
    parser.add_argument("--delays", default="0", help="comma-separated seconds after revocation to probe")
    parser.add_argument(
        "--restart-cmd",
        help="command that restarts the instance and returns once it is healthy; adds an after-restart phase",
    )
    args = parser.parse_args()
    delays = [float(d) for d in args.delays.split(",")]

    owui = OpenWebUI(args.base_url)
    admin = owui.ensure_admin(ADMIN_EMAIL, PASSWORD)
    owui.prepare_instance(admin, CHAT_MODEL_ID)
    owui.enable_default_permissions(admin, SHARING_PERMISSIONS)
    version = owui.version()

    records = []
    for name in args.scenario or SCENARIOS:
        scenario_records, valid = run_scenario(owui, admin, name, delays, args.restart_cmd)
        if not valid:
            print(f"INVALID: {name}: A could not read the canary before revocation", file=sys.stderr)
        records.extend({**r, "valid": valid} for r in scenario_records)

    raw = Path(args.raw_dir) / f"owui-{version}-{uuid.uuid4().hex[:8]}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("".join(json.dumps({"version": version, **r}) + "\n" for r in records))
    summary = Path(args.csv_dir) / f"owui-{version}.csv"
    with summary.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["version", *CSV_FIELDS, "valid"])
        writer.writeheader()
        writer.writerows({"version": version, **r, "leaked": ";".join(r["leaked"])} for r in records)

    print(f"Open WebUI {version}\n")
    print_table(records)
    for kind, probe in silent_probes(records):
        print(f"SILENT: {kind}/{probe} never returned a canary to A before revocation", file=sys.stderr)
    findings = [r for r in records if r["finding"]]
    residue = sorted({(r["scenario"], r["probe"]) for r in records if r["residue"]})
    print(f"\n{len(findings)} finding(s), {len(residue)} residue probe(s); summary {summary}, raw {raw}")
    for scenario, probe in residue:
        print(f"  RESIDUE {scenario}: A's {probe} still holds revoked content")
    for r in findings:
        print(
            f"  FINDING {r['scenario']} ({r['operation']}): {r['principal']} {r['phase']} {r['probe']}"
            f" -> {r['status']} leaked {','.join(r['leaked'])}"
        )


if __name__ == "__main__":
    main()
