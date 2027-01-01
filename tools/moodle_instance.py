"""A local Moodle in Docker with seeded test data and snapshots, one instance per git worktree.

    python3 tools/moodle_instance.py up                       # start Moodle 4.5 with seeded courses
    python3 tools/moodle_instance.py up --version 5.3         # the latest release (needs an instance without data)
    python3 tools/moodle_instance.py token --path /tmp/md     # log in as the student, write /tmp/md/config.json
    python3 tools/moodle_instance.py snapshot NAME            # keep the current state under a name
    python3 tools/moodle_instance.py restore NAME             # go back to a named state
    python3 tools/moodle_instance.py reset                    # go back to the seeded state
    python3 tools/moodle_instance.py down [--delete-data]     # stop, with --delete-data also throw it away

All commands: --help and tools/moodle-instance/README.md. Needs git and Docker with Compose, nothing else.
The very first `up` downloads and installs for many minutes: run it in the background.
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:
    fcntl = None

REPO = Path(__file__).resolve().parent.parent
ASSETS = Path(__file__).resolve().parent / 'moodle-instance'
MOODLE_GIT_URL = 'https://github.com/moodle/moodle'

PROJECT_PREFIX = 'moodledl-instance-'
FIRST_PORT = 18000
PORTS_PER_RANGE = 500
# Snapshots the script makes itself: after the installation, and after seeding (plus the seed fingerprint).
INSTALLED = 'installed'
SEEDED = 'seeded'

TEST_PASSWORD = 'moodle-dl-test'
TEST_USERS = ('student', 'student2', 'teacher', 'admin')

MOODLEDATA = '/var/www/moodledata'
# Moodle rebuilds these itself; a session of another state must not survive a restore.
MOODLEDATA_NOT_IN_SNAPSHOTS = ('cache', 'localcache', 'temp', 'sessions', 'lock', 'trashdir')

INSTALL_OPTIONS = (
    '--agree-license',
    '--fullname=Moodle-DL Test Site',
    '--shortname=Test Site',
    f'--adminpass={TEST_PASSWORD}',
    '--adminemail=admin@example.com',
)

# Without the options that need cookies, because Moodle gives cookies only to an https instance.
CONTENT_OPTIONS = {
    'download_submissions': True,
    'download_descriptions': True,
    'download_links_in_descriptions': True,
    'download_databases': True,
    'download_forums': True,
    'download_quizzes': True,
    'download_lessons': True,
    'download_workshops': True,
    'download_books': True,
    'download_ims_packages': True,
    'download_calendars': True,
}


class InstanceError(Exception):
    """Something the caller can act on; the message says what."""


@dataclass(frozen=True)
class MoodleVersion:
    name: str
    tag: str
    commit: str


VERSIONS = {
    version.name: version
    for version in (
        MoodleVersion('4.5', 'v4.5.17', '9bf85a81cca25af2547355ad8950c40118567833'),
        MoodleVersion('5.3', 'v5.3.2', '07e0b772dd712500fb508b6c0515da33f323b1f6'),
    )
}
DEFAULT_VERSION = '4.5'


@dataclass(frozen=True)
class Settings:
    """What `up` decided for an instance; the later commands read it back."""

    version: str
    port: int
    https: bool

    @property
    def wwwroot(self) -> str:
        return f'{"https" if self.https else "http"}://localhost:{self.port}'


def default_instance_name(checkout: Path) -> str:
    """The name for a checkout: `main`, or the worktree's own name (`.worktrees/t-035` -> `t-035`)."""
    if (checkout / '.git').is_dir():
        return 'main'
    ticket = re.search(r'(?:^|-)(t-\d+)$', checkout.name.lower())
    if ticket:
        return ticket.group(1)
    return re.sub(r'[^a-z0-9]+', '-', checkout.name.lower()).strip('-')


def default_port(instance_name: str) -> int:
    """`t-035` -> 18035, `main` -> 18000, every other name a stable port from 18500 on."""
    if instance_name == 'main':
        return FIRST_PORT
    ticket = re.fullmatch(r't-(\d+)', instance_name)
    if ticket:
        return FIRST_PORT + int(ticket.group(1)) % PORTS_PER_RANGE
    return FIRST_PORT + PORTS_PER_RANGE + zlib.crc32(instance_name.encode()) % PORTS_PER_RANGE


def is_port_free(port: int) -> bool:
    """Asks for a listener on every address of localhost, because a browser may try ::1 first.

    Trying to bind instead would fail for a minute after `down` (TIME_WAIT).
    """
    try:
        with socket.create_connection(('localhost', port), timeout=1):
            return False
    except OSError:
        return True


def is_made_by_script(snapshot_name: str) -> bool:
    return snapshot_name.startswith((INSTALLED, SEEDED))


def checked_name(name: str, what: str) -> str:
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', name):
        raise InstanceError(f'{what} "{name}" may contain only a-z, 0-9, "-" and "_", and starts with a-z or 0-9.')
    return name


