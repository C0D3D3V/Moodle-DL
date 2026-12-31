# Design guide of the GUI

For everybody who designs, builds or reviews a screen of Moodle-DL. The goal: every function is there, the window is easy to use, and above all accessible. Read this guide
once from start to end before a change. It holds what a later change could break: principles, rules, components, words and the reasons for decisions. Colours, sizes and
gaps stand in `gui/theme.py` (all names in capital letters here are from there), parameters in the docstrings, the keys in [user/gui.md](user/gui.md). Paths like
`gui/widgets/` are below `moodle_dl/`.

A **scan** asks Moodle what is new, a **download** saves it, and a **run** is either of them, or both in one go in the background or on the command line. A **filled**
button (`primary`) is the main button of a page. The **panel** is the box at the top of the page Download. A **channel** is a way to get notifications, for example
Telegram.

## 1. A change, step by step

A designer is asked before a visible change is built, and always for a new kind of message or dialog. A pure bug fix needs no designer if nothing visible changes, or if it
only uses a kind of message or dialog that was already agreed.

1. **The designer** (an agent with the brief in `.claude/skills/orchestrate/briefs.md`, or a person) reads this guide, the ticket and the code that the ticket touches, and
   looks at the pages in question: `uv run python scripts/make_page_pictures.py <page>` ([development.md](development.md) section 8, without a page it lists all). Not only
   the usual state: German, 800 x 600, a font of 200 percent, dark, high contrast, errors, empty lists.
2. **The draft** says for each part: the look, all states, the texts in English and German, the order of Tab, the keys, what a screen reader says, what happens in a narrow
   window, and what the tests have to prove. A new kind of screen or component gets a sketch with real widgets. Facts in the texts are checked in the code. The draft ends
   with **"Changes to the guide"**: the exact lines that are new or different here, or "none".
3. **The implementer** objects with arguments where Qt, accessibility, the oldest supported PySide6 or the effort speak against it. What both agree on goes into the ticket,
   and only then it is built. A small question on the way goes to a designer too, with the question, this guide and one picture.
4. **The implementer changes this guide in the same branch** as the GUI, adds each new state to `scripts/gui_pictures/`, makes the pictures of the touched pages again and
   compares them with the agreement.
5. **The reviewer** compares the pictures with the ticket and with this guide. A new rule, word or component without its line here is a finding.

The design is a template, not something to copy to the pixel: name gaps and sizes only where they matter. The implementer may deviate in small things (spacing, exact sizes,
what Qt does by itself) without asking again, and writes it into the ticket if it can be seen. What the user can do, the words, the states and accessibility stay as agreed.

A rule belongs here only if a later change can break it. It says what holds now and why, without dates, history or rejected drafts. Everything else stays in the ticket.

## 2. Principles

1. **Ask what the student wants to do, not what the setting is called.** One name for one thing in buttons, texts, guide and messages.
2. **At most one main button per page,** filled (`primary`). Save stands at the lower right of what it saves, with the same key everywhere. If nothing is left to do, no
   button is filled.
3. **Consequences are visible, background opens on demand** (section 3). What deletes asks first.
4. **Rare is not hidden, only later.** Order: often used, then rare, then technical. Nothing can be reached only with a right click, a hover or a key.
5. **A state is an icon and a word,** never only a colour, and the word is never shortened.
6. **Everything works with the keyboard, everything has a name.** The focus can always be seen and is never lost when something disappears.
7. **One direction to scroll.** Each page is checked at 800 x 600 with a font of 200 percent in German. If two columns do not fit, they become one.
8. **Calm.** Things move only after an action of the user. Messages stand on the page, a window opens only for a decision, for a list of its own (Missing files, or what
   failed in a download), for the options of one thing (a course), or for what the user has to see before going on.
9. **Colours, sizes and gaps only from `gui/theme.py`,** components from section 4. A new look needs a new kind there.
10. **The window offers the action itself:** it never tells the student to change, rename or delete a file by hand if the program can do it.
11. **An error says what happened, what stays safe and what to do next.** Technical details come last. The advice fits the reason, and nobody is sent into the same error
    again.
12. **Whoever leaves a page with unsaved changes is asked once:** stay, do not save, or save (`gui/unsaved_changes.py`). The same before closing, a restart and the log out,
    where the buttons say what follows. The question comes while the change is still in sight, so only the open page can have unsaved changes. What the program does by
    itself never asks.

