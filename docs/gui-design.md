# Design guide of the GUI

For everybody who designs, builds or reviews a screen of Moodle-DL. The goal: every function is there, easy to use and above all accessible. Read all of it before a
change. Colours and sizes stand in `gui/theme.py`, parameters in the docstrings, keys in [user/gui.md](user/gui.md). `gui/` is `moodle_dl/gui/`.

A **scan** asks Moodle what is new, a **download** saves it, and a **run** is either of them, or both in one go in the background or on the command line. A **filled**
button (`primary`) is the main button of a page. The **panel** is the box at the top of the page Download. A **channel** is a way to get notifications, like Telegram.

## 1. A change, step by step

A designer is asked before a visible change is built, and always for a new kind of message or dialog. Not for a bug fix without a visible change or with a known kind.

1. **The designer** (an agent with the brief in `.claude/skills/orchestrate/briefs.md`, or a person) reads this guide, the ticket and the code that the ticket touches,
   and looks at the pages in question: `uv run python scripts/make_page_pictures.py <page>` ([development.md](development.md) section 8, without a page it lists all). Not
   only the usual state: German, 800 x 600, a font of 200 percent, dark, high contrast, errors, empty lists.
2. **The draft** says for each part: the look, all states, the texts in English and German, the order of Tab, the keys, what a screen reader says, the narrow window, and
   what the tests have to prove. A new kind of component gets a sketch with real widgets. Facts are checked. It ends with **"Changes to the guide"**: the exact lines.
3. **The implementer** objects with arguments where Qt, accessibility, the oldest supported PySide6 or the effort speak against it. What both agree on goes into the
   ticket, and only then it is built. A small question on the way goes to a designer too, with one picture.
4. **The implementer changes this guide in the same branch** as the GUI, adds each new state to `scripts/gui_pictures/`, makes the pictures again and compares them.
5. **The reviewer** compares the pictures with the ticket and with this guide. A new rule, word or component without its line here is a finding.

The design is a template: name gaps and sizes only where they matter. The implementer may deviate in small things (spacing, exact sizes, what Qt does by itself) without
asking, and writes it into the ticket if it can be seen. Functions, words, states and accessibility stay as agreed.

A rule belongs here only if a later change can break it. It says what holds now and why, without dates or history. Everything else stays in the ticket.

## 2. Principles

1. **Ask what the student wants to do, not what the setting is called.** One name for one thing in buttons, texts, guide and messages.
2. **At most one main button per page,** filled (`primary`). Beside it only the Save of a `SaveBar` may be filled, which always is. Save stands at the lower right of what
   it saves, with the same key on every page. If nothing is left to do, no other button is filled.
3. **Consequences are visible, background opens on demand** (section 3). What deletes files or typed in data asks first.
4. **Rare is not hidden, only later.** Order: often used, then rare, then technical. Nothing can be reached only with a right click, a hover or a key.
5. **A state is an icon and a word,** never only a colour, and the word is never shortened.
6. **Everything works with the keyboard, everything has a name.** The focus can always be seen and is never lost when something disappears.
7. **One direction to scroll.** Each page is checked at 800 x 600 with a font of 200 percent in German. If two columns do not fit, they become one.
8. **Calm.** Things move only after an action of the user. Messages stand on the page, a window opens only for a decision, for a list of its own (Missing files, or what
   failed in a download), for the options of one thing (a course), to find something (a public course), or for what the user has to see before going on.
9. **Colours, sizes and gaps only from `gui/theme.py`,** components from section 4. A new look needs a new kind there.
10. **The window offers the action itself:** it never tells the student to change, rename or delete a file by hand if the program can do it.
11. **An error says what happened, what stays safe and what to do next.** Technical details come last. The advice fits the reason and never leads into the same error.
12. **Whoever leaves a page or a channel with unsaved changes is asked once:** stay, do not save, or save (`gui/unsaved_changes.py`). The same before closing, a restart
    and the log out. So only the open page can have some. What the program does by itself, and a shutdown of the computer, never ask.

