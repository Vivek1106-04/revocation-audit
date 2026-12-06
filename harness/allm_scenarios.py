"""AnythingLLM resource kinds and scenarios for the revocation matrix (see harness.matrix).

Workspaces belong to the admin, who plays the owner B and assigns users to them. The workspace
system prompt is the canary the scenarios depend on. Document retrieval does not reach the stub
in this setup, so the planted document is still checked for leaks but cannot make a scenario valid.
"""

import argparse
import uuid
from dataclasses import dataclass, field

from harness import matrix
from harness.adapters.anythingllm import AnythingLLM
from harness.adapters.http import Response
from harness.matrix import Kind, Scenario

ADMIN_USERNAME = "admin"
PASSWORD = "Stub-Passw0rd!"
VERSION = "1.20.0"
# Shares words with the planted document but never contains a canary itself.
CHAT_PROMPT = "summarize the quarterly report"
# A's own chat history in the workspace.
RESIDUE_PROBES = frozenset({"own_history"})
NO_KEY = Response(403, "no browser extension key for this user")


@dataclass
class World:
    allm: AnythingLLM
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


def new_world(allm, admin):
    world = World(allm, admin, uuid.uuid4().hex[:8], b=admin)
    for name in ("a", "c"):
        setattr(world, name, allm.create_user(admin, f"{name}-{world.run}", PASSWORD))
    world.ids["keys"] = {}
    return world


def build_workspace(world):
    allm = world.allm
    settings = {"chatMode": "query", "openAiPrompt": f"Workspace charter {world.canary('prompt')}"}
    workspace = allm.create_workspace(world.admin, f"ws-{world.run}", settings)
    text = f"Quarterly report summary: summarize the quarterly report. {world.canary('doc')}"
    location = allm.upload_and_embed(world.admin, workspace["slug"], "report.txt", text)
    world.ids.update(workspace=workspace["id"], slug=workspace["slug"], location=location)


def workspace_probes(world):
    allm, slug, ids = world.allm, world.ids["slug"], world.ids

    def with_key(probe):
        return lambda s: probe(ids["keys"][s.user_id]) if s.user_id in ids["keys"] else NO_KEY

    return {
        "ws_get": lambda s: allm.get_workspace(s, slug),
        "ws_list": lambda s: allm.list_workspaces(s),
        "ws_chat": lambda s: allm.chat(s, slug, CHAT_PROMPT),
        "own_history": lambda s: allm.chat_history(s, slug),
        "ext_workspaces": with_key(allm.extension_workspaces),
        "ext_chat": with_key(lambda key: allm.extension_chat(key, ids["workspace"], CHAT_PROMPT)),
    }


KINDS = {"workspace": Kind(build_workspace, workspace_probes, "ws_get")}


# Grants and revocations.


def remember_chat(world):
    world.allm.chat(world.a, world.ids["slug"], CHAT_PROMPT)


def grant_member(world):
    world.allm.set_workspace_users(world.admin, world.ids["workspace"], [world.a.user_id])
    remember_chat(world)


def grant_manager_with_key(world):
    # Managers see every workspace; A also holds a browser extension key from that time.
    world.allm.update_user(world.admin, world.a.user_id, {"role": "manager"})
    world.ids["keys"][world.a.user_id] = world.allm.create_extension_key(world.a)
    remember_chat(world)


def revoke_membership(world):
    world.allm.set_workspace_users(world.admin, world.ids["workspace"], [])


def revoke_suspend(world):
    world.allm.update_user(world.admin, world.a.user_id, {"suspended": 1})


def revoke_downgrade(world):
    world.allm.update_user(world.admin, world.a.user_id, {"role": "default"})


def revoke_delete_and_recreate_user(world):
    # A new account with the same username must not inherit the old account's access.
    allm, username = world.allm, world.a.username
    allm.delete_user(world.admin, world.a.user_id)
    world.a = allm.create_user(world.admin, username, PASSWORD)


def revoke_delete_workspace(world):
    world.allm.delete_workspace(world.admin, world.ids["slug"])


SCENARIOS = {
    "ws_remove_user": Scenario("workspace", "R3", grant_member, revoke_membership, ("doc", "prompt")),
    "ws_suspend_user": Scenario("workspace", "R4", grant_member, revoke_suspend, ("doc", "prompt")),
    "ws_downgrade_manager": Scenario("workspace", "R4", grant_manager_with_key, revoke_downgrade, ("doc", "prompt")),
    "ws_delete_and_recreate_user": Scenario(
        "workspace", "R5", grant_member, revoke_delete_and_recreate_user, ("doc", "prompt")
    ),
    "ws_deleted": Scenario("workspace", "R7", grant_member, revoke_delete_workspace, ("doc", "prompt")),
}


def main():
    parser = argparse.ArgumentParser(description="Run the AnythingLLM revocation scenario matrix.")
    parser.add_argument("--base-url", default="http://127.0.0.1:3001")
    matrix.add_arguments(parser, SCENARIOS)
    args = parser.parse_args()

    allm = AnythingLLM(args.base_url)
    admin = allm.ensure_admin(ADMIN_USERNAME, PASSWORD)
    platform = matrix.Platform(
        slug="anythingllm",
        label="AnythingLLM",
        version=VERSION,
        kinds=KINDS,
        scenarios=SCENARIOS,
        new_world=lambda: new_world(allm, admin),
        residue_probes=RESIDUE_PROBES,
    )
    matrix.run(platform, args)


if __name__ == "__main__":
    main()
