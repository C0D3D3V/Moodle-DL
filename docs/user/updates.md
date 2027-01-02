# Updates

Two things can get an update: Moodle-DL itself, and the part of it that downloads videos from other websites. Both are in the window under **Settings**,
section **Updates**. If there is something new, **New update** stands in the navigation at the side and leads you there. Nothing is installed before you
click.

## Update for videos

Websites such as YouTube change often. Then videos fail until the part for videos has an update. You have this update only in the file for Windows, Mac or
Linux, not with pip or Docker.

1. Click **Get update**. The button is in the settings, and on the page **Download** after a video has failed.
2. Moodle-DL downloads the update and tries it out. This can take a minute.
3. Click **Restart Moodle-DL**. After the start it looks for files again, and also finds the videos that were missing.

If the update does not arrive or does not work, nothing changes: Moodle-DL goes on with the part it had before. If the update only fails at the next start,
Moodle-DL goes on with the part that came with it.

## Update of Moodle-DL

Click **Open download page** and download the file that the window names. Then close Moodle-DL and follow the steps for your system:
[Windows](install.md#update), [Mac](install.md#update-1) or [Linux](install.md#update-2). Your course files, your settings and your login stay.
If the new version changes the list of your files, it saves [a copy of the list](download-folder.md#the-copy-before-an-update) first.

- **With pip:** `pip install -U "moodle-dl[gui]" "yt-dlp[default]"`. The second name is the part for videos. pip updates it only if you name it too. In
  between you can update only that part with `pip install -U "yt-dlp[default]"`.
- **With Docker:** get the new code with `git pull` and build the image again, see [Run with Docker](docker.md).

## What Moodle-DL asks on the internet

Once a week, when you open the window, Moodle-DL asks github.com for a new version of itself and pypi.org for a new part for videos. With pip it only asks
github.com. If a website does not answer, Moodle-DL asks again at the next start of the window. If you click **Get update**, the files of the update come
from files.pythonhosted.org, which belongs to pypi.org. These websites see your internet address, as every website does. They learn nothing about you, your
Moodle or your courses, and not which version you have. The first look comes one week after the first start. The command line never asks.

**Switch it off:** in the settings, turn off **Look for updates once a week** and click **Save settings**. **Look for updates now** still works whenever you
want. If you only want some rest, click **Remind me in 4 weeks**.

## For those who want to know more

- The part for videos is the free program [yt-dlp](https://github.com/yt-dlp/yt-dlp). The update comes from pypi.org, where its developers publish it, over an
  encrypted connection. Moodle-DL checks that the file is the one that pypi.org names, and tries it in a second process. That protects you from a damaged
  file. It can not protect you if somebody takes over the project yt-dlp itself.
- The update is saved in your profile: `%LOCALAPPDATA%\Moodle-DL\update-for-videos` on Windows, `Library/Application Support/Moodle-DL/update-for-videos`
  in your home folder on a Mac, `~/.local/share/moodle-dl/update-for-videos` on Linux. If it is damaged or gone, Moodle-DL uses the part that came with it.
- After an update of Moodle-DL, the part that came with the new version counts again, until you get a newer one.
- The command line of the package uses the update too, from its next start on.
