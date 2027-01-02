# Log in

You log in once. Moodle-DL does not save your password. It saves a token, a kind of key for your account. It can log in the way you do in your browser, also on
a login page of your university (single sign on, SSO). You do not need a token from the Moodle app for that.

- [In the window](#in-the-window) (`moodle-dl --gui`)
- [On the command line](#on-the-command-line)
- [A second account](#a-second-account), [a second factor](#a-second-factor), [log in again and log out](#log-in-again-and-log-out)
- [Your Moodle has a new address](#your-moodle-has-a-new-address)
- [If it does not work](#if-it-does-not-work)

## In the window

### The address

Open your Moodle in the browser and copy the address from there into **Address of your Moodle**. Any page of your Moodle will do, for example the page of a
course. Then press **Continue**. Nothing secret is sent before you see which Moodle was found.

The next page shows the name of your Moodle and its host, the main part of its address. **Check them before you type a password.** If they are wrong, press
**Other address**.

Sometimes Moodle-DL has to warn you:

- **Your Moodle does not encrypt the connection** (it offers only http). Others in the same network could read your password. Only **Continue without encryption**
  goes on. At home that is less risky than in a public network.
- **Your Moodle has another address than the one you entered.** Go on only if you know the address that is named.

### Which button to take

The page shows the ways that your Moodle offers. Take what you also do in the browser.

| What you see | When to take it |
|---|---|
| Buttons with names like **Microsoft** | You click the same button in the browser. A login page opens in the window. |
| **Open the login page** | You log in on a page of your university. After the login, Moodle-DL continues by itself. |
| **User name** and **Password** | You type both directly into Moodle. Fill them in and press **Log in**. |

If your way is not there, open **Other ways to log in**. It holds the ways that the page does not show already: the login page of this Moodle, your normal
browser, user name and password, and the token.

A login page in the window has a **Back** button, and the Escape key leads out too. Google often refuses the login in the window, so a button of Google leads to
your normal browser.

### Log in with your normal browser

**Log in with my normal browser** helps if the login does not work in the window, or if your browser already knows your password. Moodle-DL also leads you there
by itself if the login page can not open in its window.

The page shows you each step. In short:

1. Open the login page with the button and log in as always. Some Moodles first need a page that shows the error "Plugin not enabled or configured". That is
   expected.
2. The last page has the link **Click here if the app does not open automatically**, in the language of your Moodle. Click it with the right mouse button and
   choose **Copy link**. If the browser wants to open an app, cancel that.
3. In Moodle-DL press **Log in**. It takes the copied link from the clipboard. You can also press **Paste** first.

**The link is a key to your account.** Show it to nobody. After the login, Moodle-DL removes it from the clipboard, if nothing else was copied since. A program
that keeps a history of the clipboard can still have it.

If you are already logged in to Moodle in that browser, you may have to log out there first. The button **Open the page to log out** appears when that can be
needed.

### With a token

A token is a text of 32 letters and digits. Take this way only if you already have one: **Other ways to log in**, then **With a token**. Paste it and press
**Log in**. Some files and videos also need the **Private token**, 64 letters and digits, which is optional.

## On the command line

Run `moodle-dl --init` for the first login, or `moodle-dl --new-token` for a new one. `--init` asks for the address, `--new-token` uses the saved one. Then
Moodle-DL shows the name and host that it found, and asks **How do you want to log in?** Choose with the arrow keys and press Enter:

- **Log in with** a name, for example Microsoft, if your Moodle offers such buttons
- **Log in with user name and password**
- **Log in with my normal browser**
- **Log in with a token** (only if you already have a key for the Moodle app)

The first entry is the usual way of your Moodle. If a login does not work, the menu comes again.

Some options skip the menu:

| Option | What happens |
|---|---|
| `--sso` | Log in with your normal browser. |
| `--username`, `--password` | Log in with user name and password. What you do not give is asked. |
| `--token YOUR_TOKEN` | Save this token. Moodle-DL asks your Moodle first whether it is valid. |

The history of your terminal keeps what you type as an option. Without a terminal, for example in a script, there is no menu: Moodle-DL asks for user name and
password, unless an option says something else, and it asks only once. A login that fails there ends with a message and the exit code 1.

If you have a file `~/.netrc`, the login and the notifications send the password for a server in it to that server, and an entry `default` counts for every server, also for your Moodle; downloads do not use the file.

### With your normal browser

The browser can also run on another computer, so this works for a server too.

1. Choose the way in the menu, or run `moodle-dl --init --sso` or `moodle-dl --new-token --sso`.
2. Open the address that Moodle-DL shows in your browser.
3. Many Moodles answer with the error "Plugin not enabled or configured". That is expected. Open the second address that Moodle-DL shows, in the same tab. If you
   are already logged in to Moodle, log out first and begin with the first address again. You have 15 minutes.
4. Log in as always.
5. Moodle now shows a page with the link **Click here if the app does not open automatically**, in the language of your Moodle. It can also say that your
   registration has been confirmed, which means nothing here. If the browser asks whether it may open an app, refuse.
6. Click on this link with the right mouse button and choose **Copy link** (in some browsers "Copy link address"). It begins with a name like
   `moodlemobile://token=`.
7. Paste it into Moodle-DL and press Enter. Like a password, it is not shown. If a console on Windows does not paste with Ctrl+V, click with the right mouse
   button.

**The link is a key to your account.** Give it to nobody, and copy something else afterwards, so that it does not stay in the clipboard.

## A second account

Each folder has its own login, courses and files, so use another folder for a second account: **Switch folder...** in the window, or `--path` on the command
line. Otherwise the files and the choice of courses of both accounts get mixed.

On the command line, Moodle-DL notices another account if the folder still has a login. It asks **Use this account?** before it saves anything. With `--token`,
with `--username` together with `--password`, or without a terminal, it only warns and saves the login. After a log out, the folder no longer knows the account,
so there is no warning.

## A second factor

Some Moodles ask for a second factor, for example a code, after the password. Then the way with the normal browser can end without the link. Log in with user
name and password instead, if you have a password for Moodle itself. If not, only the support of your university can help. They can set the type of login of the
Moodle app to "via a browser window". The window has a text for them: **Copy a text for the support**.

## Log in again and log out

A login can expire after some weeks. That is normal, and your files and settings stay. The files that are still missing come after the new login.

- **In the window**, the page **Download** or **Courses** says it. Press **Log in again**. The address is filled in already, and then the scan continues.
- **In a terminal**, `moodle-dl` asks **Log in again now?** and goes on with the run after the login. If nobody presses a key for two minutes, the run
  ends like one without a terminal.
- **Without a terminal**, for example with cron, nobody is asked. The run ends with an error, and your notifications tell you if you turned messages about
  errors on. Then run `moodle-dl --new-token` once.

**Log out** at the bottom left of the window, or `moodle-dl --logout`, removes the login and the cookies of your Moodle from this computer. The token itself stays
valid, because the Moodle app on your phone uses the same one. If you log in as somebody else without a logout, Moodle-DL removes the cookies of the login
before.

## Your Moodle has a new address

Sometimes a university gives its Moodle a new address. If you log in there, Moodle-DL asks **Has your Moodle moved?**, because only you can know it:

- **Yes, it has moved:** it is the same Moodle with the same courses. The next scan goes on with your files, and what you already have does not arrive again.
- **Another Moodle:** for example the archive of an old semester. Better use a folder of its own for it, otherwise the files of both get mixed.
- **Do not log in**, if you are not sure. Nothing is changed. Ask the support of your university.

You are not asked if the folder has no files of the old address yet, or if you log in with another account. You are also not asked if only `http` became `https` or the other way round, or if only
`www.` was added or went away: that is the same Moodle, and the next scan goes on with your files. It also keeps a copy of the list of your files first. You can delete such copies
(`moodle_state.before_move_...`) if everything is there.

**You said yes, and it was wrong?** First log in at the old address again and say yes once more. The next scan takes the wrong answer back.
It can report links to the other Moodle once more. If a scan has already brought files of the other Moodle, they stay in the list of your files. The exact list from before is in a copy, in the folder of `config.json`: `moodle_state.before_move_` and the day
of the wrong yes. If there are several of this day, take the one from the time of the first scan after the wrong yes. The log of that scan names it too. After the login at the old address, close Moodle-DL.
Make a new folder, for example `newer list`, and move **all** files whose names begin with `moodle_state.db` into it. Usually it is one, but after a crash there can be a second one, and it must not stay behind. Then make a duplicate of the copy, and give the
duplicate the name `moodle_state.db`.

**You said no, and it was wrong?** Or your script has logged in without a question? Run this once, before the next scan, with the old address:

```sh
moodle-dl --moodle-moved-from https://moodle.old.example
```

It also works together with a login, for example `moodle-dl --new-token --token YOUR_TOKEN --moodle-moved-from https://moodle.old.example`. A script can keep the option: if your files
already have the new address, it does nothing. If the folder never had anything from this address, Moodle-DL says so, changes nothing and ends with the exit code 1. If you log in with another
account, Moodle-DL does not save the login and also ends with the exit code 1.
It does not work together with `--gui`.

## If it does not work

| What you see | What to do |
|---|---|
| "This is not an address of a Moodle." | Copy the address from the address line of your browser. |
| "This is a key to your account and not an address." | You pasted a token or a copied link as the address. Enter the address of your Moodle, and show the key to nobody. |
| "Nothing answers at this address." | Check the address and your internet connection. Some Moodles answer only in the network of the university or with its VPN. |
| "... its certificate is not valid." | Check the address, and the date and time of your computer. If your browser warns too, wait until the university has repaired it. |
| "... it is not a Moodle" | Open a course in your browser and copy the address from there. |
| "This Moodle does not let apps in" or "The Moodle Mobile API does not appear to be available" | Your university has switched off the access for apps, or the address is wrong. Only the university can change the access. The Moodle app does not work then either. |
| "This Moodle is under maintenance." or "Moodle has a problem at the moment." | Try again later. |
| "This Moodle does not encrypt the connection." | If you accept that others in the same network can read your password, go on. Without a terminal, begin the address with `http://`. For `--new-token`, run it once in a terminal. |
| "This Moodle has another address than the one you entered" | Go on only if you know the address that is named. Without a terminal, use this address. For `--new-token`, run it once in a terminal. |
| "Moodle does not know this combination of user name and password." or "Login Failed!" | Check both. If you normally log in on a page of your university, take that way. |
| "Your account is not confirmed yet." | Open the mail that Moodle sent you and click the link in it. |
| "Moodle wants you to change your password." | Change it in the browser, then log in with the new one. |
| "Your account may not log in with apps." | Ask the support of your university. |
| "Moodle does not accept this token." | It may have expired. Log in another way to get a new one. |
| "The link is not complete." or "The answer of the login is not complete." | A part of the link is missing. Copy it with a right click, and do not select it by hand. |
| "This link does not belong to this login." or "The answer belongs to another login." | The link is from an older try. Begin again with the first step and copy the new link. |
| "This is not the right link" or "This is not the answer of a login." | You copied the address of the page. Copy the one of the link on it. |
| No link at the end, but your courses | Log out in Moodle and try once more from the first step. Moodle 4.1 and 4.2 can not come back to this page with their default settings. Then use user name and password, or ask the support to set the type of login of the Moodle app to "via a browser window". |
| The error "Plugin not enabled or configured" comes again after you logged in | Probably your Moodle asks for [a second factor](#a-second-factor). |
| "Your Moodle is now probably at ..." or "Your Moodle is redirecting to ... at the moment" | Your Moodle leads to another address. Nothing was sent there. If you know the address, for example from the website of your university, log in again and confirm it. Your files stay. If you do not know it, or if it says "at the moment", wait or ask the support. |
| "... leads to an address without encryption" | The same, but the new address has no https. Log in again to decide about it. |
| "Moodle-DL stopped this login, because it would go on without encryption." | The login goes on at an address without https. In the window, **Continue without encryption** above the login page goes on anyway. |
| "Your browser did not open." | Open the address yourself. **Copy address** gives it to you. To change your password, open your Moodle in the browser. |
| "... the cookies of the login before could not be deleted" or "You are not logged in yet" | With these cookies, files could be loaded with the old account. Close other programs that use the folder, check that you may change its files, and log in again. |
