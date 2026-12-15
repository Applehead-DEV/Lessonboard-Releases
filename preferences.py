"""Portable app defaults plus per-user preferences. No third-party dependencies."""
import configparser
import json
import os
from pathlib import Path
import re
import tempfile

MAX_PEN_WIDTH = 100
TABLE_LIMIT = 8
MAX_TABLE_WIDTH = 8
FILLED_SHAPES = ("square", "circle", "equilateral", "right")
SHAPE_KINDS = (*FILLED_SHAPES, "quadrant", "axes")
LINE_STYLES = ("plain", "end", "both")
COLOR_OPTIONS = ("text_color", "line_color", "table_fill", "table_line_color", "table_border_color",
                 *(kind + "_fill" for kind in FILLED_SHAPES), *(kind + "_outline" for kind in SHAPE_KINDS))
COLOR_KEYS = ("ink", "color_2", "color_3", "color_4", "color_5", "color_6")


BOOLEAN_OPTIONS = ("block_ads", "snap_rotation", "pin_previews", "fullscreen", "touch_keyboard",
                   "text_bold", "text_italic", "text_underline", "code_wrap",
                   "code_line_numbers", "code_guides", "code_plain_guides")
WEB_SIZES = ("calculator_size", "browser_size")
DESMOS_VERSIONS = {
    "georgia": ("Georgia", "https://www.desmos.com/testing/georgia/graphing"),
    "collegeboard": ("College Board", "https://www.desmos.com/testing/collegeboard/graphing"),
    "standard": ("Standard", "https://www.desmos.com/calculator"),
}

CHOICES = {
    "desmos_version": tuple(DESMOS_VERSIONS),
    "text_align": ("left", "center", "right"),
    "text_list": ("none", "bullet", "number"),
    "code_theme": ("match", "light", "dark"),
    "code_language": ("python3", "js", "html", "css", "c", "c-sharp", "plain"),
}


