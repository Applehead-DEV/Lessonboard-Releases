# Lessonboard

Lessonboard is a digital whiteboard for teaching on Windows and Linux. You can work through a problem with your class, pick up where you left off the next day, and share the finished lesson with students.

[Download Lessonboard](https://github.com/Applehead-DEV/Lessonboard-Releases/releases) · [License and sources](NOTICE.md)

On Windows, extract the entire ZIP and open **Lessonboard.exe**. On Linux, make the AppImage executable and run it. Use **Lesson files → Check for Updates** when you want to update.

## Teach a lesson

1. Start with a blank page or graph paper, or drag in a PDF or image.
2. Write and draw with a mouse, stylus, or touchscreen. Add shapes, text, code, a Desmos graph, or a web page.
3. Open **Lesson files** in the top bar. Choose **Save project** to keep an editable `.lb` file or **Export PDF** to share the whole lesson with students.

Browser and Desmos blocks reopen as images. **Recover autosave** brings back unsaved work. Press **F1** to view or change keyboard shortcuts.

<details>
<summary>Linux setup</summary>

**AppImage** — Keep the file in a permanent folder, allow it to run as a program, then double-click it. Choose **Lesson files → Add to Applications** once to register the launcher and project files. Repeat if you move the app. [Linux build notes](packaging/README.md)

**From source** — On Omarchy or Arch Linux, install `gtk3`, `python-gobject`, `python-cairo`, and `poppler-glib`. Code editing uses `gtksourceview4`. Desmos and web browsing require `webkit2gtk-4.1` and internet access.

Run `python3 lessonboard.py` from the Lessonboard folder. To add Lessonboard to your app launcher and open projects by double-clicking them, run `python3 register_files.py` once from that folder.

</details>
