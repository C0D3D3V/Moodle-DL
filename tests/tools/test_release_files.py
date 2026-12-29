"""What a release gets beside the source code, and that only one job of the workflow may write."""

import fnmatch
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
LINUX = 'Moodle-DL-Linux-x86_64.AppImage'
MACOS = 'Moodle-DL-macOS.dmg'
WINDOWS = 'Moodle-DL-Windows-Setup.exe'


@pytest.fixture
def release_files(monkeypatch):
    monkeypatch.setattr(sys, 'path', [*sys.path, str(ROOT / 'packaging')])
    import release_files

    return release_files


@pytest.fixture
def release(release_files, monkeypatch) -> dict[str, bytes]:
    "The files of a release on GitHub"
    attached: dict[str, bytes] = {}

    def gh(_release, action, tag, *arguments):
        assert tag == '2.4.0'
        if action == 'view':
            assets = [{'name': name, 'digest': f'sha256:{_checksum(content)}'} for name, content in attached.items()]
            return json.dumps({'assets': assets})
        file, clobber = arguments
        assert (action, clobber) == ('upload', '--clobber')
        attached[Path(file).name] = Path(file).read_bytes()
        return ''

    monkeypatch.setattr(release_files, '_gh', gh)
    return attached


@pytest.fixture(scope='module')
def workflow() -> dict:
    # YAML 1.1 reads the key "on" as true.
    return yaml.load((ROOT / '.github' / 'workflows' / 'packages.yml').read_text(), Loader=yaml.BaseLoader)


def _checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _folder(path: Path, **contents: bytes) -> Path:
    path.mkdir()
    for name, content in contents.items():
        (path / {'linux': LINUX, 'macos': MACOS, 'windows': WINDOWS}[name]).write_bytes(content)
    return path


def _lines(*files: tuple[str, bytes]) -> bytes:
    return ''.join(f'{_checksum(content)}  {name}\n' for name, content in files).encode()


# --- The files ---


def test_the_names_never_change_because_links_lead_to_them(release_files):
    assert set(release_files.PACKAGES) == {LINUX, MACOS, WINDOWS}
    assert release_files.CHECKSUMS == 'SHA256SUMS'
    builder = (ROOT / 'packaging' / 'build.py').read_text()
    assert all(f"finished_file('{name}')" in builder for name in release_files.PACKAGES)


def test_the_source_of_ffmpeg_comes_with_the_packages(release_files, monkeypatch, tmp_path, capsys):
    source = tmp_path / 'downloaded'
    source.write_bytes(b'source')
    monkeypatch.setattr(release_files, 'fetch', lambda _source: source)
    folder = _folder(tmp_path / 'files', linux=b'linux', windows=b'windows')

    release_files.collect(folder)

    assert {file.name for file in folder.iterdir()} == {LINUX, WINDOWS, release_files.SOURCE_OF_FFMPEG}
    output = capsys.readouterr().out
    assert f'{_checksum(b"linux")}  {LINUX}' in output
    assert f'failed: {MACOS}' in output


def test_nothing_is_attached_without_a_package(release_files, tmp_path):
    with pytest.raises(SystemExit):
        release_files.collect(_folder(tmp_path / 'files'))


def test_an_unknown_file_does_not_get_into_a_release(release_files, release, tmp_path):
    folder = _folder(tmp_path / 'files', linux=b'linux')
    (folder / 'config.json').touch()

    with pytest.raises(SystemExit, match='config.json'):
        release_files.attach(folder, '2.4.0')

    assert not release


def test_a_second_try_adds_the_missing_system(release_files, release, tmp_path):
    release_files.attach(_folder(tmp_path / 'first', linux=b'linux', macos=b'macos'), '2.4.0')
    assert release['SHA256SUMS'] == _lines((LINUX, b'linux'), (MACOS, b'macos'))

    release_files.attach(_folder(tmp_path / 'second', linux=b'linux', macos=b'macos', windows=b'windows'), '2.4.0')

    assert release[WINDOWS] == b'windows'
    assert release['SHA256SUMS'] == _lines((LINUX, b'linux'), (WINDOWS, b'windows'), (MACOS, b'macos'))


def test_a_system_that_fails_in_a_later_try_keeps_its_package_and_checksum(release_files, release, tmp_path):
    release_files.attach(_folder(tmp_path / 'first', linux=b'linux', macos=b'macos'), '2.4.0')

    release_files.attach(_folder(tmp_path / 'second', linux=b'built anew'), '2.4.0')

    assert release[MACOS] == b'macos'
    assert release['SHA256SUMS'] == _lines((LINUX, b'built anew'), (MACOS, b'macos'))


# --- The rights of the workflow ---


