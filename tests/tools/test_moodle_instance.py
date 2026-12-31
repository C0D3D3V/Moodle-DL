"""The local Moodle instance script without Docker: a recording stand-in replaces docker compose."""

import json
import os
import shutil
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))

import moodle_instance  # noqa: E402
from moodle_instance import DataHome, DataState, Instance, InstanceError, Settings  # noqa: E402

SETTINGS = Settings(version='4.5', port=18035, https=False)


class FakeCompose:
    """Keeps the config table and the files of the site, and writes and reads recognisable dumps."""

    project = 'moodledl-instance-t-035'

    def __init__(self):
        self.commands = []
        self.running = True
        self.webserver_states = 'running\n'
        self.config = {}
        self.files = set()
        self.fail_on = None

    def run(self, *args, stdin=None, stdout=None):
        self.commands.append(args)
        if self.fail_on and self.fail_on in args:
            raise InstanceError('failed')
        if 'pg_dump' in args:
            stdout.write(json.dumps(self.config).encode())
        if 'pg_restore' in args:
            self.config = json.loads(stdin.read())
        if 'dropdb' in args:
            self.config = {}
        if 'find' in args:
            self.files = set()
        if '/instance/seed.php' in args:
            self.files = {'slides.pdf'}
        if '-cf' in args:
            stdout.write(json.dumps(sorted(self.files)).encode())
        if '-xf' in args:
            self.files = set(json.loads(stdin.read()))

    def output(self, *args):
        self.commands.append(args)
        if args[0] == 'ps':
            if '--all' in args:
                return self.webserver_states
            return 'db\nwebserver\n' if self.running else ''
        sql = args[-1]
        if 'to_regclass' in sql:
            return 'mdl_config\n' if self.config else '\n'
        if sql.startswith('INSERT'):
            name, value = sql.split("VALUES ('moodledl_")[1].split("')")[0].split("', '")
            self.config[name] = value
            return ''
        return self.config.get(sql.split("'moodledl_")[1].rstrip("'"), '') + '\n'

    def ran(self, word):
        return any(word in part for command in self.commands for part in command)


def run(home, *args):
    return moodle_instance.main(['--instance', 't-035', '--home', str(home.path), *args])


def failing_start(instance):
    raise InstanceError('no Docker')


def refuse_docker(_compose, command, **_streams):
    pytest.fail(f'A test must not start Docker, many computers have none: {command}')


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(moodle_instance.Compose, '_run_docker', refuse_docker)
    monkeypatch.setattr(moodle_instance.Compose, 'exists', lambda self: False)
    data_home = DataHome(tmp_path / 'home')
    data_home.source(moodle_instance.VERSIONS['4.5']).mkdir(parents=True)
    return data_home


@pytest.fixture
def instance(home, monkeypatch):
    created = Instance('t-035', SETTINGS, home, FakeCompose())
    monkeypatch.setattr(created.site, 'wait_until_ready', lambda: None)
    return created


def make_checkout(path, is_worktree):
    path.mkdir()
    if is_worktree:
        (path / '.git').write_text('gitdir: elsewhere')
    else:
        (path / '.git').mkdir()
    return path


@pytest.mark.parametrize(
    ('folder', 'is_worktree', 'name'),
    [
        ('Moodle-DL', False, 'main'),
        ('t-035', True, 't-035'),
        ('Moodle-DL-t-035', True, 't-035'),
        ('Moodle-DL-agent-x3', True, 'moodle-dl-agent-x3'),
        ('Moodle-DL-agent-5', True, 'moodle-dl-agent-5'),
        ('Moodle-DL-test-5', True, 'moodle-dl-test-5'),
    ],
)
def test_the_instance_is_named_after_the_worktree(tmp_path, folder, is_worktree, name):
    checkout = make_checkout(tmp_path / folder, is_worktree)

    assert moodle_instance.default_instance_name(checkout) == name


