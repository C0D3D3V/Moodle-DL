"""A local Moodle in Docker with seeded test data and snapshots, one instance per git worktree.

    python3 tools/moodle_instance.py up                       # start Moodle 4.5, install and seed it when needed
    python3 tools/moodle_instance.py up --version 5.3         # the latest release (needs an instance without data)
    python3 tools/moodle_instance.py token --path /tmp/md     # log in as the student, write /tmp/md/config.json
    python3 tools/moodle_instance.py snapshot NAME            # keep the current state under a name
    python3 tools/moodle_instance.py restore NAME             # go back to a named state
    python3 tools/moodle_instance.py reset                    # go back to the seeded state
    python3 tools/moodle_instance.py down [--delete-data]     # stop, with --delete-data also throw it away

All commands: --help and tools/moodle-instance/README.md. Needs git and Docker with Compose, nothing else.
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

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

EVERY_CONTENT_KIND = {
    'download_submissions': True,
    'download_descriptions': True,
    'download_links_in_descriptions': True,
    'download_databases': True,
    'download_forums': True,
    'download_quizzes': True,
    'download_lessons': True,
    'download_workshops': True,
    'download_books': True,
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
    """The name for a checkout: `main`, or the worktree's own name (`Moodle-DL-t-035` -> `t-035`)."""
    if (checkout / '.git').is_dir():
        return 'main'
    ticket = re.search(r't-\d+$', checkout.name.lower())
    if ticket:
        return ticket.group()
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
    """Asks for a listener. Trying to bind instead would fail for a minute after `down` (TIME_WAIT)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        return probe.connect_ex(('127.0.0.1', port)) != 0


def checked_name(name: str, what: str) -> str:
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', name):
        raise InstanceError(f'{what} "{name}" may contain only a-z, 0-9, "-" and "_", and starts with a-z or 0-9.')
    return name


def seed_fingerprint(assets: Path = ASSETS) -> str:
    """Changes whenever a file changes that decides what the seeded state looks like."""
    digest = hashlib.sha256()
    for file in sorted((assets / 'php').rglob('*')):
        if file.is_file():
            digest.update(file.relative_to(assets).as_posix().encode() + b'\0')
            digest.update(file.read_bytes().replace(b'\r\n', b'\n') + b'\0')
    return digest.hexdigest()[:12]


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

    def __init__(self, project: str, variables: Dict[str, str]):
        self.project = project
        self._command = ['docker', 'compose', '-p', project, '-f', str(ASSETS / 'compose.yml')]
        self._env = {**os.environ, **variables}

    def run(self, *args: str, stdin: Any = subprocess.DEVNULL, stdout: Any = None) -> None:
        """Raises InstanceError when the command fails. Without `stdout` its output goes to stderr."""
        try:
            result = subprocess.run(
                [*self._command, *args], env=self._env, stdin=stdin, stdout=stdout or sys.stderr, check=False
            )
        except FileNotFoundError:
            raise InstanceError('Docker is not installed or not on the PATH.') from None
        if result.returncode != 0:
            raise InstanceError(f'docker compose {args[0]} failed (exit {result.returncode}), see the output above.')

    def output(self, *args: str) -> str:
        try:
            result = subprocess.run(
                [*self._command, *args],
                env=self._env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding='utf-8',
                check=False,
            )
        except FileNotFoundError:
            raise InstanceError('Docker is not installed or not on the PATH.') from None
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

    def settings_file(self, instance_name: str) -> Path:
        return self.path / 'instances' / f'{instance_name}.json'

    def load_settings(self, instance_name: str) -> Optional[Settings]:
        file = self.settings_file(instance_name)
        try:
            return Settings(**json.loads(file.read_text(encoding='utf-8')))
        except FileNotFoundError:
            return None
        except (ValueError, TypeError) as error:
            raise InstanceError(f'{file} is damaged ({error}). Delete it and run `up` again.') from None

    def save_settings(self, instance_name: str, settings: Settings) -> None:
        file = self.settings_file(instance_name)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(asdict(settings), indent=2) + '\n', encoding='utf-8')

    def instance_names(self) -> List[str]:
        return sorted(file.stem for file in (self.path / 'instances').glob('*.json'))

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """Lets only one agent at a time fetch a source or build the seeded snapshot."""
        if fcntl is None:
            yield
            return
        self.path.mkdir(parents=True, exist_ok=True)
        with open(self.path / 'lock', 'w', encoding='utf-8') as lock_file:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log('Waiting for another instance that is being prepared ...')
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
        if subprocess.run([*clone, MOODLE_GIT_URL, str(partial)], stdout=sys.stderr, check=False).returncode != 0:
            raise InstanceError(f'Could not clone Moodle {version.tag} from {MOODLE_GIT_URL}.')
        head = subprocess.run(
            ['git', '-C', str(partial), 'rev-parse', 'HEAD'], capture_output=True, encoding='utf-8', check=True
        ).stdout.strip()
        if head != version.commit:
            raise InstanceError(f'Tag {version.tag} is commit {head}, expected {version.commit}.')
        (partial / 'config.php').write_text(
            "<?php\nrequire('/instance/config.php');\nrequire_once(__DIR__ . '/lib/setup.php');\n", encoding='utf-8'
        )
        partial.rename(target)


class Site:
    """HTTP access to the instance as a test user, the way an app talks to Moodle."""

    def __init__(self, wwwroot: str):
        self.wwwroot = wwwroot
        # The certificate of an https instance is self signed, and the host is always localhost.
        self._ssl_context = ssl._create_unverified_context() if wwwroot.startswith('https:') else None

    def fetch(self, path: str, data: Optional[Dict[str, str]] = None) -> bytes:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        try:
            with urllib.request.urlopen(
                f'{self.wwwroot}/{path}', data=body, timeout=120, context=self._ssl_context
            ) as response:
                return response.read()
        except OSError as error:
            raise InstanceError(f'{self.wwwroot}/{path} does not answer: {error}') from None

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
        answer = json.loads(self.fetch('login/token.php', login))
        if 'token' not in answer:
            raise InstanceError(f'Moodle gave {username} no token: {answer.get("error", answer)}')
        return answer['token']

    def call(self, function: str, parameters: Dict[str, str], token: str) -> Any:
        """The answer of a web service function, also when it is one of Moodle's error objects."""
        # The two settings are the ones Moodle-DL sends.
        data = {'moodlewssettingfilter': 'true', 'moodlewssettingfileurl': 'true', **parameters}
        data.update({'wsfunction': function, 'wstoken': token})
        return json.loads(self.fetch('webservice/rest/server.php?moodlewsrestformat=json', data))


