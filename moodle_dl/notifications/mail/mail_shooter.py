import contextlib
import smtplib
from collections.abc import Iterator
from email.message import EmailMessage
from email.utils import formataddr, formatdate, parseaddr
from pathlib import Path

from moodle_dl.notifications.login_errors import describe_failed_login
from moodle_dl.notifications.mail.smtp_connection import SmtpConnection
from moodle_dl.notifications.remote_service import MessageTooLargeError

_TOO_LARGE = 552
# RFC 3463. Some servers send it with another status.
_EXTENDED_CODE_OF_TOO_LARGE = b'5.3.4'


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
        Send a mail. Raise MessageTooLargeError if the server takes only smaller ones.
        @param pictures: The PNG file in this folder for each content id in the HTML
        """
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = self._sender_with_name()
        msg['To'] = target
        msg['Date'] = formatdate(localtime=True)
        # Nobody wants an out of office reply to it.
        msg['Auto-Submitted'] = 'auto-generated'
        msg.set_content(plain_text)
        msg.add_alternative(html_text, subtype='html')

        html_part = msg.get_payload()[1]
        for content_id, file_name in pictures.items():
            picture = (Path(__file__).parent / file_name).read_bytes()
            html_part.add_related(picture, 'image', 'png', cid=f'<{content_id}>', disposition='inline')

        # Send the email with starttls
        with self._connect() as smtp_connection:
            smtp_connection.starttls()
            with describe_failed_login('mail server'):
                smtp_connection.login(self.username, self.password)
            try:
                smtp_connection.send_message(msg)
            except smtplib.SMTPResponseException as error:
                if error.smtp_code == _TOO_LARGE or _starts_with_code_of_too_large(error.smtp_error):
                    raise MessageTooLargeError('The mail is too large for the server.') from error
                raise

    @contextlib.contextmanager
    def _connect(self) -> Iterator[SmtpConnection]:
        smtp_connection = SmtpConnection(self.smtp_server_host, self.smtp_server_port)
        try:
            yield smtp_connection
        finally:
            # smtplib raises an error with the answer to the goodbye, but the mail is already sent or has failed.
            with contextlib.suppress(OSError):
                smtp_connection.quit()
            smtp_connection.close()

    def _sender_with_name(self) -> str:
        "The name that the user gave the sender stays."
        name, address = parseaddr(self.sender)
        return self.sender if name or not address else formataddr(('Moodle-DL', address))


def _starts_with_code_of_too_large(answer: bytes | str) -> bool:
    return (answer if isinstance(answer, bytes) else answer.encode()).startswith(_EXTENDED_CODE_OF_TOO_LARGE)
