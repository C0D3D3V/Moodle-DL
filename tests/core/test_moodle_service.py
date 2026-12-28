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


@pytest.mark.parametrize(
    ('address', 'url_base'),
    [
        ('https://moodle.example/learn', 'https://moodle.example/learn/'),
        (' HTTP://localhost:8000 ', 'http://localhost:8000/'),
        ('https://moodle.example/?redirect=0#top', 'https://moodle.example/'),
        ('https://m\u00fcnchen.example/', 'https://m\u00fcnchen.example/'),
        (
            'https://\u0939\u093f\u0928\u094d\u0926\u0940.example/',
            'https://\u0939\u093f\u0928\u094d\u0926\u0940.example/',
        ),
        ('https://moodle-entwicklung-fakultaet-informatik', 'https://moodle-entwicklung-fakultaet-informatik/'),
        ('https://moodle_test.example.', 'https://moodle_test.example./'),
        ('https://[::1]:8443/moodle/', 'https://[::1]:8443/moodle/'),
        ('https://user:password@moodle.example/', 'https://user:password@moodle.example/'),
    ],
)
def test_address_of_a_moodle(address, url_base):
    assert MoodleService.parse_moodle_url(address).url_base == url_base


@pytest.mark.parametrize(
    'address',
    [
        sso_callback('4b1f0c7de92a83655fd1b07ac3e84926'),
        'https://' + sso_callback('4b1f0c7de92a83655fd1b07ac3e84926'),
        'https://' + sso_callback('4b1f0c7de92a83655fd1b07ac3e84926', scheme=''),
        'https://4b1f0c7de92a83655fd1b07ac3e84926',
        'https://moodle.example/token=TmV2ZXIgc2hvdyB0aGlz',
        'https://moodle.example/token%3DTmV2ZXIgc2hvdyB0aGlz',
        'https://moodle example/',
        'https://moodle..example/',
        'https://user:12/password@moodle.example/',
        'https://moodle.example:TmV2ZXIgc2hvdyB0aGlz/',
        'https://[TmV2ZXIgc2hvdyB0aGlz/',
        'moodle.example',
        'https://',
    ],
)
def test_text_that_is_no_address_of_a_moodle_is_refused_and_not_repeated(address):
    with pytest.raises(ValueError, match=r'^This is not an address of a Moodle\. Copy it from your browser\.$'):
        MoodleService.parse_moodle_url(address)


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