class Instance:
    """One Moodle with its own containers, volumes and port."""

    def __init__(self, name: str, settings: Settings, home: DataHome, compose: Optional[Compose] = None):
        self.name = name
        self.settings = settings
        self.home = home
        self.version = VERSIONS[settings.version]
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

    def start(self) -> None:
        """Containers up and the site filled, from the seeded snapshot or by installing Moodle."""
        with self.home.lock():
            fetch_source(self.version, self.home.source(self.version))
        with logged_step('Starting the containers'):
            self.compose.run('up', '--detach', '--wait', '--quiet-pull')
        seed = self._site_marker('seed')
        if seed is None:
            self.reset()
        else:
            self._align_site_url()
            if seed != seed_fingerprint():
                log('Note: the seed scripts changed since this instance was seeded. `reset` applies them.')
        self.site.wait_until_ready()

    def stop(self, delete_data: bool) -> None:
        self.compose.run('down', *(['--volumes'] if delete_data else []))
        if delete_data:
            self.home.settings_file(self.name).unlink(missing_ok=True)

    # Commands inside the containers

    def run_in_webserver(self, *command: str, stdin: Any = subprocess.DEVNULL, stdout: Any = None) -> None:
        self.compose.run('exec', '-T', '-u', 'www-data', 'webserver', *command, stdin=stdin, stdout=stdout)

    def run_in_db(self, *command: str, stdin: Any = subprocess.DEVNULL, stdout: Any = None) -> None:
        self.compose.run('exec', '-T', 'db', *command, stdin=stdin, stdout=stdout)

    def query(self, sql: str, *psql_options: str) -> str:
        psql = ['psql', '-U', 'moodle', '-d', 'moodle', '-v', 'ON_ERROR_STOP=1', '-X', *psql_options, '-c', sql]
        return self.compose.output('exec', '-T', 'db', *psql)

    # States

    def seeded_snapshot(self) -> Path:
        return self.home.snapshots(self.version) / f'{SEEDED}-{seed_fingerprint()}'

    def user_snapshot(self, name: str) -> Path:
        checked_name(name, 'Snapshot name')
        if name.startswith((INSTALLED, SEEDED)):
            raise InstanceError(
                f'Names starting with "{INSTALLED}" or "{SEEDED}" are reserved. Use `reset` for the seeded state.'
            )
        return self.home.snapshots(self.version) / name

    def reset(self) -> None:
        with self.home.lock():
            if not self.seeded_snapshot().is_dir():
                self._install()
                self._seed()
                self.save_snapshot(self.seeded_snapshot())
                return
        self.load_snapshot(self.seeded_snapshot())

    def save_snapshot(self, target: Path, overwrite: bool = False) -> None:
        if target.exists() and not overwrite:
            raise InstanceError(f'The snapshot {target.name} exists. Use --force to replace it.')
        partial = target.with_name(f'{target.name}.partial-{self.name}')
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        with logged_step(f'Saving snapshot {target.name}'):
            with open(partial / 'database.dump', 'wb') as dump:
                self.run_in_db('pg_dump', '-U', 'moodle', '-Fc', 'moodle', stdout=dump)
            with open(partial / 'moodledata.tar', 'wb') as archive:
                excludes = [f'--exclude=./{folder}' for folder in MOODLEDATA_NOT_IN_SNAPSHOTS]
                self.run_in_webserver('tar', '-C', MOODLEDATA, *excludes, '-cf', '-', '.', stdout=archive)
            if target.exists():
                shutil.rmtree(target)
            partial.rename(target)

    def load_snapshot(self, snapshot: Path) -> None:
        if not snapshot.is_dir():
            raise InstanceError(f'There is no snapshot {snapshot.name} for Moodle {self.version.tag}.')
        with logged_step(f'Restoring snapshot {snapshot.name}'):
            self._empty_the_site()
            with open(snapshot / 'database.dump', 'rb') as dump:
                self.run_in_db('pg_restore', '-U', 'moodle', '--no-owner', '-d', 'moodle', stdin=dump)
            with open(snapshot / 'moodledata.tar', 'rb') as archive:
                self.run_in_webserver('tar', '-C', MOODLEDATA, '--no-overwrite-dir', '-xf', '-', stdin=archive)
            self._align_site_url()
            self.run_in_webserver('php', 'admin/cli/purge_caches.php')

    def _empty_the_site(self) -> None:
        self.run_in_db('dropdb', '-U', 'moodle', '--maintenance-db=postgres', '--if-exists', '--force', 'moodle')
        self.run_in_db('createdb', '-U', 'moodle', '--maintenance-db=postgres', 'moodle')
        self.run_in_webserver('find', MOODLEDATA, '-mindepth', '1', '-delete')

    def _install(self) -> None:
        installed = self.home.snapshots(self.version) / INSTALLED
        if installed.is_dir():
            self.load_snapshot(installed)
            return
        with logged_step(f'Installing Moodle {self.version.tag}'):
            self._empty_the_site()
            self.run_in_webserver(
                'php',
                'admin/cli/install_database.php',
                '--agree-license',
                '--fullname=Moodle-DL Test Site',
                '--shortname=Test Site',
                f'--adminpass={TEST_PASSWORD}',
                '--adminemail=admin@example.com',
            )
            self._set_site_marker('wwwroot', self.settings.wwwroot)
        self.save_snapshot(installed)

    def _seed(self) -> None:
        with logged_step('Seeding the test data'):
            self.run_in_webserver('php', '/instance/seed.php', f'--password={TEST_PASSWORD}')
            self._set_site_marker('seed', seed_fingerprint())

    # Markers in the site's own config table say how its data was made, and travel with every snapshot.

    def _site_marker(self, name: str) -> Optional[str]:
        if not self.query("SELECT to_regclass('mdl_config')", '-At').strip():
            return None
        return self.query(f"SELECT value FROM mdl_config WHERE name = 'moodledl_{name}'", '-At').strip() or None

    def _set_site_marker(self, name: str, value: str) -> None:
        self.query(
            f"INSERT INTO mdl_config (name, value) VALUES ('moodledl_{name}', '{value}') "
            'ON CONFLICT (name) DO UPDATE SET value = excluded.value'
        )

    def _align_site_url(self) -> None:
        """Rewrites absolute links when the data was made on another port or scheme."""
        made_with = self._site_marker('wwwroot')
        if made_with == self.settings.wwwroot:
            return
        with logged_step(f'Rewriting {made_with} to {self.settings.wwwroot}'):
            self.run_in_webserver(
                'php',
                f'{self._web_folder()}admin/tool/replace/cli/replace.php',
                f'--search={made_with}',
                f'--replace={self.settings.wwwroot}',
                '--shorten',
                '--non-interactive',
                stdout=subprocess.DEVNULL,
            )
            self._set_site_marker('wwwroot', self.settings.wwwroot)
            self.run_in_webserver('php', 'admin/cli/purge_caches.php')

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
    """Writes a config.json that downloads every content kind; other keys of an existing one are kept."""
    folder = folder.expanduser().resolve()
    if folder == REPO or REPO in folder.parents:
        raise InstanceError(f'{folder} is inside the repository. Use a scratch folder outside of it.')
    file = folder / 'config.json'
    config: Dict[str, Any] = {}
    if file.exists():
        try:
            config = json.loads(file.read_text(encoding='utf-8'))
            domain = str(config.get('moodle_domain', ''))
        except (ValueError, AttributeError):
            raise InstanceError(f'{file} is not a Moodle-DL config. Use another folder.') from None
        if not re.fullmatch(r'localhost(:\d+)?', domain):
            raise InstanceError(f'{file} belongs to another Moodle ("{domain}"). Use another folder.')
    else:
        config.update(EVERY_CONTENT_KIND)
    config.update(
        {
            'token': token,
            'privatetoken': private_token,
            'moodle_domain': f'localhost:{settings.port}',
            'moodle_path': '/',
            'use_http': not settings.https,
        }
    )
    folder.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as config_file:
        json.dump(config, config_file, indent=4)
    return file


