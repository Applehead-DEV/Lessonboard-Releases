"""Local GtkSourceView word completion for the one active code editor."""
from os.path import commonprefix
import re

import gi
gi.require_version("GtkSource", "4")
from gi.repository import Gdk, GObject, Gtk, GtkSource

from codeitem import in_code

# Compact starting vocabularies; names typed in the active snippet are included from the text near the caret.
WORDS = {
    "python3": (
        "and as assert async await break case class continue def del elif else except False finally for "
        "from global if import in is lambda match None nonlocal not or pass raise return True try while "
        "with yield abs all any bool dict enumerate float input int isinstance len list max min open "
        "print range reversed round set sorted str sum tuple type zip append extend insert items join "
        "keys lower pop remove replace sort split strip upper values"
    ),
    "js": (
        "async await break case catch class const continue default delete do else export extends false "
        "finally for from function if import in instanceof let new null of return switch this throw true "
        "try typeof undefined var while Array Boolean Date JSON Math Number Object String alert console "
        "document length log prompt parseFloat parseInt stringify filter find forEach includes join map "
        "pop push reduce slice sort split toLowerCase toUpperCase addEventListener createElement "
        "getElementById querySelector querySelectorAll textContent"
    ),
    "html": (
        "article aside body button class code div footer form head header href html img input label link "
        "main meta nav pre script section span src strong style table title alt audio canvas charset "
        "DOCTYPE fieldset height lang option placeholder rel select text textarea type value video width"
    ),
    "css": (
        "absolute align align-items auto background background-color background-image block border "
        "border-radius bottom box-sizing calc color column display flex flex-direction font font-family "
        "font-size font-weight gap grid grid-template-columns height inherit inline justify justify-content "
        "left line-height margin max-width min-height none overflow padding position relative rgb right "
        "solid text text-align text-decoration top transparent var width"
    ),
    "c": (
        "auto break case char const continue default do double else enum extern float for goto if include "
        "int long register return short signed sizeof static struct switch typedef union unsigned void "
        "volatile while main printf scanf getchar putchar puts fgets strlen strcmp strcpy malloc free "
        "NULL stdio stdlib string"
    ),
    "c-sharp": (
        "abstract as async await bool break case catch char class const continue decimal default do double "
        "else enum false finally float for foreach if in int interface is namespace new null object override "
        "private protected public readonly return static string switch this throw true try using var virtual "
        "void while Console System Main Math List Add Count Length Parse TryParse ReadLine Write WriteLine "
        "ToString ToLower ToUpper"
    ),
}


