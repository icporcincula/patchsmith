import io
import json
from urllib.error import HTTPError

from llm import recover_harmony_finish


def err(message, code=500):
    body = json.dumps({"error": {"code": code, "message": message, "type": "server_error"}}).encode()
    return HTTPError("http://x/v1/chat/completions", code, "err", {}, io.BytesIO(body))


def test_recovers_final_channel_finish():
    msg = ('Failed to parse input at pos 112: <|channel|>final <|constrain|>finish<|message|>'
           '{"status":"done","note":"All tests now pass."}')
    out = recover_harmony_finish(err(msg))
    call = out["tool_calls"][0]["function"]
    assert call["name"] == "finish"
    assert json.loads(call["arguments"]) == {"status": "done", "note": "All tests now pass."}


def test_recovers_double_constrain():
    msg = ('Failed to parse input at pos 114: <|channel|>final <|constrain|>finish<|constrain|>json<|message|>'
           '{"status":"done","note":"ok"}')
    assert recover_harmony_finish(err(msg)) is not None


def test_other_errors_not_recovered():
    assert recover_harmony_finish(err("Failed to parse input at pos 1: garbage")) is None
    assert recover_harmony_finish(err("x", code=400)) is None
