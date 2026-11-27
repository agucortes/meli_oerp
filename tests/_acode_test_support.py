"""Standalone test helpers. Never import the Odoo addon package."""
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import socket
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_pure_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'models' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture(name):
    return json.loads((ROOT / 'tests' / 'fixtures' / 'acode' / (name + '.json')).read_text())


def block_network():
    """Fail closed for requests, DNS and sockets, including non-requests clients."""
    stack = ExitStack()
    def denied(*args, **kwargs):
        raise AssertionError('External network is forbidden in ACode unit tests')
    try:
        for name in ('connect', 'connect_ex', 'sendto'):
            stack.enter_context(patch.object(socket.socket, name, denied))
        for name in ('create_connection', 'getaddrinfo'):
            stack.enter_context(patch.object(socket, name, denied))
        try:
            import requests
        except ImportError:
            pass  # Pure shipment tests need only the standard library.
        else:
            stack.enter_context(patch.object(requests.Session, 'request', denied))
        return stack
    except BaseException:
        stack.close()
        raise
