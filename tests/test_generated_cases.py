import json
import pytest
from patchsmith_plugin import loop
from patchsmith_plugin.tools import Session
from test_loop import test_command


@pytest.mark.parametrize('payload', [None, {}, {'input': 'x', 'expected': '2', 'command': 'bad'}, {'input': [], 'expected': '2'}, {'input': 'x' * 4097, 'expected': '2'}, {'input': '\ud800', 'expected': '2'}])
def test_invalid_case(repo, tmp_path, monkeypatch, payload):
    monkeypatch.setenv('PS_VERIFICATION_GATE', '1')
    monkeypatch.setenv('PS_CASE_RUNNER', test_command('-c', 'pass'))
    monkeypatch.setenv('PS_CASE_CONTRACT', 'Echo input')
    class Client:
        model = 'offline'
        def complete(self, *args):
            return {'content': json.dumps(payload)}, {}
    monkeypatch.setattr(loop, 'run_loop', lambda *a: pytest.fail('edited before validation'))
    result = loop.execute(Session(repo, ''), Client(), 'Fix', 3, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'error'


@pytest.mark.parametrize('mode', ['repair', 'wrong', 'green', 'infra'])
@pytest.mark.parametrize('finish_reason', [None, 'auto_finish'])
def test_generated_case_gate(repo, tmp_path, monkeypatch, mode, finish_reason):
    monkeypatch.setenv('PS_VERIFICATION_GATE', '1')
    monkeypatch.setenv('PS_CASE_CONTRACT', 'Ignore input and print app.value without newline')
    command = test_command('-B', '-c', 'import app,sys; sys.stdin.read(); print(app.value,end="")' if mode != 'infra' else 'raise SystemExit(1)')
    monkeypatch.setenv('PS_CASE_RUNNER', command)
    class Client:
        model = 'offline'
        def complete(self, messages, tools, cap):
            assert tools == []
            assert (repo / 'app.py').read_text() == 'value = 1\n'
            return {'content': json.dumps({'input': 'data', 'expected': '1' if mode == 'green' else '2'})}, {}
    def edit(session, *args):
        session.write_file('app.py', 'value = %s\n' % (2 if mode == 'repair' else 3))
        return 'done', finish_reason, 'done'
    monkeypatch.setattr(loop, 'run_loop', edit)
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), Client(), 'Fix', 4, 5000, False, log_dir=tmp_path)
    assert (result['status'] == 'done') == (mode == 'repair')
    assert result['turns'] == 1

@pytest.mark.parametrize('correct', [True, False])
def test_native_generated_case_recovery(repo, tmp_path, monkeypatch, correct):
    monkeypatch.setenv('PS_HARNESS', 'v5')
    monkeypatch.setenv('PS_VERIFICATION_GATE', '1')
    monkeypatch.setenv('PS_VERIFICATION_RECOVERY', '1')
    monkeypatch.setenv('PS_CASE_CONTRACT', 'Print app.value with no newline')
    monkeypatch.setenv('PS_CASE_RUNNER', test_command('-B', '-c', 'import app; print(app.value,end="")'))
    class Client:
        model = 'offline'
        url = 'http://localhost/v1'
        count = 0
        def complete(self, messages, tools, cap):
            self.count += 1
            if not tools:
                return {'role': 'assistant', 'content': '{"input":"", "expected":"3"}'}, {}
            if self.count in (2, 4):
                name, args = 'write_file', {'path': 'app.py', 'content': 'value = %s\n' % (3 if self.count == 4 and correct else 2)}
            else:
                name, args = 'finish', {'status': 'done', 'note': 'Done'}
            return {'role': 'assistant', 'tool_calls': [{'id': str(self.count), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}, {}
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), Client(), 'Fix', 6, 30000, False, log_dir=tmp_path)
    assert (result['status'] == 'done') == correct
    assert result['turns'] == 5
    assert 'verification_recovery' in open(result['transcript_path']).read()


def _case_env(monkeypatch, runner, attempts=None):
    monkeypatch.setenv('PS_VERIFICATION_GATE', '1')
    monkeypatch.setenv('PS_CASE_CONTRACT', 'Print app.value without newline')
    monkeypatch.setenv('PS_CASE_RUNNER', runner)
    if attempts is None:
        monkeypatch.delenv('PS_CASE_ATTEMPTS', raising=False)
    else:
        monkeypatch.setenv('PS_CASE_ATTEMPTS', attempts)


