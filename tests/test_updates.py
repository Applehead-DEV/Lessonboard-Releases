import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import updates


def candidate(data, name=updates.LINUX, tag="v0.10.0"):
    asset = dict(name=name, digest="sha256:" + hashlib.sha256(data).hexdigest(), size=len(data),
                 browser_download_url=f"{updates.RELEASES}/download/{tag}/{name}")
    return dict(tag_name=tag, draft=False, prerelease=False, assets=[asset])


class UpdateTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_alpha_only_updates_to_public_releases(self):
        for name in (updates.LINUX, updates.WINDOWS):
            with patch.object(updates, "VERSION", "0.2.0-alpha"):
                self.assertIsNone(updates.parse_release(candidate(b"x", name, "v0.1.9"), name))
                release = updates.parse_release(candidate(b"x", name, "v0.2.0"), name)
                self.assertEqual(release.version, "0.2.0")
                self.assertTrue(release.url.startswith("https://github.com/Applehead-DEV/Lessonboard-Releases/"))
                with self.assertRaises(ValueError):
                    updates.parse_release(candidate(b"x", name, "v0.3.0-alpha"), name)
            with patch.object(updates, "VERSION", "0.2.0"):
                self.assertIsNone(updates.parse_release(candidate(b"x", name, "v0.2.0"), name))

    def test_published_releases_only(self):
        self.assertIsNone(updates.parse_release(candidate(b"x", tag="v0.1.0"), updates.LINUX))
        self.assertIsNone(updates.parse_release(candidate(b"x", tag="v0.0.9"), updates.LINUX))
        self.assertEqual(updates.parse_release(candidate(b"x", tag="v0.10.0"), updates.LINUX).version, "0.10.0")
        for field in ("draft", "prerelease"):
            info = candidate(b"x")
            info[field] = True
            with self.assertRaises(ValueError):
                updates.parse_release(info, updates.LINUX)
        for field in ("browser_download_url", "digest", "name"):
            info = candidate(b"x")
            info["assets"][0][field] = "other"
            with self.assertRaises(ValueError):
                updates.parse_release(info, updates.LINUX)

    def test_appimage_update_failure_and_restore(self):
        app = self.root / "My lesson.AppImage"
        head = b"\x7fELF\x02\x01\x01\x00AI\x02"
        old, new = head + b"one", head + b"two"
        app.write_bytes(old)
        release = updates.parse_release(candidate(new), updates.LINUX)
        with patch("updates.installation", return_value=app):
            for broken in (new[:-1], new+b"x", old):
                with patch("updates._open", return_value=BytesIO(broken)), self.assertRaises(ValueError):
                    updates.install(release, lambda _: None)
                self.assertEqual(app.read_bytes(), old)
                self.assertFalse(updates.can_restore(app))
            with patch("updates._open", return_value=BytesIO(new)):
                updates.install(release, lambda _: None)
            self.assertEqual(app.read_bytes(), new)
            self.assertEqual(updates.previous(app).read_bytes(), old)
            self.assertTrue(app.stat().st_mode & 0o100)
            updates.restore()
            self.assertEqual(app.read_bytes(), old)
            self.assertEqual(updates.previous(app).read_bytes(), new)

    def test_zip_paths(self):
        archive = self.root / "test.zip"
        for name in ("../lesson.lb", "C:/bad", "..\\foo", "/bad", "bin/../bad"):
            with ZipFile(archive, "w") as z:
                z.writestr("Lessonboard/runtime/" + name, b"bad")
            with self.assertRaises(ValueError):
                updates.unpack(archive, self.root / "stage")
            self.assertFalse((self.root / "lesson.lb").exists())

    def test_windows_slots_and_preserving_extra_files(self):
        archive = self.root / "test.zip"
        names = ["app/start.py", "app/lessonboard.py", "app/updates.py", "bin/pythonw.exe"]
        with ZipFile(archive, "w") as z:
            for name in names:
                z.writestr("Lessonboard/runtime/" + name, b"file")
            z.writestr("Lessonboard/runtime/runtime-files.txt", "\n".join(names))
        current = self.root / "runtime"
        updates.unpack(archive, current)
        other = updates.windows_slot(current)
        def update(slot):
            data = archive.read_bytes()
            release = updates.parse_release(candidate(data, updates.WINDOWS), updates.WINDOWS)
            with patch("updates.installation", return_value=slot), patch("updates._open", return_value=BytesIO(data)):
                updates.install(release, lambda _: None)
        update(current)
        self.assertEqual(updates.windows_slot(other), current)
        with self.assertRaises(RuntimeError):
            updates.windows_slot(current)
        extra = current / "Algebra.pdf"
        extra.write_bytes(b"lesson")
        with self.assertRaises(ValueError):
            update(other)
        self.assertEqual(extra.read_bytes(), b"lesson")
        extra.unlink()
        update(other)
        self.assertEqual(updates.windows_slot(current), other)


