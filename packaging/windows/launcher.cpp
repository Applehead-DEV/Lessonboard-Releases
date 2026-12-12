// Keep the entry point independent of the current directory and system Python.
#include <windows.h>
#include <string>

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR args, int) {
    wchar_t path[32768];
    const auto n = GetModuleFileNameW(nullptr, path, ARRAYSIZE(path));
    if (!n || n >= ARRAYSIZE(path)) return 1;
    std::wstring root(path);
    root.resize(root.find_last_of(L'\\'));
    // A verified update is staged beside the running runtime. Never replace
    // DLLs in use or change the location of the user's shortcut.
    auto runtime = root + L"\\runtime";
    if (GetFileAttributesW((root + L"\\.lessonboard-alt").c_str()) != INVALID_FILE_ATTRIBUTES)
        runtime += L"-alt";
    auto python = runtime + L"\\bin\\pythonw.exe";
    auto cmd = L"\"" + python + L"\" -I -B \"" + runtime + L"\\app\\start.py\" " + args;
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION process{};
    if (!CreateProcessW(python.c_str(), cmd.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &process)) {
        MessageBoxW(nullptr, L"Extract the entire Lessonboard ZIP before opening Lessonboard.exe.", L"Lessonboard", MB_ICONERROR);
        return 1;
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return 0;
}