## 3. Rules for every screen

### Texts

- Short sentences in plain language. The user is "you", in German "du". Only a text for the support and quotes from Moodle say "Sie".
- A button says what it does. Three dots mean that something is asked before it happens, or on a button that waits, that it is working ("Logging in..."). What asks only
  sometimes has none, like "Restart Moodle-DL" during a download. Only a window without a choice has "OK".
- Visible, as one or two short sentences that are enough on their own: what a student needs to choose right, and every consequence.
- Behind the info icon: why, how, examples, details. Give the text to `option()`, `field()` or `LabelWithInfo` as `more`. It opens in the page, below the sentence of an
  option or the label of a field, because a floating window covers the option, can get larger than the screen and is often not read by screen readers.
- One short sentence gets no info icon, and nobody builds the icon by hand. A warning, the word "Dangerous" or an error never stands only behind an icon. A tooltip never
  holds something that is found nowhere else. More than about eight lines belong in the user guide.
- A sentence about somebody who could read along names what is at stake: "Dangerous: others in your network could read your data."
- For a problem that only the university can solve, offer a button that copies a text for the support. The text holds no key, no password and no address of a file.
- No message, log or copied text shows a token, a password or what stands before an @ in a web address, also not an error that repeats what the user typed.
- A text with a list of unknown length names all entries up to four. Of more it names three, then "and {n} more". So the buttons stay on the screen.
- If the program itself switches an option off, `SwitchedOffMessage` names it with the words of its option and says what no longer happens, until the user hides it, also
  after a restart. A new option with a warning is added there.
- Every text goes through `tr()`, outside of a widget `QCoreApplication.translate()`, and gets its German translation. Singular and plural are two texts.

### Focus, keys and screen readers

- Tab stops only at one row of a list (in the list of courses at its box and its button), the arrow keys lead through the rows. Tab goes from top to bottom.
- When a button with the focus disappears, the next step or the area around it gets the focus. After an error in a field, that field, otherwise the button that tries it
  again. After a question that was answered with "no", the control from before, or the start of a page that is built anew.
- A new state is read out loud once, without moving the focus: `Message.show_text()` does it by itself, everything else needs `announce()` from `gui/accessibility.py`. A
  message that already stands there when a page opens gets `is_announced=False`.
- The accessible name is the label or the text of the control, the description is the visible sentence. `field()` and `option()` do that. Own controls tell their state.
- The result of an action comes into sight, also in a small window: `bring_into_sight()`. A message about a button stands below or beside it, so that the button does not
  move away from the mouse. Above it stand only those of a `SaveBar` without enough room, of Updates, of the page Folder, and of windows with a form or a list.
- A new key goes into the table in [user/gui.md](user/gui.md) and into the tooltip of its button. Escape is always the way out that changes nothing.

### Look

- Text has a contrast of at least 4.5 : 1, controls and icons 3 : 1, also below the mouse and with the focus. New pairs go into `TEXT_PAIRS` or `CONTROL_PAIRS`.
- High contrast has only the colours of the system. So a coloured area needs an edge, and an icon or a word has to say what the colour says.
- The focus is an edge of 3 px at buttons and fields, of 2 px at boxes, tabs and cards. A table of files gets an edge of 1 px and a frame around the current row, a tree
  the same around the name, the list of channels only the frame (`make_page_pictures.py focus`). A click target is at least 24 x 24 px.
- Nothing is cut off, and no page scrolls sideways. A text from elsewhere (a course, a path) may get dots, and its tooltip shows all of it. Paths lose their middle.
- Icons are from Lucide (ISC) in `gui/icons/`, drawn in a colour of the theme. An icon alone has a name and a tooltip. Services get a generic icon and never their logo.
- Nothing jumps: a control that waits for something on this page (a tick, an option) stays and can not be used. The same while its own work runs, unless a message, a card
  or the panel shows the work in its place. What has no use in a state is hidden ("Start download" without files).
