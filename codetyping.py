"""Small, local typing actions for an active GtkSource snippet."""
import re

from gi.repository import Gdk

from codeitem import MAX_SYNTAX_LINE


PAIRS = {"(": ")", "[": "]", "{": "}", "'": "'", '"': '"'}
HTML_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
# Quoted attribute values may contain angle brackets and span multiple lines.
OPEN_TAG = re.compile(r"""<([a-zA-Z][\w:.-]*)(?:\s(?:[^<>"']|"[^"]*"|'[^']*')*)?\Z""")
PYTHON_HEADER = re.compile(r"(?:async\s+)?(?:if|elif|else|for|while|try|except|finally|with|def|class|match|case)\b")
INDENT_TRIGGER = re.compile(r"([({\[:])\s*(?:(?:\#|//).*)?\Z")


class SnippetTyping:
    def __init__(self, buffer):
        self.buffer = buffer
        self.generated = buffer.create_tag(None)

    def _literal(self, it):
        buf = self.buffer
        return any(buf.iter_has_context_class(it, name) for name in ("string", "comment"))

    def _insert(self, text, caret, generated=False):
        """Insert one undoable edit, optionally marking the generated suffix for overtyping."""
        buf = self.buffer
        buf.begin_user_action()
        try:
            buf.insert_at_cursor(text)
            end = buf.get_iter_at_mark(buf.get_insert())
            at = end.copy()
            at.backward_chars(len(text) - caret)
            if generated:
                buf.apply_tag(self.generated, at, end)
            buf.place_cursor(at)
        finally:
            buf.end_user_action()
        return True

    def _open_tag(self, at, skip=0):
        end = at.copy()
        end.backward_chars(skip)
        start = end.copy()
        start.backward_chars(MAX_SYNTAX_LINE)
        match = OPEN_TAG.search(start.get_text(end))
        if not match or match.group(1).lower() in HTML_VOID or match.group().rstrip().endswith("/"):
            return None
        start.forward_chars(match.start())
        if self._literal(start):
            return None
        return match.group(1)

    def _enter(self, at, left, right, language, width):
        stripped = left.lstrip(" \t")
        indent = left[:len(left) - len(stripped)]
        match = INDENT_TRIGGER.search(left)
        closing = None
        if language == "html" and left.rstrip().endswith(">"):
            tag = self._open_tag(at, len(left) - len(left.rstrip()) + 1)
            if tag:
                closing = f"</{tag}>"
        elif match:
            symbol = match.group(1)
            pos = at.copy()
            pos.set_line_offset(match.start(1))
            if self._literal(pos):
                return False
            if symbol == ":":
                if language != "python3" or not (PYTHON_HEADER.match(stripped) or stripped.startswith(")")):
                    return False
                closing = ""
            elif language != "html":
                closing = PAIRS[symbol]
        if closing is None:
            return False  # GtkSourceView carries the existing indentation.
        line = "\n" + indent + " " * width
        split = closing and right.lower().startswith(closing.lower())
        return self._insert(line + ("\n" + indent if split else ""), len(line))

    def _backspace(self, at, prev, left, right, language):
        buf = self.buffer
        if not right or not left:
            return False
        following = right[0]
        if PAIRS.get(left[-1]) == following or left[-1] == following == "`":
            at.forward_char()
        elif language == "html" and left.endswith(">"):
            tag = self._open_tag(at, skip=1)
            if not tag or not right.startswith(f"</{tag}>"):
                return False
            at.forward_chars(len(tag) + 3)
        else:
            return False
        buf.begin_user_action()
        buf.delete(prev, at)
        buf.end_user_action()
        return True

    def _pair(self, at, prev, left, right, char, language, marked):
        closing = "`" if char == "`" and language == "js" else PAIRS.get(char)
        if not closing or (right and not marked and right[0] not in " \t)]},;:>"):
            return False
        # Syntax ranges exclude the end iterator, even in an unfinished comment.
        in_comment = self.buffer.iter_has_context_class(prev, "comment") and not left.endswith(("*/", "-->"))
        in_string = self.buffer.iter_has_context_class(prev, "string") and not left.endswith(('"', "'", "`"))
        if self._literal(at) or in_comment or in_string:
            return False
        if char in "'\"`":
            if left.endswith("\\") or (language == "html" and not left.rstrip().endswith("=")):
                return False
            if language == "python3" and left.endswith(char * 2) and not left.endswith(char * 3):
                return self._insert(char * 4, 1, generated=True)
            if left and (left[-1].isalnum() or left[-1] == "_"):
                if language != "python3" or not re.search(r"\b(?:[rubf]|br|rb|fr|rf)\Z", left, re.I):
                    return False
        return self._insert(char + closing, 1, generated=True)

    def handle(self, event, language, width):
        shortcuts = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
        if language == "plain" or event.state & shortcuts:
            return False
        key = event.keyval
        char = chr(Gdk.keyval_to_unicode(key))
        newline = key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
        backspace = key == Gdk.KEY_BackSpace
        buf = self.buffer
        if buf.get_has_selection() or not buf.get_language():
            return False
        at = buf.get_iter_at_mark(buf.get_insert())
        following = at.get_char()
        marked = at.has_tag(self.generated)
        if marked and char == following and char != "<":
            at.forward_char()
            buf.place_cursor(at)
            return True
        # Typing '<' before a generated end tag can start a nested element.
        # A subsequent slash means the user is typing the existing end tag.
        prev = at.copy()
        has_previous = prev.backward_char()
        if marked and char == "/" and following == "<" and has_previous and prev.get_char() == "<":
            buf.begin_user_action()
            buf.delete(prev, at)
            at.forward_chars(2)
            buf.place_cursor(at)
            buf.end_user_action()
            return True
        if not (newline or backspace or char in "()[]{}'\"`>"):
            return False
        start, end = at.copy(), at.copy()
        start.set_line_offset(0)
        if not end.ends_line():
            end.forward_to_line_end()
        left, right = start.get_text(at), at.get_text(end)
        if backspace:
            return marked and self._backspace(at, prev, left, right, language)
        buf.ensure_highlight(start, at)
        if newline:
            return self._enter(at, left, right, language, width)
        if char == ">" and language == "html":
            tag = self._open_tag(at)
            if tag and (marked or not right.lstrip().lower().startswith(f"</{tag.lower()}>")):
                return self._insert(f"></{tag}>", 1, generated=True)
            return False
        return self._pair(at, prev, left, right, char, language, marked)