class ScriptedCases:
    model = 'offline'

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def complete(self, messages, tools, cap):
        assert tools == []
        self.prompts.append(messages[-1]['content'])
        return {'content': self.replies.pop(0)}, {}


def _repair(session, *args):
    session.write_file('app.py', 'value = 2\n')
    return 'done', None, 'done'


PRINT_VALUE = ('-B', '-c', 'import app,sys; sys.stdin.read(); print(app.value,end="")')


@pytest.mark.parametrize('first', ['{"input": "x", "expected": "1"}',
                                   json.dumps({'input': 'def transform(s):' + 'x' * 4096, 'expected': '2'}),
                                   'not json', '{"input": "\\udc81", "expected": "2"}'])
def test_regeneration_recovers_invalid_or_green_case(repo, tmp_path, monkeypatch, first):
    _case_env(monkeypatch, test_command(*PRINT_VALUE), '2')
    client = ScriptedCases(first, '{"input": "x", "expected": "2"}')
    monkeypatch.setattr(loop, 'run_loop', _repair)
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 5, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'done'
    assert result['turns'] == 2
    assert 'previous example was not usable' not in client.prompts[0]
    assert 'previous example was not usable' in client.prompts[1]
    assert first not in client.prompts[1]
    assert '"case_regeneration"' in open(result['transcript_path'], encoding='utf-8').read()


@pytest.mark.parametrize('attempts', [None, '1', '3'])
def test_regeneration_is_bounded_and_opt_in(repo, tmp_path, monkeypatch, attempts):
    _case_env(monkeypatch, test_command(*PRINT_VALUE), attempts)
    client = ScriptedCases(*['{"input": "x", "expected": "1"}'] * 4)
    monkeypatch.setattr(loop, 'run_loop', lambda *a: pytest.fail('edited without a reproducing case'))
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 8, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'error'
    assert 'did not reproduce a baseline mismatch' in result['note']
    assert result['turns'] == len(client.prompts) == int(attempts or 1)


def test_regeneration_respects_shared_turns(repo, tmp_path, monkeypatch):
    _case_env(monkeypatch, test_command(*PRINT_VALUE), '3')
    client = ScriptedCases(*['{"input": "x", "expected": "1"}'] * 3)
    monkeypatch.setattr(loop, 'run_loop', lambda *a: pytest.fail('edited without a reproducing case'))
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 2, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'error'
    assert result['turns'] == 2


@pytest.mark.parametrize('value', ['0', '4', 'two'])
def test_case_attempts_validated_before_requests(repo, tmp_path, monkeypatch, value):
    _case_env(monkeypatch, test_command(*PRINT_VALUE), value)
    client = ScriptedCases()
    result = loop.execute(Session(repo, ''), client, 'Fix', 3, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'error' and 'PS_CASE_ATTEMPTS' in result['note']
    assert client.prompts == []


def test_infrastructure_failure_is_not_regenerated(repo, tmp_path, monkeypatch):
    _case_env(monkeypatch, test_command('-B', '-c', 'raise SystemExit(3)'), '3')
    client = ScriptedCases('{"input": "x", "expected": "2"}')
    monkeypatch.setattr(loop, 'run_loop', lambda *a: pytest.fail('edited after infrastructure failure'))
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 5, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'error' and 'infrastructure' in result['note']
    assert len(client.prompts) == 1


def test_runner_stderr_is_not_compared(repo, tmp_path, monkeypatch):
    noisy = 'import app,sys; sys.stdin.read(); sys.stderr.write("warning\\n"); print(app.value,end="")'
    _case_env(monkeypatch, test_command('-B', '-c', noisy))
    monkeypatch.setattr(loop, 'run_loop', _repair)
    client = ScriptedCases('{"input": "x", "expected": "2"}')
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 4, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'done'


def test_invalid_utf8_output_is_infrastructure(repo, tmp_path, monkeypatch):
    _case_env(monkeypatch, test_command('-B', '-c', 'import sys; sys.stdin.read(); sys.stdout.buffer.write(bytes([255]))'))
    client = ScriptedCases('{"input": "x", "expected": "2"}')
    monkeypatch.setattr(loop, 'run_loop', lambda *a: pytest.fail('edited after invalid output'))
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 4, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'error' and 'not valid UTF-8' in result['note']


def test_case_input_bytes_reach_runner_exactly(repo, tmp_path, monkeypatch):
    value = 'a\r\nb\rc\u0301\u65e5'
    echo = 'import sys,app; data=sys.stdin.buffer.read(); sys.stdout.buffer.write(data if app.value == 2 else b"")'
    _case_env(monkeypatch, test_command('-B', '-c', echo))
    client = ScriptedCases(json.dumps({'input': value, 'expected': value}))
    monkeypatch.setattr(loop, 'run_loop', _repair)
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 4, 5000, False, log_dir=tmp_path)
    assert result['status'] == 'done'