def fingerprint(*parts: bytes) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(len(part).to_bytes(8, 'big') + part)
    return digest.hexdigest()[:12]


def read_asset(file: Path) -> bytes:
    return file.read_bytes().replace(b'\r\n', b'\n')


def installation_fingerprint(assets: Path = ASSETS) -> str:
    """Changes with everything that decides what a fresh installation looks like, except the Moodle tag."""
    return fingerprint(
        read_asset(assets / 'compose.yml'),
        read_asset(assets / 'php' / 'config.php'),
        *(option.encode() for option in INSTALL_OPTIONS),
    )


def seed_fingerprint(assets: Path = ASSETS) -> str:
    """Changes with everything that decides what the seeded state looks like, except the Moodle tag."""
    parts = [installation_fingerprint(assets).encode()]
    for file in sorted((assets / 'php').glob('*.php')):
        parts += [file.name.encode(), read_asset(file)]
    return fingerprint(*parts)


def write_file_atomically(file: Path, text: str, mode: int = 0o666) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    partial = file.with_name(f'{file.name}.{os.getpid()}.partial')
    try:
        with open(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), 'w', encoding='utf-8') as opened:
            opened.write(text)
        partial.replace(file)
    finally:
        partial.unlink(missing_ok=True)


def replace_folder(target: Path, new: Path, set_aside: Path) -> None:
    """Moves `new` to `target`. The old folder is deleted last, and put back when the move fails."""
    shutil.rmtree(set_aside, ignore_errors=True)
    try:
        if target.exists():
            target.rename(set_aside)
        new.rename(target)
    except BaseException:
        if set_aside.exists() and not target.exists():
            set_aside.rename(target)
        raise
    shutil.rmtree(set_aside, ignore_errors=True)


def log(message: str) -> None:
    """Progress goes to stderr, so stdout holds only the result of a command."""
    print(message, file=sys.stderr, flush=True)


@contextlib.contextmanager
def logged_step(name: str) -> Iterator[None]:
    log(f'{name} ...')
    started = time.monotonic()
    yield
    log(f'{name}: done in {time.monotonic() - started:.1f} s')


class Compose:
    """Runs docker compose for exactly one project, so no other container can be touched."""

    def __init__(self, project: str, variables: dict[str, str]):
        self.project = project
        self._command = ['docker', 'compose', '-p', project, '-f', str(ASSETS / 'compose.yml')]
        self._env = {**os.environ, **variables}

    def _run_docker(self, command: list[str], **streams: Any) -> subprocess.CompletedProcess:
        try:
            # close_fds=False hands on the lock, the only inheritable file.
            return subprocess.run(command, env=self._env, check=False, close_fds=False, **streams)
        except FileNotFoundError:
            raise InstanceError('Docker is not installed or not on the PATH.') from None

    def execute(self, *args: str, **streams: Any) -> subprocess.CompletedProcess:
        """Runs the command and leaves its exit status to the caller. `streams` go to subprocess.run()."""
        return self._run_docker([*self._command, *args], **streams)

    def exists(self) -> bool:
        """Whether the project has containers or volumes. Works without knowing its settings."""
        label = f'label=com.docker.compose.project={self.project}'
        for listing in (['ps', '--all', '--quiet'], ['volume', 'ls', '--quiet']):
            result = self._run_docker(['docker', *listing, '--filter', label], capture_output=True, encoding='utf-8')
            if result.returncode != 0:
                raise InstanceError(f'docker {listing[0]} failed:\n{result.stderr.strip()}')
            if result.stdout.strip():
                return True
        return False

    def run(self, *args: str, stdin: Any = subprocess.DEVNULL, stdout: Any = None) -> None:
        """Raises InstanceError when the command fails. Without `stdout` its output goes to stderr."""
        result = self.execute(*args, stdin=stdin, stdout=stdout or sys.stderr)
        if result.returncode != 0:
            raise InstanceError(f'docker compose {args[0]} failed (exit {result.returncode}), see the output above.')

    def output(self, *args: str) -> str:
        result = self.execute(*args, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8')
        if result.returncode != 0:
            raise InstanceError(f'docker compose {args[0]} failed (exit {result.returncode}):\n{result.stderr.strip()}')
        return result.stdout


class DataHome:
    """The folder all worktrees share: Moodle sources, snapshots and the settings of each instance."""

    def __init__(self, path: Path):
        self.path = path.resolve()

    def source(self, version: MoodleVersion) -> Path:
        return self.path / 'source' / version.tag

    def snapshots(self, version: MoodleVersion) -> Path:
        return self.path / 'snapshots' / version.tag

    def partial_snapshot(self, instance_name: str) -> Path:
        return self.path / 'partial' / instance_name

    def replaced_snapshot(self, instance_name: str) -> Path:
        return self.path / 'partial' / f'{instance_name}.replaced'

    def unfinished_mark(self, instance_name: str) -> Path:
        """This file exists while the data of an instance is incomplete, also after an interruption."""
        return self.path / 'instances' / f'{instance_name}.unfinished'

    def settings_file(self, instance_name: str) -> Path:
        return self.path / 'instances' / f'{instance_name}.json'

    def load_settings(self, instance_name: str) -> Settings | None:
        file = self.settings_file(instance_name)
        try:
            return Settings(**json.loads(file.read_text(encoding='utf-8')))
        except FileNotFoundError:
            return None
        except (ValueError, TypeError) as error:
            raise InstanceError(
                f'{file} is damaged ({error}). Delete it and run `up` with the --version, --port and --https '
                'the instance had. Its data stays.'
            ) from None

    def save_settings(self, instance_name: str, settings: Settings) -> None:
        write_file_atomically(self.settings_file(instance_name), json.dumps(asdict(settings), indent=2) + '\n')

    def instance_names(self) -> list[str]:
        return sorted(file.stem for file in (self.path / 'instances').glob('*.json'))

    @contextlib.contextmanager
    def lock(self, purpose: str) -> Iterator[None]:
        """Lets only one script at a time do what `purpose` names; the others wait.

        The docker commands started meanwhile inherit the lock. So a new run also waits for a command that
        outlived its script.
        """
        if fcntl is None:
            yield
            return
        folder = self.path / 'locks'
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / purpose, 'w', encoding='utf-8') as lock_file:
            os.set_inheritable(lock_file.fileno(), True)
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log(f'Waiting for another run ({purpose}) ...')
                fcntl.flock(lock_file, fcntl.LOCK_EX)
            yield


