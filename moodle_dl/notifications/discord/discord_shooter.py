import json
from urllib.parse import urlsplit

from requests.exceptions import RequestException
from requests.utils import requote_uri

from moodle_dl.censoring import register_secret
from moodle_dl.error_text import describe_answer
from moodle_dl.utils import SslHelper


class DiscordShooter:
    RQ_HEADER = {
        'User-Agent': (
            'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/78.0.3904.108 Safari/537.36'
        ),
        'Content-Type': 'application/json',
    }

    def __init__(self, webhook_url: str):
        self.webhook_url = webhook_url
        for url in (webhook_url, requote_uri(webhook_url)):
            register_secret(urlsplit(url).path.strip('/ '))

    def send_msg(self, text):
        self.send_data(
            {
                'content': text,
                'username': 'Moodle Notifications',
                'avatar_url': 'https://i.imgur.com/J3Pxl41.png',
            }
        )

    def send(self, embeds: list):
        self.send_data(
            {
                'embeds': embeds,
                'username': 'Moodle Notifications',
                'avatar_url': 'https://i.imgur.com/J3Pxl41.png',
            }
        )

    def send_data(self, data: dict):

        session = SslHelper.custom_requests_session(
            skip_cert_verify=False, allow_insecure_ssl=False, use_all_ciphers=False
        )
        try:
            response = session.post(self.webhook_url, data=json.dumps(data), headers=self.RQ_HEADER, timeout=60)
        except RequestException as error:
            # The text of a request error contains the URL, which is a secret.
            raise ConnectionError(f'Discord webhook is not reachable ({type(error).__name__})') from None
        self._check_response_code(response)

    @staticmethod
    def _check_response_code(response):
        # Normally Discord answers with response 204
        if response.status_code not in [200, 204, 400]:
            raise RuntimeError(
                'An unexpected error happened on'
                + " Discord's servers."
                + f' Status code: {str(response.status_code)}'
                + f'\nAnswer: {describe_answer(response)}'
            )
