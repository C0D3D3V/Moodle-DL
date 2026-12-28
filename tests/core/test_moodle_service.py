import base64

import pytest

from moodle_dl.censoring import censor
from moodle_dl.moodle.moodle_service import MoodleService


def sso_callback(token: str, private_token: str = None, scheme: str = 'moodledl://token=') -> str:
    "The URL Moodle's admin/tool/mobile/launch.php redirects to after an SSO login."
    payload = f'signature:::{token}'
    if private_token is not None:
        payload += f':::{private_token}'
    return scheme + base64.b64encode(payload.encode()).decode()


def test_extract_token_reads_token_and_private_token():
    assert MoodleService.extract_token(sso_callback('abc123', 'secret456')) == ('abc123', 'secret456')


def test_extract_token_without_private_token():
    assert MoodleService.extract_token(sso_callback('abc123')) == ('abc123', None)


def test_tokens_of_an_sso_login_are_censored_as_soon_as_they_are_known():
    token, private_token = 'tokenofthelogin0123', 'privatetokenofthelogin4567'
    callback = sso_callback(token, private_token)

    MoodleService.extract_token(callback)

    assert censor(f'{callback} {token} {private_token}') == 'moodledl://token=[censored] [censored] [censored]'


def test_extract_token_rejects_a_bare_word():
    assert MoodleService.extract_token('not a callback url') is None


@pytest.mark.parametrize(
    ('mode', 'whitelist', 'blacklist', 'expected'),
    [
        ('whitelist', [1, 2], [], {1, 2}),
        ('whitelist', [], [], set()),
        ('blacklist', [], [3], {1, 2, 4}),
        ('blacklist', [], [], {1, 2, 3, 4}),
    ],
)
def test_should_download_course(mode, whitelist, blacklist, expected):
    selected = {cid for cid in (1, 2, 3, 4) if MoodleService.should_download_course(cid, whitelist, blacklist, mode)}
    assert selected == expected


@pytest.mark.parametrize(
    ('url', 'domain', 'path'),
    [
        ('https://moodle.example.org/', 'moodle.example.org', '/'),
        ('https://example.org/moodle/', 'example.org', '/moodle/'),
        ('https://example.org/moodle', 'example.org', '/moodle/'),
    ],
)
def test_split_moodle_url(url, domain, path):
    assert MoodleService.split_moodle_url(url) == (domain, path)
