"""What the notification of a real sync says. It finds author and subject in the names that a post gets on the disk."""

from types import SimpleNamespace

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.notifications.notifier import notify_about_pending_changes
from moodle_dl.notifications.telegram.telegram_service import TelegramService
from tests.conftest import load_configured, sync
from tests.core.test_embedded_files import add_picture, set_course, set_forum, set_page

TELEGRAM = {'token': '1:fake', 'chat_id': '42'}


@pytest.fixture
def message_after_sync(workdir, fake_moodle, monkeypatch):
    messages = []
    monkeypatch.setattr(TelegramService, 'deliver', lambda _self, items: messages.extend(items))
    options = {'telegram': TELEGRAM, 'language': 'en', 'download_forums': True, 'download_descriptions': True}
    config, opts = load_configured(workdir, fake_moodle, **options)

    def notify():
        sync(config, opts)
        notify_about_pending_changes([TelegramService(config)], StateRecorder(config, opts))
        assert len(messages) == 1
        return SimpleNamespace(title=messages[0].splitlines()[0], text=messages[0])

    return notify


def test_a_post_with_a_picture_and_an_attachment(message_after_sync, fake_moodle):
    picture = add_picture(fake_moodle, '33/mod_forum/post/3/a.png')
    url = fake_moodle.add_file('33/mod_forum/attachment/3/sheet.pdf', b'%PDF-1.4').partition('?')[0]
    attachment = {'filename': 'sheet.pdf', 'filepath': '/', 'filesize': 8, 'timemodified': 1, 'url': url}
    message = f'<p>Bring a laptop.</p><img src="{picture}"><a href="https://a.invalid/map">map</a>'
    set_course(fake_moodle, set_forum(fake_moodle, message, [attachment], subject='Exam date'))

    sent = message_after_sync()

    assert 'New post in Linear Algebra: Exam date' in sent.title
    assert 'Unknown in Questions' in sent.text
    assert 'Bring a laptop.' in sent.text
    assert '- sheet.pdf' in sent.text
    assert 'discuss.php?d=9#p3' in sent.text


def test_a_label_with_a_link_and_a_picture(message_after_sync, fake_moodle):
    picture = add_picture(fake_moodle, '33/mod_label/intro/0/a.png')
    text = f'<p>Read <b>these</b> rules.</p><img src="{picture}"><a href="https://a.invalid/rules">rules</a>'
    set_course(fake_moodle, {'id': 501, 'name': 'Rules', 'modname': 'label', 'description': text})

    sent = message_after_sync()

    assert 'New in Linear Algebra: ' in sent.title
    assert 'Read these rules.' in sent.text


def test_a_page_with_a_picture_in_a_folder(message_after_sync, fake_moodle):
    picture = add_picture(fake_moodle, '33/mod_page/content/0/sub/a.png')
    file = {'filename': 'a.png', 'filepath': '/sub/', 'filesize': 7, 'timemodified': 1, 'fileurl': picture}
    page = f'<p>Bring a laptop.</p><img src="{picture}"><a href="https://a.invalid/map">map</a>'
    set_course(fake_moodle, set_page(fake_moodle, page, [file]))

    sent = message_after_sync()

    assert 'New in Linear Algebra: Notes' in sent.title
    assert 'Bring a laptop.' in sent.text


def test_a_post_with_a_formula_and_code_arrives_unchanged(message_after_sync, fake_moodle):
    message = '<p><b>Aufgabe:</b> Zeige x**2 + y**2 = 2**5 für $a_1 + b_2$.</p><pre>if x:\n    y = f[i](x) ** 2</pre>'
    set_course(fake_moodle, set_forum(fake_moodle, message, subject='Blatt 3'))

    sent = message_after_sync()

    assert 'Aufgabe: Zeige x**2 + y**2 = 2**5 für $a_1 + b_2$.' in sent.text
    assert 'if x:\n    y = f[i](x) ** 2' in sent.text
