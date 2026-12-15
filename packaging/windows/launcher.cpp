// Keep the entry point independent of the current directory and system Python.
#include <windows.h>
#include <string>
#include <shlwapi.h>
#include <gdiplus.h>
#include <cmath>

// A non-activating layered window runs only until our own child maps its
// first real window. The launcher also works with older alternate runtimes.
static BOOL CALLBACK waitForWindow(HWND window, LPARAM process) {
    DWORD owner = 0;
    GetWindowThreadProcessId(window, &owner);
    RECT rect{};
    return !(owner == static_cast<DWORD>(process) && IsWindowVisible(window) &&
             GetWindowRect(window, &rect) && rect.right - rect.left > 160 &&
             rect.bottom - rect.top > 80);
}

static void animate(const PROCESS_INFORMATION& child, IStream* stream) {
    using namespace Gdiplus;
    Bitmap source(stream);
    if (source.GetLastStatus() != Ok) return;

    POINT cursor{};
    GetCursorPos(&cursor);
    MONITORINFO monitor{sizeof(monitor)};
    if (!GetMonitorInfoW(MonitorFromPoint(cursor, MONITOR_DEFAULTTONEAREST), &monitor)) return;
    const RECT& r = monitor.rcMonitor;
    int side = MulDiv(r.bottom - r.top, 27, 100);
    if (side < 128) side = 128;
    if (side > 448) side = 448;
    POINT pos{(r.left + r.right - side)/2, (r.top + r.bottom - side)/2};
    SIZE extent{side, side};
    Bitmap base(side, side, PixelFormat32bppPARGB);
    {
        Graphics graphics(&base);
        graphics.SetInterpolationMode(InterpolationModeHighQualityBicubic);
        if (graphics.DrawImage(&source, 0, 0, side, side) != Ok) return;
    }
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = side;
    info.bmiHeader.biHeight = -side;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    HDC dc = CreateCompatibleDC(nullptr);
    if (!dc) return;
    void* pixels = nullptr;
    HBITMAP dib = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    if (!dib) { DeleteDC(dc); return; }
    auto previous = SelectObject(dc, dib);
    HWND view = CreateWindowExW(WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE |
        WS_EX_TRANSPARENT, L"STATIC", L"Lessonboard startup", WS_POPUP,
        pos.x, pos.y, side, side, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
    BOOL motion = TRUE;
    SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, &motion, 0);
    BLENDFUNCTION blend{AC_SRC_OVER, 0, 255, AC_SRC_ALPHA};
    POINT zero{};
    const auto start = GetTickCount64();
    bool shown = false;
    while (view && IsWindow(view) && WaitForSingleObject(child.hProcess, 0) == WAIT_TIMEOUT &&
           EnumWindows(waitForWindow, child.dwProcessId) && GetTickCount64() - start < 20000) {
        if (!shown || motion) {
            // Same two quadratic segments as splash.py and the original SVG.
            const float p = motion ? std::sin(float(GetTickCount64()-start)*0.003926990817f) : 0.f;
            const float t = p < 0 ? p+1 : p;
            const float x = p < 0 ? 29+28*t+3*t*t : 60+34*t+4*t*t;
            const float y = p < 0 ? 74-82*t+66*t*t : 58+50*t-69*t*t;
            {
                Bitmap frame(side, side, side*4, PixelFormat32bppPARGB, static_cast<BYTE*>(pixels));
                Graphics g(&frame);
                g.SetCompositingMode(CompositingModeSourceCopy);
                g.DrawImage(&base, 0, 0, side, side);
                g.SetSmoothingMode(SmoothingModeAntiAlias);
                g.ScaleTransform(side/128.f, side/128.f);
                SolidBrush dot(Color(255, 255, 218, 69));
                g.FillEllipse(&dot, x-7, y-7, 14.f, 14.f);
            }
            if (!UpdateLayeredWindow(view, nullptr, &pos, &extent, dc, &zero, 0, &blend, ULW_ALPHA)) break;
            if (!shown) ShowWindow(view, SW_SHOWNOACTIVATE);
            shown = true;
        }
        MsgWaitForMultipleObjects(1, &child.hProcess, FALSE, 32, QS_ALLINPUT);
        MSG msg;
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
    }
    if (view) DestroyWindow(view);
    SelectObject(dc, previous);
    DeleteObject(dib);
    DeleteDC(dc);
}

static void splash(const PROCESS_INFORMATION& child) {
    auto module = GetModuleHandleW(nullptr);
    auto res = FindResourceW(module, MAKEINTRESOURCEW(2), MAKEINTRESOURCEW(10));
    if (!res) return;
    auto bytes = static_cast<const BYTE*>(LockResource(LoadResource(module, res)));
    if (!bytes) return;
    IStream* stream = SHCreateMemStream(bytes, SizeofResource(module, res));
    if (!stream) return;
    Gdiplus::GdiplusStartupInput input;
    ULONG_PTR token = 0;
    if (Gdiplus::GdiplusStartup(&token, &input, nullptr) == Gdiplus::Ok) {
        animate(child, stream);
        Gdiplus::GdiplusShutdown(token);
    }
    stream->Release();
}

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
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    splash(process);
    CloseHandle(process.hProcess);
    return 0;
}