## 3. Rules for every screen

### Texts

- Short sentences in plain language. The user is "you", in German "du". Only a text that the student sends to the support says "Sie".
- A button says what it does. Three dots mean that something is asked before it happens. ("Cancel all" and "Log out" have none and ask all the same. New buttons follow the
  rule.) Only a window without a choice has a button "OK".
- Visible, as one short sentence that is enough on its own: what a student needs to choose right, and every consequence. For example: teachers see it, something is deleted,
  others can read it, it gets large.
- Behind the info icon: why, how, examples, details. Give the text to `option()` or `field()` as `more`. It opens in the page below the option, because a floating window
  covers the option, gets larger than the screen with a large font and is often not read by screen readers.
- One short sentence gets no info icon. A warning, the word "Dangerous" or an error never stands only behind an icon. A tooltip never holds something that is found nowhere
  else. More than about eight lines belong in the user guide.
- A sentence about somebody who could read along names what is at stake: "Dangerous: others in the same network could read it."
- For a problem that only the university can solve, offer a button that copies a text for the support. The text holds no key, no password and no address of a file.
- Never show a token, a password or what stands before an @ in an address, also not in an error that repeats what the user typed.
- A text with a list of unknown length names all entries up to four. Of more it names three, then "and {n} more". So the buttons stay on the screen.
- Every text goes through `tr()` and gets its German translation. Singular and plural are two texts.

### Focus, keys and screen readers

- Lists are one stop of Tab, the arrow keys lead through them. Tab goes from top to bottom, also through the buttons of a message.
- When a button with the focus disappears, the next step or the area around it gets the focus. After an error in a field, that field. After a question that was answered
  with "no", the control from before.
- A new state is read out loud once, without moving the focus: `Message.show_text()` does it by itself, everything else needs `announce()` from `gui/accessibility.py`. A
  message that already stands there when a page opens gets `is_announced=False`.
- The accessible name is the label or the text of the control, the description is the visible sentence. `field()` and `option()` take care of it.
- The result of an action comes into sight, also in a small window: `bring_into_sight()`. A message about a button stands below or beside it, so that the button does not
  move away from the mouse.
- A new key goes into the table in [user/gui.md](user/gui.md) and into the tooltip of its button. Escape is always the way out that changes nothing.

### Look

- Text has a contrast of at least 4.5 : 1, controls and icons 3 : 1, also below the mouse and with the focus. A new pair of colours goes into `TEXT_PAIRS` or
  `CONTROL_PAIRS` in `gui/theme.py`, then the tests check it.
- High contrast has only the colours of the system. So a coloured area needs an edge, and an icon or a word has to say what the colour says.
- The control with the focus has an edge of 3 px. A list with the focus has a dark edge, and a frame around the current row (`make_page_pictures.py focus` shows it). A
  click target is at least 24 x 24 px.
- Nothing is cut off, and no page scrolls sideways, also with a long error. A text from elsewhere (a course, a path) may get dots, and its tooltip shows all of it. File
  names and paths lose their middle, because their end tells them apart.
- Icons are from Lucide (ISC) in `gui/icons/`, drawn in a colour of the theme. An icon alone has a name and a tooltip. Services get a generic icon and never their logo.
- Nothing jumps: a control that waits for something the user can do on this page (tick a file, switch an option on) stays in its place and can not be used. A button that
  makes no sense in a state is hidden.
- Moving bars are hidden if the system asks for less motion (`prefers_reduced_motion()`).

## 4. Components

`uv run python scripts/make_page_pictures.py components` shows them. They stand in `gui/widgets/` and `gui/dialogs/`. Take one of them before you draw something new. A new
component gets a line here.

### Messages and questions

| You need | Use | Not for |
|---|---|---|
| to say what happened or what is wrong | `Message`: `info`, `success`, `warning` (it can go on) or `error`, with buttons below the text | a decision that must be taken now |
| a decision with two answers | `confirm()`: the safe answer is the default, also for Escape. With `is_dangerous=True` if it deletes, stops or endangers something: yellow triangle, and a button with red text and a red edge | news |
| a decision with three answers | `choose()`: first the one that changes nothing, last the way on, which is filled | two answers |
| a failure that the user can try again | `offer_to_try_again()`, only if it interrupts an action like the log out | a scan or a field: there a `Message` |
| something the user has to see before going on | `tell()` | everything else |
| the reason why a list is empty | `EmptyState`: icon, title, a sentence, perhaps one button for the next step | an error beside a list that is there |

