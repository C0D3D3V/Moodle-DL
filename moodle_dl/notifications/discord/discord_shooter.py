import json
from urllib.parse import urlsplit

from requests import Response
from requests.exceptions import RequestException
from requests.utils import requote_uri

from moodle_dl.censoring import register_secret
from moodle_dl.error_text import describe_answer
from moodle_dl.notifications.patient_request import PatientSender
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
        self._patient_sender = PatientSender()
        for url in (webhook_url, requote_uri(webhook_url)):
            register_secret(urlsplit(url).path.strip('/ '))

    def send(self, message: dict) -> None:
        "@param message: Has the content and the embeds. Names of files never notify other members of the server."
        data = {**message, 'username': 'Moodle-DL', 'allowed_mentions': {'parse': []}}
        self._check_response_code(self._patient_sender.send(lambda: self._post(data)))

    def _post(self, data: dict) -> Response:
        session = SslHelper.custom_requests_session(
            skip_cert_verify=False, allow_insecure_ssl=False, use_all_ciphers=False
        )
        try:
            return session.post(self.webhook_url, data=json.dumps(data), headers=self.RQ_HEADER, timeout=60)
        except RequestException as error:
            # The text of a request error contains the URL, which is a secret.
            raise ConnectionError(f'Discord webhook is not reachable ({type(error).__name__})') from None

    @staticmethod
    def _check_response_code(response: Response) -> None:
        # Normally Discord answers with response 204
        if response.status_code not in [200, 204]:
            raise RuntimeError(
                'An unexpected error happened on'
                + " Discord's servers."
                + f' Status code: {str(response.status_code)}'
                + f'\nAnswer: {describe_answer(response)}'
            )
