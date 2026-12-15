@echo off
call "%ProgramFiles%\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat" || exit /b 1
rc /nologo /I . /fo launcher.res packaging\windows\launcher.rc || exit /b 1
cl /nologo /std:c++17 /EHsc /MT /O2 /utf-8 launcher.res packaging\windows\launcher.cpp /Fe:Lessonboard.exe user32.lib gdi32.lib gdiplus.lib shlwapi.lib /link /SUBSYSTEM:WINDOWS || exit /b 1
cl /nologo /std:c++17 /EHsc /MT /O2 /LD /DNOMINMAX /I sdk\build\native\include packaging\windows\webview.cpp sdk\build\native\x64\WebView2LoaderStatic.lib ole32.lib user32.lib version.lib shlwapi.lib advapi32.lib dcomp.lib d3d11.lib /link /OUT:lessonweb.dll || exit /b 1
