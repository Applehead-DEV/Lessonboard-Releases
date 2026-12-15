# Lessonboard

A digital whiteboard for teaching on Windows and Linux. Annotate PDFs, insert tables, graph in Desmos, draw over video, or walk through code. Save an editable lesson as an `.lb` file and export a PDF for students.

## [Download Lessonboard 0.3.0](https://github.com/Applehead-DEV/Lessonboard-Releases/releases/tag/v0.3.0)

- [Windows 11 x64 ZIP](https://github.com/Applehead-DEV/Lessonboard-Releases/releases/download/v0.3.0/Lessonboard-Windows-x64.zip) — Extract the whole ZIP into a writable folder and open **Lessonboard.exe**. Keep the runtime folder alongside it. This build is unsigned and Windows may show a SmartScreen warning. Web tools use Microsoft Edge WebView2.
- [Linux x86-64 AppImage](https://github.com/Applehead-DEV/Lessonboard-Releases/releases/download/v0.3.0/Lessonboard-x86_64.AppImage) — Allow execution and run it from a permanent location. Choose **File → Add to Applications** to register the app. The release page includes a terminal install option.

Choose **☰ → Check for Updates**. In 0.1.0, use **Lesson files → Check for Updates**. Press **F1** for shortcuts. Save lessons outside the app folder.

Browser and graph blocks reopen as images. Some MP4 videos on Linux require compatible system codecs. Use **Open in Default Browser** for unsupported videos.

Lessonboard removes its autosaved recovery copies after 90 days without changes. Use **File → Save As** to keep a lesson.

**☰ → Help** lets you copy the latest error, crash or stall report or open its folder. Each new report replaces the previous one. Reports older than seven days are removed at startup. Nothing is sent automatically. While Lessonboard runs, it keeps up to 12 recent tool and menu actions as numeric codes and timestamps. A normal exit clears this context. A crash trace can contain installation paths until Lessonboard processes it on restart.

[Code signing policy](SIGNING.md) · [Privacy policy](PRIVACY.md) · [Remove Lessonboard](REMOVE.md)

[Source and build scripts](https://github.com/Applehead-DEV/Lessonboard-Releases/releases/download/v0.3.0/Lessonboard-0.3.0-source.zip) · [GPL v3](LICENSE) · [Third-party notices](NOTICE.md) · [Dependency sources](SOURCES.md)
