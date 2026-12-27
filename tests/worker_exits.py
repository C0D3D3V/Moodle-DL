"""Pytest plugin: a test worker that does not end normally turns the run red. pytest-xdist itself ignores that.

pytest-xdist kills a worker that still runs 10 seconds after its last test; that is red too.
"""

import pytest

_workers = []
_problems = {}


def pytest_testnodeready(node):
    _workers.append(node)


def pytest_testnodedown(node, error):
    if error:
        _problems[node.gateway.id] = error


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session):
    # pytest-xdist waits in its own hook until all workers have ended.
    result = yield
    for worker in _workers:
        # execnet has no public way to the exit status.
        exit_status = worker.gateway._io.popen.returncode
        if exit_status != 0:
            _problems.setdefault(worker.gateway.id, f'exit status {exit_status}')
    if _problems:
        details = ', '.join(f'{worker_id} ({problem})' for worker_id, problem in _problems.items())
        print(f'\nTest workers that did not end normally: {details}')
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    return result
