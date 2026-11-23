"""Starts the JSON-RPC server with a fake model provider, for test_rpc.py."""
import helpers  # noqa: F401 - sets up the import path
from helpers import FakeProvider, smart_responder

from velora import llm, rpc

# `initialize` normally builds the provider from the environment; keep the fake instead.
llm.configure_from_env = lambda model=None, **kwargs: llm.configure(FakeProvider(smart_responder))
rpc.serve_stdio()
