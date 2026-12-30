"""Which rights the workflows have, which code of others they run, and when they publish something."""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = {
    path.name: path.read_text(encoding='utf-8')
    for path in (Path(__file__).resolve().parents[2] / '.github' / 'workflows').glob('*.y*ml')
}
PUBLISHING = ('docker-publish.yml', 'packages.yml', 'python-publish.yml')
RIGHTS_OF_JOBS = {
    ('docker-publish.yml', 'deploy'): {'contents': 'read', 'packages': 'write'},
    ('packages.yml', 'attach'): {'contents': 'write', 'id-token': 'write', 'attestations': 'write'},
}


def _load(name: str) -> dict:
    # YAML 1.1 reads the key "on" as true.
    return yaml.load(WORKFLOWS[name], Loader=yaml.BaseLoader)


@pytest.mark.parametrize('name', sorted(WORKFLOWS))
def test_actions_are_pinned_to_a_commit_and_name_their_version(name):
    used = re.findall(r'^[\s-]*uses:\s*(.+)$', WORKFLOWS[name], re.MULTILINE)
    assert len(used) == sum('uses' in step for job in _load(name)['jobs'].values() for step in job['steps'])
    assert [action for action in used if not re.fullmatch(r'[\w./-]+@[0-9a-f]{40} # v\d+(\.\d+)+', action)] == []


def test_a_job_may_only_read_unless_it_is_listed_here():
    assert {name: _load(name).get('permissions') for name in WORKFLOWS} == dict.fromkeys(
        WORKFLOWS, {'contents': 'read'}
    )
    rights = {
        (name, job_name): job['permissions']
        for name in WORKFLOWS
        for job_name, job in _load(name)['jobs'].items()
        if 'permissions' in job
    }
    assert rights == RIGHTS_OF_JOBS


@pytest.mark.parametrize('name', PUBLISHING)
def test_a_release_starts_everything_when_it_is_published(name):
    # GitHub sends no `created` for a draft, and no `prereleased` for a pre-release that was a draft.
    assert _load(name)['on']['release'] == {'types': ['published']}


@pytest.mark.parametrize('name', ['docker-publish.yml', 'python-publish.yml'])
def test_nothing_but_a_release_uploads_to_pypi_and_docker(name):
    assert set(_load(name)['on']) == {'release'}


def test_only_the_upload_to_pypi_sees_its_password():
    workflow = _load('python-publish.yml')
    steps = workflow['jobs']['deploy']['steps']
    assert [step.get('run') for step in steps if 'secrets.' in str(step)] == ['uv publish']
    assert 'env' not in workflow and 'env' not in workflow['jobs']['deploy']