def chosen_settings(args: argparse.Namespace, saved: Optional[Settings]) -> Settings:
    """The options of `up` win over what the instance used before, which wins over the defaults."""
    if saved and args.version and args.version != saved.version:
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


def describe(instance: Instance) -> Dict[str, Any]:
    return {
        'instance': instance.name,
        'project': instance.compose.project,
        'moodle': instance.version.tag,
        'url': instance.settings.wwwroot,
        'running': instance.is_running(),
    }


# Commands


def command_up(args: argparse.Namespace, home: DataHome) -> None:
    saved = home.load_settings(args.instance)
    settings = chosen_settings(args, saved)
    instance = Instance(args.instance, settings, home)
    publishes_port_itself = bool(saved and saved.port == settings.port and instance.is_running())
    if not publishes_port_itself and not is_port_free(settings.port):
        raise InstanceError(f'Port {settings.port} is in use by another program. Choose one with `up --port N`.')
    home.save_settings(args.instance, settings)
    instance.start()
    log(f'Test users: {", ".join(TEST_USERS)}. Password of all: {TEST_PASSWORD}')
    print(settings.wwwroot)


def command_down(args: argparse.Namespace, home: DataHome) -> None:
    existing_instance(args.instance, home).stop(args.delete_data)


def command_reset(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_running()
    instance.reset()


def command_snapshot(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_running()
    instance.save_snapshot(instance.user_snapshot(args.name), overwrite=args.force)


def command_restore(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    snapshot = instance.user_snapshot(args.name)
    instance.require_running()
    instance.load_snapshot(snapshot)


def command_snapshots(args: argparse.Namespace, home: DataHome) -> None:
    for version in VERSIONS.values():
        for snapshot in sorted(home.snapshots(version).glob('*')):
            size_mb = sum(file.stat().st_size for file in snapshot.iterdir()) / 1e6
            print(f'{version.name}\t{snapshot.name}\t{size_mb:.0f} MB')


def command_delete_snapshot(args: argparse.Namespace, home: DataHome) -> None:
    saved = home.load_settings(args.instance)
    version = VERSIONS[args.version or (saved.version if saved else DEFAULT_VERSION)]
    folder = home.snapshots(version) / checked_name(args.name, 'Snapshot name')
    if not folder.is_dir():
        raise InstanceError(f'There is no snapshot {args.name} for Moodle {version.name}. Choose with --version.')
    shutil.rmtree(folder)


def command_token(args: argparse.Namespace, home: DataHome) -> None:
    instance = existing_instance(args.instance, home)
    instance.require_running()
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
    answer = instance.site.call(args.function, parameters, instance.site.fetch_token(args.user))
    print(json.dumps(answer, indent=4, ensure_ascii=False))


def command_sql(args: argparse.Namespace, home: DataHome) -> None:
    print(existing_instance(args.instance, home).query(args.query, '--csv'), end='')


def command_exec(args: argparse.Namespace, home: DataHome) -> None:
    existing_instance(args.instance, home).run_in_webserver(*args.command, stdin=sys.stdin, stdout=sys.stdout)


def parse_arguments(argv: Optional[List[str]]) -> argparse.Namespace:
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

    def add(name: str, function, description: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=description, description=description)
        command.set_defaults(run=function)
        return command

    up = add('up', command_up, 'start the instance; install and seed it when it has no data; print its URL')
    up.add_argument('--version', choices=list(VERSIONS), help=f'Moodle version (default {DEFAULT_VERSION})')
    up.add_argument('--port', type=int, help='port on 127.0.0.1 (default: from the ticket number)')
    scheme = up.add_mutually_exclusive_group()
    scheme.add_argument('--https', action='store_true', default=None, help='self signed; needed for autologin cookies')
    scheme.add_argument('--http', action='store_false', dest='https', help='back to http (the default)')

    down = add('down', command_down, 'remove the containers; the data stays')
    down.add_argument('--delete-data', action='store_true', help='also delete the database and files of the instance')

    add('reset', command_reset, 'go back to the seeded state')

    snapshot = add('snapshot', command_snapshot, 'save the current state')
    snapshot.add_argument('name')
    snapshot.add_argument('--force', action='store_true', help='replace a snapshot with the same name')

    restore = add('restore', command_restore, 'replace the current state by a snapshot')
    restore.add_argument('name')

    add('snapshots', command_snapshots, 'list the snapshots of all worktrees')

    delete_snapshot = add('delete-snapshot', command_delete_snapshot, 'delete a snapshot')
    delete_snapshot.add_argument('name')
    delete_snapshot.add_argument('--version', choices=list(VERSIONS), help='default: the version of the instance')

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

    sql = add('sql', command_sql, 'run a query on the database and print CSV; table prefix mdl_')
    sql.add_argument('query')

    execute = add('exec', command_exec, 'run a command in the web server container, in the Moodle folder')
    execute.add_argument('command', nargs=argparse.REMAINDER)

    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_arguments(argv)
    try:
        checked_name(args.instance, 'Instance name')
        args.run(args, DataHome(args.home))
    except InstanceError as error:
        log(f'Error: {error}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
