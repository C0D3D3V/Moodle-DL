"""An error of a mail or chat server never shows the password, however the server repeats it."""

import base64
import smtplib

import pytest

from moodle_dl.error_text import describe_error, describe_traceback
from moodle_dl.notifications.mail import mail_shooter
from moodle_dl.notifications.mail.mail_shooter import MailShooter
from moodle_dl.notifications.xmpp import xmpp_shooter
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter

USER = 'robin'
PASSWORD = 'geheim7'


def encoded(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


ANSWERS = {
    'plain': f'authentication failed: user {USER}, password {PASSWORD}',
    'LOGIN': f'authentication failed: {encoded(PASSWORD)}',
    'LOGIN without padding': f'authentication failed: {encoded(PASSWORD).rstrip("=")}',
    'PLAIN': f'authentication failed: AUTH PLAIN {encoded(f"{chr(0)}{USER}{chr(0)}{PASSWORD}")}',
}


class RepeatingMailServer:
    "Stands in for smtplib.SMTP."

    answer = ''

    def __init__(self, *_address):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        return None

    def starttls(self):
        pass

    def login(self, _username, _password):
        raise smtplib.SMTPAuthenticationError(535, self.answer.encode())


def error_of_a_mail(monkeypatch, answer: str, password: str = PASSWORD) -> Exception:
    monkeypatch.setattr(mail_shooter.smtplib, 'SMTP', type('Server', (RepeatingMailServer,), {'answer': answer}))
    with pytest.raises(OSError) as raised:
        MailShooter('a@example.org', 'smtp.invalid', 587, USER, password).send('b@example.org', 's', 't', 'h', {})
    return raised.value


def error_of_a_chat(monkeypatch, answer: str) -> Exception:
    class RepeatingClient:
        def __init__(self, **_options):
            pass

        def connect(self):
            return True

        def auth(self, **_login):
            raise RuntimeError(answer)

    monkeypatch.setattr(xmpp_shooter.xmpp, 'Client', RepeatingClient)
    with pytest.raises((OSError, RuntimeError)) as raised:
        XmppShooter(f'{USER}@chat.invalid', PASSWORD, 'b@chat.invalid').send('text')
    return raised.value


@pytest.mark.parametrize('error_of', [error_of_a_mail, error_of_a_chat], ids=['mail', 'xmpp'])
@pytest.mark.parametrize('answer', ANSWERS.values(), ids=ANSWERS)
def test_a_login_error_does_not_repeat_the_password(monkeypatch, error_of, answer):
    error = error_of(monkeypatch, answer)

    shown = describe_error(error) + describe_traceback(error)
    assert 'authentication failed' in shown
    assert '[censored]' in shown
    assert not any(form.rstrip('=') in shown for form in (PASSWORD, encoded(PASSWORD), answer.split()[-1]))


def test_an_error_without_the_password_stays_as_it_is(monkeypatch):
    error = error_of_a_mail(monkeypatch, 'authentication failed', password='a')

    assert isinstance(error, smtplib.SMTPAuthenticationError)
    assert 'authentication failed' in describe_error(error)


def test_the_chat_library_prints_no_debug_output(monkeypatch):
    options = {}
    monkeypatch.setattr(xmpp_shooter.xmpp, 'Client', lambda **given: options.update(given))

    XmppShooter(f'{USER}@chat.invalid', PASSWORD, 'b@chat.invalid')

    assert options['debug'] is False