class WordProvider(GObject.Object, GtkSource.CompletionProvider):
    def __init__(self, language):
        super().__init__()
        self.keywords = set(WORDS[language].split())
        self.tokens = re.compile(r"[^\W\d][\w-]*" if language == "css" else r"[^\W\d]\w*")

    def do_get_name(self):
        return "Code suggestions"

    def do_get_interactive_delay(self):
        return 250

    def prefix(self, context):
        ok, end = context.get_iter()
        if not ok:
            return None, ""
        return self._prefix_at(end)

    def _prefix_at(self, end):
        start = end.copy()
        start.backward_chars(min(128, end.get_line_offset()))
        last = re.search(self.tokens.pattern + r"\Z", start.get_text(end))
        word = last.group() if last else ""
        start = end.copy()
        start.backward_chars(len(word))
        return start, word

    def do_match(self, context):
        start, word = self.prefix(context)
        if context.get_activation() & GtkSource.CompletionActivation.USER_REQUESTED:
            return bool(word)
        if len(word) < 3:
            return False
        buf = start.get_buffer()
        if not buf.get_language():
            return False
        end = start.copy()
        end.forward_chars(len(word))
        buf.ensure_highlight(start, end)
        return in_code(buf, start)

    def do_get_start_iter(self, context, proposal):
        start, word = self.prefix(context)
        return bool(word), start

    def do_activate_proposal(self, proposal, it):
        # Consume stale proposals too, so GTK never replaces an unrelated range.
        buf = it.get_buffer()
        caret = buf.get_iter_at_mark(buf.get_insert())
        _, prefix = self._prefix_at(caret)
        word = proposal.get_text()
        if buf.get_has_selection() or not prefix or not word.startswith(prefix):
            return True
        suffix = word[len(prefix):]
        # Reuse letters on either side of a gap (pri|n, pri|t, pri|nt).
        # Only insert missing characters, never delete surrounding text.
        end = caret.copy()
        end.forward_chars(len(suffix))
        following = caret.get_text(end)
        shared = len(commonprefix((suffix, following)))
        caret.forward_chars(shared)
        suffix, following = suffix[shared:], following[shared:]
        overlap = len(following)
        while overlap and not suffix.endswith(following[:overlap]):
            overlap -= 1
        missing = suffix[:len(suffix) - overlap]
        if missing:
            buf.begin_user_action()
            try:
                buf.insert(caret, missing)
            finally:
                buf.end_user_action()
        caret.forward_chars(overlap)
        buf.place_cursor(caret)
        return True

    def do_populate(self, context):
        start, word = self.prefix(context)
        proposals = []
        if word:
            # Bound work even for a minified line or a whole file pasted into a block.
            left, right = start.copy(), start.copy()
            left.backward_chars(4096)
            right.forward_chars(4096)
            local = set(self.tokens.findall(left.get_text(right)))
            matches = (name for name in local | self.keywords
                       if name != word and len(name) <= 128 and name.startswith(word))
            for name in sorted(matches, key=lambda name: (name not in local, name))[:24]:
                proposals.append(GtkSource.CompletionItem(label=name, text=name))
        context.add_proposals(self, proposals, True)


def _proposal_selection(widget):
    # GtkSourceView 4 exposes movement actions but no selected proposal.
    # Read the popup's actual selection so mouse and arrow navigation agree.
    if isinstance(widget, Gtk.TreeView):
        return widget.get_selection()
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            selection = _proposal_selection(child)
            if selection is not None:
                return selection
    return None


class CodeCompletion:
    def __init__(self, view):
        self.popup = view.get_completion()
        self.popup.set_property("select-on-show", False)
        self.visible = False
        self.popup.connect("show", self._shown)
        self.popup.connect("hide", self._hidden)
        self.provider = None

    def _shown(self, *_):
        self.visible = True

    def _hidden(self, *_):
        self.visible = False

    def handle_key(self, event):
        # Handle Tab before GtkSourceView's default "accept proposal" binding.
        if not self.visible:
            return False
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if modifiers & ~Gdk.ModifierType.SHIFT_MASK:
            return False
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            selection = _proposal_selection(self.popup.get_info_window().get_attached_to())
            if selection is not None and not selection.count_selected_rows():
                self.popup.hide()
                return False  # Let Return indent normally until a row is chosen.
            self.popup.emit("activate-proposal")
            return True
        if event.keyval not in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_KP_Tab):
            return False
        backwards = event.keyval == Gdk.KEY_ISO_Left_Tab or modifiers & Gdk.ModifierType.SHIFT_MASK
        direction = -1 if backwards else 1
        selection = _proposal_selection(self.popup.get_info_window().get_attached_to())
        previous = selection.get_selected()[1] if selection is not None else None
        self.popup.emit("move-cursor", Gtk.ScrollStep.STEPS, direction)
        # Native movement stops at the ends. Wrap only when it didn't move.
        if previous is not None and selection.iter_is_selected(previous):
            self.popup.emit("move-cursor", Gtk.ScrollStep.ENDS, -direction)
        return True

    def configure(self, language):
        self.clear()
        if language in WORDS:
            self.provider = WordProvider(language)
            self.popup.add_provider(self.provider)

    def clear(self):
        if self.provider:
            self.popup.hide()
            self.popup.remove_provider(self.provider)
            self.provider = None
