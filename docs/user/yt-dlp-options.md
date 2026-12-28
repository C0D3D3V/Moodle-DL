# Additional yt-dlp options

If you want to pass additional options to _yt-dlp_, you can easily do so. To do this, you have to create the option `yt_dlp_options` in the `config.json`, all options defined in it will be passed directly to yt-dlp. Attention the options that are specified can overwrite the options that are set by _moodle-dl_. Therefore you should not set the options that are listed at the end of this entry. [Click here for nearly all available options.](https://github.com/yt-dlp/yt-dlp/blob/6e634cbe4236591661f3a7f13b62994fff13c73c/yt_dlp/YoutubeDL.py#L179-L492)

E.g the following will prevent playlists from being downloaded if the link points to a specific video in a playlist:

```
  "yt_dlp_options": {
        "noplaylist": true
    },

```

`ffmpeg_location` and `js_runtimes` name the programs that yt-dlp uses, see [Install ffmpeg](ffmpeg.md).

On Windows, yt-dlp and the commands that it starts, for example with `Exec`, do not find a program in the start folder by its name alone. Use its full path.

Please do not set any of the following options (unless you know what you are doing and know the consequences):
- `logger`
- `progress_hooks`
- `outtmpl`
- `nocheckcertificate`

`cookies_path` is overwritten if the `Cookies.txt` file exists