def test_ports_come_from_the_ticket_number_and_other_names_stay_out_of_that_range():
    assert moodle_instance.default_port('main') == 18000
    assert moodle_instance.default_port('t-035') == 18035
    assert 18500 <= moodle_instance.default_port('moodle-dl-agent-x3') < 19000


def test_the_first_start_installs_seeds_and_keeps_the_seeded_snapshot(instance):
    instance.start()

    assert instance.compose.ran('install_database.php')
    assert instance.compose.ran('seed.php')
    assert (instance.seeded_snapshot() / 'database.dump').is_file()


def test_a_second_instance_starts_from_the_seeded_snapshot_with_its_own_url(instance, home, monkeypatch):
    instance.start()
    other = Instance('t-007', Settings('4.5', 18007, False), home, FakeCompose())
    monkeypatch.setattr(other.site, 'wait_until_ready', lambda: None)

    other.start()

    assert not other.compose.ran('install_database.php')
    assert other.compose.ran('--search=http://localhost:18035')
    assert other.compose.config['wwwroot'] == 'http://localhost:18007'


def test_starting_an_instance_with_data_keeps_its_state(instance):
    instance.start()
    instance.compose.config['made_by'] = 'an agent'
    instance.compose.commands.clear()

    instance.start()

    assert instance.compose.config['made_by'] == 'an agent'
    assert not instance.compose.ran('dropdb')


def test_an_interrupted_seed_is_started_again(instance):
    instance.compose.fail_on = '/instance/seed.php'
    with pytest.raises(InstanceError):
        instance.start()
    assert not instance.seeded_snapshot().exists()
    instance.compose.fail_on = None

    instance.start()

    assert instance.seeded_snapshot().is_dir()


@pytest.mark.parametrize('step', ['createdb', 'find', 'pg_restore', '-xf', 'admin/cli/purge_caches.php'])
def test_after_an_interrupted_restore_the_next_start_ends_with_a_complete_site(instance, step):
    instance.start()
    instance.compose.fail_on = step
    with pytest.raises(InstanceError):
        instance.reset()
    instance.compose.fail_on = None
    assert instance.data_state() is DataState.INCOMPLETE

    instance.start()

    assert instance.data_state() is DataState.READY
    assert instance.compose.files == {'slides.pdf'}


@pytest.mark.parametrize('settings', [SETTINGS, Settings('4.5', 18036, True), Settings('4.5', 18035, True)])
def test_an_interrupted_url_rewrite_leaves_no_old_url_whatever_comes_next(instance, home, monkeypatch, settings):
    instance.start()
    moved = Instance('t-035', Settings('4.5', 18036, True), home, instance.compose)
    instance.compose.fail_on = 'admin/cli/purge_caches.php'
    with pytest.raises(InstanceError):
        moved.start()
    instance.compose.fail_on = None
    with pytest.raises(InstanceError, match='nothing is lost'):
        instance.require_ready()
    following = Instance('t-035', settings, home, instance.compose)
    monkeypatch.setattr(following.site, 'wait_until_ready', lambda: None)
    instance.compose.commands.clear()

    following.start()

    assert following.data_state() is DataState.READY
    for old_url in {'http://localhost:18035', 'https://localhost:18036'} - {settings.wwwroot}:
        assert instance.compose.ran(f'--search={old_url}')
    assert not instance.compose.ran('dropdb')


def test_data_with_links_to_another_url_is_not_ready(instance, home):
    instance.start()

    moved = Instance('t-035', Settings('4.5', 18036, False), home, instance.compose)

    assert moved.data_state() is DataState.URL_CHANGING


@pytest.mark.parametrize('states', ['created\n', 'running\ncreated\n', 'exited\n'])
def test_a_half_replaced_web_server_is_removed_before_the_start(instance, states):
    instance.compose.webserver_states = states

    instance.start()

    assert ('rm', '--stop', '--force', 'webserver') in instance.compose.commands


def test_an_incomplete_site_gives_no_token_and_no_snapshot(instance):
    instance.start()
    instance.compose.fail_on = '-xf'
    with pytest.raises(InstanceError):
        instance.reset()

    with pytest.raises(InstanceError, match='Run `up`'):
        instance.require_ready()