def fetch_source(version: MoodleVersion, target: Path) -> None:
    """Clones the pinned tag, unless it is there, and points its config.php to the instance's configuration."""
    if target.is_dir():
        return
    partial = target.with_name(target.name + '.partial')
    shutil.rmtree(partial, ignore_errors=True)
    partial.parent.mkdir(parents=True, exist_ok=True)
    with logged_step(f'Fetching the Moodle {version.tag} source'):
        clone = ['git', '-c', 'advice.detachedHead=false', 'clone', '--depth', '1', '--branch', version.tag]
        if not shutil.which('git'):
            raise InstanceError('git is not installed or not on the PATH.')
        # The web server reads the source as another user, whatever the umask of this shell is.
        # close_fds=False hands on the lock, as in Compose.execute().
        cloned = subprocess.run(
            [*clone, MOODLE_GIT_URL, str(partial)], stdout=sys.stderr, umask=0o022, close_fds=False, check=False
        )
        if cloned.returncode != 0:
            raise InstanceError(f'Could not clone Moodle {version.tag} from {MOODLE_GIT_URL}.')
        head = subprocess.run(
            ['git', '-C', str(partial), 'rev-parse', 'HEAD'], capture_output=True, encoding='utf-8', check=True
        ).stdout.strip()
        if head != version.commit:
            raise InstanceError(f'Tag {version.tag} is commit {head}, expected {version.commit}.')
        config = partial / 'config.php'
        config.write_text(
            "<?php\nrequire('/instance/config.php');\nrequire_once(__DIR__ . '/lib/setup.php');\n", encoding='utf-8'
        )
        config.chmod(0o644)
        partial.rename(target)


class Site:
    """HTTP access to the instance as a test user, the way an app talks to Moodle."""

    def __init__(self, wwwroot: str):
        self.wwwroot = wwwroot
        # The certificate of an https instance is self signed, and the host is always localhost.
        self._ssl_context = ssl._create_unverified_context() if wwwroot.startswith('https:') else None

    def fetch(self, path: str, data: dict[str, str] | None = None) -> bytes:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        try:
            with urllib.request.urlopen(
                f'{self.wwwroot}/{path}', data=body, timeout=120, context=self._ssl_context
            ) as response:
                return response.read()
        except OSError as error:
            raise InstanceError(f'{self.wwwroot}/{path} does not answer: {error}') from None

    def fetch_json(self, path: str, data: dict[str, str]) -> Any:
        answer = self.fetch(path, data)
        try:
            return json.loads(answer)
        except ValueError:
            start = answer[:300].decode(errors='replace')
            raise InstanceError(f'{self.wwwroot}/{path.partition("?")[0]} did not answer with JSON:\n{start}') from None

    def wait_until_ready(self, timeout_seconds: int = 60) -> None:
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                self.fetch('login/index.php')
                return
            except InstanceError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def fetch_token(self, username: str) -> str:
        login = {'username': username, 'password': TEST_PASSWORD, 'service': 'moodle_mobile_app'}
        answer = self.fetch_json('login/token.php', login)
        if 'token' not in answer:
            raise InstanceError(f'Moodle gave {username} no token: {answer.get("error", answer)}')
        return answer['token']

    def call(self, function: str, parameters: dict[str, str], token: str) -> Any:
        """The answer of a web service function, also when it is one of Moodle's error objects."""
        # The two settings are the ones Moodle-DL sends.
        data = {'moodlewssettingfilter': 'true', 'moodlewssettingfileurl': 'true', **parameters}
        data.update({'wsfunction': function, 'wstoken': token})
        return self.fetch_json('webservice/rest/server.php?moodlewsrestformat=json', data)


