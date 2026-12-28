import logging
from dataclasses import dataclass
from typing import Any

from moodle_dl.config import ConfigHelper
from moodle_dl.types import MoodleDlOpts

SMALL_FILE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class DownloadLimits:
    "How many files are downloaded at the same time"

    all_files: int
    # With SMALL_FILE_BYTES or more, or of unknown size
    large_files: int


AUTOMATIC_DOWNLOADS = DownloadLimits(all_files=10, large_files=5)


def get_download_limits(max_parallel_downloads: int | None) -> DownloadLimits:
    "@param max_parallel_downloads: The number of the user, which counts for all files. None for automatic"
    if max_parallel_downloads is None:
        return AUTOMATIC_DOWNLOADS
    return DownloadLimits(all_files=max_parallel_downloads, large_files=max_parallel_downloads)


# The options that can be given as a command line flag and saved in config.json under the same name.
RUN_OPTION_DEFAULTS: dict[str, Any] = {
    'max_parallel_api_calls': 10,
    # See AUTOMATIC_DOWNLOADS
    'max_parallel_downloads': None,
    'max_parallel_yt_dlp': 5,
    'download_chunk_size': 102400,
    'allow_insecure_ssl': False,
    'use_all_ciphers': False,
    'skip_cert_verify': False,
    'verbose': False,
}

MAX_YT_DLP_THREADS = 32

# Moodle servers are shared, so saved values stay within the range the GUI offers.
SAVED_OPTION_LIMITS: dict[str, int] = {
    'max_parallel_api_calls': 50,
    'max_parallel_downloads': 50,
    'max_parallel_yt_dlp': MAX_YT_DLP_THREADS,
    'download_chunk_size': 10 * 1024 * 1024,
}


def describe_default(name: str) -> str:
    default = RUN_OPTION_DEFAULTS[name]
    if default is not None:
        return str(default)
    return (
        f'automatic: up to {AUTOMATIC_DOWNLOADS.all_files} files at a time, of which at most'
        f' {AUTOMATIC_DOWNLOADS.large_files} have {SMALL_FILE_BYTES // 1024**2} MB or more'
    )


def use_command_line_run_options(opts: MoodleDlOpts) -> None:
    "Remember which run options were given as a flag (not None) and fill in the defaults for the others."
    opts.command_line_options = {
        name: getattr(opts, name) for name in RUN_OPTION_DEFAULTS if getattr(opts, name) is not None
    }
    _set_run_options(opts, {})


def use_saved_run_options(opts: MoodleDlOpts, config: ConfigHelper) -> None:
    "Set every run option in opts: a command line flag wins over config.json, which wins over the default."
    saved = get_saved_run_options(config)
    if opts.quiet:
        saved.pop('verbose', None)
    _set_run_options(opts, saved)

    if saved.get('skip_cert_verify') and opts.skip_cert_verify:
        logging.warning('TLS certificates are not verified, because skip_cert_verify is set in config.json.')


def get_saved_run_options(config: ConfigHelper) -> dict[str, Any]:
    "Return the valid run options of config.json. Invalid ones are reported and left out."
    saved = {}
    for name, default in RUN_OPTION_DEFAULTS.items():
        value = config.get_property_or(name)
        if value is None:
            continue
        is_switch = isinstance(default, bool)
        # bool is a subclass of int, so isinstance() would accept true as a number.
        if type(value) is (bool if is_switch else int) and (is_switch or value > 0):
            limit = SAVED_OPTION_LIMITS.get(name, value)
            if value > limit:
                logging.warning('%s in config.json is limited to %d.', name, limit)
            saved[name] = min(value, limit)
        else:
            expected = 'true or false' if is_switch else 'a whole number above 0'
            logging.error(
                '%s in config.json must be %s. The default (%s) is used.', name, expected, describe_default(name)
            )
    return saved


def save_run_options(opts: MoodleDlOpts, config: ConfigHelper, values: dict[str, Any]) -> None:
    """
    Save the options the user chose. A flag stays in effect for this session unless its option was changed.
    @param values: None removes the option from config.json, so that its default applies
    """
    previous = {**RUN_OPTION_DEFAULTS, **get_saved_run_options(config)}
    for name, value in values.items():
        if value is None:
            config.remove_property(name)
        else:
            config.set_property(name, value)
        if value != previous[name]:
            opts.command_line_options.pop(name, None)
    use_saved_run_options(opts, config)


def format_command_line_flags(opts: MoodleDlOpts) -> list[str]:
    "Return the flags in effect as the user would type them."
    flags = []
    for name, value in sorted(opts.command_line_options.items()):
        flag = name.replace('_', '-')
        if isinstance(value, bool):
            flags.append(f'--{flag}' if value else f'--no-{flag}')
        else:
            flags.append(f'--{flag} {value}')
    return flags


def _set_run_options(opts: MoodleDlOpts, saved: dict[str, Any]) -> None:
    for name, value in {**RUN_OPTION_DEFAULTS, **saved, **opts.command_line_options}.items():
        setattr(opts, name, value)
    # The size of videos is not known before their download.
    max_downloads = get_download_limits(opts.max_parallel_downloads).large_files
    opts.max_parallel_yt_dlp = min(max_downloads, opts.max_parallel_yt_dlp, MAX_YT_DLP_THREADS)
