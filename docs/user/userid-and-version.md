# Set the user id and Moodle version manually

If for some reason as in Issue [#105](https://github.com/C0D3D3V/Moodle-Downloader-2/issues/105) the call to `core_webservice_get_site_info` fails, the user id and version of Moodle can be manually entered into the configuration.

An entry in `config.json` may look like the following:
```
    "userid": 49408,
    "version": 2021051701,
```

Each login and each run asks your Moodle for both. What stands in the configuration is used only if the Moodle fails at exactly this call. Then the log says so.

The order matters, because a login already needs both:

1. Your `config.json` needs `moodle_domain` and `moodle_path` of your Moodle, for example from an earlier login. A logout keeps them, but removes the user id and the version.
2. Enter the user id and the version as shown above.
3. Log in with `moodle-dl --new-token` or in the window. `moodle-dl --init` does not read the old file, so it does not help here.

If you change to another account, change the user id first. Moodle-DL can not notice it by itself on such a Moodle.

**Find the user id:**
You can find your user id on the profile page of Moodle. For example, `49408` is the user id if the URL of your profile looks like this: `https://good.moodle.it/user/profile.php?id=49408`.

**Find out the Moodle version number:** 
Visit the changelog page of your Moodle https://your.moodle.com/lib/upgrade.txt and see which version number is listed at the top. Then search for this version on the following page (Use `[Ctrl + F]`): https://docs.moodle.org/dev/Releases and enter the number from the third column into the configuration.
