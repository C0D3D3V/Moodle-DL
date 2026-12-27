import logging
from typing import Any, Dict


def move_flat_notification_keys(config: Dict[str, Any]) -> None:
    """
    Move the flat Telegram and Discord keys into the nested objects the notification services read.
    A nested object that already holds values wins. Incomplete flat settings stay untouched.
    """
    _move_flat_telegram_keys(config)
    _move_flat_discord_key(config)


def _move_flat_telegram_keys(config: Dict[str, Any]) -> None:
    flat_keys = ('telegram_token', 'telegram_chatid', 'telegram_send_error_reports')
    if not any(key in config for key in flat_keys):
        return

    token = config.get('telegram_token')
    chat_id = config.get('telegram_chatid')
    if bool(token) != bool(chat_id):
        logging.warning('telegram_token and telegram_chatid in config.json only work together. One is missing.')
        return

    if token:
        _set_unless_configured(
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


def _move_flat_discord_key(config: Dict[str, Any]) -> None:
    webhook_urls = config.get('discord_webhook_urls')
    if not isinstance(webhook_urls, list):
        return

    if webhook_urls:
        _set_unless_configured(config, 'discord', {'webhook_urls': webhook_urls}, ('discord_webhook_urls',))
    del config['discord_webhook_urls']


def _set_unless_configured(config: Dict[str, Any], channel: str, settings: Dict[str, Any], flat_keys) -> None:
    current = config.get(channel)
    if not current:
        config[channel] = settings
    elif not isinstance(current, dict) or any(current.get(key) != value for key, value in settings.items()):
        logging.warning(
            'config.json holds two different %s configurations. "%s" is used. The older %s will be removed'
            ' the next time a setting is saved.',
            channel,
            channel,
            ', '.join(flat_keys),
        )
