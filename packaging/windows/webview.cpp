// WebView2 composition host. All calls run on GTK's UI thread. The opaque
// handle owns the view and pending COM callbacks take only weak references.
#include <windows.h>
#include <dcomp.h>
#include <wrl.h>
#include <WebView2.h>
#include <memory>
#include <string>
#include <algorithm>

using namespace Microsoft::WRL;
using Notify = int (*)(const wchar_t*, const wchar_t*, const void*, size_t);
#define API extern "C" __declspec(dllexport)
#define CHECK(call) do { HRESULT hr_ = (call); if (FAILED(hr_)) return hr_; } while (0)

struct Text {
    LPWSTR data = nullptr;
    ~Text() { CoTaskMemFree(data); }
};

struct View : std::enable_shared_from_this<View> {
    HWND window;
    Notify notify;
    ComPtr<ICoreWebView2Environment> environment;
    ComPtr<ICoreWebView2Controller> controller;
    ComPtr<ICoreWebView2CompositionController> composition;
    ComPtr<ICoreWebView2> web;
    ComPtr<ICoreWebView2_8> audio;
    ComPtr<IDCompositionDevice> device;
    ComPtr<IDCompositionTarget> target;
    ComPtr<IDCompositionVisual> visual;
    bool browser;
    bool filtering = false;
    View(HWND h, Notify n, bool b) : window(h), notify(n), browser(b) {}
    ~View() {
        if (controller) controller->Close();
    }
    int send(const wchar_t* kind, const wchar_t* text = nullptr) {
        return notify ? notify(kind, text, nullptr, 0) : 0;
    }
    void report(HRESULT status) {
        if (FAILED(status)) {
            wchar_t code[16];
            swprintf_s(code, L"0x%08X", static_cast<unsigned>(status));
            send(L"error", code);
        }
    }
    HRESULT create(ICoreWebView2Environment* env) {
        environment = env;
        ComPtr<ICoreWebView2Environment10> env10;
        CHECK(environment.As(&env10));
        ComPtr<ICoreWebView2ControllerOptions> options;
        CHECK(env10->CreateCoreWebView2ControllerOptions(&options));
        CHECK(options->put_ProfileName(browser ? L"Browser" : L"Calculator"));
        CHECK(options->put_IsInPrivateModeEnabled(TRUE));
        return env10->CreateCoreWebView2CompositionControllerWithOptions(window, options.Get(),
            Callback<ICoreWebView2CreateCoreWebView2CompositionControllerCompletedHandler>(
                [weak = weak_from_this()](HRESULT hr, ICoreWebView2CompositionController* cc) -> HRESULT {
                    if (auto v = weak.lock()) v->report(FAILED(hr) ? hr : (cc ? v->attach(cc) : E_FAIL));
                    return S_OK;
                }).Get());
    }

