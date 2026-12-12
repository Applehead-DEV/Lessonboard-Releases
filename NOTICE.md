# Lessonboard 0.1.0 Preview

Lessonboard is free software under the GNU General Public License version 3. You may use, change and redistribute it under the terms in LICENSE. It comes without warranty. Third-party components retain their own licenses.

[Download source code and build scripts for this version](https://github.com/Applehead-DEV/Lessonboard-Releases/releases/download/v0.1.0/Lessonboard-0.1.0-source.zip). Linux build instructions are in packaging/README.md. The Windows build recipe is in .github/workflows/windows.yml.

## Third-party sources and notices

* Linux includes unmodified Debian components. See runtime/licenses, runtime/versions.txt and runtime/usr/share/common-licenses in the extracted AppImage. The source package and version in the version list identify the [corresponding Debian source](https://snapshot.debian.org/). Media sources and notices are in media/README.md and media/notices. LICENSE-runtime covers the [AppImage runtime](https://github.com/AppImage/type2-runtime/tree/fedfad5).
* Windows includes MSYS2 UCRT64 packages. See runtime/packages.txt, runtime/share/licenses and runtime/WebView2-LICENSE.txt. [MSYS2 source packages](https://repo.msys2.org/mingw/sources/) and [package recipes](https://github.com/msys2/MINGW-packages) correspond to the listed versions. The [WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3650.58) provides the loader. The Microsoft Edge WebView2 runtime is supplied separately by Windows.
* Both packages include the Poppler PDF library and use GTK and GtkSourceView. The filter data, its editable JSON, sources and license texts are included in filters. See filters/README.md for attribution. Lessonboard is independent of Desmos, Microsoft and the filter projects.
