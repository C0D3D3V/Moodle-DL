# Obtain a token

The Moodle REST server accepts GET/**POST** parameters and return XML/JSON values. 

The [official documentation](https://docs.moodle.org/dev/Creating_a_web_service_client) describes how to get a token for a normal login.

On most instances of Moodle, only one external service, if any, is enabled, and that is the Moodle app with the identifier `moodle_mobile_app`.

The following data are required as post data:

        'username': username,
        'password': password,
        'service': 'moodle_mobile_app'

These data are sent to: `https://www.yourmoodle.com/login/token.php`

As an answer you get the token as JSON or an error message also as JSON:

    {
        "token": "9859148a89546f0efe716a58e340849b",
        "privatetoken": "8RpHJevJ42W7QN23OMkeYcdOYw3YfWgWGKsak7WB3Z88wcApSCVZ9TgY6M5fEO1m"
    }


### Find the Moodle behind an address

Read in Moodle 4.5 and the app 5.3.0 (`src/core/services/sites.ts`, `checkSite()`), tried with 4.5. Our code: `moodle_dl/core/site_check.py`.

`tool_mobile_get_public_config` (`lib/ajax/service-nologin.php`) answers only below the address of the Moodle, so the check cuts the copied address back to it: at the
first folder that belongs to Moodle (`course`, `mod`, `login` ...), then at the last one, because the folder of a Moodle can have such a name too. Then it looks at `www.` if nobody answers, at redirects, and asks
the typed host once over http, without following what it answers. If the typed host has only a website, `www.` comes last. The app does the same, but goes to http without a question, and does not cut the address.

- **Real address:** `httpswwwroot`. A Moodle that is called by another name answers `redirecterrordetected`, and only its web pages lead to the real one.
- **Apps are switched off:** `enablewebservices` or `enablemobilewebservice` is 0. **Maintenance:** `maintenanceenabled`, or the status 503 for every page if it was started on the server.
- **Blocked settings:** `webservice/rest/server.php` without a token answers `invalidtoken`, if the web service is there. Then nobody knows the ways of this Moodle, and Moodle-DL lets the user try user name and password, the login page and a token.
- **Whose token:** `core_webservice_get_site_info` gives `userid` and `version`. It logs no view.

### Get a token on a web page (SSO)

Read in Moodle 4.1 to 5.3, tried with 4.5 and 5.3. Our code: `moodle_dl/core/web_login.py`. The Moodle app: `src/core/features/login/services/login-helper.ts`.

1. `tool_mobile_get_public_config` (`lib/ajax/service-nologin.php`, no login needed) tells the real address of the site (`httpswwwroot`), the page to open (`launchurl`) and the type of login
   (`typeoflogin`: 1 in the app, 2 browser, 3 embedded browser).
2. Open `admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=...&urlscheme=moodlemobile&confirmed=1` in a browser. The passport is a random text of our own.
3. After the login, the page has a link with the id `launchapp`. Its address is `<scheme>://token=<base64>`.
4. Decoded, it is `<signature>:::<token>` or `<signature>:::<token>:::<private token>`. The signature is `md5(wwwroot + passport)`. The token has 32 letters and digits, the private token 64.

Traps:

- **The scheme** comes from the setting `forcedurlscheme`, which wins over `urlscheme`. Its default is `moodlemobile`.
- **Without `confirmed=1`** Moodle redirects to the answer. A browser does not show it, and the web view of Qt gives an empty address.
- **A shortened answer** can still be valid base64, and anybody can make a link with a token. So Moodle-DL saves an answer only in its full length and with the signature of its own passport.
- **No answer to a local web server:** `scheme://token=...` leaves no place for a host.
- **`typeoflogin` 1 is the default,** and then `launch.php` shows an error to everybody who is not just logging in (`pluginnotenabledorconfigured`), unless OAuth2 is on. From 4.3 on it leaves
  the cookie `tool_mobile_launch` for 15 minutes, and a login at `login/index.php` leads back to it. A page with a
  footer in between ends the state "just logged in", for example the one for the second factor of Moodle (`tool_mfa`). Then only `login/token.php` works, which never asks for that factor.
- **The private token** comes only over https, not for administrators, and only right after the login or with a new token.

What the login creates: a token, if the user has none for the app yet (the Moodle app then uses the same one), the time of its last use, the event `webservice_token_sent`, and the login of the
browser. It logs no view.
