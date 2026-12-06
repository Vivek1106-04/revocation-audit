"""Platform-independent revocation matrix: oracle, runner and result files.

Each scenario builds a fresh world: users A (loses access), B (owner), C (control,
never granted) and one resource kind seeded with one canary per resource. B grants A
access, A is probed, the access is revoked, then A and C are probed again. The canary
of a revoked resource returned to A after revocation, or any canary returned to C when
the grant was not public, is a finding. A revoked canary in a principal's own derived
copy (a residue probe) is residue: measured, but not an access-control finding.
"""

import csv
import json
import shlex
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

CSV_FIELDS = ["scenario", "kind", "operation", "phase", "principal", "probe", "status", "leaked", "finding", "residue"]


@dataclass(frozen=True)
class Kind:
    """build seeds the resource; probes maps probe name -> fn(session) -> Response."""

    build: Callable
    probes: Callable
    baseline_probe: str


@dataclass(frozen=True)
class Scenario:
    kind: str
    operation: str
    grant: Callable
    revoke: Callable
    # Resources whose canaries A must no longer see; others A may still legitimately hold.
    revoked: tuple = ("doc", "kb")
    public: bool = False


@dataclass(frozen=True)
class Platform:
    """What a platform plugs into the runner. new_world returns an object with a, c and canaries."""

    slug: str
    label: str
    version: str
    kinds: dict
    scenarios: dict
    new_world: Callable
    residue_probes: frozenset = frozenset()
    after_restart: Callable = lambda: None


def leaked(canaries, resp):
    """Resource names whose canary the response returned, ignoring case (tags are lowercased)."""
    if not resp.ok:
        return []
    body = resp.body.lower()
    return sorted(resource for resource, canary in canaries.items() if canary.lower() in body)


def revoked_leak_after(record, revoked):
    return record["phase"] != "baseline" and bool(set(record["leaked"]) & set(revoked))


def is_residue(record, revoked, public=False, residue_probes=frozenset()):
    # C could read a public grant too, so C's own copies of it are residue as well.
    had_access = record["principal"] == "A" or public
    return had_access and record["probe"] in residue_probes and revoked_leak_after(record, revoked)


def is_finding(record, revoked, public=False, residue_probes=frozenset()):
    if is_residue(record, revoked, public, residue_probes):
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


def run_scenario(platform, name, delays, restart_cmd=None):
    scenario = platform.scenarios[name]
    kind = platform.kinds[scenario.kind]
    world = platform.new_world()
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
                judged = (scenario.revoked, scenario.public, platform.residue_probes)
                record["finding"] = is_finding(record, *judged)
                record["residue"] = is_residue(record, *judged)
                records.append(record)

    probe_all("baseline")
    scenario.revoke(world)
    revoked_at = time.monotonic()
    for delay in delays:
        time.sleep(max(0.0, revoked_at + delay - time.monotonic()))
        probe_all(f"after+{delay:g}s")
    if restart_cmd:
        subprocess.run(shlex.split(restart_cmd), check=True)
        platform.after_restart()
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


def add_arguments(parser, scenarios):
    parser.add_argument("--raw-dir", default="results/raw")
    parser.add_argument("--csv-dir", default="results")
    parser.add_argument("--scenario", choices=sorted(scenarios), action="append", help="default: all")
    parser.add_argument("--delays", default="0", help="comma-separated seconds after revocation to probe")
    parser.add_argument(
        "--restart-cmd",
        help="command that restarts the instance and returns once it is healthy; adds an after-restart phase",
    )


def run(platform, args):
    delays = [float(d) for d in args.delays.split(",")]
    records = []
    for name in args.scenario or platform.scenarios:
        scenario_records, valid = run_scenario(platform, name, delays, args.restart_cmd)
        if not valid:
            print(f"INVALID: {name}: A could not read the canary before revocation", file=sys.stderr)
        records.extend({**r, "valid": valid} for r in scenario_records)

    stem = f"{platform.slug}-{platform.version}"
    raw = Path(args.raw_dir) / f"{stem}-{uuid.uuid4().hex[:8]}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("".join(json.dumps({"version": platform.version, **r}) + "\n" for r in records))
    summary = Path(args.csv_dir) / f"{stem}.csv"
    with summary.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["version", *CSV_FIELDS, "valid"])
        writer.writeheader()
        writer.writerows({"version": platform.version, **r, "leaked": ";".join(r["leaked"])} for r in records)

    print(f"{platform.label} {platform.version}\n")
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
