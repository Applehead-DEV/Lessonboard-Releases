# Remove Lessonboard

Save your work, check **Recover autosave** for unsaved lessons, then close all Lessonboard windows.

- **Windows** — Move any lessons you saved in the extracted application folder elsewhere, then delete that folder and shortcuts you created. Settings, recovery copies and WebView2 data are stored under `%LOCALAPPDATA%\Lessonboard`.
- **Linux** — Delete the AppImage from its permanent location and the `.previous` backup if present. The optional terminal installer puts the app in `~/Applications`.

If you used **Add to Applications** or the Linux terminal installer, remove the following files under `~/.local/share` or your custom `$XDG_DATA_HOME`.

- `applications/io.lessonboard.Lessonboard.desktop`
- `mime/packages/io.lessonboard.Lessonboard.xml`
- `icons/hicolor/scalable/apps/io.lessonboard.Lessonboard.svg`

Refresh the MIME and application databases if available. Choose another default for lesson files in your file manager if necessary.

Linux stores settings, recovery copies and cache data under the respective `lessonboard` directories in `~/.config`, `~/.local/state` and `~/.cache`, or the corresponding XDG folders. Removing these directories is optional. Deleting recovery copies can permanently discard unsaved lessons.