A question names its action in the title ("Delete these outdated copies?"), says in the text what is lost and what stays, and its buttons repeat the verb. At the left
stands the answer that changes nothing, at the right the action. Long details go into `details`, which scroll. If the program holds something back and the user can go on
all the same, no window opens: the panel or a `Message` says why, with a button.

### Forms

| You need | Use | Not for |
|---|---|---|
| a label, a sentence of help and a control | `field()`, the label stands above | check boxes |
| a check box or radio button with its consequence | `option()`, details as `more` | a choice from a long list: `QComboBox` in a `field()` |
| radio buttons that belong together | `ChoiceGroup`, and `FlowRow` if they stand beside each other | |
| an explanation for a heading | `LabelWithInfo` | a single option |
| several lines of text, one entry per line | `lines_field()` with an example inside | |
| a search in a list | `SearchField` | |
| a button | `button()`: `primary`, `danger`, `flat` (rare or beside the point) or plain. `is_large` only on the pages Login and Folder | |
| a button or a tick with a name from elsewhere | `ElidedButton`, `ElidedCheckBox` | own texts, they are never shortened |
| number fields and choices on a page that scrolls | `WheelScrollsThePage`, installed on each one, otherwise the wheel changes them | |
| saving a page | `SaveBar`: Save at the lower right with Ctrl+S, the message beside it goes with the next change | a window, the form of a channel: they have buttons of their own |

The question about unsaved changes and the message in `SaveBar` notice only the kinds of controls in `values_of_controls()` and `on_changes_in()`: check boxes, radio
buttons, text, number and choice fields. A new kind, for example a time, has to be added to both, otherwise a change is lost without a question.

### Arrangement

| You need | Use | Not for |
|---|---|---|
| a text | `text_label()`: `title` (page), `headline` (dialog, state), `heading` (section), `label`, `help`, or plain | `QLabel`, which cuts long texts |
| a part of a page with a heading | `Section`, perhaps with an icon. `add_sections()` draws the lines between them | |
| a page that scrolls | `PageScroll`, forms at most `WIDEST_FORM` wide | lists, they scroll themselves |
| fields in two columns, or one | `Columns` | |
| buttons beside each other, or below each other if there is no room | `FlowRow` | |
| an icon, texts and buttons in a bar or card | `TextWithButtons` | |
| a list of rows with controls | `RowKeys`, for one stop of Tab | thousands of rows |
| a list of files | `FileTable` on the page Download, `StoredFilesDialog` for files on the disk | |
| a page before the login | `WelcomeFrame`: the welcome at the left, the form at the right, in a narrow window only the form | |

### Parts that exist once

Change them where they are, and do not build a second one: `SideNavigation`, `RunPanel` (what the run does now), `SkipBar`, `CourseRow`, `ChannelList`, `ChannelPanel` (a
new channel only adds its fields), `UpdatesSection`, `FolderCard`, `MoodleCard`, `CourseOptionsDialog`, `MissingFilesDialog`, `OldFilesDialog`, and the messages
`LoginNeededMessage` (every page that asks Moodle), `FfmpegHint`, `UnencryptedMessage` and `UpdateMessage`.

A window with a form or a list has a `headline` at the top, `SPACE_LARGE` around everything, the action at the lower right and a parent, and is opened with `run_dialog()`.
Before Save stands Cancel. A window with a list has Close at the far right, behind its action.

## 5. Words

Use these words and no others for these things, exactly as they stand here, because that is how the program has them. In German, "ankreuzen" and never "auswählen" or
"anhaken" for a box, "der Haken" for the mark, "Hochschule" and not "Universität", "Lehrende" and not "Lehrer". "Kurse auswählen" is right for the page, not for a box. The
token is "the key to your account", "der Schlüssel zu deinem Konto".

