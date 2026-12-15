"""The general browser is a web block with no Desmos navigation privileges."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import gi
gi.require_version("Gtk", "3.0")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from calculator import BrowserTab
from webkitengine import WebKitView, WebKitEngine
from pageitems import CalculatorItem, ImageItem, WebItem
from webbar import HOME, WebBar, destination, is_web_url


class BrowserTests(unittest.TestCase):
    def test_address_or_search(self):
        self.assertEqual(HOME, "https://start.duckduckgo.com/")
        self.assertEqual(destination("  "), HOME)
        self.assertEqual(destination("example.com/a"), "https://example.com/a")
        self.assertEqual(destination("http://example.org/"), "http://example.org/")
        self.assertEqual(destination("x + y"), "https://start.duckduckgo.com/?q=x+%2B+y")

    def test_external_browser_only_opens_current_web_address(self):
        bar = Mock()
        tab = bar.editor.active
        tab.browser, tab.failed = True, True
        with patch("webbar.sys.platform", "linux"), patch("webbar.Gio.AppInfo.launch_default_for_uri_async") as launch:
            tab.uri = "file:///tmp/private"
            WebBar.open_external(bar)
            tab.uri, tab.browser = "https://www.desmos.com/calculator", False
            WebBar.open_external(bar)
            launch.assert_not_called()
            tab.uri, tab.browser = "https://example.org/video", True
            WebBar.open_external(bar)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0], tab.uri)

    @patch("webbar.sys.platform", "win32")
    @patch("webbar.os.startfile", create=True)
    def test_windows_external_browser_uses_current_url_and_rejects_non_web_links(self, launch):
        bar = Mock()
        tab = bar.editor.active
        tab.browser = True
        for tab.uri in ("file:///C:/Windows", "javascript:alert(1)", "https://name:pass@example.org"):
            WebBar.open_external(bar)
        tab.browser, tab.uri = False, "https://www.desmos.com/calculator"
        WebBar.open_external(bar)
        launch.assert_not_called()
        tab.browser, tab.uri = True, "https://example.org/watch?v=12&t=30#chapter"
        WebBar.open_external(bar)
        launch.assert_called_once_with(tab.uri)
        bar.editor.window.message.assert_not_called()
        launch.side_effect = OSError("No registered browser")
        WebBar.open_external(bar)
        bar.editor.window.message.assert_called_once()

    def test_committed_browser_does_not_time_out_waiting_for_media(self):
        tab = Mock(disposed=False, browser=True, ready=False, failed=False)
        BrowserTab.load_committed(tab, HOME)
        tab._cancel_timeout.assert_called_once()
        self.assertTrue(tab.ready)
        tab.browser = tab.ready = False
        BrowserTab.load_committed(tab, HOME)
        self.assertFalse(tab.ready)

    def test_failure_preserves_retry_destination_when_webkit_reverts(self):
        tab = Mock(browser=True, disposed=False, failed=False, uri=HOME)
        BrowserTab.load_failed(tab, "https://www.youtube.com/", "Connection refused")
        tab._failed.assert_called_once_with(reason="Connection refused")
        tab.failed = True
        BrowserTab.uri_changed(tab, HOME)
        self.assertEqual(tab.uri, "https://www.youtube.com/")

    def test_web_only(self):
        for url in ("file:///etc/hosts", "javascript:void(0)", "data:text/html,hello",
                    "https://name:pass@example.org", "https://[", "https://"):
            with self.subTest(url=url):
                self.assertFalse(is_web_url(url))
                self.assertIsNone(destination(url))

    def test_browser_copy_is_still_and_not_a_calculator(self):
        item = WebItem.centered((0, 0, 1200, 800), (1200, 800))
        self.assertNotIsInstance(item, CalculatorItem)
        self.assertIs(type(item.still()), ImageItem)

    def test_browser_waits_for_filters_once_and_keeps_latest_address(self):
        tab = Mock(browser=True, waiting=False, disposed=False)
        tab.editor.engine.filters.ready = False
        tab.editor.window.prefs.block_ads = True
        BrowserTab.load(tab, HOME)
        BrowserTab.load(tab, "https://example.org/")
        tab.editor.engine.filters.prepare.assert_called_once()
        tab.web.load.assert_not_called()
        self.assertEqual(tab.uri, "https://example.org/")
        tab.disposed = True
        BrowserTab._filters_ready(tab)
        tab.load.assert_not_called()

    def test_filter_toggle_skips_calculator_and_avoids_double_attachment(self):
        tab = Mock(browser=False, disposed=False, filtering=False)
        tab.editor.engine.filters.rules = ["rule"]
        tab.editor.engine.filters.available = True
        tab.web = WebKitView(tab.editor.engine, tab.view, tab)
        tab.editor.window.prefs.block_ads = True
        BrowserTab.apply_filters(tab)
        tab.view.get_user_content_manager.assert_not_called()
        tab.browser = True
        BrowserTab.apply_filters(tab)
        BrowserTab.apply_filters(tab)
        manager = tab.view.get_user_content_manager.return_value
        manager.add_filter.assert_called_once_with("rule")
        manager.add_script.assert_called_once_with(tab.editor.engine.filters.player_script)
        tab.editor.window.prefs.block_ads = False
        BrowserTab.apply_filters(tab)
        manager.remove_all_filters.assert_called_once()
        manager.remove_script.assert_called_once_with(tab.editor.engine.filters.player_script)

    def test_terminated_browser_replaces_view_before_retry(self):
        tab = Mock(browser=True, disposed=False, waiting=False, uri=HOME)
        tab.editor.active = tab
        BrowserTab.terminated(tab)
        self.assertTrue(tab.crashed)
        tab.editor._cancel.assert_called_once()
        tab.editor.engine.filters.ready = True
        BrowserTab.load(tab)
        tab._replace_view.assert_called_once()
        tab.apply_filters.assert_called_once()
        tab.web.load.assert_called_once_with(HOME)

    def test_first_player_filter_is_scoped_to_youtube_watch_pages(self):
        from browserfilters import initial_player_script
        api = Mock()
        initial_player_script(api)
        _, frames, when, urls, _ = api.UserScript.new.call_args.args
        self.assertEqual(frames, api.UserContentInjectedFrames.TOP_FRAME)
        self.assertEqual(when, api.UserScriptInjectionTime.START)
        self.assertEqual(set(urls), {"https://www.youtube.com/watch*", "https://m.youtube.com/watch*",
                                     "https://youtube.com/watch*"})

    def test_webkit_ignores_events_from_replaced_view(self):
        tab = Mock(browser=False, disposed=False)
        tab.web = old = WebKitView(tab.editor.engine, Mock(), tab)
        old._loaded(old.widget, tab.editor.engine.api.LoadEvent.FINISHED)
        tab.load_finished.assert_called_once()
        tab.web = WebKitView(tab.editor.engine, Mock(), tab)
        old._loaded(old.widget, tab.editor.engine.api.LoadEvent.FINISHED)
        old._terminated()
        tab.load_finished.assert_called_once()
        tab.terminated.assert_not_called()
        tab.web._terminated()
        tab.terminated.assert_called_once()

    def test_destroy_releases_webkit_view_before_worker_collection(self):
        for browser in (True, False):
            with self.subTest(browser=browser):
                widget = Mock()
                tab = Mock(browser=browser, disposed=False)
                tab.web = web = WebKitView(Mock(), widget, tab)
                pending = Mock()
                web._keyboard_pending.add(pending)
                on_destroy = next(call.args[1] for call in widget.connect.call_args_list
                                  if call.args[0] == "destroy")
                self.assertIs(web._current(), tab)
                on_destroy(widget)
                self.assertIsNone(web.widget)
                self.assertIsNone(web._current())
                pending.cancel.assert_called_once()
                if browser:
                    manager = widget.get_user_content_manager()
                    manager.disconnect.assert_called_once_with(manager.connect.return_value)
                    manager.unregister_script_message_handler_in_world.assert_called_once_with(
                        "playback", "lessonboard-playback")

    def test_window_destroy_releases_both_webkit_contexts(self):
        window = Mock()
        engine = WebKitEngine(window, Mock())
        engine.browser, engine.calculators, engine.filters = Mock(), Mock(), Mock()
        on_destroy = next(call.args[1] for call in window.connect.call_args_list
                          if call.args[0] == "destroy")
        on_destroy(window)
        self.assertIsNone(engine.browser)
        self.assertIsNone(engine.calculators)
        self.assertIsNone(engine.filters)

    def test_separate_contexts_and_related_calculators(self):
        api, local, general = Mock(), Mock(), Mock()
        api.WebContext.new_ephemeral.side_effect = [local, general]
        engine = WebKitEngine(Mock(), api)
        api.WebContext.new_ephemeral.assert_not_called()
        first = engine.new_view(Mock(browser=False))
        api.WebView.new_with_context.assert_called_once_with(local)
        engine.new_view(Mock(browser=False), first)
        api.WebView.new_with_related_view.assert_called_once_with(first.widget)
        self.assertIsNone(engine.filters)
        with patch("browsermedia.configure_media", return_value=None):
            engine.new_view(Mock(browser=True), first)
        api.WebView.new_with_context.assert_called_with(general)
        self.assertEqual(api.WebView.new_with_related_view.call_count, 1)

    def test_navigation_respects_calculator_and_browser_boundaries(self):
        tab = Mock(browser=False, uri="https://www.desmos.com/calculator")
        self.assertTrue(BrowserTab.allows_navigation(tab, tab.uri + "#x"))
        self.assertFalse(BrowserTab.allows_navigation(tab, HOME))
        BrowserTab.open_link(tab, HOME)
        tab.browser = True
        self.assertFalse(BrowserTab.allows_navigation(tab, "file:///tmp/test"))
        BrowserTab.open_link(tab, "file:///tmp/test")
        tab.load.assert_not_called()
        BrowserTab.open_link(tab, HOME)
        tab.load.assert_called_once_with(HOME)

    def test_packaged_filters_use_complete_set_without_creating_a_second_copy(self):
        import browserfilters
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp, patch.object(browserfilters, "DATA", Path(temp)):
            cache = Path(temp) / "cache"
            compiled = Path(temp) / "compiled"
            compiled.mkdir()
            for name in browserfilters.LISTS:
                part = compiled / ("ContentRuleList-" + name)
                part.touch()
            self.assertEqual(browserfilters.prepare_cache(cache), compiled)
            self.assertFalse(cache.exists())
            part.unlink()
            self.assertIsNone(browserfilters.prepare_cache(cache))
            self.assertTrue(cache.is_dir())
