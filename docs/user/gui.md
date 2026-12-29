# Moodle-DL with the graphical interface

This page leads you through the program in the order of a first use. You do not need the pictures: the text names every step
and every button.

1. [Install and start](#install-and-start)
2. [Your folder](#your-folder)
3. [Log in](#log-in)
4. [Choose your courses](#choose-your-courses)
5. [Choose what to download](#choose-what-to-download)
6. [Scan and download](#scan-and-download)
7. [Leave files out](#leave-files-out)
8. [Clean up](#clean-up)
9. [Settings](#settings)
10. [Notifications](#notifications)
11. [Keyboard, dark mode and large fonts](#keyboard-dark-mode-and-large-fonts)
12. [What is not there](#what-is-not-there)

All courses, files and names in the pictures are invented.

## Install and start

1. Install [Python](https://www.python.org/) 3.11 or newer. For videos you also need [ffmpeg](ffmpeg.md).
2. Open a terminal and run `pip install "moodle-dl[gui]"`.
3. Create a folder for your course files, for example `Moodle` in your home folder.
4. Start the program with this folder: `moodle-dl --path ~/Moodle --gui`. In PowerShell on Windows, write
   `moodle-dl --path "$HOME\Moodle" --gui`. Without `--path`, Moodle-DL uses the folder in which the terminal is open.
   If a Linux system without a desktop reports that `libgssapi_krb5.so.2` is missing, install its package, on Ubuntu `libgssapi-krb5-2`.

Use the same folder every time.

## Your folder

Moodle-DL keeps everything in one folder: your files, your settings and your login. Do not share this folder with anyone: with the file `config.json`
in it, others can get into your Moodle account.

If you start Moodle-DL with a double click, it asks once: **Where should your course files go?** A folder is already filled in, `Moodle-DL` in your home folder.
Press **Continue**, or choose another one with **Other folder...**. Below the path you read what will happen with the folder.

- **You have used Moodle-DL before:** choose your folder from then. Nothing is downloaded twice, and you do not have to log in again.
- **The folder has other files:** Moodle-DL creates its own folder `Moodle-DL` in it, so that your files do not get mixed up.
- **The folder is synced with a cloud,** for example OneDrive: better choose one that is only on your computer. Otherwise your login lies in the cloud too, and the syncing can
  disturb Moodle-DL. If you want only the course files in the cloud, choose a folder there as **Downloads** in the [settings](#settings). Your login stays on your computer.

From then on this folder opens at every start. If you double click once more while Moodle-DL is open, you see the open window again.

### A second account, or another folder

Each folder has its own login, courses and files, so a second account needs a second folder. Press **Switch folder...**, in the settings under **Folders** or at the end of
the login page. The files in the first folder stay where they are. You can switch back at any time: the page lists the folders you have used.

If you start with `--path`, or with `moodle-dl --gui` in a terminal, that folder counts. Then the program does not ask, and there is no **Switch folder...**.

### Your folder is not there

Moodle-DL says so if it can not find your folder at the start. It has deleted nothing.

- **It is on a USB drive or an external disk:** connect it and press **Try again**.
- **You have moved or renamed it:** press **Other folder...** and choose it in its new place. See the next part.
- **You do not know where your files are:** the page names the folder you used last. While the program is open, you find it in the settings under **Folders**.

### Moving your folder

Close Moodle-DL, move or rename the whole folder, and choose it at the next start. A USB drive with another letter is the same. Moodle-DL notices by itself that your files are in
another place now, and says so once. Nothing is downloaded twice, and your files are not changed. Sometimes it asks first, and changes nothing before you answer:

- **Your files are in two places:** you have copied the folder. **Use this folder** goes on with the copy that you have opened, and the other one stays as it is. Before you
  answer, Moodle-DL does not scan.
- **Many files are not in this folder:** if you have moved only a part, move the rest too and press **Check again**. **Go on with these** uses the files that are here.

If you have chosen another place for your downloads or for the database in the settings, Moodle-DL never changes that by itself, because the drive could just not be connected. If you
have moved such a folder, choose its new place in the settings under **Folders**.

## Log in

<img src="https://github.com/user-attachments/assets/5a6d9f21-70f1-47d9-8418-7b13413060c9" width="800" alt="The login page. On the left it says what comes next: log in once, choose your courses, download. On the right are the address of the Moodle, three ways to log in, and the fields for the chosen way.">

First enter the **Address of your Moodle**. Open your Moodle in the browser and copy the address from there. Then answer the question
**How do you log in to Moodle?** Think of what you do in the browser:

| What you do in the browser | Choose |
|---|---|
| You type your user name and password directly into Moodle. | **User name and password**. Fill in both fields and press **Log in**. |
| Moodle sends you to a page of your university, and you log in there. This is called single sign on (SSO). | **Login page of my university**. Press **Open the login page** and log in on the page that opens. After that, Moodle-DL continues by itself. **Back** or the Escape key leads you out again. If it does not work, use [your normal browser](#log-in-with-your-normal-browser). |
| You already have a token, a text of 32 letters and digits. | **Token**. Paste it and press **Save token**. |

If you are not sure, try the first way. If Moodle does not accept your password, try the login page of your university. Not every Moodle offers that way to
Moodle-DL.

Moodle-DL does not save your password. It saves a token, a kind of key for your account, so you log in only once. **Log out** at the bottom left
removes the token and the cookies of your Moodle. Your files and settings stay.

The address can be the one of any page of your Moodle, for example of a course. Before Moodle-DL sends your password, it looks for the Moodle, and sometimes it asks:

| Message | What to do |
|---|---|
| "This Moodle does not encrypt the connection." | Others in the same network could read your password. Only **Continue without encryption** goes on. At home that is less risky than in a public network. |
| "This Moodle has another address than the one you entered" | If you know the address, press **Use this address**. If not, check what you have typed. |

### Log in with your normal browser

**Log in with my normal browser** stands beside **Open the login page**. It helps if your university refuses the login inside of Moodle-DL, or if your browser
already knows your password. Moodle-DL also leads you there by itself if the login page can not open in its window.

The page shows you each step. In short: open the login page with the button, log in as always, click the link on the last page with the right mouse button, choose
**Copy link**, then press **Paste** and **Log in** in Moodle-DL. Some Moodles first need a page that shows an error. That is expected.

- **The link is a key to your account.** Show it to nobody. After the login, Moodle-DL removes it from the clipboard, if nothing else was copied since. A program
  that keeps a history of the clipboard can still have it.
- **No link at the end?** Then your Moodle probably asks for a second code after the password, or it is an old version, and no browser helps. The end of the page
  then helps: **Log in with user name and password** leads you to that way. If you have no password for Moodle itself, only the support of your university can help, and
  **Copy a text for the support** gives you the words for it.

More about the link and its errors is in [the guide for the command line](token-from-moodle-app.md#if-it-does-not-work).

## Choose your courses

After the login you see the page **Courses** with all your courses.

<img src="https://github.com/user-attachments/assets/1c8030fc-ba24-4b94-9e44-357e299f5b1e" width="800" alt="The page Courses with the tab Which courses, 5 of 7. Each course has a check box, its ID and a button Options. Below the list is the question what happens when a new course appears in Moodle, and at the bottom right the button Save.">

- A ticked course is downloaded. At the first time, all courses are ticked. Untick the ones you do not want.
- Many courses? Type a part of the name into **Find a course**. **Tick all** and **Tick none** then change only the courses you see.
- **When a new course appears in Moodle** you choose **Leave it out until I tick it**, or **Download it too**. At the first time, the second answer is chosen.
- Press **Save** at the bottom right. Moodle-DL uses your choice only after you saved it.

### Options of a course

**Options** next to a course opens a small window for this one course.

<img src="https://github.com/user-attachments/assets/c5461f0b-c92f-4604-99e3-91b7903d7435" width="520" alt="The options of the course Linear Algebra 1: an own folder name, a folder for each section, and a list of five sections. The section Archive is not ticked.">

- **Own folder name:** a shorter or clearer name for the folder of the course.
- **Create a folder for each section:** without the tick, the files of all sections are saved in one folder.
- **Sections:** press **Load sections**, then untick the sections you do not want, for example an old archive.

This window has its own **Save**.

## Choose what to download

The second tab of the page **Courses** is **What to download**. It applies to all your courses.

<img src="https://github.com/user-attachments/assets/93c3b42e-fb39-405d-8746-71b2ae308360" width="800" alt="The tab What to download. Under Course material and Activities, each option has a check box and a short explanation. Descriptions, Linked files, Calendars and Forums are ticked.">

The files, folders and text pages that your teachers put into a course are always downloaded. Here you choose what you want in addition. At the beginning nothing is ticked.
**Descriptions** and **Forums** are a good start. **Linked files** can be large, because videos on other websites belong to it too
([more about linked files](linked-files.md)). If the page says that ffmpeg is missing, [install it](ffmpeg.md) for videos in full quality. Do not forget to press **Save**.

### What "Teachers see a view" means

Moodle keeps a log of who opened what. Teachers can read it. Moodle-DL downloads almost everything without a trace in this log. For some things that is not
possible. They stand in the coloured box with an eye, further down on the same tab.

<img src="https://github.com/user-attachments/assets/86b96925-82d9-4941-862b-e8b4d5cc6f2e" width="800" alt="A coloured box with an eye and the title: Teachers see a view, and the activity may count as completed. It has the options Submissions, Lessons and Also pages not reached yet, and videos of external tools.">

An **i** in a circle behind an option opens a longer explanation below it. Press it once more to close it.

If you tick one of these options, it looks to Moodle as if you had opened the activity yourself. This has two effects:

- Your teachers can see this view, with the time.
- The activity may count as completed, although you have not worked on it yet.

Nothing is submitted, answered or changed. All these options are off until you tick them. When exactly a view is logged is explained for
[videos](cookies.md#videos-that-can-only-be-downloaded-by-logging-a-view) and for [submissions and lessons](cookies.md#submissions-and-lessons).

## Scan and download

Open the page **Download**. Moodle-DL now asks Moodle what is new. This is a scan. It downloads nothing yet.

<img src="https://github.com/user-attachments/assets/67099162-8572-42fd-bc65-cb312390c41a" width="800" alt="The page Download after a scan. At the top: 8 files to download, 64.4 MB in 5 courses, 1 more file is always skipped, with the buttons Scan again and Start download. Below is a list of files with a check box, the course, the size and the state.">

1. Look at the list. The column **State** says why a file is in it:

   | State | Meaning |
   |---|---|
   | **New** | You do not have this file yet. |
   | **Changed** | There is a newer version on Moodle. Your old version is kept next to it, see [Outdated copies](#outdated-copies). |
   | **Moved** | The file is in another place on Moodle now. Your copy moves too. |
   | **Always skipped** | You decided that you never want this file. It is crossed out. |

2. Press **Start download**. **You do not need to tick anything.** Everything that is not crossed out is downloaded.
   The ticks are only for files that you [want to leave out](#leave-files-out).

<img src="https://github.com/user-attachments/assets/1a51ea8c-bdb5-4692-8bd2-e7e107342fe0" width="800" alt="A running download: 3 of 8 files are done, 35.1 MB of 64.2 MB. Files in the list are Done, Downloading with a progress bar and a button Skip, or Waiting.">

While it runs, you can use the other pages. **Skip** next to a file leaves out only this file, for example a large video. **Cancel all** stops everything after a
question. In both cases the next scan finds the missing files again. If you close the window, the download stops too.

Moodle-DL works in a folder only once at a time. If a run in the background is busy, the window waits and goes on by itself.
On some network drives it can look after a crash as if Moodle-DL was still running. Then the window also offers **Go on anyway...**.

At the end the list stays, so you can see what happened to each file. The next scan clears it.

| State | Meaning |
|---|---|
| **Done** | The file is on your computer. |
| **Skipped** | You pressed **Skip**. |
| **Cancelled** | You pressed **Cancel all** before the file was done. |
| **Failed** | An error happened, see [Failed files](#failed-files). |
| **Not available** | Moodle does not have this file any more, or it is larger than you allow in the settings. |
| **Not finished** | The whole download stopped with an error before this file was done. |

From now on this is all you do: start Moodle-DL, look at the list, press **Start download**. Each start of the program begins with a scan. **Scan again** starts
one at any time. If there is nothing new, you read **No new files**.

### Failed files

If files could not be downloaded, a window lists them with the reason. After that they stand at the top of the list.

<img src="https://github.com/user-attachments/assets/bfa75c6b-beed-418f-be87-8bc1a67fbd6f" width="800" alt="The end of a download: Finished, 1 of 8 files not downloaded. 7 downloaded, 1 failed. The failed file stands at the top of the list, all others are Done.">

Press **Scan again** and start the download once more. Often the connection was only lost for a moment. If the same file fails again and again, open it in the browser. If that does not
work either, tell your teacher. Hold the mouse over the word **Failed** to read the reason again.

If the scan itself does not work, check your internet connection. If it keeps happening, log out and log in again.

### Full scan

You need this rarely: once after an update of Moodle-DL, or if a forum post or a date is missing. **Full scan...** at the top right explains what it does and asks before
it starts. If it does not work, **Scan again** starts a normal scan. More about it: [Read everything again](full-sync.md).

<img src="https://github.com/user-attachments/assets/2d644086-8347-485c-8f96-1f511f3b96e7" width="480" alt="The question: Start a full scan? This reads all old forum posts and calendar events again and finds what an older version of Moodle-DL missed. The buttons are Cancel and Start full scan.">

## Leave files out

This surprises many people at first: **in the list of found files, a tick does not mean "download". It selects a file that you want to skip.** That is why the column is
called **Skip?**. Without any tick you get everything, so on a normal day you tick nothing.

<img src="https://github.com/user-attachments/assets/d1c69a4c-90aa-45a6-8514-41e38a8602d9" width="800" alt="The list of found files. One video is ticked. Above the list it says: 1 file is ticked. Choose: skip it only this time, or always. Otherwise it is downloaded. The buttons Skip this time and Always skip can be pressed now.">

1. Tick the files that you do not want.
2. Press one of the two buttons above the list. **The tick alone skips nothing:** without one of these buttons, a ticked file is downloaded.

| Button | What happens | How to undo it |
|---|---|---|
| **Skip this time** | The file disappears from the list and is not downloaded now. | Press **Scan again**. The file is back. The next start of the program shows it too. |
| **Always skip** | The file stays in the list, but crossed out. It is never downloaded, also not by a run on the command line. | Press the arrow in front of the file. It is a normal file again. |

You ticked a file by mistake? Click its box once more. To tick all files, click a file and press Ctrl+A. A right click offers the same
actions for the ticked files, or for the one under the mouse. There, the arrow is called **Stop skipping**.

You can also leave out whole groups of files: [a section of a course](#options-of-a-course), or [file types and large files](#settings).

## Clean up

### Missing files

If you delete or move a downloaded file on your computer, Moodle-DL does not bring it back, unless it changes on Moodle. **Missing files** shows these files.
It does not list files of courses, sections and options that you did not tick, nor file types and sizes that you left out, because a scan does not bring them back.

<img src="https://github.com/user-attachments/assets/0b97a6d5-2245-4f54-86b2-0c42be914fc2" width="720" alt="The window Missing files: two files that are no longer in the folder, sorted by course. One is ticked. The button says Download again (1).">

Here a tick means that you want the file. Tick what you want back and press **Download again**. The next scan finds these files, and you download them as usual.

### Outdated copies

When a teacher replaces a file, Moodle-DL downloads the new version and keeps your old one. So your notes in the old file are safe. The old file gets another name, usually with `_old`
at the end, for example `Solutions sheet 06_old.pdf`. **Outdated copies** lists only these old files, with the
names they have in your folder.

<img src="https://github.com/user-attachments/assets/a81d0fc0-f602-49d6-84b2-73a388e1c968" width="720" alt="The window Outdated copies: two old versions of files, sorted by course. Their names end with _old. One is ticked. The button says Delete (1).">

Tick the ones you do not need any more and press **Delete**. Moodle-DL asks once more. You cannot undo it. The current version is not touched.

## Settings

<img src="https://github.com/user-attachments/assets/ba530dcf-6e8d-4376-8100-42e5e0d1c76d" width="800" alt="The page Settings with the language of the program, the folders for downloads and for the database, and the file filters. At the bottom right is the button Save settings.">

Most students need only the first three groups.

- **Language:** English, German, or the language of your system. The program changes after a restart, notifications at once.
- **Folders:** the [folder of Moodle-DL](#your-folder) if you start with a double click, where your files are saved, and where Moodle-DL remembers what it has downloaded. Files that you already have do not move with a change
  ([more about the folders](download-folder.md)). **Only simple characters in file names** helps if a program or a device can not read umlauts.
- **File filters:** leave out file types, for example `exe, iso`, or files above a size.
- **Websites:** for linked files. You can allow only some websites, or forbid some.
- **Speed:** how much happens at the same time. If your Moodle or your internet connection is slow, smaller numbers can help.
- **Connection and log:** only for problems. **Detailed log** helps if you want to report an error. Do not tick **Do not check certificates** without a good reason:
  others in your network could then read your data.

Press **Save settings** at the end. If you started Moodle-DL with flags on the command line, the page names them at the top. They count only until you close the program.

## Notifications

Moodle-DL can send you a message when it has found something new. This is most useful together with [runs in the background](periodic-runs.md).

<img src="https://github.com/user-attachments/assets/7062a2d1-d7d6-4a8c-9fd3-61fe0a4b7ab0" width="800" alt="The page Notifications. A list on the left has Telegram, Discord, Email, ntfy and XMPP, each with an icon and the word On or Off, and below a line Length of messages. On the right are the fields for Telegram and the buttons Send a test, Pause, Save and Delete data.">

1. Choose a channel in the list: Telegram, Discord, Email, ntfy or XMPP. For Telegram there is [a guide](telegram.md). In a narrow window or with a large font, a field at
   the top takes the place of the list.
2. Fill in the fields and press **Send a test**. Look whether the message arrives.
3. Press **Save**, or Ctrl+S. The list now says **On**.

| In the list | Meaning |
|---|---|
| **Off** | The channel is not set up. |
| **On** | You get messages. |
| **Paused** | What you filled in is still there, but nothing is sent. |

**Pause** stops the messages for a while, also those of runs on the command line. The button then says **Turn on**: one press, and the messages start again. What was new during the
pause is not sent later. **Delete data...** removes everything that is saved for this channel. It asks first, and you cannot undo it.

With **Also send error reports** you also get a message about files that could not be downloaded, and about errors that stop a run on the command line. The message says why, and what
you can do.

The passwords for these channels are saved as plain text in `config.json`, so use an account that you need for nothing else. With ntfy, everyone who knows the name of the topic can read along, so
choose one that nobody guesses.

**Length of messages**, the last entry in the list, applies to all channels:

- **Name every file:** if this is off, a long list ends with "and 12 more", and you get one message about new files per run.
- **Always send whole texts:** if this is off, the text of a post or page comes along only if it is the only news, and a long text is cut.

## Keyboard, dark mode and large fonts

You can do everything without a mouse. On a Mac, press Cmd in place of Ctrl, and Option in place of Alt.

| Key | What it does |
|---|---|
| Tab, Shift+Tab | go to the next or previous field, button or list |
| Arrow keys, Page Up, Page Down, Home, End | move inside a list of courses, sections or files |
| Space | tick a course or a file, press a button. On a crossed out file: stop skipping it. On a file that is downloading: skip it |
| Ctrl+A | tick all files, while you are in a list of files |
| F5 | scan, on the page **Download** |
| Ctrl+D | start the download, on the page **Download** |
| Ctrl+S | save, on the pages **Courses**, **Settings** and **Notifications** |
| Alt+1, Alt+2, Alt+3, Alt+4 | open **Download**, **Courses**, **Settings**, **Notifications** |
| Escape | close a window without doing anything, go back from **Switch folder...**, or leave the login in a browser |

In the list of found files, Shift+Tab leads from the list to **Skip this time** and **Always skip**.

Moodle-DL follows your system. If your system is dark, the program is dark too. It also takes over the font size of the system. In a small
window, the page names on the left become icons. Hold the mouse over an icon to read its name.

<img src="https://github.com/user-attachments/assets/57555cec-60bc-4b28-950b-6eef7be9630c" width="800" alt="The page Download with the same list of files as above, in the dark theme: light text on a dark background.">

## What is not there

- **A scan can not be stopped.** Wait until it is done, or close the program.
- **You can not open files from the program.** Open them in your folder. Every course has a folder of its own.
- **What to download is the same for all courses.** For a single course you can only leave out sections or the whole course.
- **It does not run by itself.** You start it, or you set up [runs in the background](periodic-runs.md). They use the same settings and the same files.
- **Courses you are not enrolled in** are not in the list, see [public courses](public-courses.md).
- **Rare options** are only in the file `config.json`, see [all options](configuration.md).