def test_data_of_another_moodle_release_needs_a_reset(instance):
    instance.start()
    instance.compose.config['tag'] = 'v4.5.1'

    with pytest.raises(InstanceError, match='made by Moodle v4.5.1.*`reset`'):
        instance.start()

    instance.reset()
    instance.start()


def test_snapshot_and_restore_bring_a_changed_state_back(instance):
    instance.start()
    instance.compose.config['state'] = 'changed'
    instance.save_snapshot(instance.user_snapshot('changed'))
    instance.reset()
    assert 'state' not in instance.compose.config

    instance.restore(instance.user_snapshot('changed'))

    assert instance.compose.config['state'] == 'changed'


def test_an_existing_snapshot_is_replaced_only_on_request(instance):
    instance.start()
    target = instance.user_snapshot('mine')
    instance.save_snapshot(target)

    with pytest.raises(InstanceError, match='--force'):
        instance.save_snapshot(target)

    instance.save_snapshot(target, overwrite=True)


def test_a_failed_snapshot_leaves_the_old_one(instance):
    instance.start()
    target = instance.user_snapshot('mine')
    instance.save_snapshot(target)
    before = (target / 'database.dump').read_bytes()
    instance.compose.config['state'] = 'changed'
    instance.compose.fail_on = 'tar'

    with pytest.raises(InstanceError):
        instance.save_snapshot(target, overwrite=True)

    assert (target / 'database.dump').read_bytes() == before
    assert not instance.home.partial_snapshot('t-035').exists()


def test_a_snapshot_is_deleted_for_the_version_of_the_instance(home):
    home.save_settings('t-035', Settings('5.3', 18035, False))
    snapshots = [home.snapshots(version) / 'mine' for version in moodle_instance.VERSIONS.values()]
    for snapshot in snapshots:
        snapshot.mkdir(parents=True)

    status = run(home, 'delete-snapshot', 'mine')

    assert status == 0
    assert [snapshot.parent.name for snapshot in snapshots if snapshot.exists()] == ['v4.5.17']


def test_a_snapshot_that_cannot_be_replaced_stays(tmp_path):
    old = tmp_path / 'old'
    old.mkdir()

    with pytest.raises(OSError):
        moodle_instance.replace_folder(old, new=tmp_path / 'missing', set_aside=tmp_path / 'aside')

    assert old.is_dir()


@pytest.mark.parametrize('name', ['../escape', 'UPPER', '', 'seeded', 'seeded-old'])
def test_bad_and_reserved_snapshot_names_are_rejected(instance, name):
    with pytest.raises(InstanceError):
        instance.user_snapshot(name)


def test_a_missing_snapshot_does_not_empty_the_site(instance):
    instance.start()
    instance.compose.commands.clear()

    with pytest.raises(InstanceError, match='no snapshot'):
        instance.restore(instance.user_snapshot('unknown'))

    assert not instance.compose.ran('dropdb')


def test_the_seed_fingerprint_follows_the_seed_scripts(tmp_path):
    shutil.copytree(moodle_instance.ASSETS, tmp_path / 'assets')
    assets = tmp_path / 'assets'
    seed, installation = moodle_instance.seed_fingerprint(assets), moodle_instance.installation_fingerprint(assets)

    (assets / 'php' / 'seed.php').write_text('changed')

    assert moodle_instance.seed_fingerprint(assets) != seed
    assert moodle_instance.installation_fingerprint(assets) == installation


@pytest.mark.parametrize('file', ['compose.yml', 'php/config.php'])
def test_what_shapes_the_installation_changes_both_fingerprints(tmp_path, file):
    shutil.copytree(moodle_instance.ASSETS, tmp_path / 'assets')
    assets = tmp_path / 'assets'
    seed, installation = moodle_instance.seed_fingerprint(assets), moodle_instance.installation_fingerprint(assets)

    (assets / file).write_text('changed')

    assert moodle_instance.seed_fingerprint(assets) != seed
    assert moodle_instance.installation_fingerprint(assets) != installation


