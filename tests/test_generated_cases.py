import json
import pytest
from patchsmith_plugin import loop
from patchsmith_plugin.tools import Session
from test_loop import test_command


@pytest.mark.parametrize('payload', [None, {}, {'input': 'x', 'expected': '2', 'command': 'bad'}, {'input': [], 'expected': '2'}, {'input': 'x' * 4097, 'expected': '2'}])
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
