"What a run without a window says about a damaged config.json that was replaced."

import logging

from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.switched_off import OPEN_ATTEMPTS, SwitchedOff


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
    settings = [
        *switched_off.options,
        *(f'{OPEN_ATTEMPTS} of the course {course_id}' for course_id in switched_off.courses),
    ]
    if switched_off.servers:
        settings.append(f'send_token_unencrypted_to for {", ".join(switched_off.servers)}')
    if settings:
        sentences.append(
            f'These settings were on and are off now: {"; ".join(settings)}. What they allow is not downloaded any'
            ' more. Your files stay. You can switch them on again with `moodle-dl --config`, in the window or in'
            ' config.json.'
        )
    if switched_off.weaker_checks:
        sentences.append('The connection is checked strictly again. If no run works now, this can be the reason.')
    if switched_off.copy:
        sentences.append(
            f'The damaged file is still in the folder as {switched_off.copy}. The key to your account can still'
            ' be in it, so do not give the file to anyone.'
        )
    return ' '.join(sentences)