class DataState(Enum):
    INCOMPLETE = 'missing, or only partly written'
    OTHER_RELEASE = 'made by another Moodle release than the source'
    URL_CHANGING = 'not completely rewritten to the site URL'
    READY = 'ready'


class Instance:
    """One Moodle with its own containers, volumes and port."""

    def __init__(self, name: str, settings: Settings, home: DataHome, compose: Compose | None = None):
        self.name = name
        self.settings = settings
        self.home = home
        # An instance of a version that left the table can still be described and thrown away.
        self.version = VERSIONS.get(settings.version) or MoodleVersion(settings.version, 'unknown', '')
        self.site = Site(settings.wwwroot)
        self.compose = compose or Compose(
            PROJECT_PREFIX + name,
            {
                'MOODLE_INSTANCE_PORT': str(settings.port),
                'MOODLE_INSTANCE_CONTAINER_PORT': '443' if settings.https else '80',
                'MOODLE_INSTANCE_WWWROOT': settings.wwwroot,
                'MOODLE_INSTANCE_SOURCE': str(home.source(self.version)),
            },
        )

    # Containers

    def is_running(self) -> bool:
        return 'webserver' in self.compose.output('ps', '--services', '--status', 'running').split()

    def require_running(self) -> None:
        if not self.is_running():
            raise InstanceError(f'The instance {self.name} is not running. Start it with `up`.')

    def require_ready(self) -> None:
        self.require_running()
        state = self.data_state()
        if state is DataState.INCOMPLETE:
            raise InstanceError(
                f'The data of {self.name} is {state.value}. Run `up` for the seeded state, or repeat `restore NAME`.'
            )
        if state is DataState.URL_CHANGING:
            raise InstanceError(f'The data of {self.name} is {state.value}. Run `up` to finish that; nothing is lost.')
        self._reject_other_release(state)

    def data_state(self) -> DataState:
        # The mark comes first: an interrupted restore can leave no database, or a complete one without files.
        if self.home.unfinished_mark(self.name).exists() or self._site_marker('seed') is None:
            return DataState.INCOMPLETE
        if self._site_marker('tag') != self.version.tag:
            return DataState.OTHER_RELEASE
        if self._site_urls_in_data() != [self.settings.wwwroot]:
            return DataState.URL_CHANGING
        return DataState.READY

    def _reject_other_release(self, state: DataState) -> None:
        if state is DataState.OTHER_RELEASE:
            raise InstanceError(
                f'The data was made by Moodle {self._site_marker("tag")}, the source is {self.version.tag}. '
                'Run `reset` to start over with the seeded state. If the settings file was lost, run `up` with the '
                '--version of the data instead.'
            )

    def start(self) -> None:
        """Containers up and the site filled, from the seeded snapshot or by installing Moodle."""
        if not self.installed_snapshot().is_dir():
            log('The first start of a version downloads images and source and installs Moodle. This takes minutes.')
        source = self.home.source(self.version)
        if not source.is_dir():
            with self.home.lock('prepare'):
                fetch_source(self.version, source)
        with logged_step('Starting the containers'):
            self._remove_half_replaced_webserver()
            self.compose.run('up', '--detach', '--wait', '--wait-timeout', '120', '--quiet-pull')
        state = self.data_state()
        self._reject_other_release(state)
        if state is DataState.INCOMPLETE:
            log('The site has no complete data. Filling it with the seeded state.')
            self.reset()
        else:
            self._align_site_url()
            if self._site_marker('seed') != seed_fingerprint():
                log('Note: the seed scripts changed since this instance was seeded. `reset` applies them.')
        self.site.wait_until_ready()

    def _remove_half_replaced_webserver(self) -> None:
        """After an interrupted `up --https`, compose would wait forever for the container it never started."""
        states = self.compose.output('ps', '--all', '--format', '{{.State}}', 'webserver').split()
        if states not in ([], ['running']):
            self.compose.run('rm', '--stop', '--force', 'webserver')

    def stop(self, delete_data: bool) -> None:
        self.compose.run('down', *(['--volumes'] if delete_data else []))
        if delete_data:
            self.home.settings_file(self.name).unlink(missing_ok=True)
            self.home.unfinished_mark(self.name).unlink(missing_ok=True)

    # Commands inside the containers

    def run_in_webserver(self, *command: str, stdin: Any = subprocess.DEVNULL, stdout: Any = None) -> None:
        self.compose.run('exec', '-T', '-u', 'www-data', 'webserver', *command, stdin=stdin, stdout=stdout)

    def execute_in_webserver(self, command: list[str]) -> int:
        """Connects the command to this terminal and returns its exit status."""
        return self.compose.execute('exec', '-T', '-u', 'www-data', 'webserver', *command).returncode

    def run_in_db(self, *command: str, stdin: Any = subprocess.DEVNULL, stdout: Any = None) -> None:
        self.compose.run('exec', '-T', 'db', *command, stdin=stdin, stdout=stdout)

    def query(self, sql: str, *psql_options: str) -> str:
        psql = ['psql', '-U', 'moodle', '-d', 'moodle', '-v', 'ON_ERROR_STOP=1', '-X', *psql_options, '-c', sql]
        return self.compose.output('exec', '-T', 'db', *psql)

    # States

    def installed_snapshot(self) -> Path:
        return self.home.snapshots(self.version) / f'{INSTALLED}-{installation_fingerprint()}'

    def seeded_snapshot(self) -> Path:
        return self.home.snapshots(self.version) / f'{SEEDED}-{seed_fingerprint()}'

    def user_snapshot(self, name: str) -> Path:
        checked_name(name, 'Snapshot name')
        if is_made_by_script(name):
            raise InstanceError(
                f'Names starting with "{INSTALLED}" or "{SEEDED}" are reserved. Use `reset` for the seeded state.'
            )
        return self.home.snapshots(self.version) / name

    def reset(self) -> None:
        with self._replacing_data():
            if self.seeded_snapshot().is_dir() or not self._build_seeded_snapshot():
                self._load_snapshot(self.seeded_snapshot())

    def _build_seeded_snapshot(self) -> bool:
        """Installs and seeds this site and keeps the result. False when another instance was faster."""
        with self.home.lock('prepare'):
            if self.seeded_snapshot().is_dir():
                return False
            self._install()
            self._seed()
            self.save_snapshot(self.seeded_snapshot())
            return True

    def restore(self, snapshot: Path) -> None:
        if not snapshot.is_dir():
            raise InstanceError(f'There is no snapshot {snapshot.name} for Moodle {self.version.tag}.')
        with self._replacing_data():
            self._load_snapshot(snapshot)

    @contextlib.contextmanager
    def _replacing_data(self) -> Iterator[None]:
        """Marks the data as unfinished until the block has succeeded, so an interruption cannot go unnoticed."""
        mark = self.home.unfinished_mark(self.name)
        if mark.exists():
            # A PHP script of the interrupted run may still work in the container.
            self.compose.run('restart', '--timeout', '0', 'webserver')
        write_file_atomically(mark, '')
        yield
        mark.unlink()

    def save_snapshot(self, target: Path, overwrite: bool = False) -> None:
        if target.exists() and not overwrite:
            raise InstanceError(f'The snapshot {target.name} exists. Use --force to replace it.')
        partial = self.home.partial_snapshot(self.name)
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        try:
            with logged_step(f'Saving snapshot {target.name}'):
                with open(partial / 'database.dump', 'wb') as dump:
                    self.run_in_db('pg_dump', '-U', 'moodle', '-Fc', 'moodle', stdout=dump)
                with open(partial / 'moodledata.tar', 'wb') as archive:
                    excludes = [f'--exclude=./{folder}' for folder in MOODLEDATA_NOT_IN_SNAPSHOTS]
                    self.run_in_webserver('tar', '-C', MOODLEDATA, *excludes, '-cf', '-', '.', stdout=archive)
                target.parent.mkdir(parents=True, exist_ok=True)
                replace_folder(target, new=partial, set_aside=self.home.replaced_snapshot(self.name))
        finally:
            shutil.rmtree(partial, ignore_errors=True)

    def _load_snapshot(self, snapshot: Path) -> None:
        # Both files are open before anything is deleted, so another agent may replace the snapshot meanwhile.
        with open(snapshot / 'database.dump', 'rb') as dump, open(snapshot / 'moodledata.tar', 'rb') as archive:
            with logged_step(f'Restoring snapshot {snapshot.name}'):
                self._empty_the_site()
                self.run_in_db('pg_restore', '-U', 'moodle', '--no-owner', '-d', 'moodle', stdin=dump)
                self.run_in_webserver('tar', '-C', MOODLEDATA, '--no-overwrite-dir', '-xf', '-', stdin=archive)
                self._align_site_url()
                # A page request during the restore may have cached a mix of both states.
                self._purge_caches()

    def _empty_the_site(self) -> None:
        self.run_in_db('dropdb', '-U', 'moodle', '--maintenance-db=postgres', '--if-exists', '--force', 'moodle')
        self.run_in_db('createdb', '-U', 'moodle', '--maintenance-db=postgres', 'moodle')
        self.run_in_webserver('find', MOODLEDATA, '-mindepth', '1', '-delete')

    def _install(self) -> None:
        installed = self.installed_snapshot()
        if installed.is_dir():
            self._load_snapshot(installed)
            return
        with logged_step(f'Installing Moodle {self.version.tag}'):
            self._empty_the_site()
            self.run_in_webserver('php', 'admin/cli/install_database.php', *INSTALL_OPTIONS)
            self._set_site_marker('tag', self.version.tag)
            self._set_site_marker('wwwroot', self.settings.wwwroot)
        self.save_snapshot(installed)

    def _seed(self) -> None:
        with logged_step('Seeding the test data'):
            self.run_in_webserver('php', '/instance/seed.php', f'--password={TEST_PASSWORD}')
            self._set_site_marker('seed', seed_fingerprint())

    # Markers in the site's own config table say how its data was made, and travel with every snapshot.

    def _site_marker(self, name: str) -> str | None:
        if not self.query("SELECT to_regclass('mdl_config')", '-At').strip():
            return None
        return self.query(f"SELECT value FROM mdl_config WHERE name = 'moodledl_{name}'", '-At').strip() or None

    def _set_site_marker(self, name: str, value: str) -> None:
        self.query(
            f"INSERT INTO mdl_config (name, value) VALUES ('moodledl_{name}', '{value}') "
            'ON CONFLICT (name) DO UPDATE SET value = excluded.value'
        )

    def _purge_caches(self) -> None:
        self.run_in_webserver('php', 'admin/cli/purge_caches.php')

    def _site_urls_in_data(self) -> list[str]:
        """One URL, or while the data is being rewritten every URL it may contain."""
        return (self._site_marker('wwwroot') or '').split()

    def _align_site_url(self) -> None:
        """Rewrites absolute links when the data was made on another port or scheme."""
        current = self.settings.wwwroot
        found = self._site_urls_in_data()
        if found == [current]:
            return
        outdated = [url for url in found if url != current]
        # All URLs stay noted until the rewrite is complete, so going back to an old one repairs it as well.
        self._set_site_marker('wwwroot', ' '.join([*outdated, current]))
        with logged_step(f'Rewriting {" and ".join(outdated)} to {current}'):
            for url in outdated:
                self.run_in_webserver(
                    'php',
                    f'{self._web_folder()}admin/tool/replace/cli/replace.php',
                    f'--search={url}',
                    f'--replace={current}',
                    '--shorten',
                    '--non-interactive',
                    stdout=subprocess.DEVNULL,
                )
            self._purge_caches()
            self._set_site_marker('wwwroot', current)

    def _web_folder(self) -> str:
        """Since 5.1 the web root of the source is public/."""
        return 'public/' if (self.home.source(self.version) / 'public').is_dir() else ''

    # Access for a test user

    def fetch_private_token(self, token: str) -> str:
        """Read from the database, because login/token.php returns it only over https."""
        if not re.fullmatch(r'[0-9a-f]+', token):
            raise InstanceError('Moodle returned a token in an unexpected format.')
        return self.query(f"SELECT privatetoken FROM mdl_external_tokens WHERE token = '{token}'", '-At').strip()


