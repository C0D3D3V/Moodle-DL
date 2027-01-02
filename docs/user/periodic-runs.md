# Run Moodle-DL periodically or via Telegram

### To start moodle-dl **periodically**, you can create a cron-job on your Unix-System, which starts `moodle-dl` every 15 min:

1. run `crontab -e`
2. Add `*/15 * * * * cd "/absolute/path/to/moodle/folder" && moodle-dl >/dev/null 2>&1`
   
   On MacOs you have to use the absolute path to `moodle-dl` see [#122](https://github.com/C0D3D3V/Moodle-Downloader-2/issues/122). You can get the absolute path to `moodle-dl` by running `which moodle-dl` (normaly the path is ` /Users/your_user/Library/Python/3.13/bin/moodle-dl`)

   If a run has no output at all, for example with `2>&-` or `pythonw` on Windows, it writes to `MoodleDL.log` in the folder instead.

   Write `MAILTO=""` in the first line to stop cron from sending mails when an error occurs.

3. Save and you're done! (to save in vim press [ESC], then "`:x`" and then [Enter])
- Make sure the `cronie` service is running.
- Moodle-DL works in a folder only once at a time. If another run or the window is busy in that moment, the new run ends with "A downloader is already
  running", and the next one works again. After a crash there is nothing to do, except on network drives that know no locks: there, open the window and
  press **Go on anyway...**. If you only use the command line, make sure that no Moodle-DL works in the folder any more, and delete `running.lock`.
  If another user of the system has started the run, for example root through cron, the folder can stay locked after a crash until this user runs
  Moodle-DL again.
- A login expires after some weeks. A run without a terminal never asks for a new one: it ends with the exit code 1 and "Your login has expired", also in the
  middle of a download. Run `moodle-dl --new-token` once in a terminal, and the next run finds the files that are missing. If a
  notification has [`send_error_msg`](configuration.md), you hear about it. After a log out, a run ends in the same way with "Nobody is logged in".
  The notification comes after every such run, until somebody logs in again or you stop the periodic runs.
- If your Moodle has moved, a run ends in the same way with "Your Moodle is now probably at ..." or "Your Moodle is redirecting to ... at the moment". Moodle-DL never sends your login to a new address by itself.
  Run `moodle-dl --new-token` once in a terminal, confirm the address, and say that your Moodle has moved. A script that logs in by itself adds `--moodle-moved-from` with
  the old address, and can keep it for the next runs, see [Your Moodle has a new address](login.md#your-moodle-has-a-new-address).
- A command of yours can run after each run that brought something new, for example for a backup, see [a command after the download](history.md).
- The task planner of Windows can give a run a console that nobody sees. There Moodle-DL asks for the new login, waits two minutes for a key, and then ends
  in the same way.



### To start moodle-dl via **telegram** you can run the following script 24/7 on your server:
https://gist.github.com/C0D3D3V/26e02b8312f1fcac5aedf4efb086724b

To start the `moodle-dl` send `/start` to your bot.  You just have to be careful that your bot is not public :D otherwise everyone can start your `moodle-dl`.

Command to run this script: `python moodle_dl_telegram_bot.py`

You can put this script (after changing the variables) into the autostart of your server.
