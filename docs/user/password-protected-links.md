# Download password protected external links

If a link points to a password-protected external page, this can also be downloaded with yt-dlp. The prerequisite is that a yt-dlp extractor exists for this. 
This is the case for owncloud, nextcloud and Zoom (and more). 
A configuration entry can look like this:

```
    "video_passwords": {
        "ruhr-uni-bochum.sciebo.de": [
            "test",
            "password"
        ],
        "secret.service.fbi": "12345"
    }
```

Thus, multiple passwords can be defined for one domain. This is useful if different moodle courses use different passwords. However, a single password also works.

For [videos that can only be downloaded by logging a view](cookies.md#videos-that-can-only-be-downloaded-by-logging-a-view), only the first password of the domain of your Moodle is used, because each further try would log another view.

Of course all other [yt-dlp settings](yt-dlp-options.md) can still be used, it is important to note that if a password is set in `config.json` the `videopassword` parameter of yt-dlp will be overwritten for the corresponding domain.
