from typing import Any

_FLAT_TELEGRAM_KEYS = ('telegram_token', 'telegram_chatid', 'telegram_send_error_reports')
_FLAT_DISCORD_KEY = 'discord_webhook_urls'
# Those that could not be moved stay in the file, and the log already says why.
FLAT_KEYS = (*_FLAT_TELEGRAM_KEYS, _FLAT_DISCORD_KEY)


def move_flat_notification_keys(config: dict[str, Any]) -> list[str]:
    """
    Move the flat Telegram and Discord keys into the nested objects the notification services read.
    A nested object that already holds values wins. Incomplete flat settings stay untouched.
    @return: What the user should know about them
    """
    problems = (_move_flat_telegram_keys(config), _move_flat_discord_key(config))
    return [problem for problem in problems if problem is not None]


def _move_flat_telegram_keys(config: dict[str, Any]) -> str | None:
    if not any(key in config for key in _FLAT_TELEGRAM_KEYS):
        return None

    token = config.get('telegram_token')
    chat_id = config.get('telegram_chatid')
    if bool(token) != bool(chat_id):
        return 'telegram_token and telegram_chatid in config.json only work together. One is missing.'

    problem = None
    if token:
        problem = _set_unless_configured(
            config,
            'telegram',
            {
                'token': token,
                'chat_id': chat_id,
                'send_error_msg': bool(config.get('telegram_send_error_reports', False)),
            },
            _FLAT_TELEGRAM_KEYS,
        )
    for key in _FLAT_TELEGRAM_KEYS:
        config.pop(key, None)
    return problem


def _move_flat_discord_key(config: dict[str, Any]) -> str | None:
    webhook_urls = config.get(_FLAT_DISCORD_KEY)
    if not isinstance(webhook_urls, list):
        return None

    problem = None
    if webhook_urls:
        problem = _set_unless_configured(config, 'discord', {'webhook_urls': webhook_urls}, (_FLAT_DISCORD_KEY,))
    del config[_FLAT_DISCORD_KEY]
    return problem


def _set_unless_configured(config: dict[str, Any], channel: str, settings: dict[str, Any], flat_keys) -> str | None:
    current = config.get(channel)
    if not current:
        config[channel] = settings
    elif not isinstance(current, dict) or any(current.get(key) != value for key, value in settings.items()):
        return (
            f'config.json holds two different {channel} configurations. "{channel}" is used. The older'
            f' {", ".join(flat_keys)} will be removed the next time a setting is saved.'
        )
    return None