def save_scratch_config(folder: Path, settings: Settings, token: str, private_token: str) -> Path:
    """Writes a config.json with all CONTENT_OPTIONS on; other keys of an existing one are kept."""
    folder = folder.expanduser().resolve()
    for parent in (folder, *folder.parents):
        if (parent / 'moodle_dl' / 'version.py').is_file():
            raise InstanceError(f'{folder} is inside the checkout {parent}. Use a scratch folder outside of it.')
    file = folder / 'config.json'
    config: dict[str, Any] = {}
    if file.exists():
        try:
            config = json.loads(file.read_text(encoding='utf-8'))
            domain = str(config.get('moodle_domain', ''))
        except (ValueError, AttributeError):
            raise InstanceError(f'{file} is not a Moodle-DL config. Use another folder.') from None
        if not re.fullmatch(r'localhost(:\d+)?', domain):
            raise InstanceError(f'{file} belongs to another Moodle ("{domain}"). Use another folder.')
    else:
        config.update(CONTENT_OPTIONS)
    config.update(
        {
            'token': token,
            'privatetoken': private_token,
            'moodle_domain': f'localhost:{settings.port}',
            'moodle_path': '/',
            'use_http': not settings.https,
        }
    )
    write_file_atomically(file, json.dumps(config, indent=4), mode=0o600)
    return file


