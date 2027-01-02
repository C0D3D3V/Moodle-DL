# Download (external) linked files

In Moodle courses the teacher can also link to external files. This can be audio, video, text or anything else. In particular, the teacher can link to Youtube videos. 

> **_NOTE:_** These files can increase the download volume considerably.


If you want to filter the external links by their domain, you can manually set a whitelist and a blacklist. Please note that the size of the external files is determined during the download, so the total size changes during the download.

To enable downloading of linked files, you must set `download_linked_files` in the configuration as follows:

    "download_linked_files": true,

If a link leads to a file on your Moodle site that needs a login or does not exist, only the shortcut is saved. After
any other error of Moodle, the link is reported as failed, and neither the shortcut nor the file is there until a run
succeeds.

## Shortcuts for links

Links to web pages, FTP servers, mail addresses and phone numbers get a shortcut. A link to a network drive (`\\server\share`) gets one if both are true:

- It leads to a folder or to a usual document, picture, sound or video.
- Its address has no user name, and after `smb:` or `file:` none of the signs `?`, `#`, `:` and `%`. Only `%20` for a space is fine.

For any other link, for example `#chapter` or a program on a network drive, only a text file (`.txt`) with the address is saved. If you save shortcuts for Windows
(`.url`), this is also so for a network drive with an umlaut or another special letter in the address.

When you open a shortcut to a network drive, Windows can log in to that server by itself. It then sends your user name and a value computed from your password (a hash), from which somebody could try to guess a weak password. Anybody who can write in the course could have placed such a link, so open such a shortcut only if you know the server, for example one of your university. You can read the address beforehand: open the `.url` file in a text editor instead of double clicking it.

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