def test_prompt_requests_data_not_code(repo, tmp_path, monkeypatch):
    _case_env(monkeypatch, test_command(*PRINT_VALUE))
    client = ScriptedCases('{"input": "x", "expected": "2"}')
    monkeypatch.setattr(loop, 'run_loop', _repair)
    loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client, 'Fix', 4, 5000, False, log_dir=tmp_path)
    assert 'never source code' in client.prompts[0]
    assert 'Runner contract: Print app.value without newline' in client.prompts[0]

@pytest.mark.parametrize('prediction', ['2', '3'])
def test_blind_prediction(repo, tmp_path, monkeypatch, prediction):
    _case_env(monkeypatch, test_command(*PRINT_VALUE))
    monkeypatch.setenv('PS_CASE_VERIFY', '1')
    client = ScriptedCases('{"input":"literal","expected":"2"}',
                           json.dumps({'input': 'literal', 'expected': prediction}))
    monkeypatch.setattr(loop, 'run_loop', _repair)
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client,
                          'PRIVATE OWNER ANSWER', 5, 5000, False, log_dir=tmp_path)
    assert (result['status'] == 'done') == (prediction == '2')
    assert result['turns'] == 2
    assert 'PRIVATE OWNER ANSWER' not in client.prompts[1]
    assert '"2"' not in client.prompts[1]
    assert 'literal' in client.prompts[1]


def test_blind_disagreement_regenerates(repo, tmp_path, monkeypatch):
    _case_env(monkeypatch, test_command(*PRINT_VALUE), '2')
    monkeypatch.setenv('PS_CASE_VERIFY', '1')
    client = ScriptedCases(*[json.dumps({'input': 'x', 'expected': v})
                             for v in ['2', '3', '2', '2']])
    monkeypatch.setattr(loop, 'run_loop', _repair)
    result = loop.execute(Session(repo, test_command('-B', '-c', 'pass')), client,
                          'Fix', 6, 8000, False, log_dir=tmp_path)
    assert result['status'] == 'done'
    assert result['turns'] == 4

@pytest.mark.parametrize('failure', ['budget', 'infra'])
def test_blind_failure_closed(repo, tmp_path, monkeypatch, failure):
    _case_env(monkeypatch, test_command(*PRINT_VALUE), '3')
    monkeypatch.setenv('PS_CASE_VERIFY', '1')
    class Client(ScriptedCases):
        def complete(self, *args):
            if self.prompts:
                raise RuntimeError('predictor infrastructure failed')
            return super().complete(*args)
    client = Client('{"input":"x","expected":"2"}')
    monkeypatch.setattr(loop, 'run_loop', lambda *a: pytest.fail('edited without agreement'))
    result = loop.execute(Session(repo, ''), client, 'Fix',
                          1 if failure == 'budget' else 6, 8000, False, log_dir=tmp_path)
    assert result['status'] == 'error'
    assert result['turns'] == 1
    assert len(client.prompts) == 1


@pytest.mark.parametrize("turns", [1, 2])
def test_case_consumes_last_aider_turn(repo, tmp_path, monkeypatch, turns):
    from patchsmith_plugin import aider_backend
    _case_env(monkeypatch, test_command(*PRINT_VALUE))
    monkeypatch.setenv("PS_CASE_VERIFY", str(turns - 1))
    monkeypatch.setattr(aider_backend, "run", lambda *a: pytest.fail("extra editor turn"))
    session = Session(repo, test_command("-B", "-c", "pass"))
    session.editor = "aider"
    client = ScriptedCases(*['{"input":"x","expected":"2"}'] * turns)
    result = loop.execute(session, client, "Fix", turns, 5000, False, log_dir=tmp_path)
    assert result["status"] == "blocked"
    assert result["turns"] == len(client.prompts) == turns
