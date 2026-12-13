"""Integration checks for editable page code and its projected representation."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import cairo
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from boardclipboard import SelectionSnapshot
from codeitem import CodeItem

SOURCE = "for row in rows:\n\tif row:\n\t\tprint(row)\n"


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class CodeBlockTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = patch.dict(os.environ, XDG_CONFIG_HOME=directory.name)
        config.start()
        self.addCleanup(config.stop)
        self.window = LessonWindow(None)
        self.addCleanup(self.window.destroy)
        self.window.add_blank_page()
        self.window.select_tool("pointer")
        self.board = self.window.board

    def block(self, **settings):
        fit_width = self.board._geometry()[2]
        return CodeItem(text=SOURCE, pos=(.2, .2), fit_width=fit_width,
                        width=230, size=16, **settings)

    def drag(self, x, y, dx, dy):
        self.board._begin(None, x, y)
        self.board._move(None, dx, dy)
        self.board._end(None, dx, dy)

    def test_geometry_copy_and_cross_page_paste(self):
        original = self.block(theme="dark", guides=True)
        self.board.insert_items([original])
        geo = self.board._geometry()
        x, y, width, height = original.rect(geo)
        self.drag(x + width, y + height / 2, 48, 0)
        wide, = self.board.selected_objects
        self.assertGreater(wide.width, original.width)
        self.assertEqual(wide.size, original.size)
        x, y, width, height = wide.rect(geo)
        self.drag(x + width, y + height, 38, 15)
        enlarged, = self.board.selected_objects
        self.assertGreater(enlarged.size, wide.size)
        x, y, width, height = enlarged.rect(geo)
        self.drag(x + width / 2, y + height / 2, 24, 12)
        moved, = self.board.selected_objects
        self.assertNotEqual(moved.pos, enlarged.pos)
        self.assertEqual(moved.text, SOURCE)

        snapshot = SelectionSnapshot(self.board)
        snapshot.duplicate(self.board)
        duplicate, = self.board.selected_objects
        self.assertIsNot(duplicate.key, moved.key)
        self.window.add_blank_page()
        snapshot.paste(self.board)
        pasted, = self.board.selected_objects
        self.assertIsNot(pasted.key, moved.key)
        self.assertEqual((pasted.text, pasted.theme, pasted.guides), (SOURCE, "dark", True))
        self.window.undo()
        self.assertFalse(self.board.visible_items())
        self.window.redo()
        self.assertEqual(self.board.visible_items(), (pasted,))

    def test_vertical_handles_anchor_and_preserve_manual_height(self):
        board = self.board
        geo = board._geometry()
        item = replace(self.block(), text="print(42)")
        board.insert_items((item,))
        x, y, width, height = item.rect(geo)
        center = x + width / 2
        self.assertEqual(board._selection.handle(item.rect(geo), center, y), "n")
        self.assertEqual(board._selection.handle(item.rect(geo), center, y + height), "s")
        self.drag(center, y + height, 38, 52)
        taller, = board.selected_objects
        self.assertEqual(taller.pos, item.pos)
        self.assertAlmostEqual(taller.rect(geo)[3], height + 52)
        self.assertEqual((taller.width, taller.size, taller.text), (item.width, item.size, item.text))

        self.drag(center, y, -36, -24)
        raised, = board.selected_objects
        _, new_top, _, new_height = raised.rect(geo)
        self.assertAlmostEqual(new_top, y - 24)
        self.assertAlmostEqual(new_top + new_height, y + height + 52)
        self.window.undo()
        self.assertEqual(board.visible_items(), (taller,))
        self.window.redo()
        self.assertEqual(board.visible_items(), (raised,))

        editor = self.window.code_editor
        if editor.open(raised):
            self.assertAlmostEqual(editor.rect[3], new_height, delta=1)
            editor.buffer.set_text("print(42)\n" * 150)
            edited = editor.finish()
            self.assertAlmostEqual(edited.rect(geo)[3], new_height)
            self.assertIsNotNone(board._code_thumb(edited, geo))
            board._scroll_code(edited, 60)
            left, top, width, height = edited.rect(geo)
            self.drag(left + width / 2, top + height, 0, -28)
            smaller, = board.selected_objects
            self.assertAlmostEqual(smaller.rect(geo)[3], new_height - 28)
            self.assertEqual(smaller.text, edited.text)
            self.assertEqual(board.code_positions[smaller.key], 60)

    def test_vertical_handles_stop_at_one_row_and_page_boundary(self):
        board = self.board
        geo = board._geometry()
        item = self.block()
        board.insert_items((item,))
        x, y, w, h = item.rect(geo)
        self.drag(x + w / 2, y, 0, 10000)
        one, = board.selected_objects
        _, top, _, height = one.rect(geo)
        from codeitem import block_metrics
        pad, _, _, row = block_metrics(item)
        self.assertAlmostEqual(height, (2 * pad + row) * geo[2] / item.fit_width)
        self.assertAlmostEqual(top + height, y + h)
        self.drag(x + w / 2, top + height, 0, 10000)
        full, = board.selected_objects
        self.assertAlmostEqual(top + full.rect(geo)[3], geo[1] + geo[3])
        board.insert_items((self.block(),))
        board._selection.select(board.visible_items())
        self.assertFalse(board._selection.vertical_handles())

    def test_move_overflowing_block_keeps_frame_and_reading_position(self):
        b = self.board
        geo = b._geometry()
        source = "\n".join(f"score = {i}" for i in range(250))
        item = replace(self.block(), text=source, pos=(.2, .48))
        b.insert_items((item,))
        b._scroll_code(item, 60)
        offset = b.code_positions[item.key]
        x, y, width, height = item.rect(geo)
        current = item
        for dy in (30, -90):
            self.drag(x + width / 2, y + 20, 0, dy)
            current, = b.selected_objects
            y += dy
            self.assertAlmostEqual(current.rect(geo)[1], y)
            self.assertAlmostEqual(current.rect(geo)[3], height)
            self.assertEqual(b.code_positions[current.key], offset)
        self.assertEqual(current.text, source)
        b._scroll_code(current, 1e7)
        thumb = b._code_thumb(current, geo)
        self.assertAlmostEqual(thumb.offset, thumb.maximum)
        self.window.undo()
        previous, = b.visible_items()
        self.assertAlmostEqual(previous.rect(geo)[1], y + 90)
        self.window.redo()
        self.assertIs(b.visible_items()[0], current)

    def test_syntax_roles_match_in_editor_and_on_board(self):
        from gi.repository import Pango
        from codeitem import _syntax, source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")

        samples = {
            "python3": ('def greet(user):\n    if (user): print(user.upper(), "é", 42) # skip()',
                        "def if", "greet print upper", "user"),
            "js": ('function foo(user) { if (user) print("é", 42); }\n'
                   'const twice = x => x * 2; obj.run?.(); console.log(user); // skip()',
                   "function if const", "foo print twice run log", "user"),
            "c": ('int square(int n) { if (n) printf("é"); return square(42); } // skip()',
                  "int if return", "square printf", "n)"),
            "c-sharp": ('void Show(int n) { if (n > 42) Console.WriteLine("é"); Read<int>(); } // skip()',
                        "void if int", "Show WriteLine Read", "n)"),
            "css": ('p { color: rgb(42,0,0); content: "é"; width: calc(1em + 2px); } /* skip() */',
                    "color content width", "rgb calc", None),
            "html": ('<p title="é">prose()</p><script>function f() { run(42); }</script><!-- skip() -->',
                     "<p function", "title f( run", "prose"),
        }
        self.window.new_code(200, 140, None)
        editor = self.window.code_editor
        buf = editor.buffer
        for theme, palette in (
            ("light", ("A626A4", "0066B8", "237638", "B34B00", "626D76")),
            ("dark", ("FF79C6", "66D9EF", "98E6A4", "FFAD66", "A0ADB5")),
        ):
            for lang, (text, keywords, calls, variable) in samples.items():
                editor.style(language=lang, theme=theme)
                buf.set_text(text)
                buf.ensure_highlight(*buf.get_bounds())
                attrs = _syntax(text, lang, theme)
                for words, color in zip((keywords, calls, "é", "42", "skip"), palette):
                    for word in words.split():
                        with self.subTest(lang=lang, theme=theme, word=word):
                            index = text.index(word)
                            expected = tuple(bytes.fromhex(color))
                            tags = buf.get_iter_at_offset(index).get_tags()
                            rgba = next(t.props.foreground_rgba for t in reversed(tags)
                                        if t.props.foreground_set)
                            self.assertEqual(tuple(round(v * 255) for v in
                                                   (rgba.red, rgba.green, rgba.blue)), expected)
                            it = attrs.get_iterator()
                            while it.range()[1] <= len(text[:index].encode()):
                                self.assertTrue(it.next())
                            attr = it.get(Pango.AttrType.FOREGROUND)
                            rgb = attr.as_color().color
                            self.assertEqual((rgb.red, rgb.green, rgb.blue),
                                             tuple(v * 257 for v in expected))
                if variable:
                    tags = buf.get_iter_at_offset(text.index(variable)).get_tags()
                    self.assertFalse(any(t.props.foreground_set for t in tags), lang)
        editor.finish()

    def test_call_style_follows_edits_and_language_changes(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        self.window.new_code(200, 140, None)
        editor = self.window.code_editor
        editor.style(language="js", theme="dark")
        buf = editor.buffer

        def has_function_color():
            buf.ensure_highlight(*buf.get_bounds())
            return any(t.props.name == "lessonboard-function" for t in buf.get_start_iter().get_tags())

        buf.set_text("custom")
        self.assertFalse(has_function_color())
        buf.insert_at_cursor("()")
        self.assertTrue(has_function_color())
        buf.delete(buf.get_iter_at_offset(6), buf.get_end_iter())
        self.assertFalse(has_function_color())
        buf.undo()
        self.assertTrue(has_function_color())
        editor.style(language="plain")
        self.assertFalse(has_function_color())
        editor.style(language="c")
        self.assertTrue(has_function_color())
        editor.finish()

    def test_bracket_colors_in_editor_and_board(self):
        from gi.repository import Pango
        from codeitem import _syntax, source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        samples = {
            "python3": ('print([{}], "()") # {}', "([{}])"),
            "js": ('function foo() { print(["hello"]); } // {}', "(){([])}"),
            "c": ('void foo() { int x[2]; puts("()"); } // {}', "(){[]()}"),
            "c-sharp": ('void Foo() { int[] x; Print("()"); } // {}', "(){[]()}"),
            "css": ('a[x] { color: rgb(1,2,3); content: "()"; } /* {} */', "[]{()}"),
            "html": ('<script>function f() { log([1]); }</script><p>()</p><!-- {} -->', "(){([])}"),
        }
        self.window.new_code(200, 140, None)
        editor = self.window.code_editor
        buf = editor.buffer
        for theme in ("light", "dark"):
            for language, (text, expected) in samples.items():
                with self.subTest(language=language, theme=theme):
                    editor.style(language=language, theme=theme)
                    buf.set_text(text)
                    buf.ensure_highlight(*buf.get_bounds())
                    attrs = _syntax(text, language, theme).get_iterator()
                    colors = {}
                    colored = ""
                    for i, char in enumerate(text):
                        at = buf.get_iter_at_offset(i)
                        tags = [t for t in at.get_tags()
                                if (t.props.name or "").startswith("lessonboard-bracket-")]
                        if not tags:
                            continue
                        colored += char
                        self.assertEqual(len(tags), 1)
                        rgb = tags[0].props.foreground_rgba
                        color = tuple(round(v * 65535) for v in (rgb.red, rgb.green, rgb.blue))
                        pair = "(){}[]".index(char) // 2
                        self.assertEqual(colors.setdefault(pair, color), color)
                        while attrs.range()[1] <= i:
                            self.assertTrue(attrs.next())
                        attr = attrs.get(Pango.AttrType.FOREGROUND)
                        board = attr.as_color().color
                        self.assertEqual((board.red, board.green, board.blue), color)
                    self.assertEqual(colored, expected)
                    self.assertEqual(len(set(colors.values())), 3)
        editor.style(language="plain")
        self.assertFalse(buf.get_iter_at_offset(text.index("(")).get_tags())
        self.assertEqual(_syntax(text, "plain", "dark").to_string(), "")
        editor.finish()

    def test_highlighting_counts_line_content_and_recovers_on_split(self):
        from codeitem import MAX_SYNTAX_LINE, source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        self.window.new_code(220, 140, None)
        buf = editor.buffer
        with patch.object(self.window, "message") as message:
            for separator in ("\n", "\r", "\r\n", "\u2029"):
                buf.set_text(("print(1)" + separator) * 550)
                self.assertIsNotNone(buf.get_language())
                buf.set_text("x" * (MAX_SYNTAX_LINE - 1) + separator)
                buf.insert(buf.get_start_iter(), "x")
                self.assertIsNotNone(buf.get_language())
            message.assert_not_called()
            buf.insert(buf.get_start_iter(), "x")
            self.assertIsNone(buf.get_language())
            message.assert_called_once()
            buf.insert(buf.get_iter_at_offset(20), "\n")
            self.assertTrue(editor.restore_syntax)
            from gi.repository import GLib
            GLib.source_remove(editor.restore_syntax)
            editor._maybe_restore_language()
            self.assertIsNotNone(buf.get_language())
            self.assertTrue(buf.get_highlight_matching_brackets())
        editor.finish()

    def test_oversize_source_remains_editable_in_full(self):
        from codeitem import MAX_SYNTAX_LINE, source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        text = "if condition:\n" * 5000 + "x" * (MAX_SYNTAX_LINE + 32)
        item = self.block()
        item = replace(item, text=text)
        self.board.insert_items((item,))
        x, y, w, h = self.board._geometry()
        left, top, width, height = item.rect((x, y, w, h))
        self.assertLessEqual(top + height, y + h + 1)
        editor = self.window.code_editor
        editor.open(item)
        self.assertIsNone(editor.buffer.get_language())
        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), True), text)
        editor.finish()
        self.assertIs(self.board.visible_items()[0], item)

    def test_completion_inserts_only_suffix_on_short_line_in_large_block(self):
        from codeitem import source_api
        source = source_api()
        if source is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        before = "score = 10\n" * 500 + "    pri"
        after = "(score)\n# end"
        item = replace(self.block(), text=before + after)
        self.board.insert_items((item,))
        editor.open(item)
        buf = editor.buffer
        buf.place_cursor(buf.get_iter_at_offset(len(before)))
        edits = []
        buf.connect("delete-range", lambda *_: edits.append("delete"))
        buf.connect("insert-text", lambda b, it, text, n: edits.append(text))
        proposal = source.CompletionItem(label="print", text="print")
        provider = editor.completion.provider
        with patch.object(self.window, "message") as message:
            provider.activate_proposal(proposal, buf.get_iter_at_mark(buf.get_insert()))
            self.assertEqual(edits, ["nt"])
            self.assertEqual(buf.get_text(*buf.get_bounds(), True), before + "nt" + after)
            self.assertIsNotNone(buf.get_language())
            message.assert_not_called()
        buf.undo()
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), item.text)
        editor.finish()

    def test_completion_context_and_language_examples(self):
        from codeitem import source_api
        source = source_api()
        if source is None:
            self.skipTest("requires GtkSourceView 4")
        self.window.new_code(200, 140, None)
        editor = self.window.code_editor
        buf = editor.buffer

        class Request:
            activation = source.CompletionActivation.INTERACTIVE

            def get_activation(self):
                return self.activation

            def get_iter(self):
                return True, buf.get_end_iter()

            def add_proposals(self, provider, proposals, finished):
                self.names = [p.get_text() for p in proposals]

        for lang, prefix, expected, ignored in (
            ("python3", "items.app", "append", "# app"),
            ("js", "document.get", "getElementById", '"get'),
            ("html", "<tex", "textarea", "<div>tex"),
            ("css", "a { font-s", "font-size", "/* font-s"),
            ("c", "str", "strlen", "// str"),
            ("c-sharp", "Console.Rea", "ReadLine", '"Rea'),
        ):
            with self.subTest(lang=lang):
                editor.style(language=lang)
                provider = editor.completion.provider
                request = Request()
                buf.set_text(prefix)
                self.assertTrue(provider.do_match(request))
                provider.do_populate(request)
                self.assertIn(expected, request.names)
                buf.set_text(ignored)
                self.assertFalse(provider.do_match(request))
                request.activation = source.CompletionActivation.USER_REQUESTED
                self.assertTrue(provider.do_match(request))
        editor.finish()

    def test_completion_reuses_existing_word_ending(self):
        from codeitem import source_api
        source = source_api()
        if source is None:
            self.skipTest("requires GtkSourceView 4")
        self.window.new_code(200, 140, None)
        editor = self.window.code_editor
        editor.style(language="python3")
        buf = editor.buffer
        proposal = source.CompletionItem(label="print", text="print")
        for text in ("print(x)", "prit(x)", "prin(x)", "pri(x)"):
            with self.subTest(text=text):
                buf.set_text(text)
                buf.place_cursor(buf.get_iter_at_offset(3))
                editor.completion.provider.activate_proposal(proposal, buf.get_iter_at_offset(3))
                self.assertEqual(buf.get_text(*buf.get_bounds(), True), "print(x)")
                self.assertEqual(buf.get_iter_at_mark(buf.get_insert()).get_offset(), 5)
                if text != "print(x)":
                    buf.undo()
                    self.assertEqual(buf.get_text(*buf.get_bounds(), True), text)
        editor.finish()

    def test_tab_cycles_native_completions_and_enter_accepts(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        w = self.window
        w.new_code(200, 140, None)
        editor = w.code_editor
        editor.style(language="python3")
        buf = editor.buffer
        prefix = "studentA studentB studentC\nstu"

        def press(key):
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval = key
            event.state = Gdk.ModifierType.SHIFT_MASK if key == Gdk.KEY_ISO_Left_Tab else 0
            return w.key_press(w, event)

        for steps, expected in ((1, "studentA"), (2, "studentB"), (4, "studentA"), (-1, "studentC")):
            with self.subTest(steps=steps):
                buf.set_text(prefix)
                editor.view.emit("show-completion")
                self.assertTrue(editor.completion.visible)
                for _ in range(abs(steps)):
                    self.assertTrue(press(Gdk.KEY_Tab if steps > 0 else Gdk.KEY_ISO_Left_Tab))
                    self.assertEqual(buf.get_text(*buf.get_bounds(), True), prefix)
                self.assertTrue(press(Gdk.KEY_Return))
                self.assertEqual(buf.get_text(*buf.get_bounds(), True), prefix[:-3] + expected)
                self.assertFalse(editor.completion.visible)
                self.assertFalse(press(Gdk.KEY_Tab))
        editor.finish()

    def test_completion_uses_active_block_and_language(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        item = replace(self.block(), text="studentScore = 12\nstu")
        self.board.insert_items((item,))
        editor.open(item)
        class Request:
            def get_iter(self):
                return True, editor.buffer.get_end_iter()

            def add_proposals(self, provider, proposals, finished):
                self.names = [p.get_text() for p in proposals]
        request = Request()
        provider = editor.completion.provider
        provider.do_populate(request)
        self.assertEqual(request.names[0], "studentScore")
        ok, start = provider.do_get_start_iter(request, None)
        self.assertTrue(ok)
        self.assertEqual(start.get_line_offset(), 0)
        editor.style(language="js")
        editor.buffer.set_text("fun")
        editor.completion.provider.do_populate(request)
        self.assertIn("function", request.names)
        editor.style(language="plain")
        self.assertFalse(editor.completion.popup.get_providers())
        editor.finish()
        self.assertIsNone(editor.completion.provider)

    def test_smart_typing_at_the_caret(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        item = replace(self.block(), text="", indent_width=2)
        self.board.insert_items((item,))
        editor.open(item)
        buf = editor.buffer

        def press(key):
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval = key
            event.state = 0
            return editor._key_press(editor.view, event)

        def expect(before, after=""):
            caret = buf.get_iter_at_mark(buf.get_insert())
            self.assertEqual(buf.get_text(buf.get_start_iter(), caret, True), before)
            self.assertEqual(buf.get_text(caret, buf.get_end_iter(), True), after)

        buf.set_text("if ready:  # classroom example")
        self.assertTrue(press(Gdk.KEY_Return))
        expect("if ready:  # classroom example\n  ")
        self.assertTrue(press(Gdk.KEY_parenleft))
        expect("if ready:  # classroom example\n  (", ")")
        self.assertTrue(press(Gdk.KEY_BackSpace))
        expect("if ready:  # classroom example\n  ")
        buf.undo()
        self.assertTrue(buf.get_text(*buf.get_bounds(), True).endswith("()"))
        buf.redo()
        expect("if ready:  # classroom example\n  ")

        for language in ("js", "c", "c-sharp", "css"):
            with self.subTest(language=language):
                editor.style(language=language)
                buf.set_text("")
                self.assertTrue(press(Gdk.KEY_braceleft))
                self.assertTrue(press(Gdk.KEY_Return))
                expect("{\n  ", "\n}")
        editor.style(language="python3")
        buf.set_text("# comment")
        self.assertFalse(press(Gdk.KEY_parenleft))
        buf.set_text("value = 'if:'")
        self.assertFalse(press(Gdk.KEY_Return))
        buf.select_range(buf.get_start_iter(), buf.get_end_iter())
        self.assertFalse(press(Gdk.KEY_bracketleft))
        editor.style(language="plain")
        buf.set_text("if ready:")
        for key in (Gdk.KEY_Return, Gdk.KEY_quotedbl, Gdk.KEY_bracketleft):
            self.assertFalse(press(key))
        editor.finish()

    def test_html_typing_handles_attributes_nesting_and_void_tags(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        item = replace(self.block(language="html"), text="")
        self.board.insert_items((item,))
        editor.open(item)
        buf = editor.buffer

        def type_text(text):
            for char in text:
                event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                event.state = 0
                event.keyval = Gdk.unicode_to_keyval(ord(char))
                if not editor._key_press(editor.view, event):
                    buf.insert_at_cursor(char)

        type_text('<section data-title="a>b"><section></section></section>')
        self.assertEqual(buf.get_text(*buf.get_bounds(), True),
                         '<section data-title="a>b"><section></section></section>')
        self.assertTrue(buf.get_iter_at_mark(buf.get_insert()).is_end())
        for html in ("<BR>", "<img src='x'>", "<widget />", "<!-- <example> -->"):
            with self.subTest(html=html):
                buf.set_text("")
                type_text(html)
                self.assertEqual(buf.get_text(*buf.get_bounds(), True), html)
        editor.finish()

    def test_live_fit_tracks_text_paste_undo_and_page_edge(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        self.window.new_code(250, 130, None)
        buf = editor.buffer
        anchor = editor.rect[:2]

        def current_size():
            editor.reposition()
            self.assertEqual(editor.rect[:2], anchor)
            return editor.rect[2:]

        buf.insert_at_cursor("score = 1")
        short = current_size()
        pasted = "\n\tprint('score after the first round', score)\n# next"
        buf.begin_user_action()
        buf.insert_at_cursor(pasted)
        buf.end_user_action()
        wide = current_size()
        self.assertGreater(wide[0], short[0])
        self.assertGreater(wide[1], short[1])
        buf.undo()
        self.assertEqual(current_size(), short)
        buf.redo()
        self.assertEqual(current_size(), wide)
        buf.set_text("x" * 10000)
        saved = editor.finish()  # Commit before the pending GTK layout callback.
        self.assertEqual(saved.text, "x" * 10000)
        self.assertAlmostEqual(saved.width, (1 - saved.pos[0]) * saved.fit_width)

        editor.open(saved)
        editor.buffer.set_text("score = 1")
        self.assertEqual(current_size(), short)
        shrunk = editor.finish()
        self.window.undo()
        self.assertEqual(self.board.visible_items(), (saved,))
        self.window.redo()
        self.assertEqual(self.board.visible_items(), (shrunk,))

    def test_manual_width_and_wrapping_survive_edits(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        editor = self.window.code_editor
        self.window.new_code(260, 140, 220)
        initial = editor.width
        editor.buffer.set_text("x" * 80)
        self.assertGreater(editor.width, initial)
        editor.style(wrap=True)
        self.assertEqual(editor.width, initial)
        editor.style(wrap=False)
        self.assertGreater(editor.width, initial)
        editor.buffer.set_text("x")
        self.assertEqual(editor.finish().width, initial)

    def test_corner_drag_reuses_code_raster_and_layout(self):
        item = replace(self.block(), text=SOURCE * 16, wrap=True)
        self.board.insert_items((item,))
        geo = self.board._geometry()
        frame = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *self.board._size()))
        x, y, width, height = item.rect(geo)
        self.board._begin(None, x + width, y + height)
        with patch.object(CodeItem, "_paint_body", autospec=True,
                          side_effect=CodeItem._paint_body) as paint:
            for delta in (15, 20, 30, 45):
                self.board._move(None, -delta, -delta)
                self.board._draw(self.board, frame)
                self.assertLess(self.board.selection_rect()[2], width)
            self.assertLessEqual(paint.call_count, 1)
        self.board._end(None, -45, -45)
        scaled, = self.board.selected_objects
        self.assertLess(scaled.size, item.size)
        self.window.undo()
        self.assertEqual(self.board.visible_items(), (item,))

    def test_reading_scroll_uses_wheel_trackpad_and_pan_without_editing(self):
        item = replace(self.block(), text="\n".join(f"score = {n}" for n in range(250)))
        board = self.board
        board.insert_items((item,))
        board.clear_selection()
        self.window.select_tool("pen")
        geometry = board._geometry()
        x, y, width, height = item.rect(geometry)
        event = Gdk.Event.new(Gdk.EventType.SCROLL)
        event.x, event.y = x + width / 2, y + 20
        event.state = 0
        event.direction = Gdk.ScrollDirection.DOWN
        ops = list(board._strokes)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *board._size())

        def rendered():
            board._draw(board, cairo.Context(surface))
            surface.flush()
            return bytes(surface.get_data())

        initial_pixels = rendered()
        with patch.object(board, "_on_size_scroll") as resize:
            board._scroll(board, event)
            first = board.code_positions[item.key]
            self.assertGreater(first, 0)
            event.direction = Gdk.ScrollDirection.SMOOTH
            event.delta_x, event.delta_y = 0., .25
            board._scroll(board, event)
            self.assertGreater(board.code_positions[item.key], first)
            resize.assert_not_called()
            event.direction = Gdk.ScrollDirection.DOWN
            event.state = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
            board._scroll(board, event)
            resize.assert_called_once()
        self.window.select_tool("pan")
        first = board.code_positions[item.key]
        before_pan = board._pan
        self.drag(event.x, event.y, 0, -40)
        self.assertGreater(board.code_positions[item.key], first)
        self.assertEqual(board._pan, before_pan)
        self.assertFalse(self.window.code_editor.active)
        self.assertFalse(board.selected_objects)
        self.assertEqual(list(board._strokes), ops)

        board._scroll_code(item, 1e6)
        bottom = board.code_positions[item.key]
        board._scroll_code(item, 400)
        self.assertEqual(board.code_positions[item.key], bottom)
        inset, viewport = board._code_window(item, geometry)
        from codeitem import block_metrics
        factor = geometry[2] / item.fit_width
        point = (x + 60, y + (inset + viewport + block_metrics(item)[0] - 1) * factor)
        self.assertEqual(board.code_edit_location(item, point)[0], 249)
        self.assertNotEqual(rendered(), initial_pixels)
        if self.window.code_editor.open(item, point=point):
            buf = self.window.code_editor.buffer
            self.assertEqual(buf.get_iter_at_mark(buf.get_insert()).get_line(), 249)
            self.window.code_editor.finish()
        page = self.window.pages[self.window.index]
        self.window.duplicate_preview_page(page)
        self.assertEqual(board.code_positions[item.key], bottom)
        board._scroll_code(item, -1e6)
        self.assertNotIn(item.key, board.code_positions)
        self.window.select_preview_page(page)
        self.assertEqual(board.code_positions[item.key], bottom)
        board._scroll_code(item, -1e6)
        self.assertNotIn(item.key, board.code_positions)

    def test_teaching_scroll_thumb_tracks_and_drags_without_editing(self):
        board = self.board
        geo = board._geometry()
        short = self.block()
        self.assertIsNone(board._code_thumb(short, geo))
        item = replace(short, text="score = 100\n" * 500)
        board.insert_items((item,))
        board.clear_selection()
        self.window.select_tool("pen")
        history = list(board._strokes)
        top = board._code_thumb(item, geo)
        board._scroll_code(item, top.maximum / 2)
        middle = board._code_thumb(item, geo)
        self.assertAlmostEqual(middle.y, top.y + top.travel / 2)
        # Grab from the wider invisible target and continue outside the block.
        x, y = middle.x - 6, middle.y + middle.length / 2
        self.drag(x, y, -80, top.travel)
        bottom = board._code_thumb(item, geo)
        self.assertAlmostEqual(bottom.y, top.y + top.travel)
        self.assertAlmostEqual(board.code_positions[item.key], top.maximum)
        self.assertFalse(self.window.code_editor.active)
        self.assertFalse(board.selected_objects)
        self.assertEqual(list(board._strokes), history)

        self.drag(bottom.x, bottom.y + bottom.length / 2, 0, -bottom.travel)
        self.assertNotIn(item.key, board.code_positions)
        self.assertIsNone(board.code_thumb_drag)
        # A drag on the unpainted track still belongs to the current tool.
        self.drag(top.x, top.y + top.length + 10, -20, 10)
        self.assertGreater(len(board._strokes), len(history))

    def test_thumb_seek_lays_out_only_the_destination(self):
        from codeitem import code_reader
        item = replace(self.block(), text="print('hello')\n" * 10000)
        board = self.board
        geo = board._geometry()
        board.insert_items((item,))
        thumb = board._code_thumb(item, geo)
        reader = code_reader(item, "light")
        self.assertFalse(reader.layouts)
        board._scroll_code(item, thumb.maximum)
        _, height = board._code_window(item, geo)
        rows = list(reader.visible(board.code_positions[item.key], height))
        self.assertEqual(rows[-1][1][-1][0], 10001)
        self.assertLess(len(reader.layouts), 4)

    def test_wrap_scroll_reaches_the_tail_of_a_single_long_line(self):
        from codeitem import code_reader
        text = "é = 123; " * 1100 + "END"
        item = replace(self.block(), text=text, wrap=True, width=170)
        reader = code_reader(item, "light")
        height = 200.
        bottom = reader.clamp(1e8, height)
        self.assertGreater(bottom, height)
        line, column = reader.location(1000., bottom + height - 1)
        self.assertEqual((line, column), (0, len(text)))
        # A continuation row never starts a new source line in the gutter.
        self.assertTrue(all(row[0] is None for _, rows in reader.visible(bottom, height)
                            for row in rows))
        self.assertLessEqual(len(reader.layouts), 8)

    def test_guides_render_independently_and_preserve_source(self):
        item = self.block(theme="light", guides=True, line_numbers=True)
        geometry = (0, 0, item.fit_width, 470)

        def pixels(block):
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(item.fit_width), 470)
            block.paint(cairo.Context(surface), geometry)
            surface.flush()
            return bytes(surface.get_data())

        on = pixels(item)
        self.assertEqual(on, pixels(item))
        self.assertNotEqual(on, pixels(replace(item, guides=False)))
        self.assertNotEqual(on, pixels(replace(item, theme="dark")))
        self.board.insert_items([item])
        self.window.style_code(guides=False)
        changed, = self.board.selected_objects
        self.assertFalse(changed.guides)
        self.assertEqual(changed.text, item.text)
        self.window.undo()
        self.assertTrue(self.board.visible_items()[0].guides)

    def test_place_edit_and_single_board_undo(self):
        try:
            gi.require_version("GtkSource", "4")
        except ValueError:
            self.skipTest("GtkSourceView 4 introspection data unavailable")
        w, board = self.window, self.board
        w.select_tool("code")
        self.drag(220, 200, 260, 30)
        editor = w.code_editor
        self.assertTrue(editor.active)
        editor.buffer.insert_at_cursor(SOURCE)
        editor.finish()
        created, = board.visible_items()
        self.assertEqual(created.text, SOURCE)
        self.assertAlmostEqual(created.rect(board._geometry())[2], 260, delta=2)
        w.undo()
        self.assertFalse(board.visible_items())
        w.redo()
        self.assertEqual(board.visible_items(), (created,))

        x, y, width, height = created.rect(board._geometry())
        for _ in range(2):
            self.drag(x + width / 2, y + height / 2, 0, 0)
        self.assertTrue(editor.active)
        buffer = editor.buffer
        buffer.place_cursor(buffer.get_end_iter())
        buffer.begin_user_action()
        buffer.insert_at_cursor("# note")
        buffer.end_user_action()
        buffer.undo()
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), SOURCE)
        buffer.redo()
        editor.finish()
        edited, = board.visible_items()
        self.assertEqual(edited.text, SOURCE + "# note")
        w.undo()
        self.assertEqual(board.visible_items(), (created,))

    def test_empty_placement_has_live_controls_and_survives_deselection(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("requires GtkSourceView 4")
        w = self.window
        w.select_tool("code")
        self.drag(220, 200, 0, 0)
        self.assertTrue(w.selection_strip.get_visible())
        self.assertTrue(w.code_controls.get_visible())
        editor = w.code_editor
        buffer = editor.buffer
        w.code_controls.language.set_active_id("c-sharp")
        w.code_controls.theme.set_active_id("dark")
        w.code_controls.toggles["guides"].set_active(False)
        self.assertIs(buffer, editor.buffer)
        self.assertEqual(buffer.get_language().get_id(), "c-sharp")
        self.assertFalse(editor.view.show_guides)
        self.assertTrue(editor.view.dark)
        editor.finish()
        self.board.clear_selection()
        created, = self.board.visible_items()
        self.assertEqual((created.text, created.language, created.theme), ("", "c-sharp", "dark"))
        w.undo()
        self.assertFalse(self.board.visible_items())
        w.redo()
        self.assertEqual(self.board.visible_items(), (created,))

    def test_grip_moves_active_code_without_losing_edits(self):
        from types import SimpleNamespace
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("GtkSourceView 4 introspection data unavailable")
        block = self.block()
        self.board.insert_items([block])
        editor, mover = self.window.code_editor, self.window.mover
        editor.open(block)
        editor.buffer.insert_at_cursor("# end")
        buf = editor.buffer
        start = SimpleNamespace(button=1, x_root=100, y_root=150)
        end = SimpleNamespace(button=1, x_root=155, y_root=180)
        mover.begin(mover.grip, start)
        mover.move(mover.grip, end)
        mover.end(mover.grip, end)
        self.assertIs(buf, editor.buffer)
        self.assertNotEqual(editor.draft.pos, block.pos)
        self.assertEqual(editor.draft.text, SOURCE + "# end")
        self.window.undo()
        saved, = self.board.visible_items()
        self.assertEqual(saved.text, SOURCE + "# end")
        self.assertEqual(saved.pos, block.pos)

    def test_plain_text_guides_and_last_settings(self):
        from codecontrols import code_defaults
        from preferences import Preferences
        self.board.insert_items([self.block(guides=True)])
        controls = self.window.code_controls
        controls.language.set_active_id("plain")
        plain, = self.board.selected_objects
        self.assertFalse(plain.guides)
        controls.toggles["guides"].set_active(True)
        controls.theme.set_active_id("dark")
        controls.size.set_value(24)
        updated, = self.board.selected_objects
        self.assertEqual(updated.text, SOURCE)
        self.assertEqual(updated.language, "plain")
        self.assertTrue(updated.guides)
        self.window.save_preferences()
        defaults = code_defaults(Preferences())
        self.assertEqual((defaults["language"], defaults["theme"], defaults["size"], defaults["guides"]),
                         ("plain", "dark", 24, True))

    def test_navigation_commits_to_the_edited_page(self):
        from codeitem import source_api
        if source_api() is None:
            self.skipTest("GtkSourceView 4 introspection data unavailable")
        w, board = self.window, self.board
        original = self.block()
        board.insert_items([original])
        w.code_editor.open(original)
        w.code_editor.buffer.insert_at_cursor("# end")
        w.add_blank_page()
        self.assertFalse(w.code_editor.active)
        self.assertFalse(board.visible_items())
        from canvas import visible_page_items
        saved, = visible_page_items(w.pages[0].strokes)
        self.assertEqual(saved.text, SOURCE + "# end")
