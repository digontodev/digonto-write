#!/usr/bin/env python3
"""Digonto Write - word processor: DOCX, ODT, HTML, Markdown, PDF. PySide6 only."""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import datetime
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QEvent, QMarginsF, QObject, QRectF, QSize, QSizeF, Qt, QTimer, QUrl
from PySide6.QtGui import (QAction, QColor, QPen, QTextImageFormat, QFont, QFontDatabase, QImage, QKeySequence, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextBlockFormat,
                           QTextCharFormat, QTextCursor, QTextDocument, QTextDocumentWriter, QTextFormat, QTextFrameFormat, QTextLength, QTextListFormat,
                           QTextTableFormat)
from PySide6.QtWidgets import (QApplication, QColorDialog, QComboBox, QDialog, QDockWidget, QFileDialog, QFontComboBox, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QSlider, QSpinBox, QToolBar, QToolButton,
                               QVBoxLayout, QWidget, QCheckBox, QStackedWidget)

import digonto_ui as ui
import digonto_office as office
from writekit import __version__ as VERSION
from writekit import common as K
from writekit import ddoc, docx, odt
from writekit.spell import Speller
from writekit.editor import FindReplace, PageSetup, PageView
from writekit.icons import icon

APP_NAME = "Digonto Write"
SLUG = "digonto-write"
OPEN_FILTER = "Documents (*.docx *.ddoc *.odt *.html *.htm *.md *.markdown *.txt);;Word document (*.docx);;Digonto document (*.ddoc);;OpenDocument text (*.odt);;Web page (*.html *.htm);;Markdown (*.md *.markdown);;Text (*.txt);;All files (*)"
SIZES = [8, 9, 10, 10.5, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 48, 72]


def mk_action(win, text, fn, shortcut=None, icon_name=None, tip=None, checkable=False):
    a = QAction(text, win)
    if shortcut:
        a.setShortcut(shortcut)
    if icon_name:
        a.setIcon(icon(icon_name))
    a.setToolTip(tip or text)
    a.setStatusTip(tip or text)
    a.setCheckable(checkable)
    a.triggered.connect(lambda checked=False: fn())
    win.addAction(a)
    return a


class _Release(QObject):
    """calls fn after a mouse button is let go on the page"""
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.MouseButtonRelease:
            QTimer.singleShot(0, self.fn)
        return False


