"""The agent loop against a fake `claude` that replays scripted event streams."""

import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))

import agent_loop  # noqa: E402

FAKE_CLAUDE = """
import json, sys
from pathlib import Path
state = Path({state!r})
calls = json.loads(state.read_text()) if state.exists() else []
calls.append(sys.argv[1:])
state.write_text(json.dumps(calls))
streams = json.loads(Path({streams!r}).read_text())
for event in streams[min(len(calls), len(streams)) - 1]:
    print(json.dumps(event), flush=True)
"""


def with_python(command):
    return [sys.executable, *command] if command[0].endswith('.py') else command


class SubprocessWithPythonScripts:
    "Windows cannot start a script by its path, so Python gets it as an argument. Other programs start as usual."

    PIPE = subprocess.PIPE
    STDOUT = subprocess.STDOUT
    TimeoutExpired = subprocess.TimeoutExpired

    @staticmethod
    def Popen(command, **options):
        return subprocess.Popen(with_python(command), **options)

    @staticmethod
    def run(command, **options):
        return subprocess.run(with_python(command), **options)


def usage_event(status, five_hour, resets_at):
    return {
        'type': 'rate_limit_event',
        'rate_limit_info': {
            'status': status,
            'resetsAt': resets_at,
            'rateLimitType': 'five_hour',
            'unifiedWindows': {
                'five_hour': {'utilization': five_hour, 'resetsAt': resets_at},
                'seven_day': {'utilization': 0.1, 'resetsAt': resets_at + 86400},
            },
        },
    }


def result_event(outcome=None, is_error=False, api_error_status=None, text=''):
    event = {'type': 'result', 'is_error': is_error, 'api_error_status': api_error_status, 'result': text}
    if outcome:
        event['structured_output'] = {'outcome': outcome, 'ticket': 'T-024', 'summary': 'ok', 'tree_green': True}
    return event


@pytest.fixture
def loop_env(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_loop, 'LOG_DIR', tmp_path / 'log')
    monkeypatch.setattr(agent_loop, 'STOP_FILE', tmp_path / 'log' / 'STOP')
    monkeypatch.setattr(agent_loop, 'LOCK_FILE', tmp_path / 'log' / 'loop.lock')
    monkeypatch.setattr(agent_loop, 'RUNS_FILE', tmp_path / 'log' / 'runs.tsv')
    monkeypatch.setattr(agent_loop, 'RESET_MARGIN_SECONDS', 0)
    monkeypatch.setattr(agent_loop, 'checkout_problem', lambda: (None, ''))
    sleeps = []
    # subprocess also calls time.sleep() while it waits for a child, so only the clock of agent_loop is replaced.
    monkeypatch.setattr(agent_loop, 'time', SimpleNamespace(time=time.time, sleep=sleeps.append))
    monkeypatch.setattr(agent_loop, 'subprocess', SubprocessWithPythonScripts)
    state = tmp_path / 'calls.json'

    def make_loop(streams, *args):
        streams_file = tmp_path / 'streams.json'
        streams_file.write_text(json.dumps(streams))
        fake = tmp_path / 'claude.py'
        fake.write_text(FAKE_CLAUDE.format(state=str(state), streams=str(streams_file)))
        options = agent_loop.parse_options(['--claude-bin', str(fake), *args])
        return agent_loop.AgentLoop(options)

    def calls():
        return json.loads(state.read_text())

    return make_loop, calls, sleeps


def test_agents_run_until_no_work_is_left(loop_env):
    make_loop, calls, _ = loop_env
    soon = int(time.time()) + 3600
    loop = make_loop(
        [
            [usage_event('allowed', 0.2, soon), result_event()],
            [usage_event('allowed', 0.3, soon), result_event('done')],
            [usage_event('allowed', 0.4, soon), result_event('no_work')],
        ]
    )

    assert loop.run() == 0
    assert len(calls()) == 3
    assert loop.agents_started == 2


def test_an_agent_that_hits_the_limit_is_resumed_in_the_same_session(loop_env, monkeypatch):
    make_loop, calls, _ = loop_env
    reset = int(time.time()) + 2
    loop = make_loop(
        [
            [usage_event('allowed', 0.2, reset), result_event()],
            [usage_event('rejected', 1.0, reset), result_event(is_error=True, api_error_status=429, text='limit')],
            [usage_event('allowed', 0.0, reset + 18000), result_event('done')],
        ],
        '--max-agents',
        '1',
    )
    monkeypatch.setattr(agent_loop.time, 'time', lambda: reset + 1)

    assert loop.run() == 0
    first, resumed = calls()[1], calls()[2]
    session = first[first.index('--session-id') + 1]
    assert resumed[resumed.index('--resume') + 1] == session


def test_no_agent_starts_above_the_five_hour_threshold(loop_env, monkeypatch):
    make_loop, calls, sleeps = loop_env
    now = int(time.time())
    loop = make_loop(
        [
            [usage_event('allowed', 0.95, now + 600), result_event()],
            [usage_event('allowed', 0.0, now + 18600), result_event()],
            [usage_event('allowed', 0.1, now + 18600), result_event('no_work')],
        ]
    )
    monkeypatch.setattr(agent_loop.time, 'time', lambda: now)

    assert loop.run() == 0
    assert sum(sleeps) == pytest.approx(600, abs=2)
    assert len(calls()) == 3


def test_stop_file_ends_the_loop_before_the_next_agent(loop_env):
    make_loop, calls, _ = loop_env
    soon = int(time.time()) + 3600
    loop = make_loop([[usage_event('allowed', 0.2, soon), result_event('done')]])
    agent_loop.STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    agent_loop.STOP_FILE.touch()

    with pytest.raises(agent_loop.Stopped):
        loop.run()
    assert list(agent_loop.LOG_DIR.glob('*.jsonl')) == []


def test_an_unhealthy_checkout_gets_one_repair_agent_then_the_loop_stops(loop_env, monkeypatch):
    make_loop, calls, _ = loop_env
    soon = int(time.time()) + 3600
    monkeypatch.setattr(agent_loop, 'checkout_problem', lambda: ('the quality gate is red', 'FAILED test_x'))
    monkeypatch.setattr(agent_loop, 'current_branch', lambda: 'main')
    loop = make_loop(
        [
            [usage_event('allowed', 0.2, soon), result_event()],
            [usage_event('allowed', 0.3, soon), result_event('done')],
            [usage_event('allowed', 0.3, soon), result_event('done')],
        ]
    )

    assert loop.run() == 1
    repair_prompt = calls()[2][calls()[2].index('-p') + 1]
    assert 'FAILED test_x' in repair_prompt
