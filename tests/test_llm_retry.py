"""One retry on transient server faults; real 400s and repeated faults still surface."""
import io
import json
import socket
from urllib.error import HTTPError
import pytest
from patchsmith_plugin.llm import LocalModel

OK = json.dumps({"choices": [{"message": {"role": "assistant", "content": "hi"}}], "usage": {}}).encode()


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def model(monkeypatch, outcomes):
    m = LocalModel("http://127.0.0.1:8000/v1", "x")
    calls = []

    def open_(request, timeout=None):
        calls.append(timeout)
        out = outcomes[len(calls) - 1]
        if isinstance(out, Exception):
            raise out
        return Resp(out)
    monkeypatch.setattr(m.opener, "open", open_)
    return m, calls


def err400(text):
    return HTTPError("http://x", 400, "Bad Request", {}, io.BytesIO(text.encode()))


def test_timeout_retried_once(monkeypatch):
    m, calls = model(monkeypatch, [socket.timeout("timed out"), OK])
    message, _ = m.complete([], [], 10)
    assert message["content"] == "hi" and len(calls) == 2


def test_oom_400_retried_once(monkeypatch):
    m, calls = model(monkeypatch, [err400("ExpertCache::fill_slot_queued: out of memory"), OK])
    assert m.complete([], [], 10)[0]["content"] == "hi" and len(calls) == 2


def test_real_400_not_retried(monkeypatch):
    m, calls = model(monkeypatch, [err400("invalid tool schema"), OK])
    with pytest.raises(RuntimeError):
        m.complete([], [], 10)
    assert len(calls) == 1


def test_second_failure_surfaces(monkeypatch):
    m, calls = model(monkeypatch, [socket.timeout("a"), socket.timeout("b")])
    with pytest.raises(RuntimeError):
        m.complete([], [], 10)
    assert len(calls) == 2