def test_another_version_needs_an_instance_without_data(home, capsys):
    home.save_settings('t-035', SETTINGS)

    status = run(home, 'up', '--version', '5.3')

    assert status == 1
    assert '--delete-data' in capsys.readouterr().err


def test_a_failed_first_start_does_not_lock_the_version(home, monkeypatch, capsys):
    monkeypatch.setattr(moodle_instance, 'is_port_free', lambda port: True)
    monkeypatch.setattr(Instance, 'is_running', lambda self: False)
    monkeypatch.setattr(Instance, 'start', failing_start)
    assert run(home, 'up', '--version', '4.5') == 1

    run(home, 'up', '--version', '5.3')

    assert 'no Docker' in capsys.readouterr().err
    assert home.load_settings('t-035').version == '5.3'


def test_down_without_an_instance_is_no_error(home):
    assert run(home, 'down', '--delete-data') == 0


def test_down_works_without_the_settings_file(home, monkeypatch):
    stopped = []
    monkeypatch.setattr(moodle_instance.Compose, 'exists', lambda self: True)
    monkeypatch.setattr(Instance, 'stop', lambda self, delete_data: stopped.append((self.name, delete_data)))

    assert run(home, 'down') == 0
    assert stopped == [('t-035', False)]


def test_up_without_the_settings_file_keeps_existing_data(home, monkeypatch):
    monkeypatch.setattr(moodle_instance.Compose, 'exists', lambda self: True)
    monkeypatch.setattr(Instance, 'is_running', lambda self: True)
    monkeypatch.setattr(moodle_instance, 'is_port_free', lambda port: False)
    monkeypatch.setattr(Instance, 'start', lambda self: None)

    assert run(home, 'up') == 0
    assert not home.unfinished_mark('t-035').exists()


def test_a_failed_up_without_the_settings_file_does_not_guess_them(home, monkeypatch):
    monkeypatch.setattr(moodle_instance.Compose, 'exists', lambda self: True)
    monkeypatch.setattr(Instance, 'is_running', lambda self: True)
    monkeypatch.setattr(Instance, 'start', failing_start)

    assert run(home, 'up') == 1
    assert home.load_settings('t-035') is None


def test_the_shared_snapshots_are_deleted_only_on_request(home):
    snapshot = home.snapshots(moodle_instance.VERSIONS['4.5']) / 'seeded-0123456789ab'
    snapshot.mkdir(parents=True)

    assert run(home, 'delete-snapshot', snapshot.name) == 1
    assert snapshot.is_dir()

    assert run(home, 'delete-snapshot', snapshot.name, '--force') == 0
    assert not snapshot.exists()


def test_an_instance_of_a_dropped_version_needs_new_data(home, capsys):
    home.save_settings('t-035', Settings('3.9', 18035, False))

    assert run(home, 'up') == 1
    assert '`down --delete-data`' in capsys.readouterr().err


@pytest.mark.parametrize('port', ['0', '1803', '99999', 'web'])
def test_an_impossible_port_is_a_usage_error(home, port):
    with pytest.raises(SystemExit) as stopped:
        run(home, 'up', '--port', port)

    assert stopped.value.code == 2


