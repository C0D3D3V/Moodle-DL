# Test SSO without a CAS or OAuth2 server

You have to change this file: [/admin/tool/mobile/launch.php](https://git.in.moodle.com/moodle/moodle/-/blob/master/admin/tool/mobile/launch.php#L63)

Just comment out Line 63 like this:

```
if (empty($SESSION->justloggedin) and
        $typeoflogin != tool_mobile\api::LOGIN_VIA_BROWSER and
        $typeoflogin != tool_mobile\api::LOGIN_VIA_EMBEDDED_BROWSER) {
    // throw new moodle_exception('pluginnotenabledorconfigured', 'tool_mobile');
}
```
