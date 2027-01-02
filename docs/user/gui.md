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

1. Get the file for Windows, Mac or Linux and open it. [Install Moodle-DL](install.md) leads you through it, also through the warning that Windows and macOS
   show before the first start. There you also read how to update and remove the program.
2. Open **Moodle-DL** with a double click.

If you installed Moodle-DL with pip, start it in a terminal with your folder: `moodle-dl --path ~/Moodle --gui`. [More about pip](install.md#with-pip).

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

### A second Moodle or account, or another folder

Each folder has its own login, courses and files. So a second Moodle, for example of another university, or a second account needs a second folder. Press **Switch folder...**, in the settings under **Folders** or at the end of
the login page. The files in the first folder stay where they are. You can switch back at any time: the page lists the folders you have used.

If you start with `--path`, or with `moodle-dl --gui` in a terminal, that folder counts. Then the program does not ask, and there is no **Switch folder...**. Started like this with
two folders, two windows can be open at the same time.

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

<img src="https://github.com/user-attachments/assets/cc331126-3b87-417a-8457-7a23bf74b5aa" width="800" alt="The login page. On the left it says what comes next: log in once, choose your courses, download. On the right stand the name and host of the Moodle, buttons or fields to log in, and below them Other ways to log in.">

First enter the **Address of your Moodle** and press **Continue**. Moodle-DL then shows the name and host of your Moodle: check them. Below them are the ways to
log in that your Moodle offers. Take what you also do in the browser. If your way is not there, open **Other ways to log in**.

Moodle-DL does not save your password, so you log in only once. **Log out** at the bottom left removes the login from this computer. Your files and settings
stay.

[Log in](login.md#in-the-window) explains every way and what to do [if it does not work](login.md#if-it-does-not-work).

## Choose your courses

After the login you see the page **Courses** with all your courses.

<img src="https://github.com/user-attachments/assets/1c8030fc-ba24-4b94-9e44-357e299f5b1e" width="800" alt="The page Courses with the tab Which courses, 5 of 7. Each course has a check box, its ID and a button Options. Below the list is the question what happens when a new course appears in Moodle, and at the bottom right the button Save.">

- A ticked course is downloaded. At the first time, all courses are ticked. Untick the ones you do not want.
- Many courses? Type a part of the name into **Find a course**. **Tick all** and **Tick none** then change only the courses you see.
- **When a new course appears in Moodle** you choose **Leave it out until I tick it**, or **Download it too**. At the first time, the second answer is chosen.
- A course that Moodle does not list for a while, for example because a teacher has hidden it, keeps your choice until it comes back, as long as you do not change the answer about new courses.
- You can also save a choice without any course, for example between two semesters. Then nothing is downloaded, and files that you already have stay. The page says so as long as no course is ticked.
- Press **Save** at the bottom right. Moodle-DL uses your choice only after you saved it. If you forget it, Moodle-DL asks when you leave the page.

### Options of a course

**Options** next to a course opens a small window for this one course.

<img src="https://github.com/user-attachments/assets/c5461f0b-c92f-4604-99e3-91b7903d7435" width="520" alt="The options of the course Linear Algebra 1: an own folder name, a folder for each section, and a list of five sections. The section Archive is not ticked.">

- **Own folder name:** a shorter or clearer name for the folder of the course.
- **Create a folder for each section:** without the tick, the files of all sections are saved in one folder.
- **Save open quiz attempts:** yes or no for this course, or the same as for all courses. Read [the risk](#open-quiz-attempts) first.
- **Sections:** press **Load sections**, then untick the sections you do not want, for example an old archive.
  A subsection is in the list too. To leave out a section with all its subsections, untick each of them.

This window has its own **Save**.

### Public courses

You can also download courses in which you are not enrolled, if Moodle lets you open them. Press **Add public course...** below the list, and search for the name, the address or the number of the course.
They stand below your own courses, each with a button to remove it. What the states mean: [Public courses](public-courses.md).

## Choose what to download

The second tab of the page **Courses** is **What to download**. It applies to all your courses.

<img src="https://github.com/user-attachments/assets/f7ad1fc0-f482-43f1-a240-04a0379f7d8e" width="800" alt="The tab What to download. Under Course material and Activities, each option has a check box and a short explanation. Descriptions, Linked files, Calendars and Forums are ticked.">

The files, folders and text pages that your teachers put into a course are always downloaded.
The PDF of a PDF annotator arrives only if the teacher allows to save it. Here you choose what you want in addition. At the beginning only **Website packages** is ticked.
A website package (IMS content package) is learning material that a teacher uploads as a small website. In the folder of a package, open `Table of Contents.html`.
**Descriptions** and **Forums** are a good start. **Linked files** can be large, because videos on other websites belong to it too
([more about linked files](linked-files.md)). If the page says that ffmpeg is missing, [install it](ffmpeg.md) for videos in full quality. Do not forget to press **Save**.

### Open quiz attempts

With **Quizzes**, an attempt is saved after it is finished. With **Also open attempts** below it, each scan also reads attempts you have not handed in yet, with the
questions and your answers so far.

**This has a risk:** if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it. An attempt that is handed in stays handed in. Moodle-DL looks at the
time right before it reads an attempt, but it can not rule this out: a teacher can change the time in the same moment.

Left out are attempts with less than ten minutes left, and all open attempts of a course that has an exam with the Safe Exam Browser. Otherwise Moodle could write
"access prevented" with your name into the log that teachers read, see [exams with the Safe Exam Browser](cookies.md#exams-with-the-safe-exam-browser). Other quizzes that you can not open
at the moment (not open yet, already closed, or allowed only in the network of the university) do not matter for the rest of the course.

Quizzes with an access rule that your university has added to Moodle (a plugin) are left out too, because such a rule can set an end that Moodle-DL does not see. While
you can not open such a quiz, all open attempts of its course are left out.

While you work on a quiz, each download that finds new saved answers keeps the page from before as an [outdated copy](#outdated-copies). With
[runs in the background](periodic-runs.md) every hour, that can be one more copy each hour. You can delete them under **Outdated copies**.

Do not turn it on for all courses if you need it only for one. Use the [options of the course](#options-of-a-course) that needs it.

### What "Teachers see a view" means

Moodle keeps a log of who opened what. Teachers can read it. Moodle-DL downloads almost everything without a trace in this log. For some things that is not
possible. They stand in the coloured box with an eye, further down on the same tab.

<img src="https://github.com/user-attachments/assets/b62ed82a-42de-4426-8570-58d64d4d6053" width="800" alt="A coloured box with an eye and the title: Teachers see a view, and the activity may count as completed. It has the options Submissions, Lessons and Also pages not reached yet, and videos of external tools.">

An **i** in a circle behind an option opens a longer explanation below it. Press it once more to close it.

If you tick one of these options, it looks to Moodle as if you had opened the activity yourself. This has two effects:

- Your teachers can see this view, with the time.
- The activity may count as completed, although you have not worked on it yet.

Nothing is submitted, answered or changed. All these options are off until you tick them. When exactly a view is logged is explained for
[videos](cookies.md#videos-that-can-only-be-downloaded-by-logging-a-view) and for [submissions and lessons](cookies.md#submissions-and-lessons).

## Scan and download

Open the page **Download**. Moodle-DL now asks Moodle what is new. This is a scan. It downloads nothing yet. **Stop scan** ends it at once. Nothing is lost, and
**Scan again** starts from the beginning.

<img src="https://github.com/user-attachments/assets/a0661924-5445-4ea9-9fdd-04afd2c48c63" width="800" alt="The page Download after a scan. At the top: 8 files to download, 64.2 MB in 5 courses, 1 of them only moves to another folder, 1 more file is always skipped, with the buttons Scan again and Start download. Below is a list of files with a check box, the course, the size and the state.">

1. Look at the list. The column **State** says why a file is in it:

   | State | Meaning |
   |---|---|
   | **New** | You do not have this file yet. |
   | **Changed** | There is a newer version on Moodle. Your old version is kept next to it, see [Outdated copies](#outdated-copies). |
   | **Moved** | The file is in another place on Moodle now, or its activity has another name. Your copy moves too, and nothing is downloaded. |
   | **Always skipped** | You decided that you never want this file. It is crossed out. |

2. Press **Start download**. **You do not need to tick anything.** Everything that is not crossed out is downloaded.
   The ticks are only for files that you [want to leave out](#leave-files-out).

<img src="https://github.com/user-attachments/assets/02800dd9-0ff6-4c53-b51b-d91a87c88d11" width="800" alt="A running download: 4 of 8 files are done, 36.8 MB of 64.2 MB. Files in the list are Done, Downloading with a progress bar and a button Skip, or Waiting.">

While it runs, you can use the other pages. **Skip** next to a file leaves out only this file, for example a large video. **Cancel all** stops everything after a
question. Both work at once, with two exceptions: a video can need up to 20 seconds, or longer
while its parts are joined or converted, and a file that is just moved to another drive is moved to the end. In both cases the next scan finds the missing files again. If you close the window, the download stops too.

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
one at any time. If there is nothing new, you read **No new files**. If you read **No course is ticked**, press **Choose courses**.

### A command after the download

If `config.json` has a [command that runs after the download](history.md), for example for a history with git, the page names it before you start the download
and while it runs. **Stop command** ends only the command, your files stay. If it fails, a message says why. **Settings** shows the command too, at the end.

### Courses that are left out

If something is wrong with one course, Moodle-DL leaves out only this course, and says so after the scan. All others are downloaded, and your files of the course stay.

- **One of your courses:** if Moodle does not give the content of one of your courses, Moodle-DL leaves out only this course. Your files of it stay, and each scan tries it again. If it stays
  like that, open the course in your browser and tell the support of your university. **Open in Moodle** leads there.
- **A [public course](public-courses.md):** it is gone, or you may not see it or its content any more. Each scan looks for it again.
- **All public courses:** Moodle does not answer the question about them at the moment.
- **A course whose options can not be read,** usually after `config.json` was changed by hand: **Open options** leads to them. Set them again and save, then the course is scanned at once.
  If you want no own name or no section left out, press the button in the warning and save.

If a setting for all courses can not be read, for example the largest file, a scan downloads nothing and says which one it is. **Open settings** leads to its field. See
[wrong values in config.json](configuration.md#if-a-value-in-configjson-is-wrong).

You see the hint after each scan until you press **Do not show again**. After that it comes back only if the course has worked in between and then fails again, or if another course fails. **Show public courses** leads to the button that removes a public course.

If only the server had a problem for a moment, the sentence below the result of the scan names the course. Only this scan leaves it out, and the next one tries it again. If the problem lasts for more than
a day and at least three scans, the course gets the same hint and message as the others.

### Failed files

If files could not be downloaded, a window lists them with the reason. After that they stand at the top of the list.

<img src="https://github.com/user-attachments/assets/18e7b64f-7536-4981-8bf2-a5921d4904ea" width="800" alt="The end of a download: Finished, 1 of 8 files not downloaded. 7 downloaded, 1 failed. Another scan does not help, and the advice is to open the file in the browser or to ask the teacher. The failed file stands at the top of the list, all others are Done.">

The window and the page also say what helps. Often the connection was only lost for a moment: press **Scan again** and start the download once more. Sometimes you have to do something
first, for example free up space or close a file. If the server refuses a file, open it in the browser. If that does not work either, ask your teacher. Hold the mouse over the word **Failed** to read the reason again.

**"The file is at ... without encryption"**: to load it, Moodle-DL would have to send the key to your account over a connection that others in the same network can read. So it sent nothing.
Tell the support of your university, **Copy a text for the support** has the words for it. If you open the file in the browser, do not log in on a page without https. **Allow this server...** loads the
file all the same, after a question that says what can happen. You take it back under **Settings**, Connection and log. The buttons are missing if a permission would not help, for example after a redirect.

**"The file leads to ..."**: to load it, Moodle-DL would have to send your login to another server. So it sent nothing. Open the file in the browser.

Every run tries both again, in case the university has repaired it.

If a video from another website failed, the page can offer an update that often helps. [More about updates](updates.md).

If the scan itself does not work, the page says why and what you can do, for example check your internet connection or free up space. If Moodle first wants something
from you, for example a new password, **Open Moodle** leads you there. The text below is technical and helps whoever looks for the error.

If your login has expired, the page says so. Press **Log in again**: your files stay, and the scan continues after the login. The page
also says so if Moodle-DL was logged out somewhere else, for example with `moodle-dl --logout`.

If your Moodle has moved, the page names the address where it probably is now. **Log in again** shows it once more, and you go on only if you know it. Then Moodle-DL asks
whether your Moodle has moved, see [Your Moodle has a new address](login.md#your-moodle-has-a-new-address).
If the page says that your Moodle is redirecting there "at the moment", try again later first.

### Full scan

You need this rarely: once after an update of Moodle-DL, or if a forum post or a date is missing. **Full scan...** at the top right explains what it does and asks before
it starts. If it does not work, **Scan again** starts a normal scan. More about it: [Read everything again](full-sync.md).

The same window can clean quizzes and lessons that an older version saved, because those pages load scripts from other servers each time you open them. Tick
**Clean quizzes and lessons**, then press **Clean without a scan**, or **Start full scan** for both. [What the cleaning changes](full-sync.md#clean-old-quizzes-and-lessons).

<img src="https://github.com/user-attachments/assets/2d644086-8347-485c-8f96-1f511f3b96e7" width="480" alt="The question: Start a full scan? This reads all old forum posts and calendar events again and finds what an older version of Moodle-DL missed. The buttons are Cancel and Start full scan.">

## Leave files out

This surprises many people at first: **in the list of found files, a tick does not mean "download". It selects a file that you want to skip.** That is why the column is
called **Skip?**. Without any tick you get everything, so on a normal day you tick nothing.

<img src="https://github.com/user-attachments/assets/d7011c6f-a430-426b-856f-c1e2f4ef7094" width="800" alt="The list of found files. One video is ticked. Above the list it says: 1 file is ticked. Choose: skip it only this time, or always. Otherwise it is downloaded. The buttons Skip this time and Always skip can be pressed now.">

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

<img src="https://github.com/user-attachments/assets/c06968ad-5082-4289-b587-9f323251e566" width="720" alt="The window Missing files: two files that are no longer in the folder, sorted by course. One is ticked. The button says Download again (1).">

Here a tick means that you want the file. Tick what you want back and press **Download again**. The next scan finds these files, and you download them as usual.

### Outdated copies

When a teacher replaces a file, Moodle-DL downloads the new version and keeps your old one. So your notes in the old file are safe. The old file gets another name, usually with `_old`
at the end, for example `Solutions sheet 06_old.pdf`. **Outdated copies** lists only these old files, with the
names they have in your folder.

<img src="https://github.com/user-attachments/assets/a81d0fc0-f602-49d6-84b2-73a388e1c968" width="720" alt="The window Outdated copies: two old versions of files, sorted by course. Their names end with _old. One is ticked. The button says Delete (1).">

Tick the ones you do not need any more and press **Delete**. Moodle-DL asks once more. You cannot undo it. The current version is not touched.

## Settings

<img src="https://github.com/user-attachments/assets/b7dd4066-0842-4377-825c-16ac16a4f08c" width="800" alt="The page Settings with the language of the program, the folders for downloads and for the database, and the file filters. At the bottom right is the button Save settings.">

Most students need only the first three groups.

- **Language:** English, German, or the language of your system. The program changes after a restart, notifications at once.
- **Folders:** the [folder of Moodle-DL](#your-folder) if you start with a double click, where your files are saved, and where Moodle-DL remembers what it has downloaded. Files that you already have do not move with a change
  ([more about the folders](download-folder.md)). **Only simple characters in file names** helps if a program or a device can not read umlauts.
- **File filters:** leave out file types, for example `exe, iso`, or files above a size.
- **Websites:** for linked files. You can allow only some websites, or forbid some.
- **Updates:** what is new, and whether Moodle-DL looks for it once a week. [More about updates](updates.md).
- **Speed:** how much happens at the same time. If your Moodle or your internet connection is slow, smaller numbers can help.
- **Connection and log:** only for problems. **Detailed log** helps if you want to report an error. Do not tick **Do not check certificates** without a good reason:
  others in your network could then read your data. **Servers without encryption** get the key to your account although others in the same network could read it there and could
  replace the files. Remove a line to withdraw the permission. A login of another account empties the list, and so does the first login after a log out, because it can be somebody
  else. If you think that somebody has read the key, ask the support of your university to end it. A log out in Moodle-DL only removes it from this computer, by default it is valid
  for 12 weeks, and a new password ends it only if the university has set Moodle up like that.

Press **Save settings** at the end. If you forget it, Moodle-DL asks when you leave the page or close the window. If you started Moodle-DL with flags on the command line, the page names them at the top. They count only until you close the program.

## Notifications

Moodle-DL can send you a message when it has found something new. This is most useful together with [runs in the background](periodic-runs.md).

<img src="https://github.com/user-attachments/assets/7062a2d1-d7d6-4a8c-9fd3-61fe0a4b7ab0" width="800" alt="The page Notifications. A list on the left has Telegram, Discord, Email, ntfy and XMPP, each with an icon and the word On or Off, and below a line Length of messages. On the right are the fields for Telegram and the buttons Send a test, Pause, Save and Delete data.">

1. Choose a channel in the list: Telegram, Discord, Email, ntfy or XMPP. For Telegram there is [a guide](telegram.md). In a narrow window or with a large font, a field at
   the top takes the place of the list.
2. Fill in the fields and press **Send a test**. Look whether the message arrives.
3. Press **Save**, or Ctrl+S. The list now says **On**. If you forget it, Moodle-DL asks when you open another channel or page.

| In the list | Meaning |
|---|---|
| **Off** | The channel is not set up. |
| **On** | You get messages. |
| **Paused** | What you filled in is still there, but nothing is sent. |

**Pause** stops the messages for a while, also those of runs on the command line. The button then says **Turn on**: one press, and the messages start again. What was new during the
pause is not sent later. **Delete data...** removes everything that is saved for this channel. It asks first, and you cannot undo it.

With **Also send error reports** you also get a message about files that could not be downloaded, about courses that are left out, and about errors that stop a scan or a download, here in the window or on
the command line. The message says why, and what you can do. While the window is open, the same reason is sent only once, until a scan has worked. A course that is left out is always reported only once, until it works again.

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
| Page Up, Page Down | scroll the page, while you are on a button, a check box or a field with one line. In a field with a number or a choice, they never change the value, but the arrow keys and typing do, and in a choice also Home and End. If you have scrolled away from the field, the first key only brings it back into sight |
| Page Up, Page Down, Home, End | scroll the text of a question that is too long for the screen, while you are on one of its buttons |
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

<img src="https://github.com/user-attachments/assets/d24ca061-40f3-42cf-890e-6efaf00485ac" width="800" alt="The page Download with the same list of files as above, in the dark theme: light text on a dark background.">

## What is not there

- **You can not open files from the program.** Open them in your folder. Every course has a folder of its own.
- **What to download is the same for all courses.** For a single course you can only leave out sections or the whole course, and choose whether open quiz attempts are saved.
- **It does not run by itself.** You start it, or you set up [runs in the background](periodic-runs.md). They use the same settings and the same files.
- **Rare options** are only in the file `config.json`, see [all options](configuration.md).
