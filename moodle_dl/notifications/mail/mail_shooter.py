import smtplib
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from pathlib import Path


class MailShooter:
    """
    Encapsulates the sending of notifcation-mails.
    """

    def __init__(self, sender: str, smtp_server_host: str, smtp_server_port: int, username: str, password: str):
        self.sender = sender
        self.smtp_server_host = smtp_server_host
        self.smtp_server_port = smtp_server_port
        self.username = username
        self.password = password

    def send(self, target: str, subject: str, plain_text: str, html_text: str, pictures: dict[str, str]):
        """
        Sends an email
        @param pictures: The PNG file in this folder for each content id in the HTML
        """
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = self._sender_with_name()
        msg['To'] = target
        msg.set_content(plain_text)
        msg.add_alternative(html_text, subtype='html')

        html_part = msg.get_payload()[1]
        for content_id, file_name in pictures.items():
            picture = (Path(__file__).parent / file_name).read_bytes()
            html_part.add_related(picture, 'image', 'png', cid=f'<{content_id}>', disposition='inline')

        # Send the email with starttls
        with smtplib.SMTP(self.smtp_server_host, self.smtp_server_port) as smtp_connection:
            smtp_connection.starttls()
            smtp_connection.login(self.username, self.password)
            smtp_connection.send_message(msg)

    def _sender_with_name(self) -> str:
        "The name that the user gave the sender stays."
        name, address = parseaddr(self.sender)
        return self.sender if name or not address else formataddr(('Moodle-DL', address))