def chosen_settings(args: argparse.Namespace, saved: Settings | None, has_data: bool) -> Settings:
    """The options of `up` win over what the instance used before, which wins over the defaults."""
    if saved and saved.version not in VERSIONS:
        raise InstanceError(
            f'This instance holds data of Moodle {saved.version}, which this script no longer supports. '
            'Run `down --delete-data` and `up`.'
        )
    if saved and has_data and args.version and args.version != saved.version:
        raise InstanceError(
            f'This instance holds data of Moodle {saved.version}. Keep what you need with `snapshot NAME`, then '
            f'run `down --delete-data` and `up --version {args.version}`.'
        )
    return Settings(
        version=args.version or (saved.version if saved else DEFAULT_VERSION),
        port=args.port or (saved.port if saved else default_port(args.instance)),
        https=args.https if args.https is not None else bool(saved and saved.https),
    )


def existing_instance(name: str, home: DataHome) -> Instance:
    settings = home.load_settings(name)
    if settings is None:
        raise InstanceError(f'There is no instance {name} yet. Create it with `up`.')
    return Instance(name, settings, home)


def describe(instance: Instance) -> dict[str, Any]:
    is_running = instance.is_running()
    return {
        'instance': instance.name,
        'project': instance.compose.project,
        'moodle': instance.version.tag,
        'url': instance.settings.wwwroot,
        'running': is_running,
        'data': instance.data_state().value if is_running else None,
    }


