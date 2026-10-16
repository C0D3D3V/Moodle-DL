# Copy a token from the Moodle app

If you are sure that the [Moodle app](https://download.moodle.org/mobile) (for Android or IOS) works, but none of the automatic and manual methods work to get a token, there is only one way to get a token directly from the Moodle app!

* First you need to install the [moodle desktop app](https://web.archive.org/web/20210514204412/https://download.moodle.org/desktop/).
Moodle Desktop has been discontinued, but you can still download it :
  * for Windows :
    * [traditional executable installer, version 3.8.0](https://web.archive.org/web/20200406101816if_/https://download.moodle.org/desktop/windows/moodledesktop-windows-v380.zip) (courtesy of the WayBack Machine) ;
    * or [UWP app format (`.appx`), version 3.9.2](http://tlu.dl.delivery.mp.microsoft.com/filestreamingservice/files/f0fa7948-fe11-4a07-9236-d1d731fe1b97?P1=1771520795&P2=404&P3=2&P4=nL4zpiTGbSVIpZZkeVbCC34u%2f13S2iaUZuUFstpooKAJsqrm7u464TAJJtYLxkEttJqkxWgJM99xYB0IIVjsbA%3d%3d) (courtesy of the MSFT-Store project) ;
  * [for Linux](https://web.archive.org/web/*/https://download.moodle.org/desktop/linux/*), , if the WayBack Machine saved any packages, really;
* Unpack\Install the app from the downloaded archive (on Linux you can run e.g. `tar -xvzf moodledesktop-linux-64-v380.tar.gz`; on windows you can use e.g. 7Zip. or just open the `.appx` file with windows package installer)
* Now start the Moodle Desktop app in debug mode:
   - On Linux: Open a terminal in the folder where the app is located and run `./linux-x64.AppImage --debug`
   - On Windows: Install the app and then [open a comand line prompt](https://www.lifewire.com/how-to-open-command-prompt-2618089) and open the app in debug mode by running: `"%LOCALAPPDATA%\Programs\moodledesktop\Moodle Desktop.exe" --debug` (traditional executable installer) or `"%PROGRAMFILES%\WindowsApps\3312ADB7.MoodleDesktop_3.9.2.0_x64__t8q4t8fsbshw4\app\Moodle Desktop.exe" --debug` (Alternatively you can specify the `--debug` parameter during the installation via the traditional executable installer :D This will open the app in debug mode right after installation)
* [Open the developer console](https://developers.google.com/web/tools/chrome-devtools/open) by pressing [Control+Shift+I] 
* Go to the Network tab, as shown in the screenshot
* Login to your moodle account like you did on your phone
* Wait till the website is loaded and then scroll down the list of requests till you see requests starting with "`server.php?`" link in this image: 

![Screenshot_20200618_112144](https://user-images.githubusercontent.com/14315968/85003145-1ff9f480-b156-11ea-8362-f5ca6c29b63f.png)

* Select one of these requests that starts with "`server.php?`". On the right side of the window you will now see a lot of information about the request.
* Select the `Headers` tab and scroll down till you reach the `Form Data` section.
* There you see the data that was send from the app to the server, one of the data is the `wstoken`, this is the token we need:

![Screenshot_20200618_112714](https://user-images.githubusercontent.com/14315968/85003622-bfb78280-b156-11ea-9528-cc00e803ed7c.png)

* Finally copy the `wstoken` and create a `config.json` file in a folder where you want to download the moodle files. In the `config.json` file paste the following:

```
{
    "token": "06eab0your_copied_token36a492",
    "moodle_domain": "moodle.ruhr-uni-bochum.de",
    "moodle_path": "/m/"
}
```

Replace the `moodle_domain` with the domain of your moodle server and the `moodle_path` with the installation path of the moodle (often it is just `/`).


Now you are ready to go! You can start the downloader in the folder where you created the config file.

P.S. : Mind you, you might finally want to uninstall moodle desktop client due to the fact it's a _discontinued_ electron-based program, therefore it certainly suffers from several (unpatched) vulneralibities of wide-ranging severity.
