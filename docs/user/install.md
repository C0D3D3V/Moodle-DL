# Install Moodle-DL

The easiest way is one file for your system. It has everything Moodle-DL needs: you install no Python and no ffmpeg, and you need no terminal.
Look for it on the [page of the latest release](https://github.com/C0D3D3V/Moodle-DL/releases/latest) under **Assets**:

| Your computer | File | It needs |
|---|---|---|
| [Windows](#windows) | `Moodle-DL-Windows-Setup.exe` | Windows 10 (version 1809) or newer, 64 bit |
| [Mac](#mac) | `Moodle-DL-macOS.dmg` | macOS 14 or newer and an Apple processor (M1 or newer) |
| [Linux](#linux) | `Moodle-DL-Linux-x86_64.AppImage` | A 64 bit Intel or AMD processor and a system from 2022 or newer, for example Ubuntu 22.04 or Debian 12 |

If the page has no file for your system yet, or your computer is older, use [pip](#with-pip) or [Docker](docker.md).

Download the file only from this page. Windows and macOS warn you before the first start, because Moodle-DL is free and has no paid signature. The
steps below lead you through the warning. We have not yet seen them on a real Windows or Mac computer, so the words on your screen can differ a little. If
something is different, please [tell us](https://github.com/C0D3D3V/Moodle-DL/issues/new?template=installation.yml).

Later, Moodle-DL tells you by itself when there is a new version, see [Updates](updates.md).

When Moodle-DL is open, [the guide with pictures](gui.md#your-folder) goes on with your folder and the login.

## Windows

### Install and start

1. Download `Moodle-DL-Windows-Setup.exe`. The browser may say that the file is not commonly downloaded. Choose **Keep** in the menu beside the file,
   and confirm. In Edge, **Keep anyway** can be hidden behind **Show more**.
2. Open the file. A blue window says **Windows protected your PC**. Click **More info**, then **Run anyway**.
3. Follow the setup. It needs no administrator password.
4. From then on you find **Moodle-DL** in the start menu.

If you also want the command line, tick **Make the command "moodle-dl" known to the terminal** in the setup, and open a new terminal afterwards.

**Smart App Control:** if Windows says that Smart App Control blocked the file, there is no **Run anyway**. Some new computers with Windows 11 have it
turned on. You can turn it off under **Windows Security**, **App & browser control**, **Smart App Control**. That turns it off for all programs, so decide
whether you want that. Recent versions of Windows can turn it on again later. On a computer of your university, only its IT department can allow the program.

### Update

1. Close Moodle-DL.
2. Download the new file and open it, as the first time. The warning comes back, because Windows does not know the new file yet.

If the setup still says that Moodle-DL runs, a planned run is working. Wait until it has ended.

### Remove

Close Moodle-DL. Open the Windows settings, **Apps**, **Installed apps** (in Windows 10 **Apps & features**), and uninstall **Moodle-DL** there. See also
[what stays on your computer](#what-stays-on-your-computer).

## Mac

### Install and start

1. Download `Moodle-DL-macOS.dmg`, open it, and drag **Moodle-DL** to **Applications**.
2. Open Moodle-DL from **Applications**. The Mac says that it could not verify the app. Click **Done**, not **Move to Trash**.
3. Open **System Settings**, **Privacy & Security**. Scroll down to **Security**, and click **Open Anyway** beside Moodle-DL. The button is there for about
   one hour after step 2.
4. Confirm, and enter the password of your Mac. From then on a double click is enough.

The command line is in the app: `/Applications/Moodle-DL.app/Contents/MacOS/moodle-dl --help`.

### Update

1. Close Moodle-DL.
2. Download the new file, open it, drag **Moodle-DL** to **Applications** again, and choose **Replace**.
3. Allow the new version once more, as in the steps 2 to 4 above.

### Remove

Close Moodle-DL, and drag it from **Applications** to the trash. See also [what stays on your computer](#what-stays-on-your-computer).

## Linux

### Install and start

1. Download `Moodle-DL-Linux-x86_64.AppImage` and move it to a place where it can stay, for example a folder `Applications` in your home folder.
2. Allow it to start: click it with the right mouse button, open **Properties**, and turn on **Executable as Program**. The words differ between
   desktops. In a terminal it is `chmod +x Moodle-DL-Linux-x86_64.AppImage`.
3. Open it with a double click.

With options, the same file is the command line: `./Moodle-DL-Linux-x86_64.AppImage --help`.

**Nothing happens after the double click:** your system probably lacks FUSE, with which the file opens itself. Install the package `fuse3`, for example with
`sudo apt install fuse3` on Ubuntu and Debian or `sudo dnf install fuse3` on Fedora. If you can not install anything, start Moodle-DL in a terminal like
this. It then unpacks about 500 MB into the folder for temporary files:

```sh
APPIMAGE_EXTRACT_AND_RUN=1 ./Moodle-DL-Linux-x86_64.AppImage
```

### Update

1. Close Moodle-DL.
2. Download the new file, put it in the place of the old one, and allow it to start again.

### Remove

Close Moodle-DL and delete the file. See also [what stays on your computer](#what-stays-on-your-computer).

## What stays on your computer

An update and the removal never touch the folder with your courses. After an update you do not log in again, and nothing is downloaded twice.

This folder also holds your login, in the file `config.json`. If you do not want to use Moodle-DL any more, delete `config.json` and `Cookies.txt` there and
keep the rest, or delete the whole folder.

The removal also leaves these behind:

- **Planned runs:** if you made one with cron or the task planner, delete it first. Otherwise it goes on looking for a program that is gone.
- **The log,** if there is one: `%LOCALAPPDATA%\Moodle-DL` on Windows, `Library/Logs/Moodle-DL` in your home folder on a Mac, `~/.local/state/moodle-dl` on
  Linux. You can delete this folder.
- **The [update for videos](updates.md),** if you got one, on a Mac and on Linux: `Library/Application Support/Moodle-DL` in your home folder on a Mac,
  `~/.local/share/moodle-dl` on Linux. You can delete this folder. The setup program for Windows removes it.
- **Small settings of the window,** for example which folder you used last. They hold no password and no login.

## With pip

For those who have Python, or whose computer is not in the table above.

1. Install [Python](https://www.python.org/) 3.11 or newer. For videos you also need [ffmpeg](ffmpeg.md).
2. Open a terminal and run `pip install "moodle-dl[gui]"`. Without windows and buttons, `pip install moodle-dl` is enough.
3. Create a folder for your course files, for example `Moodle` in your home folder.
4. Start the program with this folder: `moodle-dl --path ~/Moodle --gui`. In PowerShell on Windows, write
   `moodle-dl --path "$HOME\Moodle" --gui`. Without `--path`, Moodle-DL uses the folder in which the terminal is open.
   If a Linux system without a desktop reports that `libgssapi_krb5.so.2` is missing, install its package, on Ubuntu `libgssapi-krb5-2`.

Use the same folder every time. Update with `pip install -U "moodle-dl[gui]"`, and remove the program with `pip uninstall moodle-dl`.

**From pip to the file for your system:** install the file, and choose your folder from before when Moodle-DL asks for it. Then remove the old one with
`pip uninstall moodle-dl`.

## With Docker

See [Run with Docker](docker.md).

## Check the download

Nobody has to do this. Beside the files lies `SHA256SUMS`, which shows whether a download is complete. On Linux:

```sh
sha256sum --check --ignore-missing SHA256SUMS
```

With the [command line program of GitHub](https://cli.github.com/) you can check that GitHub built the file from the source code of Moodle-DL:

```sh
gh attestation verify Moodle-DL-Windows-Setup.exe --repo C0D3D3V/Moodle-DL
```
