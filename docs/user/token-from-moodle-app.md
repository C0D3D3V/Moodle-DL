# Log in on the page of your university (SSO)

Many universities have a login page of their own for all their services. This is called single sign on (SSO). Moodle-DL can log in there, and you do not
need a token from the Moodle app for it.

**In the window** (`moodle-dl --gui`), choose **Login page of my university**, see [the guide](gui.md#log-in). Moodle-DL does the rest.

**On the command line** you log in with your normal browser. The browser can also run on another computer, so this works for a server too.

1. Run `moodle-dl --init --sso` for the first login, or `moodle-dl --new-token --sso` for a new one.
2. Open the address that Moodle-DL shows in your browser.
3. Many Moodles answer with the error "Plugin not enabled or configured". That is expected. Open the second address that Moodle-DL shows, in the same tab. If you are
   already logged in to Moodle, log out first and begin with the first address again. You have 15 minutes.
4. Log in as always.
5. Moodle now shows a page with the link **Click here if the app does not open automatically**, in the language of your Moodle. It can also say that your registration has been
   confirmed, which means nothing here. If the browser asks whether it may open an app, refuse.
6. Click on this link with the right mouse button and choose **Copy link** (in some browsers "Copy link address"). It begins with a name like `moodlemobile://token=`.
7. Paste it into Moodle-DL and press Enter. Like a password, it is not shown. If a console on Windows does not paste with Ctrl+V, click with the right mouse button.

**The link is a key to your account.** Give it to nobody, and copy something else afterwards, so that it does not stay in the clipboard.

## If it does not work

| What you see | What to do |
|---|---|
| "The answer of the login is not complete." | A part of the link is missing. Copy it with a right click, and do not select it by hand. |
| "The answer belongs to another login." | The link is from an older try. Each start of Moodle-DL has new addresses, so begin again with the first one. |
| "This is not the answer of a login." | You copied the address of the page. Copy the one of the link on it. |
| No link, but your courses | Moodle 4.1 and 4.2 can not come back to this page with their default settings. Try your user name and password (without `--sso`), or ask the administrators to set the type of login of the Moodle app to "via a browser window". |
| The error comes again after you logged in | This Moodle asks for a second factor, for example a code, and then this way does not work. Use your user name and password (without `--sso`), or ask the administrators to set the type of login of the Moodle app to "via a browser window". |
| "Moodle-DL stopped this login, because it would go on without encryption." | The login goes on at an address without https, and others in the same network could read your password. In the window, a button above the page goes on anyway. |
| "This Moodle does not encrypt the connection." | Your Moodle offers no https. If you accept that others in the same network can read your password, answer with Yes. Without a terminal, for example in a script, begin the address with `http://`. For `--new-token`, run it once in a terminal. |
| "This Moodle has another address than the one you entered" | Go on only if you know the address that is named. Without a terminal, use this address. For `--new-token`, run it once in a terminal. |
| "The new login has not been saved, because the cookies of the login before could not be deleted" | With these cookies, files could be loaded with the old account. Close other programs that use the folder, check that you may change its files, and log in again. |
| "... it is not a Moodle that allows apps", "This Moodle does not let apps in" or "The Moodle Mobile API does not appear to be available" | The address is wrong, or your university has switched off the access for apps. The Moodle app does not work then either. |

If you already have a token, you can save it with `moodle-dl --new-token --token YOUR_TOKEN`. The history of your terminal then holds it. Moodle-DL asks your Moodle first whether the token is valid.

## Log out

`moodle-dl --logout` removes the login and the cookies of your Moodle from this computer. Your files and settings stay. The token itself stays valid, because the Moodle app on
your phone uses the same one. If you log in as somebody else without a logout, Moodle-DL removes the cookies of the login before first.
