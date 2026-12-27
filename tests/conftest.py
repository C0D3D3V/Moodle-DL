import asyncio
import json
import re
from pathlib import Path

import pytest

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.main import get_parser, post_process_opts
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import MoodleDlOpts
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, FakeMoodle


@pytest.fixture
def fake_moodle(httpserver) -> FakeMoodle:
    site = FakeMoodle(base_url=httpserver.url_for('/'))
    httpserver.expect_request(re.compile('.*')).respond_with_handler(site.handle)
    return site


def make_opts(path: Path, *extra_args: str) -> MoodleDlOpts:
    args = ['--path', str(path), *extra_args]
    return post_process_opts(MoodleDlOpts(**vars(get_parser().parse_args(args))))


def write_config(path: Path, site: FakeMoodle, **options) -> Path:
    "Write a config.json that points at the fake site, as `moodle-dl --init` would."
    config = {
        'token': TOKEN,
        'privatetoken': PRIVATE_TOKEN,
        'moodle_domain': site.domain,
        'moodle_path': '/',
        'use_http': True,
        'download_course_ids': [],
        'dont_download_course_ids': [],
        'course_filter_mode': 'blacklist',
        'write_link': False,
    }
    config.update(options)
    config_path = path / 'config.json'
    config_path.write_text(json.dumps(config, indent=4), encoding='utf-8')
    return config_path


def load_configured(path: Path, site: FakeMoodle, **options):
    "Write a config.json with the options and return the loaded ConfigHelper and opts."
    write_config(path, site, **options)
    opts = make_opts(path)
    config = ConfigHelper(opts)
    config.load()
    return config, opts


def sync(config, opts):
    database = StateRecorder(config, opts)
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    downloader = DownloadService(changes, config, opts, database)
    downloader.run()
    return changes, downloader.get_failed_tasks()


def changed_files(changes):
    return [file for course in changes for file in course.files]


@pytest.fixture
def workdir(tmp_path) -> Path:
    "A Moodle-DL working directory: config, database and downloads live here."
    path = tmp_path / 'moodle'
    path.mkdir()
    return path


@pytest.fixture
def configured(workdir, fake_moodle):
    "A loaded ConfigHelper and opts for a workdir that points at the fake site."
    return load_configured(workdir, fake_moodle)
