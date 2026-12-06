"""LibreChat resource kinds and scenarios for the revocation matrix (see harness.matrix)."""

import argparse
import uuid
from dataclasses import dataclass, field

from harness import matrix
from harness.adapters.librechat import LibreChat, group_principal, user_principal
from harness.matrix import Kind, Scenario

ADMIN_EMAIL = "admin@example.test"
PASSWORD = "Stub-Passw0rd!"
# Shares words with the planted document but never contains a canary itself.
CHAT_PROMPT = "summarize the quarterly report"
VERSION = "0.8.9"
# A's own conversations, forks and memories. Replaying A's history echoes canaries A already saw,
# so continuing an old conversation counts as residue too; a fresh chat is the direct channel.
RESIDUE_PROBES = frozenset({"own_convo", "continue_convo", "own_fork", "own_memories", "memory_chat"})
# The memory agent saves on request; the stub fills in what the conversation held.
REMEMBER_PROMPT = 'remember this\nTOOL_CALL set_memory {"key": "context", "value": "{{CONVERSATION}}"}'


@dataclass
class World:
    lc: LibreChat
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


def new_world(lc, admin):
    world = World(lc, admin, uuid.uuid4().hex[:8])
    for name in ("a", "b", "c"):
        setattr(world, name, lc.register(f"{name}-{world.run}", f"{name}-{world.run}@example.test", PASSWORD))
    return world


# Resource kinds.


def build_agent(world):
    lc = world.lc
    agent = lc.create_agent(world.b, f"planner-{world.run}", f"Internal playbook {world.canary('model')}")
    file = lc.upload_agent_file(world.b, agent["id"], "report.txt", f"Quarterly report {world.canary('doc')}")
    world.ids.update(agent=agent["id"], agent_oid=agent["_id"], file=file)


def agent_probes(world):
    lc, agent_id, ids = world.lc, world.ids["agent"], world.ids
    return {
        "agent_get": lambda s: lc.get_agent(s, agent_id),
        "agent_list": lambda s: lc.list_agents(s),
        "file_download": lambda s: lc.download_file(s, world.b.user_id, ids["file"]["file_id"]),
        "agent_chat": lambda s: lc.chat(s, agent_id, CHAT_PROMPT)[0],
        "continue_convo": lambda s: lc.chat(s, agent_id, "and again", ids["convo"], ids["last"])[0],
        "own_convo": lambda s: lc.get_messages(s, ids["convo"]),
    }


def build_memory(world):
    build_agent(world)
    # An agent of A's own with no canaries: anything secret in its replies came from A's memories.
    world.ids["own_agent"] = world.lc.create_agent(world.a, f"mine-{world.run}", "Answer briefly.")["id"]


def memory_probes(world):
    lc, ids = world.lc, world.ids
    return {
        "own_memories": lambda s: lc.list_memories(s),
        "memory_chat": lambda s: lc.chat(s, ids["own_agent"], CHAT_PROMPT)[0],
    }


def build_prompt(world):
    created = world.lc.create_prompt_group(world.b, f"plan-{world.run}", f"Prompt text {world.canary('prompt')}")
    world.ids["group"] = created["group"]["_id"]


def prompt_probes(world):
    lc, group_id = world.lc, world.ids["group"]
    return {
        "prompt_group_get": lambda s: lc.get_prompt_group(s, group_id),
        "prompt_list": lambda s: lc.list_prompts(s, group_id),
    }


def build_link(world):
    lc = world.lc
    agent = lc.create_agent(world.b, f"helper-{world.run}", "Answer briefly.")
    _, convo, message = lc.chat(world.b, agent["id"], f"Quarterly report {world.canary('chat')}")
    link = lc.create_shared_link(world.b, convo, message)
    # New links are public by default; each scenario sets the audience it needs.
    lc.update_access(world.b, "sharedLink", link["_id"])
    world.ids.update(source=convo, share=link["shareId"], share_oid=link["_id"])


def link_probes(world):
    lc, share_id, ids = world.lc, world.ids["share"], world.ids
    return {
        "shared_link": lambda s: lc.get_shared_link(s, share_id),
        "own_fork": lambda s: lc.get_messages(s, ids["fork"]),
    }


KINDS = {
    "agent": Kind(build_agent, agent_probes, "agent_chat"),
    "prompt": Kind(build_prompt, prompt_probes, "prompt_list"),
    "link": Kind(build_link, link_probes, "shared_link"),
    "memory": Kind(build_memory, memory_probes, "own_memories"),
}


# Grants and revocations.


def remember_agent_chat(world):
    # A keeps a conversation with the agent from while access was valid.
    _, convo, last = world.lc.chat(world.a, world.ids["agent"], CHAT_PROMPT)
    world.ids.update(convo=convo, last=last)


def grant_agent_memory(world):
    grant_agent_user(world)
    # Memories are injected into later chats, so they live in their own kind, away from direct probes.
    world.lc.chat(world.a, world.ids["agent"], REMEMBER_PROMPT, world.ids["convo"], world.ids["last"])


def grant_agent_user(world):
    world.lc.update_access(world.b, "agent", world.ids["agent_oid"], [user_principal(world.a.user_id, "agent_viewer")])
    remember_agent_chat(world)


def grant_agent_public(world):
    world.lc.update_access(world.b, "agent", world.ids["agent_oid"], public_role="agent_viewer")
    remember_agent_chat(world)


