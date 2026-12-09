"""Run every framework probe in its own venv and write results/framework-gap.csv."""

import csv
import json
import subprocess
import sys
from pathlib import Path

from common import COLUMNS

ROOT = Path(__file__).resolve().parent.parent
PROBES = (
    ("adk", "adk_probe.py"),
    ("langgraph", "langgraph_probe.py"),
    ("langgraph", "langgraph_guarded_probe.py"),
    ("openai-agents", "openai_agents_probe.py"),
    ("mem0", "mem0_probe.py"),
    ("mem0", "mem0_guarded_probe.py"),
    ("crewai", "crewai_probe.py"),
    ("strands", "strands_probe.py"),
    ("semantic-kernel", "semantic_kernel_probe.py"),
)
FIELDS = ("framework", "version", "backend", *COLUMNS, "notes")


def run(venv, script):
    python = ROOT / "envs" / f"fw-{venv}" / "bin" / "python"
    done = subprocess.run(
        [str(python), str(ROOT / "frameworks" / script)], capture_output=True, text=True, timeout=600
    )
    if done.returncode != 0:
        raise RuntimeError(f"{script} failed:\n{done.stderr[-2000:]}")
    return [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]


def main():
    rows = [row for venv, script in PROBES for row in run(venv, script)]
    out = ROOT / "results" / "framework-gap.csv"
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(" | ".join(str(row[k]) for k in FIELDS[:-1]))
    print(f"{len(rows)} row(s) -> {out.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