class WindowsTrustTests(TestCase):
    def setUp(self):
        from unittest.mock import Mock
        self.api = Mock()
        self.codes = [200]
        self.target = "https://release-assets.githubusercontent.com/file?token=a%2Fb"
        self.chunks = [b'{"a":', b'1}', b'']
        self.api.WinHttpQueryHeaders.side_effect = self.header
        self.api.WinHttpReadData.side_effect = self.read
        native = patch('windowsupdate._api', return_value=self.api)
        native.start()
        self.addCleanup(native.stop)
        windows = patch.object(updates.sys, "platform", "win32")
        windows.start()
        self.addCleanup(windows.stop)

    def header(self, request, query, name, buf, size, index):
        buf._obj.value = self.target if query == 33 else self.codes.pop(0)

    def read(self, request, data, size, count):
        import ctypes
        chunk = self.chunks.pop(0)
        assert len(chunk) <= size
        ctypes.memmove(data, chunk, len(chunk))
        count._obj.value = len(chunk)

    def test_secure_download_and_short_reads(self):
        self.codes = [302, 200]
        with updates._open(updates.RELEASES + '/download/v0.3.0/' + updates.WINDOWS) as response:
            self.assertEqual(response.read(100), b'{"a":1}')
        self.assertEqual(self.api.WinHttpCloseHandle.call_count, 5)
        self.assertEqual(self.api.WinHttpOpen.call_args.args[1], 4)
        self.assertEqual(self.api.WinHttpOpenRequest.call_args.args[2], '/file?token=a%2Fb')
        for call in self.api.WinHttpOpenRequest.call_args_list:
            self.assertEqual(call.args[-1], 0x800000)
        for call in self.api.WinHttpSetOption.call_args_list:
            self.assertEqual((call.args[1], call.args[2]._obj.value), (63, 3))

    def test_untrusted_redirect_never_connected(self):
        for url in ("http://github.com/file", "https://github.com.example.org/file",
                    "https://github.com@other.test/file", "https://github.com:9999/file",
                    "https://api.github.com/file"):
            self.api.reset_mock()
            self.codes = [302]
            self.target = url
            with self.assertRaisesRegex(ValueError, 'Unexpected GitHub'):
                with updates._open(updates.RELEASES):
                    self.fail('unexpected response')
            self.assertEqual(self.api.WinHttpConnect.call_count, 1)
            self.assertEqual(self.api.WinHttpCloseHandle.call_count, 3)

    def test_certificate_failure_is_specific_and_fails_closed(self):
        from windowsupdate import _failure
        self.api.WinHttpSendRequest.side_effect = _failure(12175)
        with self.assertRaisesRegex(ValueError, 'certificate chain'):
            updates.check()
        self.api.WinHttpConnect.assert_called_once()
        self.api.WinHttpReadData.assert_not_called()
        self.assertEqual(self.api.WinHttpCloseHandle.call_count, 3)

    def test_http_error_and_redirect_loop(self):
        from urllib.error import HTTPError
        self.codes = [403]
        with self.assertRaises(HTTPError) as exc:
            updates.check()
        self.assertEqual(exc.exception.code, 403)
        self.codes = [302] * 6
        self.target = updates.API
        with self.assertRaisesRegex(ValueError, 'Too many redirects'):
            updates.check()
