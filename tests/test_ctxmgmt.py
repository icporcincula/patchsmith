import pytest

from patchsmith_plugin.ctxmgmt import ContextManager, NOTICE_PCT
from patchsmith_plugin.loop import _ctx_call


def build(turns):
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}]
    ctx = ContextManager(messages)
    for t in range(1, turns + 1):
        group = [{"role": "assistant", "content": f"a{t}", "tool_calls": [{"id": str(t)}]},
                 {"role": "tool", "tool_call_id": str(t), "content": f"[turn {t}] out{t}"}]
        messages.extend(group)
        ctx.record(t, group)
    return messages, ctx


def test_collapse_replaces_range_with_summary_and_archives():
    messages, ctx = build(5)
    out = ctx.call("collapse_events", {"start": 2, "end": 3, "summary": "explored"}, current_turn=6)
    assert out.startswith("Collapsed turns 2..3")
    assert [m["content"] for m in messages if m["role"] == "user"] == ["task", "[summary of turns 2..3] explored"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "user", "assistant", "tool", "assistant", "tool"]
    assert "out2" in ctx.call("retrieve_event", {"turn": 2}, current_turn=6)
    assert ctx.stats == {"collapses": 1, "retrievals": 1, "errors": 0}


def test_summary_sits_where_the_first_collapsed_turn_was():
    messages, ctx = build(4)
    ctx.call("collapse_events", {"start": 1, "end": 2, "summary": "x"}, current_turn=5)
    assert messages[2]["content"].startswith("[summary of turns 1..2]")
    assert messages[3]["content"] == "a3"


@pytest.mark.parametrize("start,end", [(0, 2), (3, 2), (2, 6), (5, 9)])
def test_bad_ranges_are_refused_and_change_nothing(start, end):
    messages, ctx = build(5)
    before = list(messages)
    out = ctx.call("collapse_events", {"start": start, "end": end, "summary": "x"}, current_turn=6 if end < 6 else 6)
    assert out.startswith("ERROR")
    assert messages == before


def test_current_turn_cannot_be_collapsed_and_double_collapse_errors():
    messages, ctx = build(3)
    assert ctx.call("collapse_events", {"start": 1, "end": 3, "summary": "x"}, current_turn=3).startswith("ERROR")
    ctx.call("collapse_events", {"start": 1, "end": 2, "summary": "x"}, current_turn=4)
    assert ctx.call("collapse_events", {"start": 1, "end": 2, "summary": "y"}, current_turn=4).startswith("ERROR")


def test_empty_or_oversized_summary_refused_and_unknown_retrieve():
    _, ctx = build(3)
    assert ctx.call("collapse_events", {"start": 1, "end": 1, "summary": "  "}, current_turn=4).startswith("ERROR")
    assert ctx.call("collapse_events", {"start": 1, "end": 1, "summary": "x" * 2001}, current_turn=4).startswith("ERROR")
    assert ctx.call("retrieve_event", {"turn": 1}, current_turn=4).startswith("ERROR")


def test_status_line_warns_only_at_threshold():
    assert "PRESSURE" not in ContextManager.status(8000, 10000)
    assert "[context 8000/10000 tokens, 80%]" in ContextManager.status(8000, 10000)
    assert "PRESSURE" in ContextManager.status(NOTICE_PCT * 100, 10000)


def test_ctx_call_validates_arguments():
    _, ctx = build(3)
    call = lambda name, args: {"function": {"name": name, "arguments": args}}
    assert _ctx_call(ctx, call("collapse_events", "{not json"), 4).startswith("ERROR")
    assert _ctx_call(ctx, call("collapse_events", '{"start": "1", "end": 1, "summary": "x"}'), 4).startswith("ERROR")
    assert _ctx_call(ctx, call("collapse_events", '{"start": 1, "end": 1, "summary": "x", "extra": 1}'), 4).startswith("ERROR")
    assert _ctx_call(ctx, call("collapse_events", '{"start": 1, "end": 1, "summary": "x"}'), 4).startswith("Collapsed")
