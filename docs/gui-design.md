# How the GUI is designed

The goal is a tool with the full range of functions that is easy to use, above all accessible, and still offers every function.
The design book shows every page, state and dialog of the real program with its rules and decisions
([development.md](development.md) section 8). This page holds the principles behind it, and the way a change takes.

## 1. Before you change the GUI

1. A designer (an agent with the brief in `.claude/skills/orchestrate/briefs.md`, or a person) gets the wish and the real program with pictures of the pages in question,
   and writes down the look, the states, the texts in English and German, the keyboard and what a screen reader says.
2. The implementer reads it and objects with arguments where Qt, accessibility, the oldest supported PySide6 or the effort speak against it.
3. What both agree on goes into the ticket, and only then it is built.
4. Pictures of the touched pages (`scripts/make_page_pictures.py`, [development.md](development.md) section 8) are compared with the agreement.

The design is a template and nothing to copy to the pixel. The implementer may deviate in small things (spacing, exact sizes, what Qt does by itself) without
asking again, and writes it into the ticket if it can be seen. What the user can do, the words, the states and accessibility stay as agreed.

A pure bug fix needs no designer if nothing visible changes, or if it only uses a kind of message or dialog that
was already agreed. A new kind of message or dialog goes to the designer first.

## 2. Principles

1. **Ask what the student wants to do, not what the setting is called.** One name for one thing in buttons, texts, guide and messages.
2. **One main button per page,** filled, at the right or in the panel above. Save stands at the lower right of what it saves, with the same key everywhere.
3. **Consequences are visible, background opens on demand** (section 3). What deletes asks first.
4. **Rare is not hidden, only later.** Order: often used, then rare, then technical. Nothing can be reached only with a right click, a hover or a key.
5. **A state is an icon and a word,** never only a colour, and the word is never shortened.
6. **Everything works with the keyboard, everything has a name.** Lists are one stop of Tab with arrow keys. The focus can always be seen and is never lost when
   something disappears.
7. **One direction to scroll.** Each page is checked at 800 x 600 with a font of 200 percent in German. If two columns do not fit, they become one.
8. **Calm.** Things move only after an action of the user. Messages stand on the page, a window opens only for a decision.
9. **Colours, sizes and gaps only from `gui/theme.py`,** widgets from `gui/widgets/`. A new look needs a new kind there.
10. **The window offers the action itself:** it never tells the student to change, rename or delete a file by hand if the program can do it.
11. **An error says what happened, what stays safe and what to do next.** Technical details come last. The advice fits the reason.
12. **Whoever leaves a page with unsaved changes is asked once:** stay, do not save, or save (`gui/unsaved_changes.py`). The same before closing, a restart and the log out, where the
    buttons say what follows. So nothing unsaved ever lies on a page that is not open. What the program does by itself never asks.

## 3. Texts and the info icon

Visible, as one short sentence: what a student needs to choose right, and everything with a consequence (teachers see it, something is deleted, others can read
it, it gets large). The visible sentence must be enough on its own.

Behind the info icon: why, how, examples, details. Give `option()`, `field()` or `LabelWithInfo` the text as `more`; pages never build the icon themselves. The text opens in
the page below the option and does not float, because a floating window covers the option, gets larger than the screen with a large font and is often not read by screen readers.

A text that is only one short sentence gets no icon. A warning never stands only behind an icon, and neither does an error. A tooltip never holds something that is
found nowhere else. More than about eight lines belong in the guide.

## 4. Ideas for later pages

- **All options (T-027):** the pattern of the notifications. A list at the left with at most about seven entries, usual options first, a button for the rare ones that is open if one
  of them was changed, a search over names, sentences and keys. Group, default and texts come from the schema of the config, not from the page.
- **Library (T-029):** an entry between Download and Courses, newest files first. Opening a file is the main action of a row.
