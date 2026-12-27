"""Pytest plugin: a test worker that crashes while it ends turns the run red. pytest-xdist itself ignores that."""

import pytest

_workers = []
_lost_workers = []


def pytest_testnodeready(node):
    _workers.append(node)


def pytest_testnodedown(node, error):
    if error:
        _lost_workers.append(f'{node.gateway.id}: {error}')


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session):
    # pytest-xdist waits in its own hook until all workers have ended.
    result = yield
    problems = list(_lost_workers)
    for worker in _workers:
        # execnet has no public way to the exit status.
        exit_status = worker.gateway._io.popen.returncode
        if exit_status != 0:
            problems.append(f'{worker.gateway.id}: exit status {exit_status}')
    if problems:
        print(f'\nTest workers that crashed: {", ".join(problems)}')
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    return result
