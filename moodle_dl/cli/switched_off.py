"What a run without a window says about a damaged config.json that was replaced."

import logging
from dataclasses import replace

from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.run_options import FLAG_FOR_UNENCRYPTED_SERVERS, flag_of
from moodle_dl.switched_off import COMMAND, SERVERS, SwitchedOff, name_keys_of


def tell_once_what_is_off(config: ConfigHelper) -> None:
    switched_off = config.get_switched_off()
    if (
        switched_off is None
        or switched_off.is_told_by_a_run
        # With --quiet nobody would see it.
        or not logging.getLogger().isEnabledFor(logging.WARNING)
    ):
        return
    logging.warning('%s', _describe(switched_off))
    try:
        config.note_that_a_run_told_what_is_off()
    except OSError as error:
        logging.warning(
            'The next run says this again, because config.json could not be saved: %s', describe_error(error)
        )


def _describe(switched_off: SwitchedOff) -> str:
    sentences = ['The file with your settings (config.json) was damaged and had to be written anew.']
    if switched_off.weaker_checks:
        # A flag of this run can still switch them off.
        sentences.append(
            'config.json does not switch off these checks of the connection any more:'
            f' {", ".join(switched_off.weaker_checks)}. If no run works now, this can be the reason. You can switch'
            ' them off again in the window or in config.json, or for one run with'
            f' `{" ".join(map(flag_of, switched_off.weaker_checks))}`.'
        )
    others = (*switched_off.weaker_checks, COMMAND)
    contents = replace(
        switched_off,
        options=tuple(key for key in switched_off.options if key not in others),
        servers=(),
    )
    if contents.names_something:
        # The wizard does not offer the options of every course.
        ways = 'in the window' if contents.courses else 'with `moodle-dl --config`, in the window'
        sentences.append(
            f'These settings were on and are off now: {"; ".join(name_keys_of(contents))}. What they allow is not'
            f' downloaded any more. Your files stay. You can switch them on again {ways} or in config.json.'
        )
    if switched_off.servers:
        sentences.append(
            'config.json does not allow any more to send the key to your account without encryption to'
            f' {", ".join(switched_off.servers)}. Without that, files from there are not downloaded. You can allow it'
            f' again in the window or with {SERVERS} in config.json, or for one run with'
            f' `{FLAG_FOR_UNENCRYPTED_SERVERS} SERVER`, once for each server.'
        )
    if switched_off.has_command:
        sentences.append(
            f'The command after a download ({COMMAND}) does not run any more, because a program can change all your'
            ' files. You can enter it again in config.json.'
        )
    if switched_off.copy:
        sentences.append(
            f'The damaged file is still in the folder as {switched_off.copy}. The key to your account can still'
            ' be in it, so do not give the file to anyone.'
        )
    return ' '.join(sentences)