def test_ctrl_c_says_how_to_go_on(home, monkeypatch, capsys):
    def interrupted(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(moodle_instance, 'command_down', interrupted)

    assert run(home, 'down') == 130
    assert '`up` completes' in capsys.readouterr().err


def test_an_answer_that_is_no_json_is_quoted(httpserver):
    httpserver.expect_request('/login/token.php').respond_with_data('<h1>Maintenance</h1>')
    site = moodle_instance.Site(httpserver.url_for('').rstrip('/'))

    with pytest.raises(InstanceError, match='<h1>Maintenance'):
        site.fetch_token('student')


def test_an_unusable_config_folder_is_an_error_message(home, monkeypatch, tmp_path, capsys):
    home.save_settings('t-035', SETTINGS)
    monkeypatch.setattr(Instance, 'require_ready', lambda self: None)
    monkeypatch.setattr(Instance, 'fetch_private_token', lambda self, token: 'private')
    monkeypatch.setattr(moodle_instance.Site, 'fetch_token', lambda self, user: 'abc')
    (tmp_path / 'file').write_text('')

    assert run(home, 'token', '--path', str(tmp_path / 'file')) == 1
    assert 'Error:' in capsys.readouterr().err


def test_every_content_option_of_moodle_dl_is_known():
    from moodle_dl.config import ConfigHelper

    options = {name.removeprefix('get_') for name in dir(ConfigHelper) if name.startswith('get_download_')}
    not_a_content_kind = {
        'download_options',
        'download_path',
        'download_course_ids',
        'download_public_course_ids',
        'download_domains_whitelist',
        'download_domains_blacklist',
        'download_linked_files',
        'download_also_with_cookie',
        'download_all_lesson_pages',
        'download_open_quiz_attempts',
    }

    assert options - not_a_content_kind == set(moodle_instance.CONTENT_OPTIONS)


def test_up_refuses_a_port_that_another_program_uses(home, capsys):
    with socket.socket() as other_program:
        other_program.bind(('127.0.0.1', 0))
        other_program.listen()
        port = str(other_program.getsockname()[1])

        status = run(home, 'up', '--port', port)

    assert status == 1
    assert f'Port {port} is in use' in capsys.readouterr().err
    assert home.load_settings('t-035') is None


def test_commands_before_the_first_start_say_what_to_do(home, capsys):
    status = run(home, 'reset')

    assert status == 1
    assert '`up`' in capsys.readouterr().err


def test_every_published_port_is_bound_to_localhost():
    compose_file = (moodle_instance.ASSETS / 'compose.yml').read_text(encoding='utf-8')
    published = compose_file.split('ports:')[1:]

    assert len(published) == 1
    assert published[0].split('\n')[1].strip().startswith('- "127.0.0.1:')


def test_the_scratch_config_is_loaded_by_moodle_dl(tmp_path):
    from moodle_dl.config import ConfigHelper
    from tests.conftest import make_opts

    moodle_instance.save_scratch_config(tmp_path / 'md', SETTINGS, 'abc123', 'private')

    config = ConfigHelper(make_opts(tmp_path / 'md'))
    config.load()
    assert config.get_moodle_URL().url_base == 'http://localhost:18035/'
    if os.name == 'posix':
        assert (tmp_path / 'md' / 'config.json').stat().st_mode & 0o777 == 0o600
    assert config.get_token() == 'abc123'
    assert config.get_download_forums()


def test_a_new_token_keeps_the_options_of_an_existing_scratch_config(tmp_path):
    file = moodle_instance.save_scratch_config(tmp_path, SETTINGS, 'old', 'private')
    config = json.loads(file.read_text())
    config['download_forums'] = False
    file.write_text(json.dumps(config))

    moodle_instance.save_scratch_config(tmp_path, SETTINGS, 'new', 'private')

    config = json.loads(file.read_text())
    assert config['token'] == 'new'
    assert config['download_forums'] is False


def test_the_config_of_a_real_moodle_is_never_overwritten(tmp_path):
    file = tmp_path / 'config.json'
    file.write_text('{"moodle_domain": "moodle.example.edu", "token": "real"}')

    with pytest.raises(InstanceError, match='another Moodle'):
        moodle_instance.save_scratch_config(tmp_path, SETTINGS, 'new', 'private')

    assert 'real' in file.read_text()


def test_no_scratch_config_inside_any_checkout(tmp_path):
    other_checkout = tmp_path / 'Moodle-DL'
    (other_checkout / 'moodle_dl').mkdir(parents=True)
    (other_checkout / 'moodle_dl' / 'version.py').write_text('')

    for checkout in (moodle_instance.REPO, other_checkout):
        with pytest.raises(InstanceError, match='inside the checkout'):
            moodle_instance.save_scratch_config(checkout / 'plan', SETTINGS, 'new', 'private')
