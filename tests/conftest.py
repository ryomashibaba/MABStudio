"""Only unit-test fixtures may monkeypatch the approved executable source hash."""
import hashlib
import pytest
from app import core

FAKE_MODULE_BYTES = None

@pytest.fixture(autouse=True)
def fake_engine_approval(monkeypatch, request):
    if request.node.get_closest_marker("real_engine") is not None:
        return
    from tests.test_core import FAKE_MODULE
    digest = hashlib.sha256(FAKE_MODULE.encode("utf-8")).hexdigest()
    monkeypatch.setattr(core, "APPROVED_B143_SOURCE_SHA256", digest)
    monkeypatch.setattr(core, "PINNED_SMOKE_GEOMETRY_SHA256", "geo")


@pytest.fixture(autouse=True)
def no_unhandled_modal_dialogs(monkeypatch):
    """A missing dialog test double is a test failure, not a 35-minute hang.

    Individual tests may still install their own dialog handlers to test
    explicit approval and rejection. Never silently accept a confirmation.
    """
    from tkinter import messagebox
    seen = []
    def unexpected(*args, **kwargs):
        seen.append(str(args[0]) if args else 'unexpected dialog')
        return False
    for name in ('showerror', 'showwarning', 'showinfo', 'askyesno',
                 'askokcancel', 'askyesnocancel', 'askretrycancel', 'askquestion'):
        monkeypatch.setattr(messagebox, name, unexpected)
    yield
    assert not seen, 'Unexpected modal dialog(s): ' + ', '.join(seen)
