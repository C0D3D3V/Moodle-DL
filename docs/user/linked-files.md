# Download (external) linked files

In Moodle courses the teacher can also link to external files. This can be audio, video, text or anything else. In particular, the teacher can link to Youtube videos. 

> **_NOTE:_** These files can increase the download volume considerably.


If you want to filter the external links by their domain, you can manually set a whitelist and a blacklist. Please note that the size of the external files is determined during the download, so the total size changes during the download.

To enable downloading of linked files, you must set `download_linked_files` in the configuration as follows:

    "download_linked_files": true,

If a link leads to a file on your Moodle site that needs a login or does not exist, only the shortcut is saved. After
any other error of Moodle, the link is reported as failed, and neither the shortcut nor the file is there until a run
succeeds.

## Links without a shortcut

Links to web pages, to files of FTP servers, to mail addresses and to phone numbers get a shortcut. The address of any other link, for example
`smb://server/folder` or `#chapter`, is saved as it is in a small text file with the name of the link (`.txt`). Shortcuts that
are already in your folder stay as they are. To get one again, delete it, remove its entry with
`moodle-dl --manage-database` and start a full sync.

## Whitelist and Blacklist

The whitelist `download_domains_whitelist` and the blacklist `download_domains_blacklist` are both lists of domains. These lists are used to filter the external links. This has nothing to do with the normal Moodle files, only with the linked files.

[Domains](https://en.wikipedia.org/wiki/Domain_name) are part of a [URL](https://en.wikipedia.org/wiki/URL). They are the names of the websites you visit, for example `youtube.com`. Both filter lists automatically include the subdomains, for example, if `youtube.com` was added to the blacklist, then `www.youtube.com` will also be filtered out as well as `m.youtube.com` and all other subdomains. If `download_domains_whitelist` is empty, everything is whitelisted except the domains in the blacklist. 

The filter lists can look like the following:

    "download_domains_whitelist": [
         "ruhr-uni-bochum.de",
         "sciebo.de",
         "rub.de"
    ],
    "download_domains_blacklist": [
         "youtube.com",
         "twitch.tv"
    ],
