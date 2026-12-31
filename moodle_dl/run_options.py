import logging
from collections.abc import Iterable
from typing import Any

from moodle_dl.config import ConfigHelper
from moodle_dl.types import MoodleDlOpts

# The options that can be given as a command line flag and saved in config.json under the same name.
RUN_OPTION_DEFAULTS: dict[str, Any] = {
    'max_parallel_api_calls': 10,
    'max_parallel_downloads': 10,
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
        # bool is a subclass of int, so isinstance() would accept true as a number.
        if type(value) is type(default) and (isinstance(value, bool) or value > 0):
            limit = SAVED_OPTION_LIMITS.get(name, value)
            if value > limit:
                logging.warning('%s in config.json is limited to %d.', name, limit)
            saved[name] = min(value, limit)
        else:
            expected = 'true or false' if isinstance(default, bool) else 'a whole number above 0'
            logging.error('%s in config.json must be %s. The default (%s) is used.', name, expected, default)
    return saved


def save_run_options(config: ConfigHelper, values: dict[str, Any]) -> set[str]:
    "Save the options the user chose. @return: The names of those that changed, for use_changed_run_options()"
    previous = {**RUN_OPTION_DEFAULTS, **get_saved_run_options(config)}
    with config.in_one_write():
        for name, value in values.items():
            config.set_property(name, value)
    return {name for name, value in values.items() if value != previous[name]}


def use_changed_run_options(opts: MoodleDlOpts, config: ConfigHelper, changed: set[str]) -> None:
    "Call it after the options are written. A flag stays in effect for this session unless its option was changed."
    for name in changed:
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
    return flags + format_flags_for_unencrypted_servers(opts.send_token_unencrypted_to)


def format_flags_for_unencrypted_servers(servers: Iterable[str]) -> list[str]:
    return [f'--send-token-unencrypted-to {server}' for server in servers]


def _set_run_options(opts: MoodleDlOpts, saved: dict[str, Any]) -> None:
    for name, value in {**RUN_OPTION_DEFAULTS, **saved, **opts.command_line_options}.items():
        setattr(opts, name, value)
    opts.max_parallel_yt_dlp = min(opts.max_parallel_downloads, opts.max_parallel_yt_dlp, MAX_YT_DLP_THREADS)
