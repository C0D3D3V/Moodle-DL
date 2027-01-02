import json

import requests
from requests.exceptions import RequestException

from moodle_dl.config_schema import CHANNELS
from moodle_dl.error_text import describe_answer
from moodle_dl.notifications.message import Link
from moodle_dl.notifications.patient_request import PatientSender


class NtfyShooter:
    def __init__(self, topic: str, server: str | None = None):
        self.topic = topic
        self._patient_sender = PatientSender()
        self.server = server or CHANNELS['ntfy'].default_of('server')

    def send(self, title: str, message: str, link: Link | None = None, is_problem: bool = False):
        data = {"topic": self.topic, "title": title, "message": message}
        if is_problem:
            # ntfy shows the sign of this tag before the title.
            data["tags"] = ["warning"]
        if link is not None:
            data["click"] = link.address
            data["actions"] = [{"action": "view", "label": link.text, "url": link.address}]

        try:
            resp = self._patient_sender.send(lambda: requests.post(self.server, data=json.dumps(data), timeout=60))
        except RequestException as error:
            # The text of a request error contains the URL, which can hold access data.
            raise ConnectionError(f'ntfy is not reachable ({type(error).__name__})') from None
        if not resp.ok:
            raise RuntimeError(
                f'ntfy rejected the message. Status code: {resp.status_code}. Answer: {describe_answer(resp)}'
            )
