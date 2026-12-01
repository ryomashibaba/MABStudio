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
def reject_unhandled_modal_dialogs(monkeypatch):
    """Automated GUI tests must explicitly supply any expected dialog response.

    Unexpected dialogs are failures, never implicit Yes/OK and never a
    blocking desktop window on CI. Production Tk behavior is not changed.
    """
    from tkinter import commondialog, simpledialog

    def unexpected_common(self, *args, **kwargs):
        pytest.fail('Unexpected modal dialog: ' + type(self).__name__ +
                    ' ' + repr(getattr(self, 'options', {}))[:400])

    def unexpected_simple(self, *args, **kwargs):
        pytest.fail('Unexpected input dialog: ' + type(self).__name__)

    monkeypatch.setattr(commondialog.Dialog, 'show', unexpected_common)
    monkeypatch.setattr(simpledialog.Dialog, '__init__', unexpected_simple)