    HRESULT attach(ICoreWebView2CompositionController* cc) {
        composition = cc;
        CHECK(composition.As(&controller));
        CHECK(controller->get_CoreWebView2(&web));
        CHECK(web.As(&audio));
        CHECK(DCompositionCreateDevice(nullptr, IID_PPV_ARGS(&device)));
        CHECK(device->CreateTargetForHwnd(window, TRUE, &target));
        CHECK(device->CreateVisual(&visual));
        CHECK(target->SetRoot(visual.Get()));
        CHECK(composition->put_RootVisualTarget(visual.Get()));
        CHECK(device->Commit());
        ComPtr<ICoreWebView2Settings> settings;
        CHECK(web->get_Settings(&settings));
        settings->put_AreDefaultContextMenusEnabled(FALSE);
        settings->put_AreDevToolsEnabled(FALSE);
        settings->put_IsStatusBarEnabled(FALSE);
        settings->put_AreDefaultScriptDialogsEnabled(FALSE);
        settings->put_AreHostObjectsAllowed(FALSE);
        settings->put_IsZoomControlEnabled(FALSE);
        ComPtr<ICoreWebView2Settings3> keys;
        if (SUCCEEDED(settings.As(&keys))) keys->put_AreBrowserAcceleratorKeysEnabled(FALSE);
        EventRegistrationToken token{};
        auto weak = weak_from_this();
        CHECK(web->add_NavigationStarting(Callback<ICoreWebView2NavigationStartingEventHandler>(
            [weak](ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs* e) -> HRESULT {
                Text uri;
                e->get_Uri(&uri.data);
                auto v = weak.lock();
                if (!v || !v->send(L"allow", uri.data)) return e->put_Cancel(TRUE);
                v->send(L"start", uri.data);
                return S_OK;
            }).Get(), &token));
        CHECK(web->add_SourceChanged(Callback<ICoreWebView2SourceChangedEventHandler>(
            [weak](ICoreWebView2* view, ICoreWebView2SourceChangedEventArgs*) -> HRESULT {
                Text uri;
                view->get_Source(&uri.data);
                if (auto v = weak.lock()) v->send(L"uri", uri.data);
                return S_OK;
            }).Get(), &token));
        CHECK(web->add_ContentLoading(Callback<ICoreWebView2ContentLoadingEventHandler>(
            [weak](ICoreWebView2* view, ICoreWebView2ContentLoadingEventArgs* e) -> HRESULT {
                BOOL error = FALSE;
                e->get_IsErrorPage(&error);
                Text uri;
                view->get_Source(&uri.data);
                if (auto v = weak.lock(); v && !error) v->send(L"commit", uri.data);
                return S_OK;
            }).Get(), &token));
        CHECK(web->add_NavigationCompleted(Callback<ICoreWebView2NavigationCompletedEventHandler>(
            [weak](ICoreWebView2* view, ICoreWebView2NavigationCompletedEventArgs* e) -> HRESULT {
                Text uri;
                view->get_Source(&uri.data);
                BOOL ok = FALSE;
                COREWEBVIEW2_WEB_ERROR_STATUS status{};
                e->get_IsSuccess(&ok);
                e->get_WebErrorStatus(&status);
                if (auto v = weak.lock(); v && status != COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED)
                    v->send(ok ? L"finish" : L"failed", uri.data);
                return S_OK;
            }).Get(), &token));
        CHECK(web->add_NewWindowRequested(Callback<ICoreWebView2NewWindowRequestedEventHandler>(
            [weak](ICoreWebView2*, ICoreWebView2NewWindowRequestedEventArgs* e) -> HRESULT {
                BOOL user = FALSE;
                e->get_IsUserInitiated(&user);
                Text uri;
                e->get_Uri(&uri.data);
                if (auto v = weak.lock(); v && user && v->browser) v->send(L"open", uri.data);
                return e->put_Handled(TRUE);
            }).Get(), &token));
        CHECK(web->add_PermissionRequested(Callback<ICoreWebView2PermissionRequestedEventHandler>(
            [](ICoreWebView2*, ICoreWebView2PermissionRequestedEventArgs* e) -> HRESULT {
                return e->put_State(COREWEBVIEW2_PERMISSION_STATE_DENY);
            }).Get(), &token));
        CHECK(audio->add_DownloadStarting(Callback<ICoreWebView2DownloadStartingEventHandler>(
            [](ICoreWebView2*, ICoreWebView2DownloadStartingEventArgs* e) -> HRESULT {
                return e->put_Cancel(TRUE);
            }).Get(), &token));
        CHECK(web->add_ProcessFailed(Callback<ICoreWebView2ProcessFailedEventHandler>(
            [weak](ICoreWebView2*, ICoreWebView2ProcessFailedEventArgs* e) -> HRESULT {
                COREWEBVIEW2_PROCESS_FAILED_KIND kind{};
                e->get_ProcessFailedKind(&kind);
                if (auto v = weak.lock(); v && (kind == COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED ||
                    kind == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED)) v->send(L"crash");
                return S_OK;
            }).Get(), &token));
        CHECK(controller->add_AcceleratorKeyPressed(Callback<ICoreWebView2AcceleratorKeyPressedEventHandler>(
            [weak](ICoreWebView2Controller*, ICoreWebView2AcceleratorKeyPressedEventArgs* e) -> HRESULT {
                auto v = weak.lock();
                UINT key = 0;
                COREWEBVIEW2_KEY_EVENT_KIND kind{};
                e->get_KeyEventKind(&kind);
                e->get_VirtualKey(&key);
                if (!v || kind != COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN) return S_OK;
                if (key == VK_ESCAPE) v->send(L"escape");
                else if (v->browser && (GetKeyState(VK_CONTROL) & 0x8000) && key == 'L') v->send(L"address");
                else if (v->browser && (GetKeyState(VK_CONTROL) & 0x8000) && key == 'R') v->send(L"reload");
                else return S_OK;
                return e->put_Handled(TRUE);
            }).Get(), &token));
        if (browser) {
            CHECK(web->add_WebResourceRequested(Callback<ICoreWebView2WebResourceRequestedEventHandler>(
                [weak](ICoreWebView2*, ICoreWebView2WebResourceRequestedEventArgs* e) -> HRESULT {
                    auto v = weak.lock();
                    COREWEBVIEW2_WEB_RESOURCE_CONTEXT context;
                    if (!v || !v->filtering || FAILED(e->get_ResourceContext(&context)) ||
                        context == COREWEBVIEW2_WEB_RESOURCE_CONTEXT_DOCUMENT) return S_OK;
                    ComPtr<ICoreWebView2WebResourceRequest> request;
                    Text uri;
                    CHECK(e->get_Request(&request));
                    CHECK(request->get_Uri(&uri.data));
                    if (!v->send(L"block", uri.data)) return S_OK;
                    ComPtr<ICoreWebView2WebResourceResponse> blocked;
                    CHECK(v->environment->CreateWebResourceResponse(nullptr, 403, L"Blocked", L"Cache-Control: no-store", &blocked));
                    return e->put_Response(blocked.Get());
                }).Get(), &token));
            // Only accept a playback hint. Pages have no access to native commands.
            CHECK(web->add_WebMessageReceived(Callback<ICoreWebView2WebMessageReceivedEventHandler>(
                [weak](ICoreWebView2*, ICoreWebView2WebMessageReceivedEventArgs* e) -> HRESULT {
                    Text data;
                    if (SUCCEEDED(e->TryGetWebMessageAsString(&data.data)) && data.data) {
                        if (auto v = weak.lock(); v && (!wcscmp(data.data,L"playing") || !wcscmp(data.data,L"paused")))
                            v->send(data.data);
                    }
                    return S_OK;
                }).Get(), &token));
            return web->AddScriptToExecuteOnDocumentCreated(LR"JS((()=>{
                let previous=false;
                const update=()=>{
                    const active=[...document.querySelectorAll("video,audio")].some(v=>!v.paused&&!v.ended);
                    if (active!==previous) {
                        previous=active;
                        window.chrome.webview.postMessage(active?"playing":"paused");
                    }
                };
                for (const name of ["playing","pause","ended","emptied"]) document.addEventListener(name,update,true);
            })())JS", Callback<ICoreWebView2AddScriptToExecuteOnDocumentCreatedCompletedHandler>(
                [weak](HRESULT hr, LPCWSTR) -> HRESULT {
                    if (auto v = weak.lock()) {
                        if (FAILED(hr)) v->report(hr); else v->send(L"ready");
                    }
                    return S_OK;
                }).Get());
        }
        send(L"ready");
        return S_OK;
    }
};

