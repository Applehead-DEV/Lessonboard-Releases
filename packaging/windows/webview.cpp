// WebView2 composition host. All calls run on GTK's UI thread. The opaque
// handle owns the view and pending COM callbacks take only weak references.
#include <windows.h>
#include <d3d11.h>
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
    ComPtr<IDCompositionVisual> visual, root, ink;
    ComPtr<ID3D11Device> gpu;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDCompositionSurface> surface;
    UINT surfaceW=0, surfaceH=0;
    UINT32 pointerFrame = 0;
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

    HRESULT overlay(const void* pixels, UINT w, UINT h, UINT stride, int x, int y) {
        if (!context || !ink || !pixels || !w || !h || stride < w*4) return E_INVALIDARG;
        if (!surface || w != surfaceW || h != surfaceH) {
            surface.Reset();
            CHECK(device->CreateSurface(w, h, DXGI_FORMAT_B8G8R8A8_UNORM,
                DXGI_ALPHA_MODE_PREMULTIPLIED, &surface));
            surfaceW=w;
            surfaceH=h;
        }
        POINT origin{};
        ComPtr<IDXGISurface> destination;
        CHECK(surface->BeginDraw(nullptr, IID_PPV_ARGS(&destination), &origin));
        ComPtr<ID3D11Texture2D> texture;
        HRESULT result = destination.As(&texture);
        if (SUCCEEDED(result)) {
            // A DComp surface may occupy only part of the underlying atlas.
            UINT left=origin.x, top=origin.y;
            D3D11_BOX box{left,top,0,left+w,top+h,1};
            D3D11_TEXTURE2D_DESC desc{};
            texture->GetDesc(&desc);
            if (origin.x < 0 || origin.y < 0 || box.right > desc.Width || box.bottom > desc.Height)
                result = E_BOUNDS;
            else
                context->UpdateSubresource(texture.Get(), 0, &box, pixels, stride, 0);
        }
        CHECK(surface->EndDraw());
        CHECK(result);
        CHECK(ink->SetOffsetX(static_cast<float>(x)));
        CHECK(ink->SetOffsetY(static_cast<float>(y)));
        CHECK(ink->SetContent(surface.Get()));
        return device->Commit();
    }

    HRESULT attach(ICoreWebView2CompositionController* cc) {
        composition = cc;
        CHECK(composition.As(&controller));
        CHECK(controller->get_CoreWebView2(&web));
        CHECK(web.As(&audio));
        ComPtr<IDXGIDevice> dxgi;
        if (browser) {
            for (auto driver : {D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_WARP}) {
                if (SUCCEEDED(D3D11CreateDevice(nullptr, driver, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                        nullptr, 0, D3D11_SDK_VERSION, &gpu, nullptr, &context))) {
                    gpu.As(&dxgi);
                    break;
                }
            }
        }
        if (!dxgi || FAILED(DCompositionCreateDevice(dxgi.Get(), IID_PPV_ARGS(&device)))) {
            context.Reset();
            CHECK(DCompositionCreateDevice(nullptr, IID_PPV_ARGS(&device)));
        }
        CHECK(device->CreateTargetForHwnd(window, TRUE, &target));
        CHECK(device->CreateVisual(&visual));
        CHECK(device->CreateVisual(&root));
        CHECK(device->CreateVisual(&ink));
        CHECK(root->AddVisual(visual.Get(), FALSE, nullptr));
        CHECK(root->AddVisual(ink.Get(), TRUE, visual.Get()));
        CHECK(target->SetRoot(root.Get()));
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
API HRESULT lb_overlay(Handle* h, const void* pixels, UINT w, UINT height, UINT stride, int x, int y) {
    return (*h)->overlay(pixels,w,height,stride,x,y);
}
API void lb_bounds(Handle* h, int width, int height, double zoom, int mode) {
    auto v = *h;
    RECT rect{0,0,width,height};
    v->controller->put_Bounds(rect);
    v->controller->put_ZoomFactor(std::clamp(zoom, 0.25, 5.0));
    v->controller->put_IsVisible(mode != 0);
    // 2 keeps the screenshot fallback. 3 leaves the live browser under the ink.
    if (mode != 3) {
        v->ink->SetContent(nullptr);
        v->surface.Reset();
    }
    // Both the playback fallback and a one-shot capture render offscreen.
    if (mode == 2 || mode == 4) {
        D2D_RECT_F empty{0,0,0,0};
        v->visual->SetClip(empty);
    } else v->visual->SetClip(static_cast<IDCompositionClip*>(nullptr));
    v->device->Commit();
}
API void lb_mouse(Handle* h, int event, int keys, int data, int x, int y) {
    (*h)->composition->SendMouseInput(static_cast<COREWEBVIEW2_MOUSE_EVENT_KIND>(event),
        static_cast<COREWEBVIEW2_MOUSE_EVENT_VIRTUAL_KEYS>(keys), data, POINT{x,y});
}
// GTK dispatches touch after the Win32 message has returned. Build pointer
// metadata from that contact in WebView client pixels, without GetPointerInfo
// (which would now describe a different frame or have expired).
API HRESULT lb_touch(Handle* h, UINT32 id, int phase, int x, int y, DWORD time) {
    auto v = *h;
    ComPtr<ICoreWebView2Environment3> env;
    CHECK(v->environment.As(&env));
    ComPtr<ICoreWebView2PointerInfo> p;
    CHECK(env->CreateCoreWebView2PointerInfo(&p));
    UINT32 flags = id == 1 ? POINTER_FLAG_PRIMARY : 0;
    auto change = POINTER_CHANGE_NONE;
    COREWEBVIEW2_POINTER_EVENT_KIND kind;
    if (phase == 0) {
        kind = COREWEBVIEW2_POINTER_EVENT_KIND_DOWN;
        flags |= POINTER_FLAG_NEW | POINTER_FLAG_DOWN;
        change = POINTER_CHANGE_FIRSTBUTTON_DOWN;
    } else if (phase == 1) {
        kind = COREWEBVIEW2_POINTER_EVENT_KIND_UPDATE;
        flags |= POINTER_FLAG_UPDATE;
    } else {
        kind = COREWEBVIEW2_POINTER_EVENT_KIND_UP;
        flags |= POINTER_FLAG_UP;
        if (phase == 3) flags |= POINTER_FLAG_CANCELED;
        change = POINTER_CHANGE_FIRSTBUTTON_UP;
    }
    if (phase < 2) flags |= POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT | POINTER_FLAG_FIRSTBUTTON;
    CHECK(p->put_PointerKind(PT_TOUCH));
    CHECK(p->put_PointerId(id));
    CHECK(p->put_FrameId(++v->pointerFrame));
    CHECK(p->put_PointerFlags(flags));
    CHECK(p->put_ButtonChangeKind(change));
    CHECK(p->put_PixelLocation(POINT{x, y}));
    CHECK(p->put_PixelLocationRaw(POINT{x, y}));
    CHECK(p->put_Time(time ? time : GetTickCount()));
    CHECK(p->put_HistoryCount(1));
    RECT contact{x-4, y-4, x+4, y+4};
    CHECK(p->put_TouchMask(TOUCH_MASK_CONTACTAREA));
    CHECK(p->put_TouchContact(contact));
    CHECK(p->put_TouchContactRaw(contact));
    return v->composition->SendPointerInput(kind, p.Get());
}
// Only the host requests a field check. Never accept a page message as a
// response, and never pass arbitrary renderer-provided strings into Python.
API int lb_keyboard(Handle* h, const wchar_t* script, const wchar_t* request) {
    auto weak = (*h)->weak_from_this();
    auto done = Callback<ICoreWebView2ExecuteScriptCompletedHandler>(
        [weak, id = std::wstring(request)](HRESULT status, LPCWSTR result) -> HRESULT {
            if (auto v = weak.lock(); v && !id.empty()) {
                const bool yes = SUCCEEDED(status) && result && !wcscmp(result, L"true");
                v->send(yes ? L"keyboard-yes" : L"keyboard-no", id.c_str());
            }
            return S_OK;
        });
    return SUCCEEDED((*h)->web->ExecuteScript(script, done.Get()));
}
// Allow only text and key input in this specific WebView. No system keystrokes.
API int lb_web_key(Handle* h, int text, const wchar_t* params) {
    auto done = Callback<ICoreWebView2CallDevToolsProtocolMethodCompletedHandler>(
        [](HRESULT, LPCWSTR) -> HRESULT { return S_OK; });
    return SUCCEEDED((*h)->web->CallDevToolsProtocolMethod(
        text ? L"Input.insertText" : L"Input.dispatchKeyEvent", params, done.Get()));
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
    else if (!wcscmp(action, L"keyboardFocus")) {
        // Touching a non-focusable GTK button still blurs the native child.
        // Results pages may then remove focus from their search input.
        auto done = Callback<ICoreWebView2CallDevToolsProtocolMethodCompletedHandler>(
            [](HRESULT, LPCWSTR) -> HRESULT { return S_OK; });
        v->web->CallDevToolsProtocolMethod(L"Emulation.setFocusEmulationEnabled",
            uri ? LR"({"enabled":true})" : LR"({"enabled":false})", done.Get());
    }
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
