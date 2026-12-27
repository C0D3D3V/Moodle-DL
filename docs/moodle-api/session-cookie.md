# Session cookie

Usually the session cookie for Moodle is usually called `MoodleSession` but there are also variations of it e.g. `MoodleSessionrumdl`.

To get to the cookie some steps are necessary. At the beginning there is the call of the interface `tool_mobile_get_autologin_key`. This makes it possible to generate a link that automatically logs the user in, thus generating a session cookie. In any case the private token and the web service token are necessary to create a link. The created link can only be used once, and only one link can be created every 6 minutes. 

The link redirects to the front page or the dashboard, and both log a view (`course_viewed`, `dashboard_viewed`). So
Moodle-DL does not follow the redirect; the cookie is already in that response. To test a cookie it opens
`user/preferences.php`, which needs a login and triggers no event.

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| tool_mobile | tool_mobile_get_autologin_key | 3.2 (2016120500) | Creates an auto-login key for the current user. Is created only in https sites and is restricted by time and ip address. |


### tool_mobile_get_autologin_key
> [Parameter](https://github.com/moodle/moodle/blob/1afe68f3820b2b5996aa313357e3ddd3d5890192/admin/tool/mobile/classes/external.php#L262)  
> [Funktion](https://github.com/moodle/moodle/blob/1afe68f3820b2b5996aa313357e3ddd3d5890192/admin/tool/mobile/classes/external.php#L279)   
> [Returns](https://github.com/moodle/moodle/blob/1afe68f3820b2b5996aa313357e3ddd3d5890192/admin/tool/mobile/classes/external.php#L345)
