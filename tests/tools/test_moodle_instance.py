"""The local Moodle instance script without Docker: a recording stand-in replaces docker compose."""

import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))

import moodle_instance  # noqa: E402
from moodle_instance import DataHome, Instance, InstanceError, Settings  # noqa: E402

SETTINGS = Settings(version='4.5', port=18035, https=False)


class FakeCompose:
    """Keeps the config table of the site, and writes and reads recognisable dumps."""

    project = 'moodledl-instance-t-035'

    def __init__(self):
        self.commands = []
        self.running = True
        self.config = {}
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

    def output(self, *args):
        self.commands.append(args)
        if args[0] == 'ps':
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


@pytest.fixture
def home(tmp_path):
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
        ('Moodle-DL-t-035', True, 't-035'),
        ('Moodle-DL-agent-x3', True, 'moodle-dl-agent-x3'),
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


def test_snapshot_and_restore_bring_a_changed_state_back(instance):
    instance.start()
    instance.compose.config['state'] = 'changed'
    instance.save_snapshot(instance.user_snapshot('changed'))
    instance.reset()
    assert 'state' not in instance.compose.config

    instance.load_snapshot(instance.user_snapshot('changed'))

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


def test_a_snapshot_is_deleted_for_the_version_of_the_instance(home):
    home.save_settings('t-035', Settings('5.3', 18035, False))
    snapshots = [home.snapshots(version) / 'mine' for version in moodle_instance.VERSIONS.values()]
    for snapshot in snapshots:
        snapshot.mkdir(parents=True)

    status = moodle_instance.main(['--instance', 't-035', '--home', str(home.path), 'delete-snapshot', 'mine'])

    assert status == 0
    assert [snapshot.parent.name for snapshot in snapshots if snapshot.exists()] == ['v4.5.17']


@pytest.mark.parametrize('name', ['../escape', 'UPPER', '', 'seeded', 'seeded-old'])
def test_bad_and_reserved_snapshot_names_are_rejected(instance, name):
    with pytest.raises(InstanceError):
        instance.user_snapshot(name)


def test_a_missing_snapshot_does_not_empty_the_site(instance):
    instance.start()
    instance.compose.commands.clear()

    with pytest.raises(InstanceError, match='no snapshot'):
        instance.load_snapshot(instance.user_snapshot('unknown'))

    assert not instance.compose.ran('dropdb')


def test_the_seed_fingerprint_follows_the_seed_scripts(tmp_path):
    (tmp_path / 'php').mkdir()
    script = tmp_path / 'php' / 'seed.php'
    script.write_text('one')
    before = moodle_instance.seed_fingerprint(tmp_path)

    script.write_text('two')

    assert moodle_instance.seed_fingerprint(tmp_path) != before


def test_another_version_needs_an_instance_without_data(home, capsys):
    home.save_settings('t-035', SETTINGS)

    status = moodle_instance.main(['--instance', 't-035', '--home', str(home.path), 'up', '--version', '5.3'])

    assert status == 1
    assert '--delete-data' in capsys.readouterr().err


def test_up_refuses_a_port_that_another_program_uses(home, capsys):
    with socket.socket() as other_program:
        other_program.bind(('127.0.0.1', 0))
        other_program.listen()
        port = str(other_program.getsockname()[1])

        status = moodle_instance.main(['--instance', 't-035', '--home', str(home.path), 'up', '--port', port])

    assert status == 1
    assert f'Port {port} is in use' in capsys.readouterr().err
    assert home.load_settings('t-035') is None


def test_commands_before_the_first_start_say_what_to_do(home, capsys):
    status = moodle_instance.main(['--instance', 't-035', '--home', str(home.path), 'reset'])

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


def test_no_scratch_config_inside_the_repository():
    with pytest.raises(InstanceError, match='inside the repository'):
        moodle_instance.save_scratch_config(moodle_instance.REPO / 'scratch', SETTINGS, 'new', 'private')