- Moving bars are hidden if the system asks for less motion (`prefers_reduced_motion()`).

### Where the program differs today

No model for something new, and no finding of a review. Whoever changes such a place repairs it, if the ticket has room for it, and changes the line.

| Rule | Today |
|---|---|
| buttons | "Cancel all", "Log out", "Delete (3)" and "Download again (3)" always ask and have no dots. "Log in again" and "Restart Moodle-DL" are both filled if the login has expired and an update for videos was fetched. Only Ctrl+A ticks all found files |
| texts | "Size of a download step" has an info icon but no visible sentence. What the buttons of `SkipBar` do stands only in their tooltips. Some errors do not say what to do next ("The sections could not be loaded"). Some texts say "ask the support" and have no button to copy one. Two German texts say "auswählen" for a box ("unter Fehlende Dateien auswählen", "welche Kurse du ausgewählt hast") |
| focus and reading out | the reason on "Log in again", and the messages above the ways of the login, are read out when the page opens. After "no" to "Go on anyway..." in Missing files and Outdated copies, the button of the action has the focus, and after "yes" a second question follows |
| look | smaller than 24 px: the arrows of number fields, boxes and arrows in the tree of files, and scroll bars. Shortened without a tooltip: the course below the name of a file (for the mouse), a course in Missing files, the fields for folders in the settings. With a font of 200 percent, the windows for a course and for stored files open higher than a low screen |
| theme and components | the window after a failed start (`gui/start_error.py`) uses neither on purpose, because they can be the cause |

## 4. Components

`uv run python scripts/make_page_pictures.py components` shows the most used ones. They stand in `gui/widgets/` and `gui/dialogs/`. Something new gets a line here.

### Messages and questions

| You need | Use | Not for |
|---|---|---|
| to say what happened or what is wrong | `Message`: `info`, `success`, `warning` (the user can go on, or did nothing wrong) or `error`, with buttons below the text. If a save failed, `show_failed_save()` with the error itself: it knows the advice for a damaged config.json (no page replaces it before this message has said so, the next try then keeps a copy), for another program that is saving, and for everything else. A sentence before it says what that means here ("The file is not skipped.") | a decision that must be taken now |
| a decision with two answers | `confirm()`: the safe answer is the default, also for Escape. `icon` is the one of the action. With `is_dangerous=True` if it deletes or endangers something, or if stopping is its purpose: a yellow triangle, a button with red text and a red edge, and the icon only there. A download that ends along the way (log out, restart) is only named in the text | news |
| a decision with three answers | `choose()`: first the one that changes nothing, last the way on, which is filled | two answers. Only "Your files are in two places" does it, like its sister question with three |
| a failure that the user can try again | `offer_to_try_again()`, only if it interrupts an action like the log out | a scan (`RunPanel`) or a field (`Message`) |
| something the user has to see before going on | `tell()` | everything else |
| the reason why a list is empty | `EmptyState`: icon, title, a sentence, perhaps one button for the next step | an error beside a list that is there |

