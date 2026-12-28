# Test SSO without a CAS or OAuth2 server

The login on a web page works on every Moodle, because the form of Moodle itself is such a page too. No change to the source of Moodle is needed. Start the
[local instance](../../tools/moodle-instance/README.md) and choose the type of login:

```sh
python3 tools/moodle_instance.py exec php admin/cli/cfg.php --component=tool_mobile --name=typeoflogin --set=2
```

| Type | What `launch.php` does without a login |
|---|---|
| 1 (default) | shows an error. After that, the login page leads back to it |
| 2 (browser), 3 (embedded browser) | leads to the login page |

`forcedurlscheme` in the same component is the scheme of the answer. See [Obtain a token](obtain-a-token.md).