class WriteWindow(QMainWindow):
    def __init__(self, path=None):
        super().__init__()
        self.page = K.Page()
        self.path = None
        self.meta = {"title": "", "author": ""}
        self.docs = []           # the open documents (tabs): {doc, page, path, meta}
        self.cur_i = -1
        self.find_dlg = None
        self._sync = False
        self.speller = Speller("en")
        self.spell_on = True
        self._spell_cache = {}
        self._spell_hits = []
        self.spell_timer = QTimer(self)
        self.spell_timer.setSingleShot(True)
        self.spell_timer.timeout.connect(self.refresh_spelling)
        self.view = PageView(self)
        self.editor = self.view.editor
        self._dgf = getattr(ui, "_dg_frame", None)
        self.setWindowIcon(ui.app_icon(HERE, SLUG))
        self.new_document(first=True)
        self.build_actions()
        self.build_menu()
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(ui.make_header(APP_NAME, "Word processor: DOCX, ODT, HTML, Markdown, PDF", ui.app_icon(HERE, SLUG), self.about))
        self.tb1, self.tb2 = self.make_toolbar(), self.make_toolbar()
        self.work = QWidget()
        wl = QVBoxLayout(self.work)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        wl.addWidget(self.tb2)       # row 2: the font tools. Row 1 (paragraph + insert tools) sits in the top tool bar
        self.build_toolbars()
        wl.addWidget(self.build_doc_tabs())   # the document tabs: under the font tools, right above the page
        self.body = QHBoxLayout()   # OUTLINE on the left, below the tool rows (prototype); then the page
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)
        self.body.addWidget(self.view, 1)
        wl.addLayout(self.body, 1)
        self.start = ui.StartScreen(
            "Letters, reports and documents - DOCX, ODT, HTML, Markdown and PDF",
            [("Blank document", "new", self.start_new, True), ("Open …", "open", self.file_open, False)],
            "or drop a document here", lambda: [r["path"] for r in office.recent_files(SLUG)], self.open_path)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self.work)
        self.rail = ui.Rail(
            [("open", "open", "Open (Ctrl+O)", self.file_open),
             ("save", "save", "Save (Ctrl+S)", self.file_save),
             ("print", "print", "Print (Ctrl+P)", self.print_doc),
             None,
             self.tb1,
             ("export", "export", "Export PDF (Save as … is in the File menu)", self.export_pdf)],
            [("settings", "settings", "Settings and help", self.rail_settings)])
        self.rail.button("export").setText(_t("  Export PDF"))
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.rail)
        body.addWidget(self.stack, 1)
        cl.addLayout(body, 1)
        self.setCentralWidget(central)
        self.build_status()
        self.build_nav()
        self.connect_signals()
        self.view.apply_page()
        self.update_title()
        self.spell_timer.start(300)
        ui.fit_window(self, 1180, 860)
        self.show_start()
        QTimer.singleShot(0, self.view.fit_width_soft if hasattr(self.view, "fit_width_soft") else self.initial_zoom)
        if path and os.path.isfile(path):
            QTimer.singleShot(0, lambda: self.open_path(path))

    # ------------------------------------------------------------------ start screen
    def rail_export(self):
        m = QMenu(self)
        m.addAction(_t("Save as …"), self.file_save_as)
        m.addAction(_t("Export PDF …"), self.export_pdf)
        b = self.rail.button("export")
        m.exec(b.mapToGlobal(b.rect().topRight()))

    def rail_settings(self):
        m = QMenu(self)
        m.addAction(_t("Page setup …"), self.a_setup.trigger)
        m.addAction(_t("Spelling"), self.a_spell.trigger)
        m.addSeparator()
        m.addAction(_t("Keyboard shortcuts"), lambda: ui.show_all_shortcuts(self, APP_NAME))
        m.addAction(_t("About Digonto Write"), self.about)
        b = self.rail.button("settings")
        m.exec(b.mapToGlobal(b.rect().topRight()))

    def _rail_state(self, editing):
        self.rail.set_enabled(["save", "export", "print", "find", "nav"], editing)
        self.tb1.setEnabled(editing)

    def show_start(self):
        self.start.refresh()
        self._rail_state(False)
        self.stack.setCurrentWidget(self.start)
        self.statusBar().setVisible(False)
        self.setWindowTitle(APP_NAME)

    def show_editor(self):
        self._rail_state(True)
        self.stack.setCurrentWidget(self.work)
        self.statusBar().setVisible(True)
        self.set_nav(not getattr(self, "_nav_closed", False), remember=False)   # the OUTLINE, like the prototype
        self.update_title()
        QTimer.singleShot(0, self.initial_zoom)
        QTimer.singleShot(60, lambda: self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().minimum()))
        self.editor.setFocus()

    def on_start(self):
        return hasattr(self, "stack") and self.stack.currentWidget() is self.start

    def _in_use(self):
        if self.on_start() or self.cur_i < 0 or self.docs[self.cur_i]["doc"] is None:
            return False
        d = self.editor.document()
        return bool(self.path or d.isModified() or d.toPlainText().strip())

    def start_new(self):
        if self._in_use():
            self._new_slot()
        self.page = K.Page()
        self.path = None
        self.meta = {"title": "", "author": ""}
        self.new_document()
        self.view.apply_page()
        self.show_editor()

    def close_document(self):
        """close the document in the current tab"""
        if not self.maybe_save():
            return False
        if len(self.docs) > 1:
            i = self.cur_i
            self._drop_slot(i, i - 1 if i > 0 else 1)
            return True
        self.path = None
        self.page = K.Page()
        self.new_document()
        self.view.apply_page()
        self.show_start()
        return True

    # ------------------------------------------------------------------ document tabs (like Digonto PDF)
    def build_doc_tabs(self):
        from PySide6.QtWidgets import QTabBar
        self.dtabs_row = QWidget()
        h = QHBoxLayout(self.dtabs_row)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(0)
        self.dtabs = QTabBar()
        self.dtabs.setObjectName("dgDocs")
        self.dtabs.setMovable(False)
        self.dtabs.setExpanding(False)
        self.dtabs.setDrawBase(False)
        self.dtabs.setUsesScrollButtons(True)
        self.dtabs.setStyleSheet("QTabBar#dgDocs::tab { margin-top: 8px; margin-right: 4px; padding: 1px 2px 1px 12px;"
                                 " min-width: 60px; max-width: 220px; }")
        h.addWidget(self.dtabs, 0, Qt.AlignBottom)
        if self._dgf is not None:
            self._dgf.snug_tabs(self.dtabs)
            self._plus = self._dgf.new_tab_button(self.file_new, "New document in a new tab (Ctrl+N)")
            h.addWidget(self._plus, 0, Qt.AlignBottom)
        h.addStretch(1)
        self.dtabs.currentChanged.connect(self._tab_chosen)
        self.dtabs_row.hide()
        for k in range(len(self.docs)):          # documents made before the tabs existed
            self._add_tab_for(k)
        return self.dtabs_row

    def _tab_text(self, d):
        name = os.path.basename(d["path"]) if d.get("path") else "Untitled"
        doc = d.get("doc")
        return ("* " if doc is not None and doc.isModified() else "") + name

    def _new_slot(self):
        self._store()
        self.docs.append({"doc": None, "page": K.Page(), "path": None, "meta": {"title": "", "author": ""}})
        if not hasattr(self, "dtabs"):          # the very first document, before the window is built
            self.cur_i = len(self.docs) - 1
            return
        self._add_tab_for(len(self.docs) - 1)

    def _add_tab_for(self, idx):
        self.dtabs.blockSignals(True)
        i = self.dtabs.addTab("Untitled")
        self.dtabs.setCurrentIndex(i)
        self.dtabs.blockSignals(False)
        self.cur_i = i
        if self._dgf is not None:
            from PySide6.QtWidgets import QTabBar
            d = self.docs[i]
            self.dtabs.setTabButton(i, QTabBar.RightSide, self._dgf.CornerClose(lambda _=False, d=d: self._close_tab(d)))
        self.dtabs_row.setVisible(len(self.docs) > 1)

    def _store(self):
        if 0 <= self.cur_i < len(self.docs):
            self.docs[self.cur_i].update(page=self.page, path=self.path, meta=self.meta)

    def _tab_chosen(self, i):
        if i < 0 or i == self.cur_i or i >= len(self.docs):
            return
        self._store()
        d = self.docs[i]
        self.cur_i = i
        self.page, self.path, self.meta = d["page"], d["path"], d["meta"]
        if d["doc"] is not None:
            self.editor.setDocument(d["doc"])
        self.view.apply_page()
        self.update_stats()
        self.refresh_nav()
        self.update_title()
        self.spell_timer.start(300)
        self.editor.setFocus()

    def _drop_slot(self, i, go_to):
        d = self.docs.pop(i)
        self.dtabs.blockSignals(True)
        self.dtabs.removeTab(i)
        self.dtabs.blockSignals(False)
        self.cur_i = -1
        go_to = max(0, min(go_to if go_to < i else go_to - 1, len(self.docs) - 1))
        self.dtabs.setCurrentIndex(go_to)
        self._tab_chosen(go_to)
        if d.get("doc") is not None and d["doc"] is not self.editor.document():
            d["doc"].deleteLater()
        self.dtabs_row.setVisible(len(self.docs) > 1)

    def _close_tab(self, d):
        if d not in self.docs:
            return
        i = self.docs.index(d)
        if i != self.cur_i:
            self.dtabs.setCurrentIndex(i)
        self.close_document()

    def initial_zoom(self):
        self.view.set_zoom(1.0 if self.view.viewport().width() > self.page.paper_px()[0] + 60 else (self.view.viewport().width() - 40) / self.page.paper_px()[0])
        self.zoom_slider.setValue(int(self.view.zoom * 100))

    # ------------------------------------------------------------------ document
    def new_document(self, first=False):
        doc = QTextDocument()
        doc.setDefaultFont(K.body_font(11))
        doc.setDocumentMargin(0)
        doc.setDefaultStyleSheet("")
        doc.setUndoRedoEnabled(True)
        cur = QTextCursor(doc)
        cur.setBlockFormat(self.preset_block("Normal"))
        cur.setBlockCharFormat(self.preset_char("Normal"))
        self.set_doc(doc, first)
        doc.setModified(False)

    def set_doc(self, doc, first=False):
        if self.cur_i < 0:
            self._new_slot()
        self.docs[self.cur_i]["doc"] = doc
        self.editor.setDocument(doc)
        doc.setParent(self)                 # the window keeps every tab's document (the editor would delete them)
        if not doc.property("dg_hooked"):
            doc.setProperty("dg_hooked", True)
            lay = doc.documentLayout()
            lay.documentSizeChanged.connect(lambda s, d=doc: (self.view.relayout(), self.update_stats())
                                            if self.editor.document() is d else None)
            doc.contentsChanged.connect(lambda d=doc: self.on_changed() if self.editor.document() is d else None)
            doc.modificationChanged.connect(lambda m: self.update_title())
        if not first:
            self.view.apply_page()
            self.update_stats()
            self.refresh_nav()

    def preset_block(self, name):
        p = K.PRESETS[name]
        bf = QTextBlockFormat()
        bf.setTopMargin(K.pt_px(p["before"]))
        bf.setBottomMargin(K.pt_px(p["after"]))
        bf.setLineHeight(float(p["line"]), QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        bf.setLeftMargin(K.pt_px(p["indent"]))
        if p["level"]:
            bf.setHeadingLevel(p["level"])
        elif name != "Normal":
            bf.setProperty(K.PROP_STYLE, name)
        if p["bg"]:
            bf.setBackground(QColor(p["bg"]))
        return bf

    def preset_char(self, name):
        p = K.PRESETS[name]
        cf = QTextCharFormat()
        cf.setFontPointSize(p["size"])
        cf.setFontWeight(700 if p["bold"] else 400)
        cf.setFontItalic(p["italic"])
        if p["color"]:
            cf.setForeground(QColor(p["color"]))
        if p["family"] == "mono":
            cf.setFontFamilies(K.MONO_FAMILIES)
        return cf

    # ------------------------------------------------------------------ actions
    def build_actions(self):
        A = lambda *a, **k: mk_action(self, *a, **k)
        self.a_new = A("New", self.file_new, QKeySequence.New, "new")
        self.a_open = A("Open...", self.file_open, QKeySequence.Open, "open")
        self.a_save = A("Save", self.file_save, QKeySequence.Save, "save")
        self.a_saveas = A("Save as...", self.file_save_as, "Ctrl+Shift+S")
        self.a_pdf = A("Export PDF...", self.export_pdf, "Ctrl+Shift+E", "pdf")
        self.a_print = A("Print...", self.print_doc, QKeySequence.Print, "print")
        self.a_setup = A("Page setup...", self.page_setup)
        self.a_undo = A("Undo", self.editor.undo, QKeySequence.Undo, "undo")
        self.a_redo = A("Redo", self.editor.redo, QKeySequence.Redo, "redo")
        self.a_cut = A("Cut", self.editor.cut, QKeySequence.Cut)
        self.a_copy = A("Copy", self.editor.copy, QKeySequence.Copy)
        self.a_paste = A("Paste", self.editor.paste, QKeySequence.Paste)
        self.a_all = A("Select all", self.editor.selectAll, QKeySequence.SelectAll)
        self.a_find = A("Find...", lambda: self.show_find(False), QKeySequence.Find, "find")
        self.a_replace = A("Replace...", lambda: self.show_find(True), "Ctrl+H")
        self.a_bold = A("Bold", lambda: self.toggle_char("b"), "Ctrl+B", "bold", checkable=True)
        self.a_italic = A("Italic", lambda: self.toggle_char("i"), "Ctrl+I", "italic", checkable=True)
        self.a_under = A("Underline", lambda: self.toggle_char("u"), "Ctrl+U", "underline", checkable=True)
        self.a_strike = A("Strikethrough", lambda: self.toggle_char("s"), None, "strike", checkable=True)
        self.a_sub = A("Subscript", lambda: self.set_valign(QTextCharFormat.AlignSubScript), "Ctrl+,", "sub", checkable=True)
        self.a_sup = A("Superscript", lambda: self.set_valign(QTextCharFormat.AlignSuperScript), "Ctrl+.", "sup", checkable=True)
        self.a_left = A("Align left", lambda: self.align(Qt.AlignLeft), "Ctrl+L", "alignl", checkable=True)
        self.a_center = A("Center", lambda: self.align(Qt.AlignHCenter), "Ctrl+E", "alignc", checkable=True)
        self.a_right = A("Align right", lambda: self.align(Qt.AlignRight), "Ctrl+R", "alignr", checkable=True)
        self.a_just = A("Justify", lambda: self.align(Qt.AlignJustify), "Ctrl+J", "justify", checkable=True)
        self.a_bullets = A("Bulleted list", lambda: self.toggle_list(QTextListFormat.ListDisc), "Ctrl+Shift+8", "bullets", checkable=True)
        self.a_numbers = A("Numbered list", lambda: self.toggle_list(QTextListFormat.ListDecimal), "Ctrl+Shift+7", "numbers", checkable=True)
        self.a_indent = A("Increase indent", lambda: self.change_indent(1), "Ctrl+M", "indent")
        self.a_outdent = A("Decrease indent", lambda: self.change_indent(-1), "Ctrl+Shift+M", "outdent")
        self.a_color = A("Text color", self.pick_color, None, "textcolor")
        self.a_hilite = A("Highlight", self.pick_highlight, None, "highlight")
        self.a_clear = A("Clear formatting", self.clear_format, "Ctrl+Space", "clear")
        self.a_image = A("Picture...", self.insert_image, None, "image")
        self.a_table = A("Table...", self.insert_table, None, "table")
        self.a_link = A("Link...", self.insert_link, "Ctrl+K", "link")
        self.a_break = A("Page break", self.insert_break, "Ctrl+Return", "pagebreak")
        self.a_hr = A("Horizontal line", self.insert_hr)
        self.a_date = A("Date and time", self.insert_date)
        self.a_nav = A("Outline", lambda: self.set_nav(not self.nav.isVisible()), "Ctrl+F10", "navpane", checkable=True)
        self.a_fit = A("Fit width", lambda: (self.view.fit_width(), self.zoom_slider.setValue(int(self.view.zoom * 100))))
        self.a_100 = A("Zoom 100 %", lambda: self.zoom_to(100), "Ctrl+0")
        self.a_in = A("Zoom in", lambda: self.zoom_to(self.view.zoom * 100 * 1.15), "Ctrl+=")
        self.a_out = A("Zoom out", lambda: self.zoom_to(self.view.zoom * 100 / 1.15), "Ctrl+-")
        self.a_props = A("Document properties...", self.doc_props)
        self.a_grow = A("Grow font", lambda: self.bump_size(1), "Ctrl+Shift+.")
        self.a_shrink = A("Shrink font", lambda: self.bump_size(-1), "Ctrl+Shift+,")
        self.a_copyfmt = A("Copy format", self.copy_format, "Ctrl+Shift+C")
        self.a_pastefmt = A("Paste format", self.paste_format, "Ctrl+Shift+V")
        self.a_marks = A("Formatting marks", self.toggle_marks, None, checkable=True)
        self.a_spell = A("Check spelling as you type (English)", self.toggle_spell, None, checkable=True)
        self.a_spell.setChecked(True)
        self.a_nextspell = A("Go to next misspelled word", self.next_misspelling, "F7")
        self.a_wc = A("Word count...", self.word_count)
        # Word keyboard shortcuts
        self.a_h1 = A("Heading 1", lambda: self.apply_style("Heading 1"), "Ctrl+Alt+1")
        self.a_h2 = A("Heading 2", lambda: self.apply_style("Heading 2"), "Ctrl+Alt+2")
        self.a_h3 = A("Heading 3", lambda: self.apply_style("Heading 3"), "Ctrl+Alt+3")
        self.a_normal = A("Normal style", lambda: self.apply_style("Normal"), "Ctrl+Shift+N")
        self.a_ls1 = A("Single line spacing", lambda: self.line_spacing(1.0), "Ctrl+1")
        self.a_ls15 = A("1.5 line spacing", lambda: self.line_spacing(1.5), "Ctrl+5")
        self.a_ls2 = A("Double line spacing", lambda: self.line_spacing(2.0), "Ctrl+2")
        self.a_cycle = A("Change case (cycle)", self.cycle_case, "Shift+F3")
        self.a_up1 = A("Font 1 point bigger", lambda: self.step_point(1), "Ctrl+]")
        self.a_down1 = A("Font 1 point smaller", lambda: self.step_point(-1), "Ctrl+[")
        self.a_fontdlg = A("Font...", self.font_dialog, "Ctrl+D")
        self.a_saveas12 = A("Save as...", self.file_save_as, "F12")
        self.a_toc = A("Table of contents", self.insert_toc, None, "navpane")
        self.a_painter = A("Format painter", lambda: self.toggle_painter(self.a_painter.isChecked()), None, "paintformat", checkable=True)
        self.a_symbol = A("Symbol ...", self.symbol_dialog)
        self.a_plain = A("Paste as plain text", self.paste_plain, "Ctrl+Alt+V")
        self.a_dropcap = A("Drop cap (big first letter)", self.drop_cap)
        self.a_sort_az = A("Sort paragraphs A to Z", lambda: self.sort_paragraphs(False))
        self.a_sort_za = A("Sort paragraphs Z to A", lambda: self.sort_paragraphs(True))
        self.a_painter.setToolTip(_t("Format painter: copy the format here, then select the text to paint it on"))

    def build_menu(self):
        mb = self.menuBar()
        self.a_close = mk_action(self, "Close project", self.close_document, "Ctrl+W")
        ui.file_menu(self, extra=[self.a_new, self.a_open, self.a_save, self.a_saveas, self.a_pdf, self.a_setup, self.a_print, self.a_wc, self.a_props], before_exit=[self.a_close])
        m = mb.addMenu(_t("Edit"))
        for a in (self.a_undo, self.a_redo, None, self.a_cut, self.a_copy, self.a_paste, self.a_plain, self.a_all, None,
                  self.a_find, self.a_replace):
            m.addAction(a) if a else m.addSeparator()
        m = mb.addMenu(_t("View"))
        for a in (self.a_nav, self.a_marks, self.a_spell, self.a_nextspell, None, self.a_fit, self.a_100, self.a_in, self.a_out):
            m.addAction(a) if a else m.addSeparator()
        m = mb.addMenu(_t("Insert"))
        for a in (self.a_image, self.a_table, self.a_link, self.a_break, self.a_hr, self.a_date, self.a_toc, None,
                  self.a_symbol, self.a_dropcap):
            m.addAction(a) if a else m.addSeparator()
        self.fill_page_numbers(m.addMenu(_t("Page numbers")))
        m = mb.addMenu(_t("Format"))
        for a in (self.a_bold, self.a_italic, self.a_under, self.a_strike, self.a_sub, self.a_sup, None, self.a_left, self.a_center, self.a_right, self.a_just, None,
                  self.a_bullets, self.a_numbers, self.a_indent, self.a_outdent, None, self.a_grow, self.a_shrink, self.a_copyfmt, self.a_pastefmt, None, self.a_clear):
            m.addAction(a) if a else m.addSeparator()
        stm = m.addMenu(_t("Styles"))
        for a in (self.a_normal, self.a_h1, self.a_h2, self.a_h3):
            stm.addAction(a)
        m.addAction(self.a_fontdlg)
        cm = m.addMenu(_t("Change case"))
        cm.addAction(self.a_cycle)
        for t, fn in (("UPPERCASE", str.upper), ("lowercase", str.lower), ("Title Case", str.title), ("Sentence case", lambda x: x[:1].upper() + x[1:].lower())):
            cm.addAction(t, lambda fn=fn: self.change_case(fn))
        sp = m.addMenu(_t("Line spacing"))
        for v in (1.0, 1.15, 1.5, 2.0, 2.5, 3.0):
            sp.addAction(f"{v}", lambda v=v: self.line_spacing(v))
        m.addSeparator()
        self.fill_list_styles(m.addMenu(_t("Bullet and number styles")))
        self.fill_borders(m.addMenu(_t("Borders and shading")))
        m.addAction(self.a_sort_az)
        m.addAction(self.a_sort_za)
        self.fill_layout(mb.addMenu(_t("Layout")))
        m = mb.addMenu(_t("Table"))
        for t, fn in (("Insert row above", lambda: self.table_op("row_above")), ("Insert row below", lambda: self.table_op("row_below")),
                      ("Insert column left", lambda: self.table_op("col_left")), ("Insert column right", lambda: self.table_op("col_right")), (None, None),
                      ("Delete row", lambda: self.table_op("del_row")), ("Delete column", lambda: self.table_op("del_col")), ("Delete table", lambda: self.table_op("del_table")),
                      (None, None), ("Merge cells", lambda: self.table_op("merge")), ("Split cell", lambda: self.table_op("split")),
                      ("Toggle borders", lambda: self.table_op("borders")), ("Shade cell...", lambda: self.table_op("shade"))):
            m.addAction(t, fn) if t else m.addSeparator()
        m = mb.addMenu(_t("Help"))
        m.addAction(_t("About"), self.about)

    def make_toolbar(self):
        tb = QToolBar()
        tb.setMovable(False)
        tb.setIconSize(tb.iconSize().__class__(20, 20))
        tb.setStyleSheet("/*dg-keep*/ QToolBar{background:transparent; border:none; spacing:4px; padding:0 6px;}"
                         " QToolButton{padding:4px; border:1px solid rgba(255,255,255,0.16); border-radius:8px; min-width:22px; min-height:22px;}"
                         " QToolButton:hover{background:rgba(255,255,255,0.08);}"
                         " QToolButton:checked{background:rgba(255,179,71,0.18); border-color:#FFB347;}"
                         " QToolBar::separator{width:10px;}")
        return tb

    def build_toolbars(self):
        """two rows like Word / the prototype. Row 1 (in the top bar): undo, paragraph and insert tools.
        Row 2 (under it): outline, styles, font, size and all font tools."""
        t1, t2 = self.tb1, self.tb2

        def menu_button(text, tip, items, ic=None):
            b = QToolButton()
            if ic is not None:
                b.setIcon(ic)
            if text:
                b.setText(text)
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if ic is not None else Qt.ToolButtonTextOnly)
            b.setToolTip(tip)
            b.setPopupMode(QToolButton.InstantPopup)
            m = QMenu(b)
            for it in items:
                if it is None:
                    m.addSeparator()
                elif isinstance(it, QAction):
                    m.addAction(it)
                else:
                    m.addAction(it[0], it[1])
            b.setMenu(m)
            return b

        def text_button(text, tip, fn, style=""):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            if style:
                b.setStyleSheet(style)
            b.clicked.connect(fn)
            return b

        # ---- row 1: undo | align | lists, indent, spacing | insert
        for a in (self.a_undo, self.a_redo):
            t1.addAction(a)
        t1.addSeparator()
        for a in (self.a_left, self.a_center, self.a_right, self.a_just):
            t1.addAction(a)
        t1.addSeparator()
        for a in (self.a_bullets, self.a_numbers):
            t1.addAction(a)
        ls = menu_button("", "Bullet, number and multi-level list styles", [], None)
        ls.setText("▾")
        self.fill_list_styles(ls.menu())
        t1.addWidget(ls)
        for a in (self.a_outdent, self.a_indent):
            t1.addAction(a)
        sp = menu_button("", "Line and paragraph spacing",
                         [(f"{v}", lambda v=v: self.line_spacing(v)) for v in (1.0, 1.15, 1.5, 2.0, 2.5, 3.0)]
                         + [None, ("Space before paragraph...", lambda: self.para_space(True)),
                            ("Space after paragraph...", lambda: self.para_space(False))], icon("spacing"))
        t1.addWidget(sp)
        bd = menu_button("", "Borders and shading", [], self._dgf.stroke_icon("M4 4h16v16H4z", 20, "#F3EAF7", 1.8)
                         if self._dgf else None)
        self.fill_borders(bd.menu())
        t1.addWidget(bd)
        t1.addWidget(menu_button("A→Z", "Sort paragraphs", [self.a_sort_az, self.a_sort_za]))
        t1.addSeparator()
        for a in (self.a_image, self.a_link, self.a_break):
            t1.addAction(a)
        tm = menu_button("", "Table: insert, rows, columns, merge, borders",
                         [self.a_table, None] + [(t, lambda op=op: self.table_op(op)) for t, op in (
                             ("Row above", "row_above"), ("Row below", "row_below"), ("Column left", "col_left"),
                             ("Column right", "col_right"), ("Delete row", "del_row"), ("Delete column", "del_col"),
                             ("Merge cells", "merge"), ("Split cell", "split"), ("Toggle borders", "borders"),
                             ("Shade cell...", "shade"), ("Delete table", "del_table"))], icon("table"))
        t1.addWidget(tm)
        t1.addWidget(text_button("Ω", "Symbol and special characters", self.symbol_dialog, "font-size:15px;"))
        lay = menu_button("", "Layout: orientation, size, margins, page colour, watermark, page numbers", [],
                          self._dgf.stroke_icon("M7 3h7l5 5v13H7zM14 3v5h5", 20, "#F3EAF7", 1.8) if self._dgf else None)
        self.fill_layout(lay.menu())
        t1.addWidget(lay)

        # ---- row 2: outline | style, font, size, A+ A- | B I U S x2 x² | colour, highlight, case, effects, spacing | painter, clear, Font...
        t2.addAction(self.a_nav)
        t2.addSeparator()
        self.style_box = QComboBox()
        self.style_box.addItems(list(K.PRESETS))
        self.style_box.setMinimumWidth(120)
        self.style_box.setToolTip(_t("Style"))
        self.style_box.activated.connect(lambda i: self.apply_style(self.style_box.itemText(i)))
        t2.addWidget(self.style_box)
        self.font_box = QFontComboBox()
        self.font_box.setMinimumWidth(150)
        self.font_box.setMaximumWidth(200)
        self.font_box.setToolTip(_t("Font"))
        self.font_box.activated.connect(lambda i: self.merge_char(lambda f: f.setFontFamilies([self.font_box.currentFont().family()])))
        t2.addWidget(self.font_box)
        self.size_box = QComboBox()
        self.size_box.setEditable(True)
        self.size_box.addItems([str(s).rstrip("0").rstrip(".") if isinstance(s, float) else str(s) for s in SIZES])
        self.size_box.setMaximumWidth(70)
        self.size_box.setToolTip(_t("Font size"))
        self.size_box.activated.connect(lambda i: self.set_size(self.size_box.currentText()))
        self.size_box.lineEdit().returnPressed.connect(lambda: self.set_size(self.size_box.currentText()))
        t2.addWidget(self.size_box)
        t2.addWidget(text_button("A+", "Grow font (Ctrl+Shift+.)", lambda: self.bump_size(1), "font-weight:700;"))
        t2.addWidget(text_button("A−", "Shrink font (Ctrl+Shift+,)", lambda: self.bump_size(-1), "font-weight:700;"))
        t2.addSeparator()
        for a in (self.a_bold, self.a_italic, self.a_under, self.a_strike, self.a_sub, self.a_sup):
            t2.addAction(a)
        t2.addSeparator()
        for a in (self.a_color, self.a_hilite):
            t2.addAction(a)
        t2.addWidget(menu_button("Aa", "Change case (Shift+F3)", [
            ("Sentence case.", lambda: self.set_case("sentence")), ("lowercase", lambda: self.set_case("lower")),
            ("UPPERCASE", lambda: self.set_case("upper")), ("Capitalize Each Word", lambda: self.set_case("title")),
            ("tOGGLE cASE", lambda: self.set_case("toggle"))]))
        t2.addWidget(menu_button("A", "Text effects", [
            ("Outline", lambda: self.text_effect("outline")), ("Small caps", lambda: self.text_effect("smallcaps")),
            ("All caps", lambda: self.text_effect("allcaps")), ("Overline", lambda: self.text_effect("overline")),
            ("Dashed underline", lambda: self.text_effect("dunder")), ("Wavy underline", lambda: self.text_effect("wave"))],
            None))
        t2.addWidget(menu_button("A↔", "Character spacing", [
            ("Condensed", lambda: self.char_spacing(-1.0)), ("Normal", lambda: self.char_spacing(0.0)),
            ("Expanded", lambda: self.char_spacing(1.5)), ("Very expanded", lambda: self.char_spacing(3.0))]))
        t2.addSeparator()
        t2.addAction(self.a_painter)
        t2.addAction(self.a_clear)
        t2.addWidget(text_button("Font…", "All font settings (Ctrl+D)", self.font_dialog))

    # ================================================================ Word tools (1.7)
    def fill_list_styles(self, m):
        L = QTextListFormat
        for t, st in (("• Bullet", L.ListDisc), ("○ Hollow bullet", L.ListCircle), ("▪ Square bullet", L.ListSquare)):
            m.addAction(t, lambda st=st: self.set_list_style(st))
        m.addSeparator()
        for t, st in (("1. 2. 3.", L.ListDecimal), ("a. b. c.", L.ListLowerAlpha), ("A. B. C.", L.ListUpperAlpha),
                      ("i. ii. iii.", L.ListLowerRoman), ("I. II. III.", L.ListUpperRoman)):
            m.addAction(t, lambda st=st: self.set_list_style(st))
        m.addSeparator()
        m.addAction(_t("Multi-level: 1. → a. → i."), lambda: self.set_list_style(L.ListDecimal, multi=True))
        m.addAction(_t("Multi-level: • → ○ → ▪"), lambda: self.set_list_style(L.ListDisc, multi=True))
        m.addAction(_t("Next level (Tab)"), lambda: self.change_indent(1))
        m.addAction(_t("Previous level (Shift+Tab)"), lambda: self.change_indent(-1))

    def set_list_style(self, style, multi=False):
        """a list with this style (or change the style of the current list)"""
        self._multi = multi
        cur = self.editor.textCursor()
        lst = cur.currentList()
        if lst is not None:
            lf = QTextListFormat(lst.format())
            lf.setStyle(self._level_style(style, lf.indent()) if multi else style)
            lst.setFormat(lf)
        else:
            self.toggle_list(style)
        self._list_base = style
        self.editor.setFocus()

    def _level_style(self, base, lvl):
        L = QTextListFormat
        if base in (L.ListDecimal, L.ListLowerAlpha, L.ListUpperAlpha, L.ListLowerRoman, L.ListUpperRoman):
            return [L.ListDecimal, L.ListLowerAlpha, L.ListLowerRoman][(lvl - 1) % 3]
        return [L.ListDisc, L.ListCircle, L.ListSquare][(lvl - 1) % 3]

    def fill_borders(self, m):
        m.addAction(_t("Box border"), lambda: self.para_border("#1B1040"))
        m.addAction(_t("Box border (colour) ..."), lambda: self.para_border(None))
        m.addAction(_t("No border"), lambda: self.para_border(""))
        m.addSeparator()
        for name, col in (("Light grey", "#EEEEEE"), ("Light yellow", "#FFF4C2"), ("Light blue", "#DCEBFA"),
                          ("Light green", "#DDF2DF"), ("Light pink", "#FBE1E8")):
            m.addAction(f"Shading: {name}", lambda col=col: self.para_shading(col))
        m.addAction(_t("Shading: other colour ..."), lambda: self.para_shading(None))
        m.addAction(_t("No shading"), lambda: self.para_shading(""))

    def para_border(self, col):
        if col is None:
            c = QColorDialog.getColor(QColor("#1B1040"), self, "Border colour")
            if not c.isValid():
                return
            col = c.name()
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        for b in self.selected_blocks():
            bf = QTextBlockFormat(b.blockFormat())
            if col:
                bf.setProperty(K.PROP_BORDER, col)
            else:
                bf.clearProperty(K.PROP_BORDER)
            QTextCursor(b).setBlockFormat(bf)
        cur.endEditBlock()
        self.editor.viewport().update()

    def para_shading(self, col):
        if col is None:
            c = QColorDialog.getColor(QColor("#FFF4C2"), self, "Shading colour")
            if not c.isValid():
                return
            col = c.name()
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        for b in self.selected_blocks():
            bf = QTextBlockFormat(b.blockFormat())
            if col:
                bf.setBackground(QColor(col))
            else:
                bf.clearBackground()
            QTextCursor(b).setBlockFormat(bf)
        cur.endEditBlock()

    def sort_paragraphs(self, desc):
        from PySide6.QtGui import QTextDocumentFragment
        blocks = self.selected_blocks()
        if len(blocks) < 2:
            QMessageBox.information(self, APP_NAME, "Select the paragraphs (lines) to sort first.")
            return
        frags = []
        for b in blocks:
            c = QTextCursor(b)
            c.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            frags.append((b.text().lower(), QTextDocumentFragment(c), QTextBlockFormat(b.blockFormat())))
        frags.sort(key=lambda t: t[0], reverse=desc)
        cur = QTextCursor(blocks[0])
        cur.beginEditBlock()
        cur.setPosition(blocks[0].position())
        cur.setPosition(blocks[-1].position() + blocks[-1].length() - 1, QTextCursor.KeepAnchor)
        cur.removeSelectedText()
        for i, (_, fr_, bf) in enumerate(frags):
            if i:
                cur.insertBlock(bf)
            else:
                cur.setBlockFormat(bf)
            cur.insertFragment(fr_)
        cur.endEditBlock()

    def fill_layout(self, m):
        o = m.addMenu(_t("Orientation"))
        o.addAction(_t("Portrait"), lambda: self.set_page(landscape=False))
        o.addAction(_t("Landscape"), lambda: self.set_page(landscape=True))
        sz = m.addMenu(_t("Size"))
        for name in K.PAPERS:
            sz.addAction(name, lambda name=name: self.set_page(paper=name))
        mg = m.addMenu(_t("Margins"))
        for t, v in (("Normal (2.54 cm)", [1.0, 1.0, 1.0, 1.0]), ("Narrow (1.27 cm)", [0.5, 0.5, 0.5, 0.5]),
                     ("Moderate", [1.0, 0.75, 1.0, 0.75]), ("Wide", [1.0, 2.0, 1.0, 2.0])):
            mg.addAction(t, lambda v=v: self.set_page(margins=list(v)))
        mg.addAction(_t("Custom ..."), self.page_setup)
        m.addSeparator()
        pc = m.addMenu(_t("Page colour"))
        for t, c in (("White (none)", ""), ("Cream", "#FFF8E7"), ("Light grey", "#F2F2F2"), ("Light blue", "#EAF3FB"),
                     ("Light green", "#EEF7EE"), ("Light pink", "#FCEFF3")):
            pc.addAction(t, lambda c=c: self.set_page(color=c))
        pc.addAction(_t("Other colour ..."), self.page_colour_pick)
        wm = m.addMenu(_t("Watermark"))
        for t in ("DRAFT", "CONFIDENTIAL", "COPY", "SAMPLE", "DO NOT COPY"):
            wm.addAction(t, lambda t=t: self.set_page(watermark=t))
        wm.addAction(_t("Own text ..."), self.watermark_custom)
        wm.addAction(_t("Remove watermark"), lambda: self.set_page(watermark=""))
        self.fill_page_numbers(m.addMenu(_t("Page numbers")))

    def fill_page_numbers(self, m):
        m.addAction(_t("Bottom: Page 1 of 3"), lambda: self.page_numbers("footer", "Page {page} of {pages}"))
        m.addAction(_t("Bottom: 1"), lambda: self.page_numbers("footer", "{page}"))
        m.addAction(_t("Top: Page 1"), lambda: self.page_numbers("header", "Page {page}"))
        m.addAction(_t("Remove page numbers"), lambda: self.page_numbers(None, ""))

    def set_page(self, **kw):
        for k, v in kw.items():
            setattr(self.page, k, v)
        self.view.apply_page()
        self.view.paper.update()
        self.editor.document().setModified(True)
        self.update_stats()
        self.update_title()

    def page_colour_pick(self):
        c = QColorDialog.getColor(QColor(self.page.color or "#FFFFFF"), self, "Page colour")
        if c.isValid():
            self.set_page(color=c.name())

    def watermark_custom(self):
        t, ok = QInputDialog.getText(self, _t("Watermark"), "Text:", text=self.page.watermark or "")
        if ok:
            self.set_page(watermark=t.strip())

    def page_numbers(self, where, text):
        pg = self.page
        for k in ("header", "footer"):
            if "{page}" in getattr(pg, k):
                setattr(pg, k, "")
                setattr(pg, k + "_on", False)
        if where:
            setattr(pg, where, text)
            setattr(pg, where + "_on", True)
        self.set_page()

    def symbol_dialog(self):
        groups = [
            ("Common", "©®™§¶†‡•·…–—‰′″€£¥¢$°±×÷=≈≠≤≥∞√∑∏∫∂∆∇µΩπ½⅓⅔¼¾⅛¹²³⁴ⁿ"),
            ("Arrows", "←↑→↓↔↕⇐⇑⇒⇓⇔↖↗↘↙➔➜➤▲▼◀▶"),
            ("Shapes", "★☆✓✔✗✘☐☑☒●○◆◇■□▪▫♠♣♥♦☺☹♪♫☀☁☂☎✉✂✏"),
            ("Quotes", "«»‹›„“”‚‘’¿¡"),
            ("Greek", "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"),
            ("Letters", "ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÑÒÓÔÕÖØŒÙÚÛÜßàáâãäåæçèéêëìíîïñòóôõöøœùúûüÿ"),
        ]
        specials = [("Non-breaking space", "\u00A0"), ("En space", "\u2002"), ("Em space", "\u2003"),
                    ("En dash –", "–"), ("Em dash —", "—"), ("Non-breaking hyphen", "\u2011"), ("Soft hyphen", "\u00AD"),
                    ("Ellipsis …", "…"), ("Bullet •", "•")]
        from PySide6.QtWidgets import QGridLayout, QTabWidget
        d = QDialog(self)
        d.setWindowTitle(_t("Symbol"))
        v = QVBoxLayout(d)
        tabs = QTabWidget()
        for name, chars in groups:
            w = QWidget()
            g = QGridLayout(w)
            g.setSpacing(4)
            for i, ch in enumerate(chars):
                b = QPushButton(ch)
                b.setFixedSize(38, 34)
                b.setStyleSheet("font-size:16px; padding:0;")
                b.clicked.connect(lambda _=False, ch=ch: (self.editor.textCursor().insertText(ch), self.editor.setFocus()))
                g.addWidget(b, i // 12, i % 12)
            tabs.addTab(w, name)
        w = QWidget()
        g = QGridLayout(w)
        for i, (t, ch) in enumerate(specials):
            b = QPushButton(t)
            b.clicked.connect(lambda _=False, ch=ch: (self.editor.textCursor().insertText(ch), self.editor.setFocus()))
            g.addWidget(b, i // 2, i % 2)
        tabs.addTab(w, _t("Special characters"))
        v.addWidget(tabs)
        close = QPushButton(_t("Close"))
        close.clicked.connect(d.accept)
        v.addWidget(close, 0, Qt.AlignRight)
        d.exec()

    def paste_plain(self):
        t = QApplication.clipboard().text()
        if t:
            self.editor.textCursor().insertText(t)

    def drop_cap(self):
        """Word's drop cap as a big first letter (3 lines tall) at the start of the paragraph"""
        cur = self.editor.textCursor()
        b = cur.block()
        if not b.text().strip():
            return
        c = QTextCursor(b)
        c.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
        f = QTextCharFormat(c.charFormat())
        f.clearProperty(QTextFormat.FontPixelSize)            # a pixel size or a size step (markdown headings)
        f.clearProperty(QTextFormat.FontSizeAdjustment)       # would win over the point size
        size = c.charFormat().fontPointSize() or c.charFormat().font().pointSizeF() or 11
        big = c.charFormat().property(K.PROP_STYLE + 50)
        if big:                                     # second click: back to normal
            f.setFontPointSize(float(big))
            f.clearProperty(K.PROP_STYLE + 50)
            f.setFontWeight(QFont.Normal)
        else:
            f.setFontPointSize(size * 3)
            f.setProperty(K.PROP_STYLE + 50, size)
            f.setFontWeight(QFont.Bold)
        c.setCharFormat(f)

    def image_at(self, cur):
        """(position, QTextImageFormat) of a picture at / just before the cursor, or None"""
        doc = self.editor.document()
        for pos in (cur.position() - 1, cur.position()):
            if 0 <= pos < doc.characterCount() - 1:
                c = QTextCursor(doc)
                c.setPosition(pos)
                c.setPosition(pos + 1, QTextCursor.KeepAnchor)
                f = c.charFormat()
                if f.isImageFormat():
                    return (pos, f.toImageFormat())
        return None

    def _set_image(self, img, fmt):
        pos, _ = img
        c = QTextCursor(self.editor.document())
        c.setPosition(pos)
        c.setPosition(pos + 1, QTextCursor.KeepAnchor)
        c.setCharFormat(fmt)

    def _image_data(self, fmt):
        r = self.editor.document().resource(QTextDocument.ImageResource, QUrl(fmt.name()))
        if isinstance(r, QImage):
            return r
        try:
            q = QImage(r)
            if not q.isNull():
                return q
        except Exception:  # noqa: BLE001
            pass
        return QImage(fmt.name().replace("file://", ""))

    def picture_size(self, img, reset=False):
        pos, fmt = img
        q = self._image_data(fmt)
        nat_w = q.width() * K.dpi() / 96 if not q.isNull() else 300
        nat_h = q.height() * K.dpi() / 96 if not q.isNull() else 200
        f = QTextImageFormat(fmt)
        if reset:
            f.setWidth(nat_w)
            f.setHeight(nat_h)
        else:
            cur_w = fmt.width() or nat_w
            pct, ok = QInputDialog.getInt(self, _t("Picture size"), "Size in % of the original:",
                                          int(round(cur_w / nat_w * 100)), 5, 500)
            if not ok:
                return
            f.setWidth(nat_w * pct / 100)
            f.setHeight(nat_h * pct / 100)
        self._set_image(img, f)

    def picture_turn(self, img, how):
        from PySide6.QtGui import QTransform
        pos, fmt = img
        q = self._image_data(fmt)
        if q.isNull():
            return
        if how == "h":
            q2 = q.mirrored(True, False)
        elif how == "v":
            q2 = q.mirrored(False, True)
        else:
            q2 = q.transformed(QTransform().rotate(how))
        self._img_n = getattr(self, "_img_n", 0) + 1
        name = f"{fmt.name()}#t{self._img_n}"
        self.editor.document().addResource(QTextDocument.ImageResource, QUrl(name), q2)
        f = QTextImageFormat(fmt)
        f.setName(name)
        if how in (90, -90) and fmt.width() and fmt.height():
            f.setWidth(fmt.height())
            f.setHeight(fmt.width())
        self._set_image(img, f)

    def set_nav(self, on, remember=True):
        self.nav.setVisible(on)
        self.a_nav.setChecked(on)
        if remember:
            self._nav_closed = not on
        if on:
            self.refresh_nav()

    # ---- Word-like font tools (row 2)
    def set_case(self, how):
        fn = {"sentence": lambda t: t[:1].upper() + t[1:].lower(), "lower": str.lower, "upper": str.upper,
              "title": str.title, "toggle": str.swapcase}[how]
        cur = self.editor.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor)
            self.editor.setTextCursor(cur)
        if cur.hasSelection():
            self.change_case(fn)

    def text_effect(self, kind):
        def fx(f):
            cur = self.editor.currentCharFormat()
            if kind == "outline":
                on = cur.textOutline().style() == Qt.NoPen
                f.setTextOutline(QPen(cur.foreground().color() if cur.foreground().style() else QColor("#1B1040"), 0.7)
                                 if on else QPen(Qt.NoPen))
                if on:
                    f.setForeground(QColor("#FFFFFF"))
            elif kind == "smallcaps":
                f.setFontCapitalization(QFont.MixedCase if cur.fontCapitalization() == QFont.SmallCaps else QFont.SmallCaps)
            elif kind == "allcaps":
                f.setFontCapitalization(QFont.MixedCase if cur.fontCapitalization() == QFont.AllUppercase
                                        else QFont.AllUppercase)
            elif kind == "overline":
                f.setFontOverline(not cur.fontOverline())
            elif kind == "dunder":
                f.setUnderlineStyle(QTextCharFormat.NoUnderline if cur.underlineStyle() == QTextCharFormat.DashUnderline
                                    else QTextCharFormat.DashUnderline)
            elif kind == "wave":
                f.setUnderlineStyle(QTextCharFormat.NoUnderline if cur.underlineStyle() == QTextCharFormat.WaveUnderline
                                    else QTextCharFormat.WaveUnderline)
        self.merge_char(fx)

    def char_spacing(self, px):
        def sp(f):
            f.setFontLetterSpacingType(QFont.AbsoluteSpacing)
            f.setFontLetterSpacing(px)
        self.merge_char(sp)

    def toggle_painter(self, on):
        """Format painter (like Word): copy the format here, paint it on the next text you select"""
        if on:
            self.copy_format()
            self.editor.viewport().setCursor(Qt.CrossCursor)
        else:
            self.editor.viewport().setCursor(Qt.IBeamCursor)

    def _painter_release(self):
        if self.a_painter.isChecked() and self.editor.textCursor().hasSelection():
            self.paste_format()
            self.a_painter.setChecked(False)
            self.toggle_painter(False)

    def build_status(self):
        sb = self.statusBar()
        self.lbl_stats = QLabel("")
        self.lbl_page = QLabel("")
        sb.addWidget(self.lbl_page)
        sb.addWidget(self.lbl_stats, 1)
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(25, 300)
        self.zoom_slider.setValue(100)
        self.zoom_slider.setFixedWidth(150)
        self.zoom_slider.valueChanged.connect(self.zoom_to)
        self.lbl_zoom = QLabel("100 %")
        sb.addPermanentWidget(self.zoom_slider)
        sb.addPermanentWidget(self.lbl_zoom)
        self.view.zoomed.connect(lambda z: self.lbl_zoom.setText(f"{int(z * 100)} %"))

    def build_nav(self):
        self.nav = QWidget()                      # the OUTLINE panel, left of the page (a panel, not a dock)
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(230)
        self.nav.setStyleSheet("/*dg-keep*/ QWidget#nav{background:transparent; border-right:1px solid rgba(255,255,255,0.10);}"
                               " QLabel#navTitle{color:#BBA6CF; font-size:11px; font-weight:700; letter-spacing:1px;}"
                               " QListWidget{background:transparent; border:none; padding:0 8px; font-size:13px;}"
                               " QListWidget::item{color:#F3EAF7; padding:7px 6px; border-radius:8px;}"
                               " QListWidget::item:hover{background:rgba(255,255,255,0.06);}"
                               " QListWidget::item:selected{background:rgba(255,179,71,0.16); color:#FFD08A;}")
        self.nav.setAttribute(Qt.WA_StyledBackground, True)
        nv = QVBoxLayout(self.nav)
        nv.setContentsMargins(0, 12, 0, 8)
        nv.setSpacing(6)
        nh = QHBoxLayout()
        nh.setContentsMargins(16, 0, 10, 0)
        nt = QLabel(_t("OUTLINE"))
        nt.setObjectName("navTitle")
        nh.addWidget(nt, 1)
        nx = QToolButton()
        nx.setText("×")
        nx.setToolTip(_t("Hide the outline (Ctrl+F10)"))
        nx.setStyleSheet("/*dg-keep*/ QToolButton{border:none; color:#BBA6CF; font-size:16px; padding:0 4px;}"
                         " QToolButton:hover{color:#FFFFFF;}")
        nx.clicked.connect(lambda: self.set_nav(False))
        nh.addWidget(nx)
        nv.addLayout(nh)
        self.nav_list = QListWidget()
        self.nav_list.setIconSize(QSize(16, 16))
        self.nav_list.itemClicked.connect(self.goto_heading)
        nv.addWidget(self.nav_list, 1)
        self.body.insertWidget(0, self.nav)
        self.nav.hide()
        self.nav_timer = QTimer(self)
        self.nav_timer.setSingleShot(True)
        self.nav_timer.timeout.connect(self.refresh_nav)

    def connect_signals(self):
        self._rel = _Release(self._painter_release)       # format painter: paint when the mouse is let go
        self.editor.viewport().installEventFilter(self._rel)
        self.editor.cursorPositionChanged.connect(self.sync_ui)
        self.editor.selectionChanged.connect(self.sync_ui)
        self.editor.currentCharFormatChanged.connect(lambda f: self.sync_ui())
        self.editor.cursorPositionChanged.connect(lambda: QTimer.singleShot(0, self.view.ensure_cursor_visible))

    # ------------------------------------------------------------------ state
    # ---- spelling (English)
    def refresh_spelling(self):
        from PySide6.QtWidgets import QTextEdit
        hits = []
        sels = []
        if self.spell_on:
            self.speller.load()
            doc = self.editor.document()
            fmt = QTextCharFormat()
            fmt.setUnderlineStyle(QTextCharFormat.SpellCheckUnderline)
            fmt.setUnderlineColor(QColor("#D93025"))
            b = doc.begin()
            seen = {}
            while b.isValid():
                text = b.text()
                if text.strip() and K.block_style_name(b.blockFormat()) != "Code":
                    key = text
                    if key not in self._spell_cache:
                        self._spell_cache[key] = self.speller.check_text(text)
                    seen[key] = self._spell_cache[key]
                    for st, ln in seen[key]:
                        c = QTextCursor(b)
                        c.setPosition(b.position() + st)
                        c.setPosition(b.position() + st + ln, QTextCursor.KeepAnchor)
                        if c.charFormat().isAnchor():
                            continue
                        sel = QTextEdit.ExtraSelection()
                        sel.cursor = c
                        sel.format = fmt
                        sels.append(sel)
                        hits.append(b.position() + st)
                b = b.next()
            if len(self._spell_cache) > 5000:
                self._spell_cache = seen
        self._spell_hits = hits
        self.editor.setExtraSelections(sels)

    def misspelled_at(self, cur):
        b = cur.block()
        pos = cur.position() - b.position()
        for st, ln in self.speller.check_text(b.text()):
            if st <= pos <= st + ln:
                return b.text()[st:st + ln], b.position() + st, ln
        return None

    def replace_range(self, start, length, text):
        c = QTextCursor(self.editor.document())
        c.setPosition(start)
        c.setPosition(start + length, QTextCursor.KeepAnchor)
        fmt = c.charFormat()
        c.insertText(text, fmt)
        self.refresh_spelling()

    def spell_ignore(self, word, add):
        if add:
            self.speller.add_personal(word)
        else:
            self.speller.ignore.add(word.lower())
        self._spell_cache.clear()
        self.refresh_spelling()

    def toggle_spell(self):
        self.spell_on = self.a_spell.isChecked()
        self.refresh_spelling()
        self.statusBar().showMessage("Spell check " + ("on" if self.spell_on else "off"), 2500)

    def next_misspelling(self):
        if not self.spell_on:
            self.a_spell.setChecked(True)
            self.toggle_spell()
        pos = self.editor.textCursor().selectionEnd()
        nxt = next((h for h in sorted(self._spell_hits) if h >= pos), None)
        if nxt is None and self._spell_hits:
            nxt = min(self._spell_hits)
        if nxt is None:
            self.statusBar().showMessage("No spelling mistakes found.", 3000)
            return
        c = QTextCursor(self.editor.document())
        c.setPosition(nxt)
        c.select(QTextCursor.WordUnderCursor)
        self.editor.setTextCursor(c)
        self.view.ensure_cursor_visible()
        self.editor.setFocus()

    def on_changed(self):
        if self.spell_on:
            self.spell_timer.start(700)
        self.update_stats()
        if self.nav.isVisible():
            self.nav_timer.start(400)

    def update_title(self):
        if self.on_start():
            self.setWindowTitle(APP_NAME)
            return
        name = os.path.basename(self.path) if self.path else "Untitled"
        mod = "*" if self.editor.document().isModified() else ""
        self.setWindowTitle(f"{mod}{name} - {APP_NAME}")
        fr = getattr(self, "_dg_frame", None)
        if fr is not None:
            fr.set_subtitle(mod + name)
        if 0 <= self.cur_i < len(self.docs) and hasattr(self, "dtabs") and self.cur_i < self.dtabs.count():
            self._store()
            self.dtabs.setTabText(self.cur_i, self._tab_text(self.docs[self.cur_i]))
            self.dtabs.setTabToolTip(self.cur_i, self.path or "not saved yet")

    def update_stats(self):
        doc = self.editor.document()
        text = doc.toPlainText()
        words = len(re.findall(r"\S+", text))
        self.lbl_stats.setText(f"   {words} words   {max(0, len(text))} characters   {max(1, doc.pageCount())} page(s)")
        self.sync_page_label()

    def sync_page_label(self):
        _, ch = self.page.content_px()
        y = self.editor.cursorRect().top()
        self.lbl_page.setText(f"Page {int(y // max(1, ch)) + 1}")

    def sync_ui(self):
        if self._sync:
            return
        self._sync = True
        try:
            cur = self.editor.textCursor()
            f = cur.charFormat()
            self.a_bold.setChecked(f.fontWeight() >= 600)
            self.a_italic.setChecked(f.fontItalic())
            self.a_under.setChecked(f.fontUnderline())
            self.a_strike.setChecked(f.fontStrikeOut())
            va = f.verticalAlignment()
            self.a_sub.setChecked(va == QTextCharFormat.AlignSubScript)
            self.a_sup.setChecked(va == QTextCharFormat.AlignSuperScript)
            al = cur.blockFormat().alignment()
            self.a_center.setChecked(bool(al & Qt.AlignHCenter))
            self.a_right.setChecked(bool(al & Qt.AlignRight))
            self.a_just.setChecked(bool(al & Qt.AlignJustify))
            self.a_left.setChecked(not (al & (Qt.AlignHCenter | Qt.AlignRight | Qt.AlignJustify)))
            lst = cur.currentList()
            st = lst.format().style() if lst else None
            self.a_bullets.setChecked(st in (QTextListFormat.ListDisc, QTextListFormat.ListCircle, QTextListFormat.ListSquare))
            self.a_numbers.setChecked(st in (QTextListFormat.ListDecimal, QTextListFormat.ListLowerAlpha, QTextListFormat.ListUpperAlpha,
                                             QTextListFormat.ListLowerRoman, QTextListFormat.ListUpperRoman))
            self.style_box.setCurrentText(K.block_style_name(cur.blockFormat()))
            fam = K.char_family(f) or K.BODY_FAMILIES[0]
            self.font_box.setCurrentFont(QFont(fam))
            sz = f.fontPointSize() or 11
            self.size_box.setEditText(("%g" % sz))
            self.sync_page_label()
        finally:
            self._sync = False

    def zoom_to(self, pct):
        pct = max(25, min(300, int(pct)))
        self.view.set_zoom(pct / 100.0)
        if self.zoom_slider.value() != pct:
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setValue(pct)
            self.zoom_slider.blockSignals(False)

    # ------------------------------------------------------------------ formatting
    def merge_char(self, fn):
        cur = self.editor.textCursor()
        f = QTextCharFormat()
        fn(f)
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor) if False else None
            self.editor.mergeCurrentCharFormat(f)
        else:
            cur.mergeCharFormat(f)
            self.editor.mergeCurrentCharFormat(f)
            if f.hasProperty(QTextFormat.FontPointSize):   # a size step (markdown headings) would win: remove it
                self._drop_size_steps(cur.selectionStart(), cur.selectionEnd())
        self.editor.setFocus()

    def _drop_size_steps(self, a, z):
        doc = self.editor.document()
        todo = []                                   # collect first, change after (changing merges fragments)
        b = doc.findBlock(a)
        while b.isValid() and b.position() < z:
            it = b.begin()
            while not it.atEnd():
                frag = it.fragment()
                fa, fz = max(a, frag.position()), min(z, frag.position() + frag.length())
                cf = frag.charFormat()
                if fz > fa and cf.hasProperty(QTextFormat.FontSizeAdjustment):
                    cf.clearProperty(QTextFormat.FontSizeAdjustment)
                    todo.append((fa, fz, cf))
                it += 1
            b = b.next()
        for fa, fz, cf in todo:
            c = QTextCursor(doc)
            c.setPosition(fa)
            c.setPosition(fz, QTextCursor.KeepAnchor)
            c.setCharFormat(cf)

    def toggle_char(self, what):
        cur = self.editor.textCursor()
        f = cur.charFormat()
        if what == "b":
            on = f.fontWeight() < 600
            self.merge_char(lambda x: x.setFontWeight(700 if on else 400))
        elif what == "i":
            self.merge_char(lambda x, on=not f.fontItalic(): x.setFontItalic(on))
        elif what == "u":
            self.merge_char(lambda x, on=not f.fontUnderline(): x.setFontUnderline(on))
        elif what == "s":
            self.merge_char(lambda x, on=not f.fontStrikeOut(): x.setFontStrikeOut(on))

    def set_valign(self, va):
        cur = self.editor.textCursor()
        now = cur.charFormat().verticalAlignment()
        self.merge_char(lambda f: f.setVerticalAlignment(QTextCharFormat.AlignNormal if now == va else va))

    def bump_size(self, d):
        cur = self.editor.textCursor()
        sz = cur.charFormat().fontPointSize() or 11
        steps = SIZES
        if d > 0:
            new = next((v for v in steps if v > sz + 0.01), sz + 2)
        else:
            new = next((v for v in reversed(steps) if v < sz - 0.01), max(1, sz - 1))
        self.merge_char(lambda f: f.setFontPointSize(float(new)))

    def copy_format(self):
        cur = self.editor.textCursor()
        self._fmt_clip = (QTextCharFormat(cur.charFormat()), QTextBlockFormat(cur.blockFormat()))
        self.statusBar().showMessage("Format copied - select text and use Paste format (Ctrl+Shift+V)", 4000)

    def paste_format(self):
        if not getattr(self, "_fmt_clip", None):
            return
        cf, bf = self._fmt_clip
        cf = QTextCharFormat(cf)
        cf.setAnchor(False)
        cf.setAnchorHref("")
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        if cur.hasSelection():
            cur.setCharFormat(cf)
        else:
            self.editor.setCurrentCharFormat(cf)
        for b in self.selected_blocks():
            c = QTextCursor(b)
            nb = QTextBlockFormat(b.blockFormat())
            nb.setAlignment(bf.alignment())
            nb.setTopMargin(bf.topMargin())
            nb.setBottomMargin(bf.bottomMargin())
            c.setBlockFormat(nb)
        cur.endEditBlock()

    def change_case(self, fn):
        cur = self.editor.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor)
        if not cur.hasSelection():
            return
        start, end = sorted((cur.position(), cur.anchor()))
        doc = self.editor.document()
        cur.beginEditBlock()
        # keep the character formats: replace run by run
        c = QTextCursor(doc)
        for b in self.selected_blocks():
            it = b.begin()
            runs = []
            while not it.atEnd():
                fr = it.fragment()
                it += 1
                a, z = max(start, fr.position()), min(end, fr.position() + fr.length())
                if z > a and not fr.charFormat().isImageFormat():
                    runs.append((a, z, fr.charFormat()))
            for a, z, f in reversed(runs):
                c.setPosition(a)
                c.setPosition(z, QTextCursor.KeepAnchor)
                c.insertText(fn(c.selectedText()), f)
        cur.endEditBlock()

    def cycle_case(self):
        """Shift+F3 like Word: lowercase -> UPPERCASE -> Title Case -> lowercase"""
        cur = self.editor.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor)
            self.editor.setTextCursor(cur)
        t = cur.selectedText()
        if not t:
            return
        if t == t.lower():
            fn = str.upper
        elif t == t.upper():
            fn = str.title
        else:
            fn = str.lower
        a, z = cur.anchor(), cur.position()
        self.change_case(fn)
        c = self.editor.textCursor()
        c.setPosition(a)
        c.setPosition(z, QTextCursor.KeepAnchor)
        self.editor.setTextCursor(c)

    def step_point(self, d):
        """Ctrl+] / Ctrl+[ like Word: the font one point bigger / smaller"""
        size = self.editor.currentCharFormat().fontPointSize() or 11
        v = max(1.0, min(400.0, size + d))
        self.merge_char(lambda f: f.setFontPointSize(v))

    def font_dialog(self):
        from PySide6.QtWidgets import QFontDialog
        f = self.editor.currentCharFormat().font()
        ok, font = QFontDialog.getFont(f, self, "Font")
        if isinstance(ok, QFont):                    # PySide returns (font, ok) or (ok, font) depending on version
            ok, font = font, ok
        if ok:
            self.merge_char(lambda cf: cf.setFont(font))

    def insert_toc(self):
        """Insert > Table of contents: the headings of the document, indented by level"""
        items = []
        b = self.editor.document().begin()
        while b.isValid():
            lvl = b.blockFormat().headingLevel()
            if lvl and b.text().strip():
                items.append((lvl, b.text().strip()))
            b = b.next()
        if not items:
            QMessageBox.information(self, APP_NAME, "There are no headings yet.\n\nGive titles a heading style first (Ctrl+Alt+1, 2 or 3).")
            return
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        cur.insertBlock()
        self.editor.setTextCursor(cur)
        self.apply_style("Normal")
        cur = self.editor.textCursor()
        tf = QTextCharFormat()
        tf.setFontWeight(QFont.Bold)
        tf.setFontPointSize(16)
        tf.setForeground(QColor("#8A2150"))
        cur.insertText("Contents", tf)            # not a heading itself, so it is not listed in the contents
        for lvl, text in items:
            cur.insertBlock()
            self.editor.setTextCursor(cur)
            self.apply_style("Normal")
            cur = self.editor.textCursor()
            bf = cur.blockFormat()
            bf.setLeftMargin(18 * (lvl - 1))
            bf.setBottomMargin(2)
            cur.setBlockFormat(bf)
            cf = QTextCharFormat()
            cf.setFontWeight(QFont.Bold if lvl == 1 else QFont.Normal)
            cur.insertText(text, cf)
        cur.insertBlock()
        self.editor.setTextCursor(cur)
        self.apply_style("Normal")
        cur.endEditBlock()

    def toggle_marks(self):
        doc = self.editor.document()
        o = doc.defaultTextOption()
        from PySide6.QtGui import QTextOption
        fl = o.flags()
        flag = QTextOption.ShowTabsAndSpaces | QTextOption.ShowLineAndParagraphSeparators
        o.setFlags(fl | flag if self.a_marks.isChecked() else fl & ~flag)
        doc.setDefaultTextOption(o)

    def word_count(self):
        doc = self.editor.document()
        t = doc.toPlainText()
        cur = self.editor.textCursor()
        sel = cur.selectedText()
        words = len(re.findall(r"\S+", t))
        QMessageBox.information(self, _t("Word count"), f"Pages: {max(1, doc.pageCount())}\nWords: {words}\nCharacters (with spaces): {len(t)}\n"
                                f"Characters (no spaces): {len(re.sub(r'\s', '', t))}\nParagraphs: {doc.blockCount()}"
                                + (f"\n\nSelection: {len(re.findall(r'\S+', sel))} words" if sel else ""))

    def set_size(self, text):
        try:
            v = float(text)
        except ValueError:
            return
        if 1 <= v <= 400:
            self.merge_char(lambda f: f.setFontPointSize(v))

    def pick_color(self):
        c = QColorDialog.getColor(QColor("#000000"), self, "Text color")
        if c.isValid():
            self.merge_char(lambda f: f.setForeground(c))

    def pick_highlight(self):
        c = QColorDialog.getColor(QColor("#FFE66B"), self, "Highlight color (cancel to remove)")
        if c.isValid():
            self.merge_char(lambda f: f.setBackground(c))
        else:
            self.merge_char(lambda f: f.setBackground(Qt.transparent))
            cur = self.editor.textCursor()
            if cur.hasSelection():
                cf = QTextCharFormat()
                cf.clearBackground()
                cur.mergeCharFormat(cf)

    def align(self, a):
        self.editor.setAlignment(a)
        self.sync_ui()
        self.editor.setFocus()

    def selected_blocks(self):
        cur = self.editor.textCursor()
        doc = self.editor.document()
        start, end = sorted((cur.position(), cur.anchor()))
        b = doc.findBlock(start)
        out = []
        while b.isValid() and b.position() <= end:
            out.append(b)
            b = b.next()
        return out

    def apply_style(self, name):
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        pr = K.PRESETS[name]
        for b in self.selected_blocks():
            c = QTextCursor(b)
            old = b.blockFormat()
            nf = self.preset_block(name)
            nf.setAlignment(old.alignment())
            if b.textList() is not None:
                nf.setLeftMargin(old.leftMargin())
            c.setBlockFormat(nf)
            c.select(QTextCursor.BlockUnderCursor) if False else None
            c.setPosition(b.position())
            c.setPosition(b.position() + max(0, b.length() - 1), QTextCursor.KeepAnchor)
            cf = self.preset_char(name)
            # keep character-level family / size choices of body text only for Normal
            c.mergeCharFormat(cf)
            c.setBlockCharFormat(cf)
        cur.endEditBlock()
        self.editor.setFocus()
        self.refresh_nav()

    def clear_format(self):
        cur = self.editor.textCursor()
        if cur.hasSelection():
            cur.beginEditBlock()
            sel = QTextCursor(cur)
            start, end = sorted((cur.position(), cur.anchor()))
            doc = self.editor.document()
            for b in self.selected_blocks():
                name = K.block_style_name(b.blockFormat())
                c = QTextCursor(doc)
                c.setPosition(max(start, b.position()))
                c.setPosition(min(end, b.position() + b.length() - 1), QTextCursor.KeepAnchor)
                c.setCharFormat(self.preset_char(name))
            cur.endEditBlock()
        else:
            self.editor.setCurrentCharFormat(self.preset_char(K.block_style_name(cur.blockFormat())))
        self.editor.setFocus()

    def line_spacing(self, v):
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        for b in self.selected_blocks():
            c = QTextCursor(b)
            bf = b.blockFormat()
            bf.setLineHeight(v * 100.0, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            c.setBlockFormat(bf)
        cur.endEditBlock()

    def para_space(self, before):
        cur = self.editor.textCursor()
        bf = cur.blockFormat()
        v, ok = QInputDialog.getDouble(self, _t("Paragraph spacing"), "Points " + ("before" if before else "after") + " the paragraph:",
                                       K.px_pt(bf.topMargin() if before else bf.bottomMargin()), 0, 200, 1)
        if not ok:
            return
        cur.beginEditBlock()
        for b in self.selected_blocks():
            c = QTextCursor(b)
            f = b.blockFormat()
            (f.setTopMargin if before else f.setBottomMargin)(K.pt_px(v))
            c.setBlockFormat(f)
        cur.endEditBlock()

    def toggle_list(self, style):
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        cur_list = cur.currentList()
        same = cur_list is not None and (style is None or cur_list.format().style() == style)
        made = None
        for b in self.selected_blocks():
            c = QTextCursor(b)
            lst = b.textList()
            if same or style is None:
                if lst is not None:
                    lst.remove(b)
                    bf = c.blockFormat()
                    bf.setIndent(0)
                    bf.setLeftMargin(0)
                    bf.setTextIndent(0)
                    c.setBlockFormat(bf)
            else:
                if made is not None and (lst is None or lst is not made):   # one list for all selected lines: 1. 2. 3.
                    if lst is not None:
                        lst.remove(b)
                    made.add(b)
                    continue
                lf = QTextListFormat()
                lf.setStyle(style)
                lf.setIndent(lst.format().indent() if lst is not None else 1)
                made = c.createList(lf)
        cur.endEditBlock()
        self.sync_ui()
        self.editor.setFocus()

    def change_indent(self, d):
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        for b in self.selected_blocks():
            c = QTextCursor(b)
            lst = b.textList()
            if lst is not None:
                lf = lst.format()
                lvl = max(1, min(9, lf.indent() + d))
                if lvl == lf.indent():
                    continue
                nf = QTextListFormat(lf)
                nf.setIndent(lvl)
                nf.setStyle(self._level_style(lf.style(), lvl))
                # join the list of that level just above (numbering goes on: 1. a. b. 2.)
                prev = b.previous()
                target = None
                while prev.isValid() and prev.textList() is not None:
                    pl = prev.textList()
                    if pl.format().indent() == lvl:
                        target = pl
                        break
                    if pl.format().indent() < lvl:
                        break
                    prev = prev.previous()
                if target is not None:
                    lst.remove(b)
                    target.add(b)
                else:
                    c.createList(nf)
            else:
                bf = b.blockFormat()
                bf.setLeftMargin(max(0.0, bf.leftMargin() + d * K.pt_px(36)))
                c.setBlockFormat(bf)
        cur.endEditBlock()
        self.sync_ui()

    # ------------------------------------------------------------------ insert
    def insert_qimage(self, img, name=None):
        if img.isNull():
            return
        cw, _ = self.page.content_px()
        w = img.width() * K.dpi() / 96.0
        h = img.height() * K.dpi() / 96.0
        if w > cw:
            h, w = h * cw / w, cw
        res = name or f"img{id(img)}_{self.editor.document().revision()}"
        self.editor.document().addResource(QTextDocument.ImageResource, QUrl(res), img)
        from PySide6.QtGui import QTextImageFormat
        f = QTextImageFormat()
        f.setName(res)
        f.setWidth(w)
        f.setHeight(h)
        self.editor.textCursor().insertImage(f)

    def insert_image(self):
        path, _ = QFileDialog.getOpenFileName(self, _t("Insert picture"), "", "Pictures (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.svg);;All files (*)")
        if path:
            img = QImage(path)
            if img.isNull():
                QMessageBox.warning(self, APP_NAME, "This picture could not be opened.")
                return
            self.insert_qimage(img)

    def insert_table(self):
        d = QDialog(self)
        d.setWindowTitle(_t("Insert table"))
        f = QFormLayout(d)
        r, c = QSpinBox(), QSpinBox()
        r.setRange(1, 100)
        c.setRange(1, 20)
        r.setValue(3)
        c.setValue(3)
        bd = QCheckBox(_t("Borders"))
        bd.setChecked(True)
        f.addRow("Rows", r)
        f.addRow("Columns", c)
        f.addRow(bd)
        ok = ui.primary(QPushButton(_t("Insert")))
        ok.clicked.connect(d.accept)
        f.addRow(ok)
        if d.exec() != QDialog.Accepted:
            return
        self.make_table(r.value(), c.value(), bd.isChecked())

    def make_table(self, rows, cols, border=True):
        tf = QTextTableFormat()
        tf.setBorder(1 if border else 0)
        if border:
            tf.setBorderBrush(QColor("#808080"))
        tf.setCellPadding(4)
        tf.setCellSpacing(0)
        tf.setBorderCollapse(True)
        tf.setWidth(QTextLength(QTextLength.PercentageLength, 100))
        tf.setColumnWidthConstraints([QTextLength(QTextLength.PercentageLength, 100.0 / cols)] * cols)
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        if cur.block().text():
            cur.insertBlock()
        t = cur.insertTable(rows, cols, tf)
        cur.endEditBlock()
        # a paragraph must remain after the table
        last = QTextCursor(self.editor.document())
        last.movePosition(QTextCursor.End)
        if last.currentTable() is not None:
            last.insertBlock()
        c2 = t.cellAt(0, 0).firstCursorPosition()
        self.editor.setTextCursor(c2)

    def table_op(self, op):
        cur = self.editor.textCursor()
        t = cur.currentTable()
        if t is None:
            self.statusBar().showMessage("Put the cursor inside a table first.", 3000)
            return
        cell = t.cellAt(cur)
        r, c = cell.row(), cell.column()
        if op == "row_above":
            t.insertRows(r, 1)
        elif op == "row_below":
            t.insertRows(r + cell.rowSpan(), 1)
        elif op == "col_left":
            t.insertColumns(c, 1)
        elif op == "col_right":
            t.insertColumns(c + cell.columnSpan(), 1)
        elif op == "del_row":
            if t.rows() > 1:
                t.removeRows(r, 1)
            else:
                self.table_op("del_table")
        elif op == "del_col":
            if t.columns() > 1:
                t.removeColumns(c, 1)
            else:
                self.table_op("del_table")
        elif op == "del_table":
            start = t.firstPosition() - 1
            end = t.lastPosition() + 1
            dc = QTextCursor(self.editor.document())
            dc.setPosition(start)
            dc.setPosition(end, QTextCursor.KeepAnchor)
            dc.removeSelectedText()
        elif op == "merge":
            if cur.hasSelection():
                t.mergeCells(cur)
        elif op == "split":
            if cell.rowSpan() > 1 or cell.columnSpan() > 1:
                t.splitCell(r, c, 1, 1)
        elif op == "borders":
            f = t.format()
            f.setBorder(0 if f.border() > 0 else 1)
            f.setBorderBrush(QColor("#808080"))
            t.setFormat(f)
        elif op == "shade":
            col = QColorDialog.getColor(QColor("#EFE7F5"), self, "Cell shading")
            if col.isValid():
                cells = [cell]
                if cur.hasSelection():
                    r0, c0, nr, nc = cur.selectedTableCells()
                    cells = [t.cellAt(rr, cc) for rr in range(r0, r0 + nr) for cc in range(c0, c0 + nc)]
                for ce in cells:
                    cf = ce.format().toTableCellFormat()
                    cf.setBackground(col)
                    ce.setFormat(cf)

    def insert_link(self):
        cur = self.editor.textCursor()
        sel = cur.selectedText()
        url, ok = QInputDialog.getText(self, _t("Link"), "Address (https://...):", text=cur.charFormat().anchorHref() if cur.charFormat().isAnchor() else "https://")
        if not ok:
            return
        if not url.strip() or url.strip() == "https://":
            f = QTextCharFormat()
            f.setAnchor(False)
            f.setFontUnderline(False)
            f.setForeground(QColor("black"))
            cur.mergeCharFormat(f)
            return
        f = QTextCharFormat()
        f.setAnchor(True)
        f.setAnchorHref(url.strip())
        f.setFontUnderline(True)
        f.setForeground(QColor("#0563C1"))
        if cur.hasSelection():
            cur.mergeCharFormat(f)
        else:
            cur.insertText(url.strip(), f)
            cur.insertText(" ", QTextCharFormat())

    def insert_break(self):
        cur = self.editor.textCursor()
        cur.insertBlock()
        bf = cur.blockFormat()
        bf.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
        cur.setBlockFormat(bf)

    def insert_hr(self):
        cur = self.editor.textCursor()
        cur.insertHtml("<hr>")

    def insert_date(self):
        self.editor.textCursor().insertText(datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))

    # ------------------------------------------------------------------ find / nav
    def show_find(self, replace):
        if self.find_dlg is None:
            self.find_dlg = FindReplace(self)
        sel = self.editor.textCursor().selectedText()
        if sel:
            self.find_dlg.find.setText(sel)
        self.find_dlg.show()
        self.find_dlg.raise_()
        self.find_dlg.find.setFocus()
        self.find_dlg.find.selectAll()

    def refresh_nav(self):
        self.nav_list.clear()
        b = self.editor.document().begin()
        while b.isValid():
            lvl = b.blockFormat().headingLevel()
            if lvl and b.text().strip():
                it = QListWidgetItem("  " * max(0, lvl - 2) + b.text().strip()[:80])
                if self._dgf is not None:
                    it.setIcon(self._dgf.stroke_icon("M5 5h14M12 5v14" if lvl == 1 else
                                                     "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
                                                     16, "#FFD08A" if lvl == 1 else "#C9B6DA", 1.8))
                it.setData(Qt.UserRole, b.position())
                self.nav_list.addItem(it)
            b = b.next()

    def goto_heading(self, item):
        c = self.editor.textCursor()
        c.setPosition(item.data(Qt.UserRole))
        self.editor.setTextCursor(c)
        self.view.ensure_cursor_visible()
        self.editor.setFocus()

    # ------------------------------------------------------------------ files
    def maybe_save(self):
        if not self.editor.document().isModified():
            return True
        r = QMessageBox.question(self, APP_NAME, "Save changes to this document first?", QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Cancel:
            return False
        if r == QMessageBox.Save:
            return self.file_save()
        return True

    def file_new(self):
        self.start_new()                 # a new tab (the open documents stay open)

    def file_open(self):
        d = office.OpenDialog(self, SLUG, OPEN_FILTER)
        if d.exec() == QDialog.Accepted and d.path:
            self.open_path(d.path)

    def open_path(self, path):
        ext = os.path.splitext(path)[1].lower()
        for i, d in enumerate(self.docs):              # already open: show its tab
            if d.get("path") and os.path.abspath(d["path"]) == os.path.abspath(path) and i != self.cur_i:
                self.dtabs.setCurrentIndex(i)
                self.show_editor()
                return
        prev_i = self.cur_i
        if self._in_use():
            self._new_slot()
        try:
            if ext == ".docx":
                doc, page = docx.read_docx(path)
                self.page = page
            elif ext == ".odt":
                doc, page = odt.read_odt(path)
                self.page = page
            elif ext == ".ddoc":
                doc, page = ddoc.read_ddoc(path)
                self.page = page
            else:
                doc = QTextDocument()
                doc.setDefaultFont(K.body_font(11))
                with open(path, "rb") as fh:
                    raw = fh.read()
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw.decode("latin-1")
                if ext in (".html", ".htm"):
                    doc.setBaseUrl(QUrl.fromLocalFile(os.path.dirname(path) + "/"))
                    doc.setHtml(text)
                elif ext in (".md", ".markdown"):
                    doc.setMarkdown(text)
                else:
                    doc.setPlainText(text)
                self.page = K.Page()
            doc.setDefaultFont(K.body_font(11))
        except Exception as e:  # noqa
            QMessageBox.warning(self, APP_NAME, f"This file could not be opened.\n\n{e}")
            if self.cur_i != prev_i and self.docs[self.cur_i]["doc"] is None:
                self._drop_slot(self.cur_i, prev_i)
            return
        self.path = path if ext in (".docx", ".ddoc", ".odt", ".html", ".htm", ".md", ".markdown", ".txt") else None
        self.meta = {"title": "", "author": ""}
        self.set_doc(doc)
        doc.setModified(False)
        self.view.apply_page()
        self.initial_zoom()
        self.show_editor()
        self.refresh_nav()
        self.spell_timer.start(300)
        ui.add_recent(SLUG, path)
        self.statusBar().showMessage("Opened " + os.path.basename(path), 4000)
        fams = self.fonts_used(doc)
        if any(not ui.font_installed(x) for x in fams):
            QTimer.singleShot(150, lambda: ui.note_missing_fonts(self, fams))

    @staticmethod
    def fonts_used(doc):
        """every font family the document's text asks for"""
        fams = set()
        # the document's own list of formats (walking the text fragments with the block iterator crashes PySide6 6.10)
        for f in doc.allFormats():
            if not f.isCharFormat():
                continue
            cf = f.toCharFormat()
            fl = cf.fontFamilies()
            if fl:
                fams.add(str(fl[0]))
        return fams

    def file_save(self):
        if not self.path or os.path.splitext(self.path)[1].lower() not in (".docx", ".ddoc", ".html", ".md", ".txt", ".odt"):
            return self.file_save_as()
        return self.write_to(self.path)

    def file_save_as(self):
        path, flt = QFileDialog.getSaveFileName(self, _t("Save as"), self.path or "Untitled.docx",
                                                "Word document (*.docx);;Digonto document (*.ddoc);;OpenDocument text (*.odt);;Web page (*.html);;Markdown (*.md);;Text (*.txt);;PDF (*.pdf)")
        if not path:
            return False
        ext = os.path.splitext(path)[1].lower()
        if not ext:
            ext = {"docx": ".docx", "ddoc": ".ddoc", "odt": ".odt", "html": ".html", "md": ".md", "txt": ".txt", "pdf": ".pdf"}.get(flt.split("*.")[1].split(")")[0], ".docx")
            path += ext
        if ext == ".pdf":
            return self.write_pdf(path)
        ok = self.write_to(path)
        if ok and ext in (".docx", ".ddoc", ".html", ".md", ".txt", ".odt"):
            self.path = path
            self.update_title()
        return ok

    def write_to(self, path):
        ext = os.path.splitext(path)[1].lower()
        doc = self.editor.document()
        try:
            if ext == ".docx":
                docx.write_docx(doc, path, self.page, self.meta)
            elif ext == ".ddoc":
                ddoc.write_ddoc(doc, path, self.page, self.meta)
            elif ext == ".odt":
                w = QTextDocumentWriter(path, b"odf")
                if not w.write(doc):
                    raise OSError("Qt could not write ODT")
            elif ext in (".html", ".htm"):
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(doc.toHtml())
            elif ext in (".md", ".markdown"):
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(doc.toMarkdown())
            elif ext == ".pdf":
                return self.write_pdf(path)
            else:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(doc.toPlainText())
        except Exception as e:  # noqa
            QMessageBox.warning(self, APP_NAME, f"The file could not be saved.\n\n{e}")
            return False
        if ext in (".docx", ".ddoc", ".html", ".htm", ".md", ".markdown", ".txt", ".odt"):
            doc.setModified(False)
        ui.add_recent(SLUG, path)
        self.statusBar().showMessage("Saved " + os.path.basename(path), 4000)
        if ext in (".html", ".md", ".txt"):
            self.statusBar().showMessage("Saved " + os.path.basename(path) + " (this format keeps less layout than DOCX)", 6000)
        return True

    # ------------------------------------------------------------------ pdf / print
    def paint_pages(self, device, resolution):
        """draw every page on a QPagedPaintDevice: same layout as on screen, margins and header / footer per page"""
        doc = self.editor.document()
        pg = self.page
        cw, ch = pg.content_px()
        t, r, b, l = [m * resolution for m in pg.margins]
        scale = resolution / K.dpi()
        n = max(1, doc.pageCount())
        painter = QPainter(device)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pw_in, ph_in = pg.size_in()
        for i in range(n):
            if i > 0:
                device.newPage()
            if pg.color:
                painter.fillRect(QRectF(0, 0, pw_in * resolution, ph_in * resolution), QColor(pg.color))
            if pg.watermark:
                K.draw_watermark(painter, pg.watermark, pw_in * resolution / 2, ph_in * resolution / 2, pw_in * resolution * 0.8)
            painter.save()
            painter.translate(l, t)
            painter.scale(scale, scale)
            painter.setClipRect(QRectF(0, 0, cw, ch))
            painter.translate(0, -i * ch)
            # draw with a light-paper palette: the app's dark theme must not turn the printed text light
            from PySide6.QtGui import QAbstractTextDocumentLayout, QPalette
            ctx = QAbstractTextDocumentLayout.PaintContext()
            pal = QPalette()
            pal.setColor(QPalette.Text, QColor("#000000"))
            pal.setColor(QPalette.WindowText, QColor("#000000"))
            ctx.palette = pal
            ctx.clip = QRectF(0, i * ch, cw, ch)
            doc.documentLayout().draw(painter, ctx)
            K.draw_borders(painter, doc, i * ch, (i + 1) * ch)
            painter.restore()
            f = K.body_font(9)
            painter.setFont(f)
            painter.setPen(QColor("#555555"))
            if pg.header_on and pg.header:
                painter.drawText(QRectF(l, 0, pw_in * resolution - l - r, t * 0.8), Qt.AlignCenter | Qt.AlignBottom, pg.header.replace("{page}", str(i + 1)).replace("{pages}", str(n)))
            if pg.footer_on and pg.footer:
                painter.drawText(QRectF(l, ph_in * resolution - b * 0.8, pw_in * resolution - l - r, b * 0.8), Qt.AlignCenter | Qt.AlignTop,
                                 pg.footer.replace("{page}", str(i + 1)).replace("{pages}", str(n)))
        painter.end()

    def write_pdf(self, path):
        try:
            w = QPdfWriter(path)
            pw, ph = self.page.size_in()
            w.setPageSize(QPageSize(QSizeF(pw * 25.4, ph * 25.4), QPageSize.Millimeter))
            w.setPageMargins(QMarginsF(0, 0, 0, 0))
            w.setResolution(600)
            w.setTitle(self.meta.get("title") or os.path.basename(path))
            self.paint_pages(w, 600)
        except Exception as e:  # noqa
            QMessageBox.warning(self, APP_NAME, f"The PDF could not be written.\n\n{e}")
            return False
        self.statusBar().showMessage("PDF written: " + os.path.basename(path), 5000)
        return True

    def export_pdf(self):
        base = os.path.splitext(self.path)[0] + ".pdf" if self.path else "Untitled.pdf"
        path, _ = QFileDialog.getSaveFileName(self, _t("Export PDF"), base, "PDF (*.pdf)")
        if path:
            self.write_pdf(path if path.lower().endswith(".pdf") else path + ".pdf")

    def print_doc(self):
        try:
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        except ImportError:
            QMessageBox.information(self, APP_NAME, "Printing is not available here. Export a PDF and print that.")
            return
        pr = QPrinter(QPrinter.HighResolution)
        pw, ph = self.page.size_in()
        pr.setPageSize(QPageSize(QSizeF(pw * 25.4, ph * 25.4), QPageSize.Millimeter))
        pr.setPageMargins(QMarginsF(0, 0, 0, 0))
        dlg = QPrintDialog(pr, self)
        if dlg.exec() == QDialog.Accepted:
            self.paint_pages(pr, pr.resolution())

    # ------------------------------------------------------------------ misc
    def page_setup(self):
        d = PageSetup(self)
        if d.exec() == QDialog.Accepted:
            d.apply(self.page)
            self.view.apply_page()
            self.editor.document().setModified(True)
            self.update_stats()
            self.update_title()

    def doc_props(self):
        t, ok = QInputDialog.getText(self, _t("Document title"), "Title:", text=self.meta.get("title", ""))
        if ok:
            self.meta["title"] = t
            a, ok2 = QInputDialog.getText(self, _t("Author"), "Author:", text=self.meta.get("author", ""))
            if ok2:
                self.meta["author"] = a

    def about(self):
        QMessageBox.about(self, "About " + APP_NAME,
                          f"<b>{APP_NAME}</b> {VERSION}<br>Word processor: opens and saves DOCX and ODT, saves HTML, Markdown, text and PDF.<br><br>"
                          "Layout: the sheet on screen is one continuous page with dashed page-break lines. Margins, headers and footers are applied per page in "
                          "PDF, print and DOCX.<br>Spell check: English only.")

    def closeEvent(self, e):
        for i in range(len(self.docs)):
            d = self.docs[i]
            if d.get("doc") is not None and d["doc"].isModified():
                self.dtabs.setCurrentIndex(i)
                if not self.maybe_save():
                    e.ignore()
                    return
        e.accept()
        ui.force_exit_soon()


def main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    ui.mac_app_name(APP_NAME)
    app = QApplication(sys.argv)
    if ui.forward_to_running(SLUG, sys.argv[1:]):
        os._exit(0)
    ui.setup_app(app, APP_NAME, SLUG, ui.app_icon(HERE, SLUG), theme=True)
    path = next((a for a in sys.argv[1:] if os.path.isfile(a)), None)
    w = WriteWindow(path)
    w.show()
    _extra = []

    def _new_window(p):
        if p:                               # a file from the desktop: a new tab in the open window (like PDF)
            w.open_path(p)
            w.raise_()
            w.activateWindow()
            return w
        x = WriteWindow(p)
        x.show()
        _extra.append(x)
        return x
    ui.serve_single(SLUG, w, _new_window)
    os._exit(app.exec())


if __name__ == "__main__":
    main()
