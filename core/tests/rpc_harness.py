"""Starts the JSON-RPC server with a fake model provider, for test_rpc.py."""
import helpers  # noqa: F401 - sets up the import path
from helpers import FakeProvider

from velora import llm, rpc
from velora.restructure import StructurePlan


def responder(prompt, schema):
    if schema is StructurePlan:
        return {"moves": [{"source": "app.py", "destination": "src/app.py", "reason": "entry point"},
                          {"source": "lib.py", "destination": "src/lib.py", "reason": "library"}]}
    if schema is not None:
        return {"clusters": [{"name": "Structure", "items": ["messy"]}]}
    return "Fake AI text."


# `initialize` normally builds the provider from the environment; keep the fake instead.
llm.configure_from_env = lambda model=None: llm.configure(FakeProvider(responder))
rpc.serve_stdio()