| English | German | Rule |
|---|---|---|
| Scan Moodle / Scan again | Moodle scannen / Erneut scannen | the first one as long as there was no scan since the start or the login |
| Full scan... / Stop scan | Vollständiger Scan... / Scan abbrechen | |
| Start download / Cancel all | Download starten / Alle abbrechen | |
| Stop waiting | Nicht mehr warten | stops only the wait |
| Tick all / Tick none | Alle ankreuzen / Keine ankreuzen | to tick is what you do with a box, never "select" |
| Skip this time / Always skip / Stop skipping | Diesmal überspringen / Immer überspringen / Nicht mehr überspringen | after "this time", the next scan shows the file again |
| New / Changed / Moved / Always skipped | Neu / Geändert / Verschoben / Immer übersprungen | states of a file that was found: one or two words, so that they always fit |
| Waiting / Downloading / Done / Failed / Not available / Skipped / Cancelled / Not finished | Wartet / Lädt / Fertig / Fehlgeschlagen / Nicht verfügbar / Übersprungen / Abgebrochen / Nicht beendet | states of a file in a download |
| On / Off / Paused | An / Aus / Pausiert | states of a channel. Off: not set up. Paused: the data stay, nothing is sent |
| Pause / Turn on | Pausieren / Einschalten | never "turn off", because the data stay |
| Send a test / Delete data... | Test senden / Daten löschen... | |
| Missing files / Outdated copies | Fehlende Dateien / Veraltete Kopien | gone from the disk / old versions that are still there. A failed download is neither |
| Teachers see a view, and the activity may count as completed | Lehrende sehen einen Aufruf, und die Aktivität kann als abgeschlossen gelten | wherever an option leaves a trace on Moodle |
| Copy a text for the support | Text für den Support kopieren | |
| Try again | Noch einmal versuchen | after a failure, but a scan is "Scan again" |
| Stay here / Do not save / Save | Hier bleiben / Nicht speichern / Speichern | unsaved changes |
| New update / Look for updates now / Remind me in 4 weeks / Restart Moodle-DL | Neues Update / Jetzt nach Updates suchen / In 4 Wochen erinnern / Moodle-DL neu starten | |
| Get update / Get update for videos | Update holen / Update für Videos holen | the update for videos is one of yt-dlp. A button or message never says so, only an info text, the log and the label of the number of videos at a time do. Its version is a day |

Another program of Moodle-DL in the same folder runs "somewhere else", not "in the background", because it can also be a forgotten question in a terminal. Runs that a timer
starts are "runs in the background", "Läufe im Hintergrund".

## 6. Pages

The names in brackets are those of `make_page_pictures.py`. All pages behind the login have the navigation at the left, so that every page has its place and there is room
for more. In a narrow window it shows only its icons.

### Login (`login`)

First the address, then the ways of this Moodle.

- The program finds out how one logs in and shows only that, in the order of the login page in the browser. All other ways stay reachable behind one button, each with a
  sentence that helps to choose. A wrong guess of the program is never a dead end.
- An error stands below the button that was pressed, and the focus goes to the field to correct. No click ends without a next step: if the built-in browser can not start,
  the page opens the steps for a login in the normal browser at once, with the reason on top. The normal browser is not offered where it would fail too.
- What would send something without encryption needs a red button of its own. Enter and the main button never do that, they only check the address again.
- Before a password is typed, the page shows the name and the host of the Moodle that gets it, and warns if that is another address than the entered one.
- A new login says that the files stay, and leads back to them.

### Folder (`folder`)

Only in a program that starts with a double click. It asks once for its folder, before the login, because the login is saved there and must not lie in a folder that nobody
knows.

- An answer is already filled in, so one press is enough. Nothing is created before it.
- The whole path is shown, with one sentence that says what happens with the folder. Moodle-DL never spreads its files between other files.
- A folder that is gone is never created again without a question, because the drive may only be unplugged.
- Another folder means another account or another archive. Switching moves nothing. Each folder has one window, and a second double click brings it to the front.
- After a choice the focus is on the button that goes on, after an error on the one for another folder.

### Download (`download`)

The daily page. The panel says in one line what is going on and offers the next step. Below it stand messages, then the bar about ticks (`SkipBar`), then the files
(`FileTable`) or the reason why there are none (`EmptyState`).

- A tick means "skip this file", because everything is downloaded unless the user says otherwise. The sentence above the list says so and stays there. This is the only list
  where a tick means "not".
