import json
from typing import Optional

import requests
from requests.exceptions import RequestException


class NtfyShooter:
    def __init__(self, topic: str, server: Optional[str] = None):
        self.topic = topic
        self.server = server or "https://ntfy.sh/"

    def send(self, title: str, message: str, source_url: Optional[str] = None):
        data = {"topic": self.topic, "title": title, "message": message}
        if source_url:
            data["click"] = source_url
            view_action = {"action": "view", "label": "View", "url": source_url}
            data.setdefault("actions", []).append(view_action)

        try:
            resp = requests.post(self.server, data=json.dumps(data), timeout=60)
        except RequestException as error:
            # The text of a request error contains the URL, which can hold access data.
            raise ConnectionError(f'ntfy is not reachable ({type(error).__name__})') from None
        if not resp.ok:
            raise RuntimeError(f'ntfy rejected the message. Status code: {resp.status_code}')
