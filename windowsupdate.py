"""Stream updates with Windows' certificate chain engine and system proxy settings."""
from contextlib import contextmanager, ExitStack
import ctypes as c
from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, WORD
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit

AUTOMATIC_PROXY = 4
SECURE = 0x00800000
DISABLE_FEATURE = 63
NO_COOKIES, NO_REDIRECTS = 1, 2
QUERY_STATUS_NUMBER = 19 | 0x20000000
QUERY_LOCATION = 33


def _failure(code):
    if code in (12037, 12038, 12045, 12057, 12169, 12170, 12175, 12179, 12188):
        return ValueError(
            f"Windows couldn’t verify the secure connection to GitHub (error {code}). "
            "Check the device clock. On a managed network, ask IT to check the certificate chain.")
    if code == 12002:
        return TimeoutError()
    return URLError(f"WinHTTP error {code}")


def _checked(result, func, args):
    if not result:
        raise _failure(c.get_last_error())
    return result


def _api():
    # Load only for a user-initiated check. WinHTTP uses Schannel with the
    # normal Windows certificate and hostname checks, including managed roots.
    dll = c.WinDLL("winhttp.dll", use_last_error=True, winmode=0x800)  # System32
    ptr = c.c_void_p
    for name, result, *args in (
        ("Open", HANDLE, LPCWSTR, DWORD, LPCWSTR, LPCWSTR, DWORD),
        ("SetTimeouts", BOOL, HANDLE, c.c_int, c.c_int, c.c_int, c.c_int),
        ("Connect", HANDLE, HANDLE, LPCWSTR, WORD, DWORD),
        ("OpenRequest", HANDLE, HANDLE, LPCWSTR, LPCWSTR, LPCWSTR, LPCWSTR, ptr, DWORD),
        ("SetOption", BOOL, HANDLE, DWORD, ptr, DWORD),
        ("SendRequest", BOOL, HANDLE, LPCWSTR, DWORD, ptr, DWORD, DWORD, c.c_size_t),
        ("ReceiveResponse", BOOL, HANDLE, ptr),
        ("QueryHeaders", BOOL, HANDLE, DWORD, LPCWSTR, ptr, ptr, ptr),
        ("ReadData", BOOL, HANDLE, ptr, DWORD, ptr),
        ("CloseHandle", BOOL, HANDLE),
    ):
        fn = getattr(dll, "WinHttp" + name)
        fn.restype, fn.argtypes = result, args
        if name != "CloseHandle":
            fn.errcheck = _checked
    return dll


class _Body:
    def __init__(self, api, request):
        self.api, self.request = api, request

    def read(self, limit):
        # WinHTTP can return a short chunk before EOF, including mid-JSON.
        data = c.create_string_buffer(limit)
        used, count = 0, DWORD()
        while used < limit:
            self.api.WinHttpReadData(self.request, c.byref(data, used), limit - used, c.byref(count))
            if not count.value:
                break
            used += count.value
        return data[:used]


def _header(api, request, query, value):
    size = DWORD(c.sizeof(value))
    api.WinHttpQueryHeaders(request, query, None, c.byref(value), c.byref(size), None)
    return value.value


@contextmanager
def open_url(url, user_agent, allowed_hosts):
    api = _api()
    with ExitStack() as session_handles:
        session = api.WinHttpOpen(user_agent, AUTOMATIC_PROXY, None, None, 0)
        session_handles.callback(api.WinHttpCloseHandle, session)
        api.WinHttpSetTimeouts(session, 25000, 25000, 25000, 25000)
        for _ in range(6):
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.netloc not in allowed_hosts:
                raise ValueError("Unexpected GitHub download location.")
            with ExitStack() as handles:
                connection = api.WinHttpConnect(session, parts.netloc, 443, 0)
                handles.callback(api.WinHttpCloseHandle, connection)
                path = parts.path or "/"
                if parts.query:
                    path += "?" + parts.query
                request = api.WinHttpOpenRequest(connection, "GET", path, None, None, None, SECURE)
                handles.callback(api.WinHttpCloseHandle, request)
                # Validate each Location before WinHTTP can contact another host.
                flags = DWORD(NO_REDIRECTS | NO_COOKIES)
                api.WinHttpSetOption(request, DISABLE_FEATURE, c.byref(flags), c.sizeof(flags))
                api.WinHttpSendRequest(request, None, 0, None, 0, 0, 0)
                api.WinHttpReceiveResponse(request, None)
                status = _header(api, request, QUERY_STATUS_NUMBER, DWORD())
                if status in (301, 302, 303, 307, 308):
                    location = _header(api, request, QUERY_LOCATION, c.create_unicode_buffer(16384))
                    url = urljoin(url, location)
                    continue
                if status != 200:
                    raise HTTPError(url, status, "GitHub update request failed", {}, None)
                yield _Body(api, request)
                return
        raise ValueError("Too many redirects while connecting to GitHub.")