def _steps(job: dict, action: str) -> list[dict]:
    return [step for step in job['steps'] if step.get('uses', '').startswith(f'{action}@')]


def test_only_the_job_that_attaches_may_write(workflow):
    assert workflow['permissions'] == {'contents': 'read'}
    rights = {name: job['permissions'] for name, job in workflow['jobs'].items() if 'permissions' in job}
    assert rights == {'attach': {'contents': 'write', 'id-token': 'write', 'attestations': 'write'}}


def test_the_files_are_attached_only_to_a_published_release(workflow):
    # `pull_request_target` and `workflow_run` would give rights to the code of a fork.
    assert set(workflow['on']) == {'pull_request', 'release', 'schedule'}
    assert workflow['on']['release'] == {'types': ['published']}
    condition = workflow['jobs']['attach']['if'].removeprefix('${{').removesuffix('}}')
    assert "github.event_name == 'release'" in [part.strip() for part in condition.split('&&')]
    assert '||' not in condition


def test_the_job_that_attaches_runs_nothing_but_our_script(workflow):
    steps = workflow['jobs']['attach']['steps']
    actions = [step['uses'].split('@')[0] for step in steps if 'uses' in step]
    assert actions == ['actions/checkout', 'actions/download-artifact', 'actions/attest']
    assert [step['run'] for step in steps if 'run' in step] == [
        'python3 packaging/release_files.py attach release-files "$TAG"'
    ]


def test_nothing_else_gets_a_token_or_a_secret(workflow):
    others = {name: job for name, job in workflow['jobs'].items() if name != 'attach'}
    assert not re.search(r'\bsecrets\b', json.dumps(workflow))
    assert not re.search(
        r'github\.token|toJSON\(\s*github\s*\)', json.dumps(workflow | {'jobs': others}), re.IGNORECASE
    )
    script = workflow['jobs']['attach']['steps'][-1]
    assert script['env'] == {
        'TAG': '${{ github.event.release.tag_name }}',
        'GH_TOKEN': '${{ github.token }}',
        'GH_REPO': '${{ github.repository }}',
    }


def test_every_job_takes_the_commit_that_started_the_workflow(workflow):
    for job in workflow['jobs'].values():
        assert [step['with'] for step in _steps(job, 'actions/checkout')] == [{'persist-credentials': 'false'}]


def test_names_from_github_are_not_run_as_commands(workflow):
    # A branch can have a name such as `$(command)`, which the shell would execute.
    commands = [step['run'] for job in workflow['jobs'].values() for step in job['steps'] if 'run' in step]
    assert [command for command in commands if re.search(r'\$\{\{(?!\s*env\.RUN\s*\}\})', command)] == []
    assert '${{' not in workflow['env']['RUN']


def test_all_packages_are_attested(workflow, release_files):
    (attest,) = _steps(workflow['jobs']['attach'], 'actions/attest')
    folder, pattern = attest['with']['subject-path'].split('/')
    assert folder == 'release-files'
    assert all(fnmatch.fnmatchcase(name, pattern) for name in release_files.PACKAGES)


def test_actions_are_pinned_to_a_commit(workflow):
    used = [step['uses'] for job in workflow['jobs'].values() for step in job['steps'] if 'uses' in step]
    assert [action for action in used if not re.fullmatch(r'[\w./-]+@[0-9a-f]{40}', action)] == []


def test_only_a_package_that_passed_its_test_gets_into_a_release(workflow, release_files):
    job = workflow['jobs']['release-files']
    conditions = {step['with']['name']: step['if'] for step in _steps(job, 'actions/download-artifact')}
    assert conditions == {
        LINUX: "needs.linux.result == 'success'",
        MACOS: "needs.macos.result == 'success'",
        WINDOWS: "needs.windows.result == 'success'",
    }
    for name in job['needs']:
        (smoke_test,) = [step for step in workflow['jobs'][name]['steps'] if 'smoke_test' in step.get('run', '')]
        assert not {'if', 'continue-on-error'} & set(smoke_test)
        assert 'continue-on-error' not in workflow['jobs'][name]


def test_a_failed_system_does_not_hold_back_the_others(workflow):
    # Without this function GitHub skips a job if any job before it has failed.
    for name in ('release-files', 'attach'):
        assert '!cancelled()' in workflow['jobs'][name]['if']


def test_a_release_takes_nothing_from_a_cache(workflow):
    only_pull_requests = "github.event_name == 'pull_request'"
    for job in workflow['jobs'].values():
        for step in _steps(job, 'actions/cache'):
            assert step['if'] == only_pull_requests
        for step in _steps(job, 'astral-sh/setup-uv'):
            assert step['with']['enable-cache'] == f'${{{{ {only_pull_requests} }}}}'