using Handle = std::shared_ptr<View>;
API HRESULT lb_runtime() {
    LPWSTR version = nullptr;
    HRESULT hr = GetAvailableCoreWebView2BrowserVersionString(nullptr, &version);
    CoTaskMemFree(version);
    return hr;
}
API Handle* lb_create(HWND parent, const wchar_t* data, int browser, Notify event) {
    auto v = std::make_shared<View>(parent, event, browser != 0);
    auto weak = v->weak_from_this();
    v->report(CreateCoreWebView2EnvironmentWithOptions(nullptr, data, nullptr,
        Callback<ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler>(
            [weak](HRESULT hr, ICoreWebView2Environment* env) -> HRESULT {
                if (auto self = weak.lock()) self->report(FAILED(hr) ? hr : (env ? self->create(env) : E_FAIL));
                return S_OK;
            }).Get()));
    return new Handle(v);
}
API void lb_release(Handle* h) {
    (*h)->notify = nullptr;
    delete h;
}
API void lb_bounds(Handle* h, int width, int height, double zoom, int mode) {
    auto v = *h;
    RECT rect{0,0,width,height};
    v->controller->put_Bounds(rect);
    v->controller->put_ZoomFactor(std::clamp(zoom, 0.25, 5.0));
    v->controller->put_IsVisible(mode != 0);
    // GTK draws passive video frames, so it can composite ink and other layers.
    if (mode == 2) {
        D2D_RECT_F empty{0,0,0,0};
        v->visual->SetClip(empty);
    } else v->visual->SetClip(static_cast<IDCompositionClip*>(nullptr));
    v->device->Commit();
}
API void lb_mouse(Handle* h, int event, int keys, int data, int x, int y) {
    (*h)->composition->SendMouseInput(static_cast<COREWEBVIEW2_MOUSE_EVENT_KIND>(event),
        static_cast<COREWEBVIEW2_MOUSE_EVENT_VIRTUAL_KEYS>(keys), data, POINT{x,y});
}
API int lb_action(Handle* h, const wchar_t* action, const wchar_t* uri) {
    auto v = *h;
    BOOL value = FALSE;
    if (!wcscmp(action,L"load")) v->report(v->web->Navigate(uri));
    else if (!wcscmp(action,L"filter") && v->browser && v->filtering != (uri != nullptr)) {
        HRESULT hr = uri ? v->web->AddWebResourceRequestedFilter(L"*", COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL)
                         : v->web->RemoveWebResourceRequestedFilter(L"*", COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL);
        if (SUCCEEDED(hr)) v->filtering = uri != nullptr;
        else v->report(hr);
    }
    else if (!wcscmp(action,L"stop")) v->web->Stop();
    else if (!wcscmp(action,L"reload")) v->web->Reload();
    else if (!wcscmp(action,L"back")) v->web->GoBack();
    else if (!wcscmp(action,L"forward")) v->web->GoForward();
    else if (!wcscmp(action,L"canBack")) v->web->get_CanGoBack(&value);
    else if (!wcscmp(action,L"canForward")) v->web->get_CanGoForward(&value);
    else if (!wcscmp(action,L"playing")) v->audio->get_IsDocumentPlayingAudio(&value);
    else if (!wcscmp(action,L"mute")) v->audio->put_IsMuted(uri != nullptr);
    else if (!wcscmp(action,L"focus")) v->controller->MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
    return value;
}
API void lb_snapshot(Handle* h) {
    auto weak = (*h)->weak_from_this();
    ComPtr<IStream> stream;
    HRESULT hr = CreateStreamOnHGlobal(nullptr, TRUE, &stream);
    if (SUCCEEDED(hr)) hr = (*h)->web->CapturePreview(COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_PNG,
        stream.Get(), Callback<ICoreWebView2CapturePreviewCompletedHandler>(
            [weak, stream](HRESULT status) -> HRESULT {
                auto v = weak.lock();
                if (!v || !v->notify) return S_OK;
                STATSTG stat{};
                HGLOBAL buffer = nullptr;
                if (SUCCEEDED(status) && SUCCEEDED(stream->Stat(&stat, STATFLAG_NONAME)) &&
                    stat.cbSize.QuadPart <= 100 * 1024 * 1024 && SUCCEEDED(GetHGlobalFromStream(stream.Get(), &buffer))) {
                    if (auto data = GlobalLock(buffer)) {
                        v->notify(L"frame", nullptr, data, stat.cbSize.LowPart);
                        GlobalUnlock(buffer);
                        return S_OK;
                    }
                }
                v->send(L"frame");
                return S_OK;
            }).Get());
    if (FAILED(hr)) (*h)->send(L"frame");
}
