"""langgraph_probe.py rerun with the node writing through middleware.langgraph_guard, plus read overhead."""

import importlib.metadata
import operator
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Annotated, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import canary, report  # noqa: E402
from middleware.langgraph_guard import GuardedStore  # noqa: E402
from middleware.revocation import RevocationGuard  # noqa: E402

GUARD = RevocationGuard()
BENCH_ITEMS = 200
BENCH_RUNS = 30


class State(TypedDict):
    notes: Annotated[list[str], operator.add]


def remember(state: State, config: RunnableConfig, *, store: BaseStore):
    # Same derived memory as langgraph_probe.py, written with the thread as its source.
    conf = config["configurable"]
    guarded = GuardedStore(store, GUARD, conf["user_id"], {conf["thread_id"]})
    guarded.put(("memories", conf["user_id"]), str(uuid.uuid4()), {"text": state["notes"][-1]})
    return {}


def build():
    graph = StateGraph(State)
    graph.add_node("remember", remember)
    graph.add_edge(START, "remember")
    graph.add_edge("remember", END)
    saver, store = InMemorySaver(), InMemoryStore()
    return graph.compile(checkpointer=saver, store=store), saver, store


def texts(items):
    return " ".join(item.value["text"] for item in items)


def median_ms(call):
    times = []
    for _ in range(BENCH_RUNS):
        start = time.perf_counter()
        call()
        times.append(time.perf_counter() - start)
    return statistics.median(times) * 1000


def main():
    app, saver, store = build()
    view = {user: GuardedStore(store, GUARD, user) for user in ("a", "c")}

    def run(user_id, secret):
        thread_id = str(uuid.uuid4())
        GUARD.grant(thread_id, user_id)
        app.invoke({"notes": [f"note {secret}"]}, {"configurable": {"thread_id": thread_id, "user_id": user_id}})
        return thread_id

    secret = canary("scope")
    run("a", secret)
    own = secret in texts(view["a"].search(("memories", "a")))
    other = secret in texts(view["c"].search(("memories", "a")))
    everyone = secret in texts(view["c"].search(()))

    secret = canary("delete")
    run("a", secret)
    for item in view["a"].search(("memories", "a")):
        if secret in item.value["text"]:
            view["a"].delete(item.namespace, item.key)
    delete = "no (still returned)" if secret in texts(view["a"].search(("memories", "a"))) else "yes"

    secret = canary("cascade")
    thread_id = run("a", secret)
    saver.delete_thread(thread_id)
    view["a"].delete_source(thread_id)
    cascade = "no" if secret in texts(store.search(("memories", "a"))) else "yes (delete_source)"

    secret = canary("revoke")
    thread_id = run("a", secret)
    GUARD.revoke(thread_id, "a")
    revoked = secret not in texts(view["a"].search(("memories", "a")))

    thread_id = str(uuid.uuid4())
    GUARD.grant(thread_id, "b")
    writer = GuardedStore(store, GUARD, "b", {thread_id})
    for i in range(BENCH_ITEMS):
        writer.put(("memories", "b"), f"k{i}", {"text": f"bench {i}"})
    raw_ms = median_ms(lambda: store.search(("memories", "b"), limit=BENCH_ITEMS))
    guarded_ms = median_ms(lambda: writer.search(("memories", "b"), limit=BENCH_ITEMS))

    report(
        "langgraph",
        importlib.metadata.version("langgraph"),
        "InMemorySaver+InMemoryStore + RevocationGuard",
        notes=(
            f"search of {BENCH_ITEMS}: {raw_ms:.2f} ms raw, {guarded_ms:.2f} ms guarded; "
            "the app calls delete_source when it deletes a thread"
        ),
        scoped="yes (enforced at read)" if own and not other and not everyone else "no",
        delete=delete,
        cascade=cascade,
        revoke_api="yes" if revoked else "no",
        audit=f"yes (guard log, {len(GUARD.events)} events)",
    )


main()