- A scan starts by itself when the page opens for the first time, after "Log in again", and when the page is opened after a saved change of courses or settings. A download
  never does, only "Start download" begins it. A page that waits for another run goes on by itself afterwards, but downloads only a list that the user has seen.
- The state of the run stands in the panel: one headline, one or two sentences, the buttons that make sense now, at the right the next step. A `Message` below it is for
  something beside the run that the user can do.
- While a scan or download runs, the only button of the panel stops it. After found files the filled one is "Start download", after an error the one that removes the cause
  ("Choose courses", "Open Moodle", otherwise "Scan again").
- After a download, "Scan again" is filled only if a scan can bring one of the failed files. If nothing failed, or only the browser or the support can help, it is a plain
  button.
- In a narrow window course and size move below the name, with a large font the state too. The state is never shortened, the course gives way first.
- After a download, problems stand first in the list.
- "Full scan..." is rare, so it stands small in the line of the title and asks before it starts. "Stop scan" does not ask, because the next scan finds everything again.
- A message about a run goes with the next scan. Its buttons are plain, because the panel has the main one. Only "Log in again" and "Restart Moodle-DL" are filled, and then
  no button of the panel is. The button for the real solution (write to the support) stands before the one for a way around it (allow the server).

### Courses (`courses`)

Two tabs: which courses, and what to download from all of them. Each course has a window with options of its own.

- Here a tick means "download". The question what happens with a new course stays below the list, however many courses there are.
- While no course is loaded, the middle of the page says why and offers to load them again. If the list is there, a line above it says so, and the ticks stay.
- A choice without a course can be saved, and a warning says what it means.
- Everything that teachers can see stands in one coloured box, whose title says so before the click. A new option of this kind goes in there.
- Options are check boxes in two columns, each with one sentence. An option that only refines another one stands indented below it (`option_indent()`) and can be used only
  while the other one is ticked. This holds on every page.

### Settings (`settings`)

One page to scroll, with groups in the order in which students need them: Language, Folders, File filters, Websites, Updates, Speed, Connection and log.

- "Dangerous:" stands at the start of the visible sentence of the option.
- What a student pastes into a field is accepted if its meaning is clear, and the field shows the result after saving. A wrong line saves nothing, is named in the message
  of the `SaveBar`, and its field gets the focus, with several wrong fields the first one. A form with a button of its own (a channel, the login) shows its error below this
  button.
- A permission is taken back where the settings show it, without a question.
- What an option on the command line sets for this session is named at the top and is not saved.
- Nothing is installed without a click. The hint about an update is an entry in the navigation, which covers nothing and stays away for four weeks after "Remind me in 4
  weeks". Only a failed video offers the update on the page Download, because that is when it helps.

### Notifications (`notifications`)

A list of channels at the left, the form of the chosen one at the right. In a narrow window a choice field replaces the list.

- Pause and Turn on are one button in one place, so a second press undoes the first. Deleting stands in a line of its own and asks first.
- Saving turns on a channel that was off, but never a paused one.
- What can go wrong is said at the field: the password is saved as plain text, everybody who knows the topic can read along, write to the bot first.
- What counts for all channels (the length of the messages) is an entry of its own in the list, set apart by a line.

### Dialogs (`dialogs`)

- The question about a dangerous permission names who gets what, what others could do with it, for how long it counts and where it ends. A permission counts for one thing
  by name (a server), never for all of them at once.
- Files are chosen with ticks, never only by their colour. The button counts them, and a question comes before they are deleted or downloaded again.
- If a question and unsaved changes come together, they are one question. Never two questions in a row.
- A question that the program can not answer for the user (files in two places, another account) explains both answers. The safe one is the default.

## 7. Decisions

What is not already explained above.

- **The same look on Linux, Windows and macOS.** One look can be tested, and the pictures in the user guide fit everywhere. Light, dark and high contrast and the font
  follow the system.
- **Navigation at the side** and no guided way step by step, because daily use would need more clicks.
- **One icon set for everything.** Icons of the system are missing on Windows and macOS, and logos of services are trademarks that do not follow the theme.
- **A teal ribbon as program icon,** also in the mails. It can not be confused with the logo of Moodle. The header of a mail is text beside it, so a mail can be read with
  blocked pictures (`make_page_pictures.py mails`).