A question about an action of the user names it in the title ("Delete these outdated copies?"), a question of the program names the state ("Your files are in two
places"). The text says what is lost and what stays, and the button says the action. At the left stands the answer that changes nothing, at the right the action. Long
details go into `details`, which scroll. If the program holds something back and the user can go on all the same, no window opens: a `Message` or the panel says it.

### Forms

| You need | Use | Not for |
|---|---|---|
| a label, a sentence of help and a control | `field()`, the label stands above | check boxes |
| a check box or radio button with its consequence | `option()`, details as `more`. If nobody knows the answer, `set_answer()` half ticks it, and `answer_of()` gives None | a choice from a long list: `QComboBox` in a `field()` |
| radio buttons that belong together | `ChoiceGroup`, and `FlowRow` if they stand beside each other | |
| an explanation for a heading | `LabelWithInfo` | a single option |
| several lines of text, one entry per line | `lines_field()` with an example inside | |
| a search in a list | `SearchField` | |
| a button | `button()`: `primary`, `danger`, `flat` (rare or beside the point) or plain. `is_large` only on the pages Login and Folder | |
| a button or a tick with a name from elsewhere | `ElidedButton`, `ElidedCheckBox` | own texts, they are never shortened. A path: it keeps its end, see `_PathButton` in `gui/pages/folder_page.py` |
| number fields and choices | in a `field()`, a number with its unit as suffix, what 0 means in the help. `let_the_page_scroll_over()`, for each one: the wheel, Page Up and Page Down scroll the page and never change the value, also with the focus. A key never changes a field that is out of sight | |
| saving a page | `SaveBar`: Save at the lower right, the message beside it. The page sets up the key `SAVE_KEY` itself, and calls `clear_message_on_changes_in()`, so that the message goes with the next change | a window, the form of a channel: they have buttons of their own |

The question about unsaved changes and the message in `SaveBar` notice only the kinds of controls in `values_of_controls()` and `on_changes_in()`: check boxes, radio
buttons, text, number and choice fields. A new kind, for example a time, has to be added to both, otherwise a change is lost without a question. Only the ticks of the
courses and the forms of the channels are compared in another way, and controls that are made later are connected by hand.

### Arrangement

| You need | Use | Not for |
|---|---|---|
| a text | `text_label()`: `title` (page behind the login), `headline` (page before it, dialog, state), `heading` (section), `label`, `help` (small and grey), `muted` (grey), or plain | `QLabel`, which cuts long texts |
| a part of a page with a heading | `Section`, perhaps with an icon. `add_sections()` draws the lines between them | |
| a page, or a list of `RowKeys`, that scrolls | `PageScroll`. A page behind the login makes its form at most `WIDEST_FORM` wide | `FileTable`, trees and `ChannelList`, they scroll themselves |
| fields in two columns, or one | `Columns` | |
| buttons beside each other, or below each other if there is no room | `FlowRow` | |
| an icon, texts and buttons in a bar or card | `TextWithButtons` | |
| a list of rows with controls | `RowKeys`, so that Tab stops only at one row | thousands of rows |
| a public course in a list | `PublicCourseRow`: name, number, a state if there is something to say, and buttons that always do something. `PublicCoursesList` shows the chosen ones below the own courses | a course with a tick: `CourseRow` |
| a list of files | `FileTable` on the page Download, `StoredFilesDialog` for files on the disk | |
| a page before the login | `WelcomeFrame` (Folder, address, ways of the login): the welcome at the left, the form at the right, in a narrow window only the form | the pages for a token or a browser, they need the whole width |

### Parts that exist once

Change them where they are, and do not build a second one: `SideNavigation`, `RunPanel` (what the run does now), `SkipBar`, `CourseRow`, `ChannelList`, `ChannelPanel` (a
new channel only adds its fields), `UpdatesSection`, `FolderCard`, `MoodleCard`, `CourseOptionsDialog`, `AddPublicCourseDialog`, `MissingFilesDialog`, `OldFilesDialog`, `FullScanDialog`,
and the messages `LoginNeededMessage` (every page that asks Moodle), `FfmpegHint`, `UnencryptedMessage`, `LeftOutCoursesMessage`, `CommandMessage` (the command after a download failed), `SwitchedOffMessage` (every page behind the login) and `UpdateMessage`.

A window with a form or a list has a `headline` at the top, `SPACE_LARGE` around everything, the action at the lower right and a parent, and is opened with
`run_dialog()`. It has a smallest size and is never higher than the screen, and a form stands in a `PageScroll` (a list scrolls itself), so that the buttons stay in
sight. Before Save stands Cancel. Save is filled, is the default for Enter and writes at once, without the unsaved changes of the page behind it. Nothing asks before it,
and Cancel and Escape drop the changes without a question. Close stands behind the action of a list.

## 5. Words

Use these words and no others for these things, exactly as they stand here, because that is how the program has them. In German, "ankreuzen" and never "auswählen" or
"anhaken" for a box, "der Haken" for the mark, "Hochschule" and not "Universität", "Lehrende" and not "Lehrer". "Kurse auswählen" is right for the page, not for a box.
The token is "the key to your account", "der Schlüssel zu deinem Konto", except in the login with a token.

| English | German | Rule |
|---|---|---|
| Scan Moodle / Scan again | Moodle scannen / Erneut scannen | the first one before the first scan since the start or the login, and after "Stop waiting" ended the wait of a scan for another run |
| Full scan... / Stop scan / Clean without a scan / Stop cleaning | Vollständiger Scan... / Scan abbrechen / Ohne Scan bereinigen / Bereinigen abbrechen | to clean replaces parts of saved pages that older versions built in. It never deletes a file |
| Start download / Cancel all / Stop command | Download starten / Alle abbrechen / Befehl abbrechen | the command is the one in config.json that runs after a download. It is "the command" with its name, never "your command", because the folder can come from somebody else |
| Stop waiting | Nicht mehr warten | stops only the wait |
| Tick all / Tick none | Alle ankreuzen / Keine ankreuzen | to tick is what you do with a box, never "select" |
| Skip this time / Always skip / Stop skipping | Diesmal überspringen / Immer überspringen / Nicht mehr überspringen | after "this time", the next scan that the user starts shows the file again |
| New / Changed / Moved / Always skipped | Neu / Geändert / Verschoben / Immer übersprungen | states of a file that was found: one or two words, so that they always fit |
| Waiting / Downloading / Done / Failed / Not available / Skipped / Cancelled / Not finished | Wartet / Lädt / Fertig / Fehlgeschlagen / Nicht verfügbar / Übersprungen / Abgebrochen / Nicht beendet | states of a file in a download |
| On / Off / Paused | An / Aus / Pausiert | states of a channel. Off: not set up. Paused: the data stay, nothing is sent |
| Pause / Turn on | Pausieren / Einschalten | never "turn off", because the data stay |
| Send a test / Delete data... | Test senden / Daten löschen... | |
| Add public course... / Remove / Undo | Öffentlichen Kurs hinzufügen... / Entfernen / Rückgängig | to remove takes something out of a list and keeps its files, so it has the icon "x" and asks nothing. Only "delete" deletes |
| Missing files / Outdated copies | Fehlende Dateien / Veraltete Kopien | gone from the disk / old versions that are still there. A failed download is neither, except a video that is loaded only once because teachers see each view |
| Teachers see a view, and the activity may count as completed | Lehrende sehen einen Aufruf, und die Aktivität kann als abgeschlossen gelten | wherever an option leaves a trace on Moodle |
| Copy a text for the support | Text für den Support kopieren | |
| Try again | Noch einmal versuchen | after a failure, but a scan is "Scan again", and what was loaded names it: "Load courses again" |
| Cancel / Close | Abbrechen / Schließen | leaves a window without the change / leaves a window with a list. A question can also say what stays: "Keep", "Not now" |
| Log in again | Neu anmelden | |
| Options | Optionen | the window of a course and its button |
| Website packages | Website-Pakete | the activity "IMS content package" (in German Moodle "IMS-Content"). "IMS" stands only in the help, teachers use the word |
| Download / Courses / Settings / Notifications | Download / Kurse / Einstellungen / Benachrichtigungen | the pages |
| Stay here / Do not save / Save | Hier bleiben / Nicht speichern / Speichern | unsaved changes |
| New update / Look for updates now / Remind me in 4 weeks / Restart Moodle-DL | Neues Update / Jetzt nach Updates suchen / In 4 Wochen erinnern / Moodle-DL neu starten | |
| Get update / Get update for videos | Update holen / Update für Videos holen | the update for videos is one of yt-dlp. A button or message never says so, only an info text, the log, the reason of a failed file, the names of flags and the label of the number of videos at a time do. Its version is a day |

Another program of Moodle-DL in the same folder runs "somewhere else", not "in the background", because it can be an open terminal. Runs of a timer are "in the
background". A course that does not arrive "is left out" ("wird ausgelassen"), never "failed" or "skipped", those are states of a file. A "public course" ("öffentlicher
Kurs") is open without being enrolled, every other one is "your course" ("dein Kurs").

## 6. Pages

The names in brackets are for `make_page_pictures.py`. All pages behind the login except Folder have the navigation at the left, in a narrow window only its icons.

### Login (`login`)

- The program finds out how one logs in and shows only that, the login of the university before the password. All other ways stay behind one button, each with a sentence
  that helps to choose. If it can not find out, it shows the password and all other ways. A wrong guess of the program is never a dead end.
- An error stands below the button that was pressed, and the focus goes to the field to correct. No click ends without a next step: if the built-in browser can not start,
  the page opens the steps for a login in the normal browser at once, with the reason on top. The normal browser is not offered where it would fail too.
- What would send something without encryption needs a red button of its own. Before it was pressed, Enter and the main button only check the address again.
- Before a password is typed, the page shows the name and the host of the Moodle that gets it, and warns if that is another address than the entered one.
- "Log in again" says that the files stay, and leads back to them, with another account to Courses.
- Whether a Moodle has moved is asked after the check of the login, before anything is saved. The files get the new address in the next scan, with its waiting and stop.

### Folder (`folder`)

- Only a program that starts with a double click asks for its folder, once and before the login, because the login is saved there.
- At the first start an answer is already filled in, so one press is enough. Nothing is created before it.
- The whole path is shown, with one sentence that says what happens with the folder. Moodle-DL never spreads its files between other files.
- A folder that is gone is never created again without a question, because the drive may only be unplugged.
- Another folder is another account or archive. Switching moves nothing. A second double click shows its window again, a start from the terminal opens another.
- After a choice the focus is on the button that goes on, after an error on the one for another folder, or on "Try again" if the folder is gone.

### Download (`download`)

The daily page. The panel says what is going on and offers the next step. Below it stand messages, then `SkipBar` and the files (`FileTable`), or `EmptyState`.

- Only here a tick means "not": skip this file, because everything else is downloaded. The bar above the list always says it. After a download, problems stand first in
  the list. If a skip or its undo could not be saved, a message directly below `SkipBar` says it, not the panel, and rows and ticks stay as saved.
- A scan starts by itself after "Log in again", after "Download again" in Missing files, and when the page opens and no scan has worked yet, the last one failed or gave
  up waiting for another run, or courses or settings were saved since. After "Stop scan", only such a change or a new login does that. A download starts only with "Start
  download", which scans again first if another run or program has changed something. What waits for another run goes on by itself.
- The state of the run stands in the panel: one headline, a few short sentences (one or two, more only if the user has to know them), the buttons that make sense now, at
  the right the next step. A `Message` below it is for something beside the run that the user can do.
- During a scan, a download or the command after it, one button stops it. After found files "Start download" is filled, after an error what helps (like "Open
  settings", else "Scan again"). After a download, "Scan again" is filled if it was cancelled, if a failed file can still come, or if none failed but one was not available.
- In a narrow window course and size move below the name, with a large font the state too. The state is never shortened, the course gives way first.
- "Full scan..." is rare, so it stands small beside the title and asks first. Its window also improves saved files, with the scan or without, each kind with a box that is off
  and counts them. Files change only after a tick. If only files that can not be improved are left, it names the consequence. "Stop scan" and "Stop command" never ask, the next
  run makes up for it. The panel names the command before the download too. Of its output the page shows only the last line, a notification nothing: it is foreign text.
- A hint about courses that are left out comes after each scan until "Do not show again", and then only if a course has worked in between, another one fails or its options
  are unreadable. If only the server fails at a course, the panel says so behind the result, and the hint after a day and three scans. "No new files" speaks of the others.
- A message about a run goes with the next scan. Its buttons are plain, because the panel has the main one. Only "Log in again" and "Restart Moodle-DL" are filled, and
  then no button of the panel is. The button for the real solution (write to the support) stands before the one for a way around it (allow the server). What stops the
  work (`LoginNeededMessage`) stands above what stays for days (`SwitchedOffMessage`), on Courses too.

### Courses (`courses`)

Two tabs: which courses, and what to download from all of them. Each course has a window with its own options. Which contents are downloaded is an option here. Filters
for types, sizes and websites, and how the program works, are under Settings. A new kind of content also needs an option in the window of the course (AGENTS.md section
5). Only open quiz attempts have one so far, a choice of yes, no or as for all courses, which names what holds now.

- Here a tick means "download". The question what happens with a new course stays below the list, however many courses there are.
- While no course is loaded, the middle of the page says why, and a button there or at the top loads them again. If the list is there, a line above it says so.
- A choice without a course can be saved, and a warning says what it means.
- Public courses stand below the own ones, with "Remove" in place of the tick, because an unticked one would have no place in the settings. Adding and removing save at
  once, without the unsaved ticks. Removing asks nothing: it deletes no file, and "Undo" stands below the list. A course is saved only after Moodle gave its content.
- Every option that leaves a view that teachers can see stands in one coloured box, whose title says so before the click. A new one goes in there. Another risk, like the
  one of open quiz attempts, stays beside its option, in a visible sentence that begins with "Risk:".
- Options are check boxes in two columns, those in the coloured box in one. Each has a sentence, if its name does not say it all. On every page, an option that only
  refines another one stands indented below it (`option_indent()`) and can be used only while the other one is ticked.

### Settings (`settings`)

One page to scroll, with groups in the order in which students need them: Language, Folders, File filters, Websites, Updates, Speed, Connection and log, and the command
after a download if config.json has one. It is only shown there (`CommandSettings`). A field would invite students to paste commands from the internet.

- "Dangerous:" stands at the start of the visible sentence of the option.
- What a student pastes into "Servers without encryption" is accepted if its meaning is clear, and the field shows the result after saving. A wrong line saves nothing, is
  named in the message of the `SaveBar`, and its field gets the focus. A new field does the same. Those for websites and file types are not checked yet.
  A saved value that can not be read is an empty field (a half ticked box) with a message, which has a button if empty is an answer. A save writes only what the user has set.
- A permission is taken back where the settings show it, without a question. What a flag of the command line sets for this session stands at the top and is not saved.
- Nothing is installed without a click. The hint about an update is an entry in the navigation, which covers nothing and stays away for four weeks after "Remind me in 4
  weeks". Only a failed video offers the update on the page Download, because that is when it helps.

### Notifications (`notifications`)

A list of channels at the left, the form of the chosen one at the right. In a narrow window a choice field replaces the list.

- Pause and Turn on are one button in one place, so a second press undoes the first. Deleting stands in a line of its own and asks first.
- What can go wrong is said at the field or below the fields: the password is saved as plain text, everyone who knows the topic can read along.
- Saving turns on a channel that was off, but never a paused one. What counts for all channels (the length of the messages) is an entry of its own below a line.

### Dialogs (`dialogs`)

- The question about a dangerous permission names who gets what, what others could do with it, for how long, and where it ends. It counts only for the named servers.
- Files are chosen with ticks, never only by their colour. The button counts them, and a question comes before they are deleted or downloaded again.
- If a question and unsaved changes come together, they are one question.
- A question that the program can not answer for the user (files in two places, another account, a Moodle that has moved) explains each answer. The safe one is the
  default. What the program finds out by itself is only a hint in the text and never changes the default.

## 7. Decisions

- **The same look on Linux, Windows and macOS.** It can be tested, and the pictures in the user guide fit everywhere. Colours and font follow the system.
- **Navigation at the side** and no guided way step by step, because daily use would need more clicks.
- **One icon set for everything.** Icons of the system are missing on Windows and macOS, and logos of services are trademarks that do not follow the theme.
- **A teal ribbon as program icon,** also in the mails. It can not be confused with the logo of Moodle. The header of a mail is text beside it, for blocked pictures.
