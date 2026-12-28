import json
import time
from urllib.parse import urlsplit

from requests import Response
from requests.exceptions import RequestException
from requests.utils import requote_uri

from moodle_dl.censoring import register_secret
from moodle_dl.utils import SslHelper


class DiscordShooter:
    RQ_HEADER = {
        'User-Agent': (
            'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/78.0.3904.108 Safari/537.36'
        ),
        'Content-Type': 'application/json',
    }
    MAX_TRIES = 3
    MAX_SECONDS_TO_WAIT = 10

    def __init__(self, webhook_url: str):
        self.webhook_url = webhook_url
        for url in (webhook_url, requote_uri(webhook_url)):
            register_secret(urlsplit(url).path.strip('/ '))

    def send(self, message: dict) -> None:
        "@param message: Has the content and the embeds. Names of files never notify other members of the server."
        data = {**message, 'username': 'Moodle-DL', 'allowed_mentions': {'parse': []}}
        for tries_left in reversed(range(self.MAX_TRIES)):
            response = self._post(data)
            if response.status_code != 429 or not tries_left:
                break
            time.sleep(self._seconds_to_wait(response))
        self._check_response_code(response)

    def _post(self, data: dict) -> Response:
        session = SslHelper.custom_requests_session(
            skip_cert_verify=False, allow_insecure_ssl=False, use_all_ciphers=False
        )
        try:
            return session.post(self.webhook_url, data=json.dumps(data), headers=self.RQ_HEADER, timeout=60)
        except RequestException as error:
            # The text of a request error contains the URL, which is a secret.
            raise ConnectionError(f'Discord webhook is not reachable ({type(error).__name__})') from None

    def _seconds_to_wait(self, response: Response) -> float:
        "Discord takes about 5 messages in 2 seconds, and says when it takes the next one."
        try:
            seconds = float(response.headers.get('Retry-After', 1))
        except ValueError:
            seconds = 1
        return min(max(seconds, 0), self.MAX_SECONDS_TO_WAIT)

    @staticmethod
    def _check_response_code(response: Response) -> None:
        # Normally Discord answers with response 204
        if response.status_code not in [200, 204]:
            raise RuntimeError(
                'An unexpected error happened on'
                + " Discord's servers."
                + f' Status code: {str(response.status_code)}'
                + f'\nHeader: {response.headers}'
                + f'\nResponse: {response.text}'
            )
