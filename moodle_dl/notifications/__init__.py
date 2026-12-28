from enum import Enum, auto

from moodle_dl.config import ConfigHelper
from moodle_dl.notifications.console.console_service import ConsoleService
from moodle_dl.notifications.discord.discord_service import DiscordService
from moodle_dl.notifications.mail.mail_service import MailService
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.notifications.ntfy.ntfy_service import NtfyService
from moodle_dl.notifications.remote_service import RemoteNotificationService
from moodle_dl.notifications.telegram.telegram_service import TelegramService
from moodle_dl.notifications.xmpp.xmpp_service import XmppService

REMOTE_SERVICES: list[type[RemoteNotificationService]] = [
    DiscordService,
    MailService,
    NtfyService,
    TelegramService,
    XmppService,
]
ALL_SERVICES: list[type[NotificationService]] = [ConsoleService, *REMOTE_SERVICES]


def get_remote_notify_services(config: ConfigHelper) -> list[NotificationService]:
    result_list = []
    for service in REMOTE_SERVICES:
        result_list.append(service(config))
    return result_list


def get_all_notify_services(config: ConfigHelper) -> list[NotificationService]:
    result_list = []
    for service in ALL_SERVICES:
        result_list.append(service(config))
    return result_list


def get_service_class(channel: str) -> type[RemoteNotificationService]:
    "@param channel: The key of the channel in config.json"
    for service_class in REMOTE_SERVICES:
        if service_class.CHANNEL == channel:
            return service_class
    raise ValueError(f'There is no notification channel {channel!r}')


class ChannelState(Enum):
    # Nothing is saved, or not enough to send something
    OFF = auto()
    ON = auto()
    # The settings are kept, and nothing is sent.
    PAUSED = auto()


def get_channel_state(config: ConfigHelper, channel: str) -> ChannelState:
    "@param channel: The key of the channel in config.json"
    service_class = get_service_class(channel)
    if service_class.can_use(config.get_notification_config(channel)):
        return ChannelState.ON
    if service_class.can_use(config.get_paused_notification_config(channel)):
        return ChannelState.PAUSED
    return ChannelState.OFF


def send_test_message(config: ConfigHelper, channel: str, channel_config: dict) -> None:
    """
    Send a message with settings that may not be saved yet. Raises an error if it does not arrive.
    @param channel: The key of the channel in config.json
    """
    service = get_service_class(channel)(config, channel_config)
    if not service.is_configured():
        raise ValueError(f'The settings of the channel {channel!r} are not complete')
    service.send_test_message()