# Commands


def command_up(args: argparse.Namespace, home: DataHome) -> None:
    saved = home.load_settings(args.instance)
    unfinished_mark = home.unfinished_mark(args.instance)
    settings = chosen_settings(args, saved, has_data=not unfinished_mark.exists())
    instance = Instance(args.instance, settings, home)
    exists_without_settings = saved is None and instance.compose.exists()
    may_publish_port = exists_without_settings or (saved is not None and saved.port == settings.port)
    if not (may_publish_port and instance.is_running()) and not is_port_free(settings.port):
        raise InstanceError(f'Port {settings.port} is in use by another program. Choose one with `up --port N`.')
    if saved is None and not exists_without_settings:
        write_file_atomically(unfinished_mark, '')
    if exists_without_settings:
        # Only a successful start proves that the settings fit the data.
        instance.start()
        home.save_settings(args.instance, settings)
    else:
        home.save_settings(args.instance, settings)
        instance.start()
    log(f'Test users: {", ".join(TEST_USERS)}. Password of all: {TEST_PASSWORD}')
    print(settings.wwwroot)


def command_down(args: argparse.Namespace, home: DataHome) -> None:
    saved = home.load_settings(args.instance)
    instance = Instance(args.instance, saved or Settings(DEFAULT_VERSION, default_port(args.instance), False), home)
    if saved is None and not instance.compose.exists():
        log(f'There is no instance {args.instance}, nothing to do.')
        return
    instance.stop(args.delete_data)


