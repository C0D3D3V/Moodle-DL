from getpass import getpass

from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.language import language_of_environment
from moodle_dl.notifications import ChannelState, get_channel_state, send_test_message
from moodle_dl.notifications.telegram.telegram_shooter import RequestRejectedError
from moodle_dl.types import MoodleDlOpts


class NotificationsWizard:
    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        self.config = config
        self.opts = opts

    def interactively_configure_all_services(self) -> None:
        services = [
            getattr(self, func)
            for func in dir(self)
            if callable(getattr(self, func))
            and func.startswith("interactively_configure_")
            and func != "interactively_configure_all_services"
        ]
        for service in services:
            service()

    def _shall_set_up(self, channel: str, name: str) -> bool:
        "Asks whether the channel is wanted. @return: False if there is nothing to type in."
        state = get_channel_state(self.config, channel)
        if state == ChannelState.PAUSED:
            print(f'Notifications via {name} are paused. Your settings are kept.')
            if Cutie.prompt_yes_or_no('Do you want to turn them on again with these settings?'):
                self.config.resume_notifications(channel)
                print(f'{name} is on again. What was new during the pause is not sent later.')
                return False
        if Cutie.prompt_yes_or_no(f'Do you want to activate Notifications via {name}?'):
            return True
        if self.config.get_saved_notification_config(channel):
            self._delete_or_pause(channel, name, state)
        return False

    def _delete_or_pause(self, channel: str, name: str, state: ChannelState) -> None:
        if state == ChannelState.OFF:
            question = 'The saved settings are not complete, so nothing is sent there. Do you want to delete them?'
        else:
            question = 'Do you want to delete the settings? If not, they are only paused.'
        if Cutie.prompt_yes_or_no(question):
            self.config.delete_notification_config(channel)
            print(f'The settings are deleted. {name} is off.')
        elif state == ChannelState.OFF:
            print(f'The settings are kept. {name} is off.')
        else:
            self.config.pause_notifications(channel)
            print(f'{name} is paused. It sends no messages and no error reports. Your settings are kept.')

    def _is_test_message_delivered(self, channel: str, channel_config: dict) -> bool:
        print('Sending a test message...')
        try:
            send_test_message(self.config, channel, channel_config)
        except (OSError, RuntimeError, ValueError, RequestRejectedError) as error:
            print(f'Error while sending the test message: {describe_error(error)}')
            return False
        input(
            'Please check if you received the test message.'
            + ' If yes, confirm with Return.\nIf not, exit'
            + ' this program ([CTRL]+[C]) and try again later.'
        )
        return True

    def _save(self, channel: str, channel_config: dict) -> None:
        answer = ''
        while answer not in ['y', 'n']:
            answer = input('Do you want to also get error reports there? [y/n]   ')
        self.config.update_notification_config(channel, {**channel_config, 'send_error_msg': answer == 'y'})
        self.config.resume_notifications(channel)
        # The runs of cron do not know it, and the messages shall come in the language of the test message.
        self.config.remember_system_language(language_of_environment())

    def interactively_configure_mail(self) -> None:
        "Guides the user through the configuration of the mail notification."

        if self._shall_set_up('mail', 'mail'):
            print('[The following Inputs are not validated!]')

            while True:
                sender = input('E-Mail-Address of the Sender:   ')
                server_host = input('Host of the SMTP-Server:   ')
                server_port = input('Port of the SMTP-Server [STARTTLS, default 587]:   ')
                if server_port == '':
                    print('Using default port 587!')
                    server_port = '587'
                username = input('Username for the SMTP-Server:   ')
                password = getpass('Password for the SMTP-Server [no output]:   ')
                target = input('E-Mail-Address of the Target:   ')
                mail_cfg = {
                    'sender': sender,
                    'server_host': server_host,
                    'server_port': server_port,
                    'username': username,
                    'password': password,
                    'target': target,
                }
                if self._is_test_message_delivered('mail', mail_cfg):
                    self._save('mail', mail_cfg)
                    break

    def interactively_configure_telegram(self) -> None:
        "Guides the user through the configuration of the telegram notification."

        if self._shall_set_up('telegram', 'Telegram'):
            print('[The following Inputs are not validated!]')
            print(
                'Open the following link for help in setting up telegram notifications:'
                + ' https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/user/telegram.md'
            )
            while True:
                telegram_cfg = {
                    'token': input('Telegram Token:    '),
                    'chat_id': input('Telegram Chat ID:   '),
                }
                if self._is_test_message_delivered('telegram', telegram_cfg):
                    self._save('telegram', telegram_cfg)
                    break

    def interactively_configure_discord(self) -> None:
        "Guides the user through the configuration of the discord notification."

        if self._shall_set_up('discord', 'Discord'):
            print('[The following Inputs are not validated!]')
            while True:
                webhook_urls = input('Discord webhook URLs separated by commas: ').split(',')
                discord_cfg = {'webhook_urls': [webhook_url.strip() for webhook_url in webhook_urls]}
                if self._is_test_message_delivered('discord', discord_cfg):
                    self._save('discord', discord_cfg)
                    break

    def interactively_configure_ntfy(self) -> None:
        "Guides the user through the configuration of the ntfy notification."

        if self._shall_set_up('ntfy', 'ntfy'):
            print('[The following Inputs are not validated!]')
            while True:
                topic = input('ntfy topic: ')
                server = ''
                if Cutie.prompt_yes_or_no('Do you want to set a custom ntfy server?'):
                    server = input('ntfy server: ')
                ntfy_cfg = {'topic': topic, 'server': server}
                if self._is_test_message_delivered('ntfy', ntfy_cfg):
                    self._save('ntfy', ntfy_cfg)
                    break

    def interactively_configure_xmpp(self) -> None:
        "Guides the user through the configuration of the xmpp notification."

        if self._shall_set_up('xmpp', 'XMPP'):
            print('[The following Inputs are not validated!]')
            while True:
                xmpp_cfg = {
                    'sender': input('JID of the Sender:   '),
                    'password': getpass('Password for the Sender [no output]:   '),
                    'target': input('JID of the Target:   '),
                }
                if self._is_test_message_delivered('xmpp', xmpp_cfg):
                    self._save('xmpp', xmpp_cfg)
                    break