class Preferences:
    def __init__(self):
        defaults = Path(__file__).with_name("defaults.ini")
        directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        self.path = directory / "lessonboard" / "settings.ini"
        self.shortcuts = {}
        self.timer_seconds = 300
        self.timer_volume = 50
        self.last_folder = None
        self.toolbar = "left"
        self.colors = ["#176b58", "#2457c5", "#b72f39", "#7a40b0", "#c26b00", "#252936"]
        self.color_slot = 0
        self.page_background = "#ffffff"
        self.page_pattern = "plain"
        self.custom_page_background = ""
        self.width = 4
        self.eraser_width = 24
        self.eraser_mode = "brush"
        self.transparency = 0
        self.theme = "day"
        self.line_style = "end"
        self.arrow_style = "end"
        self.shape_kind = "square"
        self.tool_widths = {}  # Follow pen width until explicitly changed.
        self.table_line_width = self.table_border_width = 1
        self.table_rows = self.table_cols = 3
        self.table_cell_size = None
        for name in COLOR_OPTIONS:
            setattr(self, name, "")
        self.line_color = "#3478ca"
        self.text_align = "left"
        self.text_list = "none"
        self.text_size = 24
        for name in BOOLEAN_OPTIONS:
            setattr(self, name, False)
        self.block_ads = self.touch_keyboard = True
        self.desmos_version = "georgia"
        self.calculator_size = self.browser_size = None
        self.code_language = "python3"
        self.code_theme = "match"
        self.code_size = 18
        self.code_indent_width = 4
        self.code_line_numbers = self.code_guides = True
        for path in (defaults, self.path):
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read(path, encoding="utf-8")
            except (configparser.Error, OSError, UnicodeError):
                continue
            if parser.has_section("shortcuts"):
                self.shortcuts.update(parser["shortcuts"])
            if not parser.has_section("board"):
                continue
            board = parser["board"]
            if "last_folder" in board:
                try:
                    folder = json.loads(board["last_folder"])
                    if isinstance(folder, str) and "\0" not in folder and Path(folder).is_absolute():
                        self.last_folder = Path(folder)
                except ValueError:
                    pass
            for name in BOOLEAN_OPTIONS:
                try:
                    setattr(self, name, board.getboolean(name, fallback=getattr(self, name)))
                except ValueError:
                    pass
            for name, choices in CHOICES.items():
                if board.get(name) in choices:
                    setattr(self, name, board[name])
            for name in WEB_SIZES:
                if name not in board:
                    continue
                try:
                    width, css_width, css_height = map(float, board[name].split())
                except ValueError:
                    continue
                if 0 < width <= 1000 and 1 <= css_width <= 4001 and 1 <= css_height <= 4001:
                    setattr(self, name, (width, css_width, css_height))
            if "table_cell_size" in board:
                try:
                    cw, ch = map(float, board["table_cell_size"].split())
                    if 1e-9 <= cw <= 100 and 1e-9 <= ch <= 100:
                        self.table_cell_size = (cw, ch)
                except ValueError:
                    pass
            for name in COLOR_OPTIONS:
                color = board.get(name, "")
                if re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color):
                    setattr(self, name, color.lower())
            toolbar = board.get("toolbar", "").strip().lower()
            if toolbar in {"left", "right", "top"}:
                self.toolbar = toolbar
            eraser_mode = board.get("eraser_mode", "").strip().lower()
            if eraser_mode in {"brush", "stroke"}:
                self.eraser_mode = eraser_mode
            for index, key in enumerate(COLOR_KEYS):
                color = board.get(key, "")
                if re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    self.colors[index] = color.lower()
            pattern = board.get("page_pattern", "")
            if pattern in ("plain", "graph"):
                self.page_pattern = pattern
            background = board.get("page_background", "")
            if re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", background):
                self.page_background = background.lower()
            custom = board.get("custom_page_background", "").lower()
            if re.fullmatch(r"#[0-9a-f]{6}(?:[0-9a-f]{2})?", custom) and custom not in ("#ffffff", "#000000"):
                self.custom_page_background = custom
            # Migrate settings that only recorded the active blank-page color.
            if self.page_background not in ("#ffffff", "#000000"):
                self.custom_page_background = self.page_background
            slot = board.get("color_slot", "")
            if slot in ("1", "2", "3", "4", "5", "6"):
                self.color_slot = int(slot) - 1
            elif slot == "" and "ink" in board:
                self.color_slot = 0  # Older settings have one pen color.
            kind = board.get("shape_kind")
            if board.get("line_style") in LINE_STYLES:
                self.line_style = board["line_style"]
            if board.get("arrow_style") in ("end", "both"):
                self.arrow_style = board["arrow_style"]
            if kind in SHAPE_KINDS:
                self.shape_kind = kind
            theme = board.get("theme", "").strip().lower()
            if theme in {"day", "dark"}:
                self.theme = theme
            for tool in (*SHAPE_KINDS, *LINE_STYLES):
                try:
                    width = board.getint(tool + "_width")
                except ValueError:
                    continue
                if width is not None and 1 <= width <= MAX_PEN_WIDTH:
                    self.tool_widths[tool] = width
            for name, low, high in (("timer_seconds", 1, 5999), ("timer_volume", 0, 100),
                                    ("table_rows", 1, TABLE_LIMIT), ("table_cols", 1, TABLE_LIMIT),
                                    ("text_size", 6, 240), ("code_size", 6, 240),
                                    ("code_indent_width", 1, 8), ("width", 1, MAX_PEN_WIDTH),
                                    ("eraser_width", 1, 64), ("transparency", 0, 100),
                                    ("table_line_width", 0, MAX_TABLE_WIDTH),
                                    ("table_border_width", 0, MAX_TABLE_WIDTH)):
                try:
                    value = board.getint(name)
                except ValueError:
                    continue
                if value is not None and low <= value <= high:
                    setattr(self, name, value)

    @property
    def ink(self):
        return self.colors[self.color_slot]

    @ink.setter
    def ink(self, color):
        self.colors[self.color_slot] = color

    def save(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        colors = "".join(f"{key} = {color}\n" for key, color in zip(COLOR_KEYS, self.colors))
        data = (f"[board]\ntoolbar = {self.toolbar}\n{colors}color_slot = {self.color_slot + 1}\nwidth = {self.width}\n"
                f"page_pattern = {self.page_pattern}\npage_background = {self.page_background}\ncustom_page_background = {self.custom_page_background}\n"
                f"eraser_width = {self.eraser_width}\neraser_mode = {self.eraser_mode}\n"
                f"line_style = {self.line_style}\narrow_style = {self.arrow_style}\n"
                f"shape_kind = {self.shape_kind}\ntransparency = {self.transparency}\ntheme = {self.theme}\n")
        for name in (*BOOLEAN_OPTIONS, *CHOICES, "timer_seconds", "timer_volume", *COLOR_OPTIONS,
                     "table_rows", "table_cols", "table_line_width", "table_border_width",
                     "text_size", "code_size", "code_indent_width"):
            data += f"{name} = {getattr(self, name)}\n"
        for tool, width in self.tool_widths.items():
            data += f"{tool}_width = {width}\n"
        for name in (*WEB_SIZES, "table_cell_size"):
            size = getattr(self, name)
            if size:
                data += f"{name} = {' '.join(map(str, size))}\n"
        if self.last_folder:
            # Escape newlines and preserve spaces in directory names in the INI.
            data += f"last_folder = {json.dumps(str(self.last_folder))}\n"
        if self.shortcuts:
            data += "\n[shortcuts]\n" + "".join(f"{key} = {value}\n" for key, value in self.shortcuts.items())
        temp = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, delete=False
        )
        try:
            with temp:
                temp.write(data)
            os.replace(temp.name, self.path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
