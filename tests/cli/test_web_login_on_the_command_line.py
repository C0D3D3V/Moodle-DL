"""What the command line says about a login that would give up https."""

import pytest

from tests.conftest import run_cli, write_config
from tests.fake_web_login import PUBLIC_CONFIG

LOGINS = {
    'web page': (PUBLIC_CONFIG, ['--sso']),
    'password': ('/login/token.php', ['--username', 'student', '--password', 'geheim-7-secret']),
}


@pytest.mark.parametrize(('page', 'options'), LOGINS.values(), ids=LOGINS)
def test_a_login_that_would_go_on_without_encryption_is_explained(workdir, https_moodle, fake_moodle, page, options):
    write_config(workdir, https_moodle, use_http=False)
    https_moodle.web_login.redirects[page] = fake_moodle.base_url.rstrip('/') + page

    result = run_cli('--path', str(workdir), '--new-token', '--skip-cert-verify', *options)

    assert result.returncode != 0
    assert (
        'Moodle-DL stopped this login, because it would go on without encryption. Others in the same network could read'
        ' your password. If you accept that, begin the address with http:// instead of https://.'
    ) in result.stdout + result.stderr
    assert fake_moodle.requests == []
