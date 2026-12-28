from getpass import getpass

from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.notifications.discord.discord_shooter import DiscordShooter
from moodle_dl.notifications.mail.mail_formater import create_full_welcome_mail
from moodle_dl.notifications.mail.mail_shooter import MailShooter
from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter
from moodle_dl.notifications.telegram.telegram_shooter import (
    RequestRejectedError,
    TelegramShooter,
)
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import Cutie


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

    def interactively_configure_mail(self) -> None:
        "Guides the user through the configuration of the mail notification."

        do_mail = Cutie.prompt_yes_or_no('Do you want to activate Notifications via mail?')

        if not do_mail:
            self.config.remove_property('mail')
        else:
            print('[The following Inputs are not validated!]')

            config_valid = False
            while not config_valid:
                sender = input('E-Mail-Address of the Sender:   ')
                server_host = input('Host of the SMTP-Server:   ')
                server_port = input('Port of the SMTP-Server [STARTTLS, default 587]:   ')
                if server_port == '':
                    print('Using default port 587!')
                    server_port = '587'
                username = input('Username for the SMTP-Server:   ')
                password = getpass('Password for the SMTP-Server [no output]:   ')
                target = input('E-Mail-Address of the Target:   ')

                print('Testing Mail-Config...')
                welcome_content = create_full_welcome_mail()
                mail_shooter = MailShooter(sender, server_host, int(server_port), username, password)
                try:
                    mail_shooter.send(target, 'Hey!', welcome_content[0], welcome_content[1])
                except OSError as e:
                    print(f'Error while sending the test mail: {describe_error(e)}')
                    continue
                else:
                    input(
                        'Please check if you received the Welcome-Mail.'
                        + ' If yes, confirm with Return.\nIf not, exit'
                        + ' this program ([CTRL]+[C]) and try again later.'
                    )
                    config_valid = True

                raw_send_error_msg = ''
                while raw_send_error_msg not in ['y', 'n']:
                    raw_send_error_msg = input('Do you want to also get error reports sent by mail? [y/n]   ')
                do_send_error_msg = raw_send_error_msg == 'y'

                mail_cfg = {
                    'sender': sender,
                    'server_host': server_host,
                    'server_port': server_port,
                    'username': username,
                    'password': password,
                    'target': target,
                    'send_error_msg': do_send_error_msg,
                }

                self.config.update_notification_config('mail', mail_cfg)

    def interactively_configure_telegram(self) -> None:
        "Guides the user through the configuration of the telegram notification."

        do_telegram = Cutie.prompt_yes_or_no('Do you want to activate Notifications via Telegram?')

        if not do_telegram:
            self.config.remove_property('telegram')
        else:
            print('[The following Inputs are not validated!]')
            print(
                'Open the following link for help in setting up telegram notifications:'
                + ' https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/user/telegram.md'
            )
            config_valid = False
            while not config_valid:
                telegram_token = input('Telegram Token:    ')
                telegram_chatID = input('Telegram Chat ID:   ')

                print('Testing Telegram-Config...')

                try:
                    telegram_shooter = TelegramShooter(telegram_token, telegram_chatID)
                    telegram_shooter.send('This is a test message from moodle-dl!')
                except (ConnectionError, RuntimeError, RequestRejectedError) as e:
                    print(f'Error while sending the test message: {describe_error(e)}')
                    continue

                else:
                    input(
                        'Please check if you received the Testmessage.'
                        + ' If yes, confirm with Return.\nIf not, exit'
                        + ' this program ([CTRL]+[C]) and try again later.'
                    )
                    config_valid = True

                raw_send_error_msg = ''
                while raw_send_error_msg not in ['y', 'n']:
                    raw_send_error_msg = input('Do you want to also get error reports sent in telegram? [y/n]   ')

                do_send_error_msg = raw_send_error_msg == 'y'

                telegram_cfg = {
                    'token': telegram_token,
                    'chat_id': telegram_chatID,
                    'send_error_msg': do_send_error_msg,
                }

                self.config.update_notification_config('telegram', telegram_cfg)

    def interactively_configure_discord(self) -> None:
        "Guides the user through the configuration of the discord notification."

        do_discord = Cutie.prompt_yes_or_no('Do you want to activate Notifications via Discord?')

        if not do_discord:
            self.config.remove_property('discord')
        else:
            print('[The following Inputs are not validated!]')
            config_valid = False
            while not config_valid:
                webhook_urls = input('Discord webhook URLs separated by commas: ')
                webhook_urls = webhook_urls.split(',')
                webhook_urls = [webhook_url.strip() for webhook_url in webhook_urls]

                print('Testing Dicord-Config...')

                try:
                    for webhook_url in webhook_urls:
                        DiscordShooter(webhook_url).send_msg('This is a test message from moodle-dl!')

                except (ConnectionError, RuntimeError, RequestRejectedError) as e:
                    print(f'Error while sending the test message: {describe_error(e)}')
                    continue

                else:
                    input(
                        'Please check if you received the Testmessage.'
                        + ' If yes, confirm with Return.\nIf not, exit'
                        + ' this program ([CTRL]+[C]) and try again later.'
                    )
                    config_valid = True

                discord_cfg = {'webhook_urls': webhook_urls}

                self.config.update_notification_config('discord', discord_cfg)

    def interactively_configure_ntfy(self) -> None:
        "Guides the user through the configuration of the ntfy notification."

        do_ntfy = Cutie.prompt_yes_or_no('Do you want to activate Notifications via ntfy?')

        if not do_ntfy:
            self.config.remove_property('ntfy')
        else:
            print('[The following Inputs are not validated!]')
            config_valid = False
            while not config_valid:
                topic = input('ntfy topic: ')
                do_ntfy_server = Cutie.prompt_yes_or_no('Do you want to set a custom ntfy server?')
                server = None
                if do_ntfy_server:
                    server = input('ntfy server: ')

                print('Testing server-Config...')

                try:
                    ntfy_shooter = NtfyShooter(topic=topic, server=server)
                    ntfy_shooter.send(title='', message='This is a test message from moodle-dl!')

                except (ConnectionError, RuntimeError) as e:
                    print(f'Error while sending the test message: {describe_error(e)}')
                    continue

                else:
                    input(
                        'Please check if you received the Testmessage.'
                        + ' If yes, confirm with Return.\nIf not, exit'
                        + ' this program ([CTRL]+[C]) and try again later.'
                    )
                    config_valid = True

                ntfy_cfg = {'topic': topic, 'server': server or ''}

                self.config.update_notification_config('ntfy', ntfy_cfg)

    def interactively_configure_xmpp(self) -> None:
        "Guides the user through the configuration of the xmpp notification."

        do_xmpp = Cutie.prompt_yes_or_no('Do you want to activate Notifications via XMPP?')

        if not do_xmpp:
            self.config.remove_property('xmpp')
        else:
            print('[The following Inputs are not validated!]')
            config_valid = False
            while not config_valid:
                sender = input('JID of the Sender:   ')
                password = getpass('Password for the Sender [no output]:   ')
                target = input('JID of the Target:   ')
                print('Testing XMPP-Config...')

                try:
                    xmpp_shooter = XmppShooter(sender, password, target)
                    xmpp_shooter.send('This is a test message from moodle-dl!')
                except (
                    ConnectionError,
                    OSError,
                    RuntimeError,
                ) as e:
                    print(f'Error while sending the test message: {describe_error(e)}')
                    continue

                else:
                    input(
                        'Please check if you received the Testmessage.'
                        + ' If yes, confirm with Return.\nIf not, exit'
                        + ' this program ([CTRL]+[C]) and try again later.'
                    )
                    config_valid = True

                raw_send_error_msg = ''
                while raw_send_error_msg not in ['y', 'n']:
                    raw_send_error_msg = input('Do you want to also get error reports sent in xmpp? [y/n]   ')

                do_send_error_msg = raw_send_error_msg == 'y'

                xmpp_cfg = {
                    'sender': sender,
                    'password': password,
                    'target': target,
                    'send_error_msg': do_send_error_msg,
                }

                self.config.update_notification_config('xmpp', xmpp_cfg)
