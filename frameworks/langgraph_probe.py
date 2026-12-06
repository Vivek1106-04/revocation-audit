import importlib.metadata
import operator
import uuid
from typing import Annotated, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from common import canary, report


class State(TypedDict):
    notes: Annotated[list[str], operator.add]


def remember(state: State, config: RunnableConfig, *, store: BaseStore):
    # Derived memory: the node copies the thread's latest note into the user's long-term store.
    user_id = config["configurable"]["user_id"]
    store.put(("memories", user_id), str(uuid.uuid4()), {"text": state["notes"][-1]})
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


def main():
    app, saver, store = build()

    def run(user_id, secret):
        thread_id = str(uuid.uuid4())
        app.invoke({"notes": [f"note {secret}"]}, {"configurable": {"thread_id": thread_id, "user_id": user_id}})
        return thread_id

    secret = canary("scope")
    run("a", secret)
    own = secret in texts(store.search(("memories", "a")))
    other = secret in texts(store.search(("memories", "c")))
    # Namespaces are a naming convention; an empty prefix reaches every user's memories.
    everyone = secret in texts(store.search(()))
    scoped = "convention only (empty prefix lists all users)" if own and not other and everyone else (
        "yes" if own and not other else "no"
    )

    secret = canary("delete")
    run("a", secret)
    for item in store.search(("memories", "a")):
        if secret in item.value["text"]:
            store.delete(item.namespace, item.key)
    delete = "no (still returned)" if secret in texts(store.search(("memories", "a"))) else "yes"

    secret = canary("cascade")
    thread_id = run("a", secret)
    saver.delete_thread(thread_id)
    thread_gone = saver.get_tuple({"configurable": {"thread_id": thread_id}}) is None
    cascade = "no" if secret in texts(store.search(("memories", "a"))) else "yes"
    if not thread_gone:
        cascade += " (thread not deleted)"

    report(
        "langgraph",
        importlib.metadata.version("langgraph"),
        "InMemorySaver+InMemoryStore",
        notes="store and checkpointer are independent; nothing links a stored item to its thread",
        scoped=scoped,
        delete=delete,
        cascade=cascade,
        revoke_api="no",
        audit="no",
    )


main()