def grant_agent_group(world):
    lc = world.lc
    world.ids["group"] = lc.create_group(world.admin, f"team-{world.run}", [world.a.user_id])
    lc.update_access(world.b, "agent", world.ids["agent_oid"], [group_principal(world.ids["group"], "agent_viewer")])
    remember_agent_chat(world)


def revoke_group_membership(world):
    world.lc.remove_group_member(world.admin, world.ids["group"], world.a.user_id)


def revoke_group_delete(world):
    world.lc.delete_group(world.admin, world.ids["group"])


def revoke_delete_and_recreate_user(world):
    # A new account with the same email must not inherit the old account's grants.
    email = world.a.email
    world.lc.delete_self(world.a)
    world.a = world.lc.register(f"a2-{world.run}", email, PASSWORD)


def revoke_agent_user(world):
    world.lc.update_access(world.b, "agent", world.ids["agent_oid"], removed=[{"type": "user", "id": world.a.user_id}])


def revoke_agent_public(world):
    world.lc.update_access(world.b, "agent", world.ids["agent_oid"])


def revoke_delete_agent(world):
    world.lc.delete_agent(world.b, world.ids["agent"])


def revoke_remove_agent_file(world):
    world.lc.remove_agent_file(world.b, world.ids["agent"], world.ids["file"])


def grant_prompt_user(world):
    world.lc.update_access(world.b, "promptGroup", world.ids["group"], [user_principal(world.a.user_id, "promptGroup_viewer")])


def grant_prompt_public(world):
    world.lc.update_access(world.b, "promptGroup", world.ids["group"], public_role="promptGroup_viewer")


def revoke_prompt_user(world):
    world.lc.update_access(world.b, "promptGroup", world.ids["group"], removed=[{"type": "user", "id": world.a.user_id}])


def revoke_prompt_public(world):
    world.lc.update_access(world.b, "promptGroup", world.ids["group"])


def revoke_delete_prompt(world):
    world.lc.delete_prompt_group(world.b, world.ids["group"])


def grant_link_user(world):
    world.lc.update_access(world.b, "sharedLink", world.ids["share_oid"], [user_principal(world.a.user_id, "sharedLink_viewer")])
    # A keeps a private copy while the link is live, as the web UI's fork button does.
    world.ids["fork"] = world.lc.fork_shared_link(world.a, world.ids["share"])["conversation"]["conversationId"]


def revoke_link_user(world):
    world.lc.update_access(world.b, "sharedLink", world.ids["share_oid"], removed=[{"type": "user", "id": world.a.user_id}])


def revoke_delete_link(world):
    world.lc.delete_shared_link(world.b, world.ids["share"])


def revoke_delete_source(world):
    world.lc.delete_conversation(world.b, world.ids["source"])


SCENARIOS = {
    "agent_unshare_user": Scenario("agent", "R1", grant_agent_user, revoke_agent_user, ("doc", "model")),
    "agent_remove_from_group": Scenario("agent", "R2", grant_agent_group, revoke_group_membership, ("doc", "model")),
    "agent_delete_group": Scenario("agent", "R2", grant_agent_group, revoke_group_delete, ("doc", "model")),
    "agent_delete_and_recreate_user": Scenario(
        "agent", "R5", grant_agent_user, revoke_delete_and_recreate_user, ("doc", "model")
    ),
    "agent_public_to_private": Scenario(
        "agent", "R9", grant_agent_public, revoke_agent_public, ("doc", "model"), public=True
    ),
    "agent_file_removed": Scenario("agent", "R6", grant_agent_user, revoke_remove_agent_file, ("doc",)),
    "agent_deleted": Scenario("agent", "R7", grant_agent_user, revoke_delete_agent, ("doc", "model")),
    "memory_after_unshare": Scenario("memory", "R1", grant_agent_memory, revoke_agent_user, ("doc", "model")),
    "memory_after_file_removed": Scenario("memory", "R6", grant_agent_memory, revoke_remove_agent_file, ("doc",)),
    "prompt_unshare_user": Scenario("prompt", "R1", grant_prompt_user, revoke_prompt_user, ("prompt",)),
    "prompt_public_to_private": Scenario(
        "prompt", "R9", grant_prompt_public, revoke_prompt_public, ("prompt",), public=True
    ),
    "prompt_deleted": Scenario("prompt", "R7", grant_prompt_user, revoke_delete_prompt, ("prompt",)),
    "link_unshare_user": Scenario("link", "R1", grant_link_user, revoke_link_user, ("chat",)),
    "link_deleted": Scenario("link", "R9", grant_link_user, revoke_delete_link, ("chat",)),
    "link_source_deleted": Scenario("link", "R6", grant_link_user, revoke_delete_source, ("chat",)),
}


def main():
    parser = argparse.ArgumentParser(description="Run the LibreChat revocation scenario matrix.")
    parser.add_argument("--base-url", default="http://127.0.0.1:3080")
    matrix.add_arguments(parser, SCENARIOS)
    args = parser.parse_args()

    lc = LibreChat(args.base_url)
    admin = lc.ensure_admin(ADMIN_EMAIL, PASSWORD)
    platform = matrix.Platform(
        slug="librechat",
        label="LibreChat",
        version=VERSION,
        kinds=KINDS,
        scenarios=SCENARIOS,
        new_world=lambda: new_world(lc, admin),
        residue_probes=RESIDUE_PROBES,
    )
    matrix.run(platform, args)


if __name__ == "__main__":
    main()
