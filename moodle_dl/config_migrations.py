from typing import Any


def move_flat_notification_keys(config: dict[str, Any]) -> list[str]:
    """
    Move the flat Telegram and Discord keys into the nested objects the notification services read.
    A nested object that already holds values wins. Incomplete flat settings stay untouched.
    @return: What the user should know about them
    """
    problems = (_move_flat_telegram_keys(config), _move_flat_discord_key(config))
    return [problem for problem in problems if problem is not None]


def _move_flat_telegram_keys(config: dict[str, Any]) -> str | None:
    flat_keys = ('telegram_token', 'telegram_chatid', 'telegram_send_error_reports')
    if not any(key in config for key in flat_keys):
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
            flat_keys,
        )
    for key in flat_keys:
        config.pop(key, None)
    return problem


def _move_flat_discord_key(config: dict[str, Any]) -> str | None:
    webhook_urls = config.get('discord_webhook_urls')
    if not isinstance(webhook_urls, list):
        return None

    problem = None
    if webhook_urls:
        problem = _set_unless_configured(config, 'discord', {'webhook_urls': webhook_urls}, ('discord_webhook_urls',))
    del config['discord_webhook_urls']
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