def command_reset(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_running()
    instance.reset()


def command_snapshot(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_ready()
    instance.save_snapshot(instance.user_snapshot(args.name), overwrite=args.force)


def command_restore(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    snapshot = instance.user_snapshot(args.name)
    instance.require_running()
    instance.restore(snapshot)


def command_snapshots(args: argparse.Namespace, home: DataHome) -> None:
    for version in VERSIONS.values():
        for snapshot in sorted(home.snapshots(version).glob('*')):
            size_mb = sum(file.stat().st_size for file in snapshot.iterdir()) / 1e6
            print(f'{version.name}\t{snapshot.name}\t{size_mb:.0f} MB')


def command_delete_snapshot(args: argparse.Namespace, home: DataHome) -> None:
    if is_made_by_script(args.name) and not args.force:
        raise InstanceError(f'All worktrees start from {args.name}. Use --force if nobody needs it any more.')
    saved = home.load_settings(args.instance)
    version_name = args.version or (saved.version if saved else DEFAULT_VERSION)
    if version_name not in VERSIONS:
        raise InstanceError(f'This script does not support Moodle {version_name} any more. Choose with --version.')
    version = VERSIONS[version_name]
    folder = home.snapshots(version) / checked_name(args.name, 'Snapshot name')
    if not folder.is_dir():
        raise InstanceError(f'There is no snapshot {args.name} for Moodle {version.name}. Choose with --version.')
    shutil.rmtree(folder)


def command_token(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_ready()
    token = instance.site.fetch_token(args.user)
    if args.path:
        file = save_scratch_config(args.path, instance.settings, token, instance.fetch_private_token(token))
        log(f'Wrote {file}')
    print(token)


def command_url(args: argparse.Namespace, home: DataHome) -> None:
    print(existing_instance(args.instance, home).settings.wwwroot)


def command_status(args: argparse.Namespace, home: DataHome) -> None:
    names = home.instance_names() if args.all else [args.instance]
    print(json.dumps([describe(existing_instance(name, home)) for name in names], indent=2))


def command_ws(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    parameters = {}
    for parameter in args.parameters:
        key, separator, value = parameter.partition('=')
        if not separator:
            raise InstanceError(f'"{parameter}" is not of the form name=value.')
        parameters[key] = value
    instance.require_ready()
    answer = instance.site.call(args.function, parameters, instance.site.fetch_token(args.user))
    print(json.dumps(answer, indent=4, ensure_ascii=False))


def command_views(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_ready()
    query = f"""
        SELECT log.id, to_timestamp(log.timecreated) AS time, log.eventname, log.origin,
               CASE WHEN log.contextlevel = 70 THEN log.contextinstanceid END AS cmid
          FROM mdl_logstore_standard_log log
          JOIN mdl_user account ON account.id = log.userid
         WHERE account.username = '{args.user}'
           AND (log.action IN ('viewed', 'downloaded', 'reviewed')
                OR log.origin = 'ws' AND log.eventname <> '\\core\\event\\webservice_function_called')
         ORDER BY log.id"""
    print(instance.query(query, '--csv'), end='')


def command_sql(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_running()
    print(instance.query(args.query, '--csv'), end='')


def command_exec(args: argparse.Namespace, home: DataHome) -> int:
    instance = existing_instance(args.instance, home)
    instance.require_running()
    return instance.execute_in_webserver([args.program, *args.arguments])


def port_number(text: str) -> int:
    """Five digits, so that no site URL is the beginning of another one when links are rewritten."""
    port = int(text)
    if not 10000 <= port <= 65535:
        raise argparse.ArgumentTypeError(f'{port} is not between 10000 and 65535')
    return port


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        '--instance',
        default=os.environ.get('MOODLE_INSTANCE') or default_instance_name(REPO),
        help='name of the instance (default: from this checkout, now %(default)s)',
    )
    parser.add_argument(
        '--home',
        type=Path,
        default=Path(os.environ.get('MOODLE_INSTANCE_HOME') or REPO / 'reference' / 'moodle-instance'),
        help='folder for sources, snapshots and settings (default: reference/moodle-instance)',
    )
    commands = parser.add_subparsers(metavar='command', required=True)

    def add(
        name: str, function: Callable[..., int | None], description: str, changes_instance: bool = False
    ) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=description, description=description)
        command.set_defaults(run=function, changes_instance=changes_instance)
        return command

    up = add(
        'up',
        command_up,
        'start the instance; install and seed it when it has no data; print its URL',
        changes_instance=True,
    )
    up.add_argument('--version', choices=list(VERSIONS), help=f'Moodle version (default {DEFAULT_VERSION})')
    up.add_argument('--port', type=port_number, help='port on 127.0.0.1 (default: from the ticket number)')
    scheme = up.add_mutually_exclusive_group()
    scheme.add_argument('--https', action='store_true', default=None, help='self signed; needed for autologin cookies')
    scheme.add_argument('--http', action='store_false', dest='https', help='back to http (the default)')

    down = add('down', command_down, 'remove the containers; the data stays', changes_instance=True)
    down.add_argument('--delete-data', action='store_true', help='also delete the database and files of the instance')

    add('reset', command_reset, 'go back to the seeded state', changes_instance=True)

    snapshot = add('snapshot', command_snapshot, 'save the current state', changes_instance=True)
    snapshot.add_argument('name')
    snapshot.add_argument('--force', action='store_true', help='replace a snapshot with the same name')

    restore = add('restore', command_restore, 'replace the current state by a snapshot', changes_instance=True)
    restore.add_argument('name')

    add('snapshots', command_snapshots, 'list the snapshots of all worktrees')

    delete_snapshot = add('delete-snapshot', command_delete_snapshot, 'delete a snapshot')
    delete_snapshot.add_argument('name')
    delete_snapshot.add_argument('--version', choices=list(VERSIONS), help='default: the version of the instance')
    delete_snapshot.add_argument('--force', action='store_true', help='also a snapshot the script made itself')

    token = add('token', command_token, 'log in through login/token.php and print the token')
    token.add_argument('--user', choices=TEST_USERS, default=TEST_USERS[0])
    token.add_argument('--path', type=Path, help='also write a config.json for `moodle-dl --path`')

    add('url', command_url, 'print the URL')

    status = add('status', command_status, 'describe the instance as JSON')
    status.add_argument('--all', action='store_true', help='the instances of all worktrees')

    ws = add('ws', command_ws, 'call a web service function and print the JSON answer')
    ws.add_argument('function')
    ws.add_argument('parameters', nargs='*', metavar='name=value', help="for example 'courseids[0]=2'")
    ws.add_argument('--user', choices=TEST_USERS, default=TEST_USERS[0])

    views = add(
        'views',
        command_views,
        'list what Moodle has logged for a user: views, downloads and all events of web services, as CSV',
    )
    views.add_argument('--user', choices=TEST_USERS, default=TEST_USERS[0])

    sql = add('sql', command_sql, 'run a query on the database and print CSV; table prefix mdl_')
    sql.add_argument('query')

    execute = add('exec', command_exec, 'run a command in the web server container, in the Moodle folder')
    execute.add_argument('program')
    execute.add_argument('arguments', nargs=argparse.REMAINDER)

    return parser.parse_args(argv)


def raise_keyboard_interrupt(*_signal: Any) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(argv)
    try:
        checked_name(args.instance, 'Instance name')
        home = DataHome(args.home)
        with home.lock(f'instance-{args.instance}') if args.changes_instance else contextlib.nullcontext():
            return args.run(args, home) or 0
    except (InstanceError, OSError) as error:
        log(f'Error: {error}')
        return 1
    except KeyboardInterrupt:
        log(
            'Interrupted. `status` shows the state of the data. `up` completes a changed URL without loss, and brings '
            'the seeded state when the data was being replaced.'
        )
        return 130


if __name__ == '__main__':
    # Then a timeout ends the running docker command together with the script.
    signal.signal(signal.SIGTERM, raise_keyboard_interrupt)
    sys.exit(main())
