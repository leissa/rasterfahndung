#!/usr/bin/env python3
"""Lauschangriff, the music and sound effect editor.

A tracker for the songs in assets/songs/ and the sound effects in assets/sounds.effects; tools/c64song.py describes both
and has everything that is not a window.
What it plays is src/player.acme, the game's own player, in an emulator with reSID (tools/sidemu.py): every edit goes to
the player while it runs, and what one hears is what the game will sound like.

Three parts show the same position of a tune:

  arrangement   which pattern each track plays when; blocks are entries of the order lists
  pattern       the rows of all tracks side by side, straight through the tune; editing a row edits its pattern,
                wherever else that is played
  sound         the instrument, its wave, pulse and filter programs as text, a step a line

The switch in the toolbar shows and plays the version for two SIDs or the one for a single SID.
Its voices follow three of the six tracks, until one gets an order list of its own: the arrangement's menu.

  tools/lauschangriff.py [song]
"""
import argparse
import bisect
import html
import os
import re
import sys

from PySide6.QtCore import QPointF, QProcess, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPen, QPolygonF, QTextCharFormat,
                           QTextCursor, QUndoCommand)
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider,
                               QSpinBox, QSplitter, QTabWidget, QTextBrowser, QTextEdit, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c64song
import sidemu
import songaudio
import songbackup
import songplay
import songscore
import songsheet
from c64area import FormatError
from c64song import (ABSOLUTE, FIRST, KINDS, LAST, NONE, NOTES, OFF, ON, PROGRAM_FX, REST_ROW, Instrument, Pattern,
                     Program, Song, Track, Tune, clone, fx_text, note_name, parse_fx)
from editorkit import EditorWindow

PANE, LINE = QColor(24, 25, 29), QColor(58, 60, 68)
BEAT, BAR = QColor(33, 35, 41), QColor(42, 45, 53)
TEXT, DIM, FAINT = QColor(214, 216, 222), QColor(120, 124, 134), QColor(66, 69, 78)
PLAY, CURSOR, EDIT = QColor(70, 120, 82), QColor(96, 130, 190), QColor(190, 84, 84)
SELECT = QColor(90, 120, 180, 70)
FX_INK = QColor(214, 178, 110)

# ADSR times in milliseconds, 3.2 of the 6581's data sheet
ATTACK_MS = (2, 8, 16, 24, 38, 56, 68, 80, 100, 250, 500, 800, 1000, 3000, 5000, 8000)
DECAY_MS = tuple(3 * t for t in ATTACK_MS)

# The piano on the keyboard, by where a key is rather than what is on it: scan codes of Linux, minus 8 under X11 and
# Wayland alike.  Two rows of white keys with the black ones above, as in every tracker.
PIANO_SCAN = {44: 0, 31: 1, 45: 2, 32: 3, 46: 4, 47: 5, 34: 6, 48: 7, 35: 8, 49: 9, 36: 10, 50: 11, 51: 12, 38: 13, 52: 14,
              39: 15, 53: 16,
              16: 12, 3: 13, 17: 14, 4: 15, 18: 16, 19: 17, 6: 18, 20: 19, 7: 20, 21: 21, 8: 22, 22: 23, 23: 24, 10: 25,
              24: 26, 11: 27, 25: 28}
PIANO_KEYS = {c: n for row, first in (("ZSXDCVGBHNJM", 0), ("Q2W3ER5T6Y7UI9O0P", 12)) for n, c in enumerate(row, first)}
SCAN_OFF, SCAN_ON = 30, 33                  # A and F
SCAN_OCTAVE = {26: -1, 27: 1}               # right of P: [ and ], or Ü and + on a German keyboard
PIANO, NAMES, INTERVALS = range(3)          # the ways to type notes
# Names go by what is on the key.  H is the German B.
NOTE_LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11, "H": 11}
# Intervals from the note before: the digits go up, the row of letters under them down, 1 to 10 by position.
INTERVAL_SCAN = {**{2 + n: n + 1 for n in range(10)}, **{16 + n: -n - 1 for n in range(10)}}
INTERVAL_KEYS = {**{c: n for n, c in enumerate("1234567890", 1)}, **{c: -n for n, c in enumerate("QWERTYUIOP", 1)}}
INTERVALS_UP = (0, 2, 4, 5, 7, 9, 11, 12, 14, 16)       # the major and perfect ones
# The same keys for playing in a scale: (row, step) of the white ones, and the black ones are a semitone above the white at
# their left.
SCALE_SCAN = {**{44 + n: (0, n, 0) for n in range(10)}, **{16 + n: (1, n, 0) for n in range(10)},
              **{k: (0, n, 1) for k, n in {31: 0, 32: 1, 34: 3, 35: 4, 36: 5, 38: 7, 39: 8}.items()},
              **{k: (1, n, 1) for k, n in {3: 0, 4: 1, 6: 3, 7: 4, 8: 5, 10: 7, 11: 8}.items()}}
SCALE_KEYS = {c: (row, n, black) for row, black, chars in ((0, 0, "ZXCVBNM,./"), (1, 0, "QWERTYUIOP"), (0, 1, "SD GHJ L;"),
                                                           (1, 1, "23 567 90")) for n, c in enumerate(chars) if c != " "}


def instrument_color(n):
    return QColor.fromHsv(n * 137 % 360, 120, 225) if n else DIM


def pattern_color(n, value=150):
    return QColor.fromHsv((n * 83 + 200) % 360, 110, value)


class SetState(QUndoCommand):
    """Undo by value: the whole document before and after.  Steps with the same `key` in a row become one."""

    def __init__(self, text, doc, before, after, refresh, key=None):
        super().__init__(text)
        self.doc, self.before, self.after, self.refresh, self.key = doc, before, after, refresh, key

    def id(self):
        return 1 if self.key is not None else -1

    def mergeWith(self, other):
        if other.key != self.key or other.doc is not self.doc:
            return False
        self.after = other.after
        return True

    def redo(self):
        self._set(self.after)

    def undo(self):
        self._set(self.before)

    def _set(self, state):
        self.doc.__dict__.update(clone(state).__dict__)
        self.refresh()


# -------------------------------------------------------------------------------------------------------------
# small widgets
# -------------------------------------------------------------------------------------------------------------

class FxEdit(QLineEdit):
    """One effect as text, with the possible ones below it while typing."""
    done = Signal(object)                   # (fx, parameter), or None if given up

    def __init__(self, parent):
        super().__init__(parent)
        self.hide()
        self.help = QLabel(parent)
        self.help.setStyleSheet("background:#33363f; color:#d6d8de; border:1px solid #6a6e7a; padding:4px")
        self.help.setTextFormat(Qt.RichText)
        self.help.hide()
        self.textChanged.connect(self.update_help)

    def open(self, rect, text):
        self.setGeometry(rect.toRect())
        self.setText(text)
        self.show()
        self.setFocus()
        self.end(False)
        self.update_help()

    def matches(self):
        word = self.text().split(" ")[0].lower()
        exact = [h for h in c64song.FX_HELP if h[0].split(" ")[0] == word]
        return exact if exact and " " in self.text() else [h for h in c64song.FX_HELP if h[0].startswith(word)]

    def update_help(self):
        if not self.isVisible():
            return
        rows = "".join(f"<tr><td><b>{a}</b>&nbsp;&nbsp;</td><td>{b}</td></tr>" for a, b in self.matches())
        error = ""
        try:
            parse_fx(self.text())
        except FormatError as e:
            if not rows or " " in self.text():          # not while the name is being typed
                error = f"<div style='color:#e0a060'>{e}</div>"
        self.help.setText(f"<table>{rows}</table>{error}")
        self.help.adjustSize()
        g = self.geometry()
        below = g.bottom() + 2 + self.help.height() <= self.parent().height()
        self.help.move(max(0, min(g.left(), self.parent().width() - self.help.width())),
                       g.bottom() + 2 if below else max(0, g.top() - self.help.height() - 2))
        self.help.show()
        self.help.raise_()

    def finish(self, result):
        self.hide()
        self.help.hide()
        self.parent().setFocus()
        self.done.emit(result)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            try:
                self.finish(parse_fx(self.text()))
            except FormatError:
                self.update_help()
        elif e.key() == Qt.Key_Escape:
            self.finish(None)
        elif e.key() == Qt.Key_Tab:
            m = self.matches()
            if m:
                self.setText(m[0][0])
                at = m[0][0].find(" ")
                if at >= 0:
                    self.setSelection(at + 1, 99)
        else:
            super().keyPressEvent(e)

    def event(self, e):
        if e.type() == e.Type.KeyPress and e.key() == Qt.Key_Tab:       # before the focus gets it
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self.isVisible():
            self.finish(None)


class StepsEdit(QPlainTextEdit):
    """Steps as text, a line each.  Every change that makes sense is reported, the line that does not is marked."""
    edited = Signal(object)

    def __init__(self, parse, help_rows, lines=5):
        super().__init__()
        self.parse = parse
        self.valid = None
        self.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.setFixedHeight(int(QFontMetricsF(self.font()).lineSpacing() * lines + 14))
        self.setTabChangesFocus(True)
        self.help_rows = help_rows
        self.setToolTip("<table>" + "".join(f"<tr><td><b>{a}</b>&nbsp;&nbsp;</td><td>{b}</td></tr>"
                                            for a, b in help_rows) + "</table>")
        self.message = QLabel()
        self.message.setStyleSheet("color:#d08040")
        self.message.setWordWrap(True)
        self.message.hide()
        self.textChanged.connect(self.changed)

    def show_value(self, value, text):
        """Display `value`, unless that is what the text says already, however it is written."""
        if value == self.valid:
            return
        self.valid = value
        self.blockSignals(True)
        self.setPlainText(text)
        self.blockSignals(False)
        self.mark(None)

    def mark(self, error):
        marks = []
        if error is not None and hasattr(error, "line"):
            m = QTextEdit.ExtraSelection()
            m.cursor = QTextCursor(self.document().findBlockByNumber(error.line))
            m.cursor.select(QTextCursor.LineUnderCursor)
            f = QTextCharFormat()
            f.setUnderlineStyle(QTextCharFormat.WaveUnderline)
            f.setUnderlineColor(QColor(230, 120, 60))
            m.format = f
            marks.append(m)
        self.setExtraSelections(marks)
        self.message.setText(str(error or ""))
        self.message.setVisible(error is not None)

    def changed(self):
        try:
            value = self.parse(self.toPlainText())
        except FormatError as e:
            self.mark(e)
            return
        self.mark(None)
        if value != self.valid:
            self.valid = value
            self.edited.emit(value)

    def contextMenuEvent(self, e):
        m = self.createStandardContextMenu()
        m.addSeparator()
        ins = m.addMenu("Insert step")
        for text, what in self.help_rows:
            ins.addAction(f"{text}\t{what[:60]}", lambda t=text: self.insert_line(t))
        m.exec(e.globalPos())

    def insert_line(self, text):
        c = self.textCursor()
        c.movePosition(QTextCursor.EndOfBlock)
        c.insertText(("\n" if c.block().text().strip() else "") + text)
        self.setTextCursor(c)


class Curve(QWidget):
    """A pulse width or cutoff over the first seconds."""
    FRAMES = 300

    def __init__(self, top):
        super().__init__()
        self.top, self.values = top, []
        self.setFixedHeight(44)

    def show_program(self, prog):
        self.values = prog.curve(self.FRAMES) if prog and prog.steps else []
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), PANE)
        w, h = self.width(), self.height() - 4
        p.setPen(FAINT)
        for s in range(1, self.FRAMES // 50):
            p.drawLine(QPointF(w * s * 50 / self.FRAMES, 0), QPointF(w * s * 50 / self.FRAMES, self.height()))
        if self.values:
            p.setPen(QPen(FX_INK, 1.5))
            p.setRenderHint(QPainter.Antialiasing)
            p.drawPolyline(QPolygonF([QPointF(w * i / self.FRAMES, 2 + h * (1 - v / self.top))
                                      for i, v in enumerate(self.values)]))
            p.setPen(DIM)
            p.drawText(self.rect().adjusted(4, 0, -4, 0), Qt.AlignRight | Qt.AlignTop, "6 s")


class Envelope(QWidget):
    """Attack, decay, sustain and release: four sliders with their times, and the shape they make."""
    edited = Signal(int, int)               # ad, sr

    def __init__(self):
        super().__init__()
        self.ad = self.sr = 0
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(2)
        self.sliders, self.labels = [], []
        for row, name in enumerate(("Attack", "Decay", "Sustain", "Release")):
            s = QSlider(Qt.Horizontal)
            s.setRange(0, 15)
            s.setPageStep(1)
            s.valueChanged.connect(self.moved)
            label = QLabel()
            label.setMinimumWidth(82)
            grid.addWidget(QLabel(name), row, 0)
            grid.addWidget(s, row, 1)
            grid.addWidget(label, row, 2)
            self.sliders.append(s)
            self.labels.append(label)
        self.shape = QWidget()
        self.shape.setFixedHeight(56)
        self.shape.paintEvent = self.paint_shape
        grid.addWidget(self.shape, 4, 0, 1, 3)

    def show_value(self, ad, sr):
        self.ad, self.sr = ad, sr
        for s, v in zip(self.sliders, (ad >> 4, ad & 15, sr >> 4, sr & 15)):
            s.blockSignals(True)
            s.setValue(v)
            s.blockSignals(False)
        self.update_labels()

    def moved(self):
        a, d, s, r = (x.value() for x in self.sliders)
        self.ad, self.sr = a << 4 | d, s << 4 | r
        self.update_labels()
        self.edited.emit(self.ad, self.sr)

    def update_labels(self):
        a, d, s, r = self.ad >> 4, self.ad & 15, self.sr >> 4, self.sr & 15

        def ms(t):
            return f"{t} ms" if t < 1000 else f"{t / 1000:g} s"
        for label, v, t in zip(self.labels, (a, d, s, r), (ms(ATTACK_MS[a]), ms(DECAY_MS[d]), f"{s * 100 // 15} %",
                                                           ms(DECAY_MS[r]))):
            label.setText(f"{v}  ({t})")
        self.shape.update()

    def paint_shape(self, _):
        p = QPainter(self.shape)
        w, h = self.shape.width(), self.shape.height()
        p.fillRect(self.shape.rect(), PANE)
        # each phase gets a width that grows with its setting, or the short ones would be invisible
        a, d, s, r = self.ad >> 4, self.ad & 15, self.sr >> 4, self.sr & 15
        part, top, floor = w / 60, 4, h - 3
        level = floor - (floor - top) * s / 15
        x = [0, 1 + a, 2 + a + d, 2 + a + d + 12, 3 + a + d + 12 + r]
        pts = [QPointF(x[0] * part, floor), QPointF(x[1] * part, top), QPointF(x[2] * part, level),
               QPointF(x[3] * part, level), QPointF(x[4] * part, floor)]
        p.setRenderHint(QPainter.Antialiasing)
        fill = QColor(FX_INK)
        fill.setAlpha(50)
        p.setBrush(fill)
        p.setPen(QPen(FX_INK, 1.5))
        p.drawPolygon(QPolygonF(pts))


# -------------------------------------------------------------------------------------------------------------
# pattern view
# -------------------------------------------------------------------------------------------------------------

class PatternView(QAbstractScrollArea):
    """All tracks side by side.  The cursor is (voice, row of the tune, column): note, instrument, effect."""
    HEAD = 24
    CHARS = (3, 2, 12)                      # of the three columns; the status bar has an effect that is longer

    def __init__(self, win):
        super().__init__()
        self.win = win
        f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        f.setPointSizeF(max(9.5, f.pointSizeF()))
        f.setStyleHint(QFont.Monospace)
        self.setFont(f)
        m = QFontMetricsF(f)
        self.cw, self.rh = m.horizontalAdvance("0"), round(m.lineSpacing() * 1.12)
        self.voice = self.row = self.col = 0
        self.anchor = None                  # (voice, row) where a selection started
        self.digits = None                  # the cell that the last typed digit went to
        self.held = {}                      # keys that are down -> voice
        self.tried = None                   # (voice, row, pitch) of the last note, for intervals without Edit
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(False)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self.fx_edit = FxEdit(self)
        self.fx_edit.done.connect(self.fx_done)
        self.setMinimumSize(420, 260)

    # --- geometry ------------------------------------------------------------------------------------------

    def gutter(self):
        return 5 * self.cw

    def strip(self):
        """What is left of a track's notes: the pattern's number."""
        return 3.4 * self.cw

    def voice_width(self):
        return self.strip() + (sum(self.CHARS) + 3) * self.cw

    def voice_x(self, v):
        return self.gutter() + v * self.voice_width() - self.horizontalScrollBar().value()

    def col_rect(self, v, c, row):
        x = self.voice_x(v) + self.strip() + sum(self.CHARS[:c]) * self.cw + c * self.cw
        return QRectF(x, self.row_y(row), self.CHARS[c] * self.cw, self.rh)

    def row_y(self, row):
        return self.HEAD + (row - self.verticalScrollBar().value()) * self.rh

    def visible_rows(self):
        return max(1, int((self.viewport().height() - self.HEAD) // self.rh))

    def hit(self, pos):
        x = pos.x() - self.gutter() + self.horizontalScrollBar().value()
        v = min(max(int(x // self.voice_width()), 0), len(self.win.tracks()) - 1)
        x -= v * self.voice_width() + self.strip()
        c = 0 if x < (self.CHARS[0] + .5) * self.cw else 1 if x < (sum(self.CHARS[:2]) + 1.5) * self.cw else 2
        row = int((pos.y() - self.HEAD) // self.rh) + self.verticalScrollBar().value()
        return v, min(max(row, 0), max(0, self.win.total_rows() - 1)), c

    def update_bars(self):
        sb = self.verticalScrollBar()
        sb.setRange(0, max(0, self.win.total_rows() - self.visible_rows() + 4))
        sb.setPageStep(self.visible_rows())
        hb = self.horizontalScrollBar()
        full = self.gutter() + self.voice_width() * len(self.win.tracks())
        hb.setRange(0, max(0, int(full - self.viewport().width())))
        hb.setPageStep(self.viewport().width())
        hb.setSingleStep(int(self.cw * 4))

    def resizeEvent(self, _):
        self.update_bars()

    def scrollContentsBy(self, *_):
        self.viewport().update()

    def show_row(self, row, centre=False):
        top, n = self.verticalScrollBar().value(), self.visible_rows()
        if centre:
            self.verticalScrollBar().setValue(row - n // 2)
        elif row < top + 3:
            self.verticalScrollBar().setValue(row - 3)
        elif row > top + n - 4:
            self.verticalScrollBar().setValue(row - n + 4)

    # --- cursor and selection ------------------------------------------------------------------------------

    def move_to(self, voice, row, col=None, select=False, centre=False):
        if select and self.anchor is None:
            self.anchor = (self.voice, self.row)
        elif not select:
            self.anchor = None
        self.digits = None
        self.voice = min(max(voice, 0), len(self.win.tracks()) - 1)
        self.row = min(max(row, 0), max(0, self.win.total_rows() - 1))
        if col is not None:
            self.col = col
        self.show_row(self.row, centre)
        x0, x1 = self.voice_x(self.voice), self.voice_x(self.voice) + self.voice_width()
        hb = self.horizontalScrollBar()
        if x0 < self.gutter():
            hb.setValue(int(hb.value() + x0 - self.gutter()))
        elif x1 > self.viewport().width():
            hb.setValue(int(hb.value() + x1 - self.viewport().width()))
        self.viewport().update()
        self.win.cursor_moved()

    def selection(self):
        """(first voice, first row, last voice, last row); the cursor's cell without a selection."""
        v, r = self.anchor or (self.voice, self.row)
        return min(v, self.voice), min(r, self.row), max(v, self.voice), max(r, self.row)

    # --- drawing -------------------------------------------------------------------------------------------

    def paintEvent(self, _):
        p = QPainter(self.viewport())
        p.setFont(self.font())
        w, h = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, w, h, PANE)
        win = self.win
        song, tracks = win.song, win.tracks()
        top = self.verticalScrollBar().value()
        rows = range(top, min(win.total_rows(), top + self.visible_rows() + 2))
        vw = self.voice_width()
        playing = win.play_rows
        v0, r0, v1, r1 = self.selection()
        base = self.rh * .78

        for v in range(len(tracks)):
            x = self.voice_x(v)
            if x > w or x + vw < self.gutter():
                continue
            muted = not win.audible(v)
            for row in rows:
                y = self.row_y(row)
                at = win.locate(v, row)
                if at is None:
                    continue
                entry, r = at
                number, transpose = tracks[v].order[entry]
                pattern = song.patterns[number]
                beat = win.beat.value()
                if r % (4 * beat) == 0:
                    p.fillRect(QRectF(x, y, vw - 2, self.rh), BAR)
                elif r % beat == 0:
                    p.fillRect(QRectF(x, y, vw - 2, self.rh), BEAT)
                if playing and playing[v] == row:
                    p.fillRect(QRectF(x, y, vw - 2, self.rh), PLAY)
                p.fillRect(QRectF(x, y, 3, self.rh), pattern_color(number))
                if r == 0:
                    p.setPen(pattern_color(number, 190))
                    p.drawLine(QPointF(x, y), QPointF(x + vw - 2, y))
                    p.drawText(QPointF(x + 5, y + base), f"{number:02d}")
                elif r == 1 and transpose:
                    p.setPen(DIM)
                    p.drawText(QPointF(x + 5, y + base), f"{transpose:+d}")

                note, instr, fx, param = pattern.rows[r]
                nx, ix, fxx = (self.col_rect(v, c, row).x() for c in range(3))
                ink = instrument_color(instr or win.instrument_before(v, row)) if FIRST <= note <= LAST else TEXT
                if muted:
                    ink = DIM
                p.setPen(FAINT if note == NONE else ink)
                p.drawText(QPointF(nx, y + base),
                           {NONE: "···", OFF: "off", ON: "on"}.get(note) or note_name(note - 1))
                if (v, row) in win.foreign:     # not in the scale
                    p.fillRect(QRectF(nx, y + self.rh - 2.5, self.cw * 3, 1.5), QColor(225, 120, 70))
                p.setPen(instrument_color(instr) if instr and not muted else DIM if instr else FAINT)
                p.drawText(QPointF(ix, y + base), f"{instr:02d}" if instr else "··")
                if (v, row) in win.odd_chords:
                    p.fillRect(QRectF(ix, y + self.rh - 2.5, self.cw * 2, 1.5), QColor(225, 120, 70))
                if fx:
                    p.setPen(DIM if muted else FX_INK)
                    p.drawText(QPointF(fxx, y + base), fx_text(fx, param)[:self.CHARS[2]])
                else:
                    p.setPen(FAINT)
                    p.drawText(QPointF(fxx, y + base), "·")
            if self.anchor and v0 <= v <= v1:
                p.fillRect(QRectF(x + 3, self.row_y(r0), vw - 5, (r1 - r0 + 1) * self.rh), SELECT)
            p.fillRect(QRectF(x + vw - 2, self.HEAD, 2, h), LINE)

        # where another scale starts
        for row in win.scales.rows:
            if row in rows:
                p.setPen(QPen(FX_INK, 2))
                p.drawLine(QPointF(0, self.row_y(row)), QPointF(self.voice_x(len(tracks)), self.row_y(row)))

        # the cursor
        c = self.col_rect(self.voice, self.col, self.row).adjusted(-2, 0, 2, 0)
        colour = EDIT if win.editing() else CURSOR
        p.setPen(QPen(colour, 2 if self.hasFocus() else 1))
        p.drawRect(c)

        # row numbers, of the cursor's pattern, over anything that scrolled under them
        p.fillRect(QRectF(0, 0, self.gutter(), h), PANE)
        for row in rows:
            at = win.locate(self.voice, row)
            p.setPen(TEXT if row == self.row else DIM)
            p.drawText(QPointF(self.cw, self.row_y(row) + base), f"{at[1]:3d}" if at else "  -")
        self.paint_heads(p, tracks, w)

    def paint_heads(self, p, tracks, w):
        p.fillRect(QRectF(0, 0, w, self.HEAD), QColor(44, 47, 55))
        levels = self.win.levels
        for v in range(len(tracks)):
            x, vw = self.voice_x(v), self.voice_width()
            if x + vw < self.gutter():
                continue
            on = self.win.audible(v)
            p.setPen(TEXT if on else EDIT)
            p.drawText(QRectF(x + 6, 0, vw, self.HEAD), Qt.AlignVCenter, self.win.voice_name(v) + ("" if on else "  muted"))
            if levels and v < len(levels):
                bar = QRectF(x + vw * .6, 9, vw * .35, 6)
                p.fillRect(bar, PANE)
                bar.setWidth(bar.width() * levels[v] / 255)
                p.fillRect(bar, PLAY.lighter(150) if on else FAINT)
        p.fillRect(QRectF(0, 0, self.gutter(), self.HEAD), QColor(44, 47, 55))

    # --- mouse ---------------------------------------------------------------------------------------------

    def mousePressEvent(self, e):
        self.setFocus()
        if e.position().y() < self.HEAD:
            v = self.hit(e.position())[0]
            if e.position().x() >= self.gutter() and e.button() == Qt.LeftButton:
                self.win.toggle_mute(v, solo=bool(e.modifiers() & Qt.ShiftModifier))
            return
        v, row, c = self.hit(e.position())
        if e.button() == Qt.LeftButton:
            self.move_to(v, row, c, select=bool(e.modifiers() & Qt.ShiftModifier))
        elif e.button() == Qt.RightButton:
            v0, r0, v1, r1 = self.selection()
            if not (v0 <= v <= v1 and r0 <= row <= r1):
                self.move_to(v, row, c)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton and e.position().y() >= self.HEAD:
            v, row, _ = self.hit(e.position())
            if (v, row) != (self.voice, self.row):
                self.move_to(v, row, select=True)

    def mouseDoubleClickEvent(self, e):
        if e.position().y() >= self.HEAD and self.hit(e.position())[2] == 2:
            self.open_fx()

    def contextMenuEvent(self, e):
        m = QMenu(self)
        self.win.fill_pattern_menu(m)
        m.exec(e.globalPos())

    # --- keys ----------------------------------------------------------------------------------------------

    def event(self, e):
        # Tab goes to the next track, not to the next widget
        if e.type() == e.Type.KeyPress and e.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            self.move_to(self.voice + (1 if e.key() == Qt.Key_Tab else -1), self.row, 0)
            return True
        if e.type() == e.Type.ShortcutOverride and self.col == 0 and self.flat(e):
            e.accept()
            return True
        return super().event(e)

    def piano(self, e):
        """The semitone a key plays, or None."""
        scan = e.nativeScanCode() - 8
        return PIANO_SCAN.get(scan) if scan > 0 else PIANO_KEYS.get(chr(e.key())) if 32 < e.key() < 127 else None

    def scale_step(self, e):
        """(row of keys, step, 1 for a black key) of a key when they play a scale, or None."""
        scan = e.nativeScanCode() - 8
        return SCALE_SCAN.get(scan) if scan > 0 else SCALE_KEYS.get(chr(e.key())) if 32 < e.key() < 127 else None

    def octave_key(self, e):
        """Change the octave if that is what a key does."""
        scan, key = e.nativeScanCode() - 8, e.key()
        octave = self.win.octave
        if e.modifiers() & Qt.KeypadModifier and key in (Qt.Key_Plus, Qt.Key_Minus):
            by = 1 if key == Qt.Key_Plus else -1
        elif scan > 0:
            by = SCAN_OCTAVE.get(scan)
        else:
            by = {Qt.Key_BracketLeft: -1, Qt.Key_BracketRight: 1}.get(key)
        if by:
            octave.stepBy(by)
        elif self.win.typing.currentIndex() == NAMES and Qt.Key_0 <= key <= Qt.Key_0 + octave.maximum():
            octave.setValue(key - Qt.Key_0)
        else:
            return False
        self.win.status(f"Octave {octave.value()}")
        return True

    def letter(self, e):
        """The note that is on a key, A to G, or None."""
        c = chr(e.key()) if 32 < e.key() < 127 else ""
        return "B" if c == "H" else c if c in NOTE_LETTERS else None

    def interval(self, e):
        """The interval on a key, 1 to 10, or -1 to -10 for one down; or None."""
        scan = e.nativeScanCode() - 8
        if scan > 0:
            return INTERVAL_SCAN.get(scan)
        return INTERVAL_KEYS.get(chr(e.key())) if 32 < e.key() < 127 else None

    def by_interval(self):
        return self.win.typing.currentIndex() == INTERVALS

    def flat(self, e):
        """Is this a note with Alt?  Then it is not for the menus."""
        if e.modifiers() & ~Qt.KeypadModifier != Qt.AltModifier:
            return False
        return {NAMES: self.letter, INTERVALS: self.interval}.get(self.win.typing.currentIndex(), lambda _: None)(e) is not None

    def before(self, scale):
        """The pitch that an interval counts from: the track's last note above the cursor, or the octave's C or root."""
        win = self.win
        if not win.editing() and self.tried and self.tried[:2] == (self.voice, self.row):
            return self.tried[2]
        for row in range(min(self.row, win.track_rows(self.voice)) - 1, -1, -1):
            entry, at = win.locate(self.voice, row)
            number, transpose = win.tracks()[self.voice].order[entry]
            note = win.song.patterns[number].rows[at][0]
            if FIRST <= note <= LAST:
                return note - FIRST + transpose
        return 12 * win.octave.value() + (scale.root if scale else 0)

    def typed_pitch(self, e, scale):
        """The pitch a key stands for, whichever way notes are typed, or None.  In a scale it is the scale's."""
        octave, way = self.win.octave.value(), self.win.typing.currentIndex()
        if way == PIANO:
            n = self.scale_step(e) if scale else self.piano(e)
            if n is None or not scale:
                return None if n is None else 12 * octave + n
            row, step, black = n
            return scale.at((octave + row) * len(scale.steps) + step) + black
        accidental = bool(e.modifiers() & Qt.ShiftModifier) - bool(e.modifiers() & Qt.AltModifier)
        if way == NAMES:
            letter = self.letter(e)
            if letter is None:
                return None
            return 12 * octave + NOTE_LETTERS[letter] + accidental + (scale.accidental(letter) if scale else 0)
        n = self.interval(e)
        if n is None:
            return None
        down, steps, start = n < 0, abs(n) - 1, self.before(scale)
        if scale:
            return scale.move(start, -steps if down else steps) + accidental
        return start + (-INTERVALS_UP[steps] if down else INTERVALS_UP[steps]) + accidental

    def keyPressEvent(self, e):
        key, mod = e.key(), e.modifiers() & ~Qt.KeypadModifier
        shift = bool(mod & Qt.ShiftModifier)
        win = self.win
        page = 4 * win.beat.value()
        moves = {Qt.Key_Up: -1, Qt.Key_Down: 1, Qt.Key_PageUp: -page, Qt.Key_PageDown: page}
        if key in moves and mod in (Qt.NoModifier, Qt.ShiftModifier):
            self.move_to(self.voice, self.row + moves[key], select=shift)
        elif key in (Qt.Key_Left, Qt.Key_Right) and mod == Qt.ShiftModifier:
            self.move_to(self.voice + (1 if key == Qt.Key_Right else -1), self.row, select=True)
        elif key in (Qt.Key_Left, Qt.Key_Right) and mod == Qt.NoModifier:
            at = self.voice * 3 + self.col + (1 if key == Qt.Key_Right else -1)
            if 0 <= at < 3 * len(win.tracks()):
                self.move_to(at // 3, self.row, at % 3)
        elif key in (Qt.Key_Home, Qt.Key_End) and not mod & Qt.ControlModifier:
            at = win.locate(self.voice, self.row)
            if at:
                start = self.row - at[1]
                size = len(win.pattern_at(self.voice, self.row).rows)
                self.move_to(self.voice, start if key == Qt.Key_Home else start + size - 1, select=shift)
        elif key in (Qt.Key_Home, Qt.Key_End):
            self.move_to(self.voice, 0 if key == Qt.Key_Home else win.total_rows() - 1, select=shift)
        elif key in (Qt.Key_Return, Qt.Key_Enter) and not mod:
            self.open_fx()
        elif self.col == 0 and self.flat(e):
            self.note_key(e)
        elif mod & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            super().keyPressEvent(e)
        elif key == Qt.Key_Insert:
            win.insert_row()
        elif key == Qt.Key_Backspace:
            win.delete_row()
        elif key == Qt.Key_Delete:
            win.clear_cells()
        elif self.col == 0:
            self.note_key(e)
        elif self.col == 1 and Qt.Key_0 <= key <= Qt.Key_9:
            self.digit(key - Qt.Key_0)
        elif self.col == 2 and e.text() and e.text().isprintable() and e.text() != " ":
            self.open_fx(e.text())
        else:
            super().keyPressEvent(e)

    def note_key(self, e):
        if e.isAutoRepeat():
            return
        scan = e.nativeScanCode() - 8
        win = self.win
        if self.octave_key(e):
            return
        way = win.typing.currentIndex()
        if e.key() == Qt.Key_O if way == NAMES else scan == SCAN_OFF or scan <= 0 and e.key() == Qt.Key_A:
            win.enter_note(OFF)
        elif e.key() == Qt.Key_N if way == NAMES else scan == SCAN_ON or scan <= 0 and e.key() == Qt.Key_F:
            win.enter_note(ON)
        else:
            scale = win.scale() if win.in_scale.isChecked() else None
            pitch = self.typed_pitch(e, scale)
            if pitch is None:
                super().keyPressEvent(e)
                return
            # a scale and an interval are about what is heard
            note = FIRST + pitch - (win.transposed(self.voice, self.row) if scale or way == INTERVALS else 0)
            if FIRST <= note <= LAST:
                self.held[e.nativeScanCode() or e.key()] = self.voice
                self.tried = self.voice, self.row, pitch
                win.enter_note(note, FIRST + pitch)

    def keyReleaseEvent(self, e):
        voice = None if e.isAutoRepeat() else self.held.pop(e.nativeScanCode() or e.key(), None)
        if voice is not None and not self.held:
            self.win.release_note(voice)

    def focusOutEvent(self, e):
        for voice in set(self.held.values()):
            self.win.release_note(voice)
        self.held = {}
        self.viewport().update()

    def focusInEvent(self, _):
        self.viewport().update()

    def digit(self, d):
        """An instrument's number, typed digit by digit."""
        pattern = self.win.pattern_at(self.voice, self.row)
        if pattern is None or not self.win.editing():
            return
        here = (self.voice, self.row)
        old = pattern.rows[self.win.locate(*here)[1]][1]
        new = old * 10 + d if self.digits == here else d
        if new > len(self.win.song.instruments):
            new = d if d <= len(self.win.song.instruments) else old
        self.win.set_cell(instr=new, text="instrument")
        self.digits = here
        if new:
            self.win.choose_instrument(new)

    def open_fx(self, text=None):
        pattern = self.win.pattern_at(self.voice, self.row)
        if pattern is None:
            return
        if not self.win.editing():
            self.win.status("Esc switches editing on")
            return
        self.move_to(self.voice, self.row, 2)
        row = pattern.rows[self.win.locate(self.voice, self.row)[1]]
        r = self.col_rect(self.voice, 2, self.row).adjusted(-4, -3, 4, 3)
        r.moveLeft(r.left() + self.viewport().x())
        r.moveTop(r.top() + self.viewport().y())
        self.fx_edit.open(r, fx_text(*row[2:]) if text is None else text)
        if text is None:
            self.fx_edit.selectAll()

    def fx_done(self, result):
        if result is not None:
            self.win.set_cell(fx=result, text="effect")
            self.move_to(self.voice, self.row + self.win.step.value())


# -------------------------------------------------------------------------------------------------------------
# arrangement
# -------------------------------------------------------------------------------------------------------------

class ArrangeView(QAbstractScrollArea):
    """The order lists as blocks on lanes, as long as their patterns."""
    LANE, HEAD, NAMES = 27, 16, 118

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.zoom = 3.0                     # pixels a row
        self.voice, self.first, self.last = 0, 0, 0     # the selected entries
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(self.HEAD + 3 * self.LANE + 20)

    def x(self, row):
        return self.NAMES + row * self.zoom - self.horizontalScrollBar().value()

    def update_bars(self):
        hb = self.horizontalScrollBar()
        hb.setRange(0, max(0, int(self.win.total_rows() * self.zoom + 60 - (self.viewport().width() - self.NAMES))))
        hb.setPageStep(self.viewport().width() - self.NAMES)
        hb.setSingleStep(40)

    def resizeEvent(self, _):
        self.update_bars()

    def scrollContentsBy(self, *_):
        self.viewport().update()

    def select(self, voice, entry, extend=False):
        if extend and voice == self.voice:
            self.last = entry
        else:
            self.voice, self.first, self.last = voice, entry, entry
        self.viewport().update()

    def selected(self):
        """(voice, first entry, last entry), or None if there is nothing."""
        tracks = self.win.tracks()
        if self.voice >= len(tracks):
            return None
        n = len(tracks[self.voice].order)
        a, b = sorted((min(self.first, n - 1), min(self.last, n - 1)))
        return (self.voice, a, b) if n else None

    def paintEvent(self, _):
        p = QPainter(self.viewport())
        w, h = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, w, h, PANE)
        win = self.win
        bar = 4 * win.beat.value()
        step = bar
        while step * self.zoom < 36:
            step *= 2
        for row in range(0, win.total_rows() + step, step):
            p.setPen(LINE)
            p.drawLine(QPointF(self.x(row), 0), QPointF(self.x(row), h))
            p.setPen(DIM)
            p.drawText(QPointF(self.x(row) + 2, self.HEAD - 4), str(row))
        for row, scale in zip(win.scales.rows, win.scales.scales):
            text = str(scale or "no scale")
            wide = p.fontMetrics().horizontalAdvance(text) + 10
            p.fillRect(QRectF(self.x(row), 0, wide, self.HEAD - 1), QColor(92, 76, 44))
            p.setPen(FX_INK)
            p.drawText(QPointF(self.x(row) + 4, self.HEAD - 4), text)
        chosen = self.selected()
        for v, track in enumerate(win.tracks()):
            y = self.HEAD + v * self.LANE
            for entry, (start, size) in enumerate(win.layout_of(v)):
                r = QRectF(self.x(start), y + 1, size * self.zoom - 1, self.LANE - 3)
                if r.right() < self.NAMES or r.left() > w:
                    continue
                number, transpose = track.order[entry]
                p.fillRect(r, pattern_color(number, 120 if win.audible(v) else 60))
                if chosen and chosen[0] == v and chosen[1] <= entry <= chosen[2]:
                    p.setPen(QPen(QColor(255, 255, 255), 2))
                    p.drawRect(r.adjusted(1, 1, -1, -1))
                name = win.song.patterns[number].name
                p.setPen(TEXT)
                p.drawText(r.adjusted(4, 0, -2, 0), Qt.AlignVCenter,
                           f"{number:02d}" + (f"{transpose:+d}" if transpose else "") + (f" {name}" if name else ""))
                if entry == track.loop:     # where it goes on from the end
                    p.setBrush(FX_INK)
                    p.setPen(Qt.NoPen)
                    p.drawPolygon(QPolygonF([r.topLeft(), r.topLeft() + QPointF(8, 0), r.topLeft() + QPointF(0, 8)]))
                    p.setBrush(Qt.NoBrush)
            end = self.x(win.track_rows(v))
            p.setPen(DIM)
            p.drawText(QRectF(end + 4, y, 60, self.LANE), Qt.AlignVCenter, "↺" if track.loop is not None else "■")
            if win.play_rows and win.play_rows[v] is not None:
                p.setPen(QPen(PLAY.lighter(190), 2))
                p.drawLine(QPointF(self.x(win.play_rows[v]), y), QPointF(self.x(win.play_rows[v]), y + self.LANE))
        cx = self.x(win.patterns.row)
        p.setPen(QPen(CURSOR, 1))
        p.drawLine(QPointF(cx, 0), QPointF(cx, h))
        p.fillRect(0, 0, self.NAMES - 2, h, QColor(44, 47, 55))
        for v in range(len(win.tracks())):
            p.setPen(TEXT if win.audible(v) else EDIT)
            p.drawText(QRectF(6, self.HEAD + v * self.LANE, self.NAMES - 8, self.LANE), Qt.AlignVCenter, win.voice_name(v))

    def hit(self, pos):
        """(voice, entry or None, row)."""
        v = int((pos.y() - self.HEAD) // self.LANE)
        if not 0 <= v < len(self.win.tracks()):
            return None
        row = int((pos.x() - self.NAMES + self.horizontalScrollBar().value()) / self.zoom)
        at = self.win.locate(v, row) if row >= 0 else None
        return v, at[0] if at else None, max(0, row)

    def mousePressEvent(self, e):
        hit = self.hit(e.position())
        if not hit:
            return
        v, entry, row = hit
        if e.position().x() < self.NAMES:
            if e.button() == Qt.LeftButton:
                self.win.toggle_mute(v, solo=bool(e.modifiers() & Qt.ShiftModifier))
            else:
                self.select(v, 0)
            return
        n = len(self.win.tracks()[v].order)
        chosen = self.selected()
        entry = max(0, n - 1) if entry is None else entry
        if e.button() == Qt.RightButton and chosen and chosen[0] == v and chosen[1] <= entry <= chosen[2]:
            return
        self.select(v, entry, bool(e.modifiers() & Qt.ShiftModifier))
        self.win.patterns.move_to(v, row - row % self.win.beat.value(), centre=True)

    def mouseDoubleClickEvent(self, e):
        hit = self.hit(e.position())
        if hit and e.position().x() >= self.NAMES and hit[1] is None:
            self.win.new_pattern()

    def contextMenuEvent(self, e):
        m = QMenu(self)
        self.win.fill_arrange_menu(m)
        m.exec(e.globalPos())

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.zoom = min(12.0, max(.3, self.zoom * (1.2 if e.angleDelta().y() > 0 else 1 / 1.2)))
            self.update_bars()
            self.viewport().update()
        else:
            hb = self.horizontalScrollBar()
            hb.setValue(hb.value() - (e.angleDelta().y() or e.angleDelta().x()))

    def keyPressEvent(self, e):
        chosen = self.selected()
        keys = {Qt.Key_Delete: self.win.remove_entries, Qt.Key_Insert: self.win.new_pattern,
                Qt.Key_Plus: lambda: self.win.change_pattern(1), Qt.Key_Minus: lambda: self.win.change_pattern(-1)}
        if e.key() in keys:
            keys[e.key()]()
        elif e.key() in (Qt.Key_Left, Qt.Key_Right) and chosen:
            step = 1 if e.key() == Qt.Key_Right else -1
            if e.modifiers() & Qt.AltModifier:
                self.win.move_entries(step)
            else:
                layout = self.win.layout_of(self.voice)
                entry = min(max(self.last + step, 0), len(layout) - 1)
                self.select(self.voice, entry, bool(e.modifiers() & Qt.ShiftModifier))
                self.win.patterns.move_to(self.voice, layout[entry][0], centre=True)
        elif e.key() in (Qt.Key_Up, Qt.Key_Down):
            v = min(max(self.voice + (1 if e.key() == Qt.Key_Down else -1), 0), len(self.win.tracks()) - 1)
            at = self.win.locate(v, self.win.patterns.row)
            self.select(v, at[0] if at else 0)
            self.win.patterns.move_to(v, self.win.patterns.row)
        else:
            super().keyPressEvent(e)


# -------------------------------------------------------------------------------------------------------------
# the panels at the right
# -------------------------------------------------------------------------------------------------------------

def combo(items, slot):
    c = QComboBox()
    c.addItems(items)
    c.activated.connect(slot)
    return c


def spin(lo, hi, slot=None, suffix=""):
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setSuffix(suffix)
    if slot:
        s.valueChanged.connect(slot)
    return s


def quietly(widget, method, *args):
    widget.blockSignals(True)
    getattr(widget, method)(*args)
    widget.blockSignals(False)


class ProgramBox(QGroupBox):
    """Which wave, pulse or filter program an instrument uses, and that program."""
    TITLES = {"wave": "Wave and pitch", "pulse": "Pulse width", "filter": "Filter"}

    def __init__(self, win, kind):
        super().__init__(self.TITLES[kind])
        self.win, self.kind = win, kind
        self.choice = QComboBox()
        self.choice.activated.connect(self.chosen)
        self.users = QLabel()
        self.users.setWordWrap(True)
        self.users.setStyleSheet("color:#c09050")
        self.own = QPushButton("Own copy")
        self.own.clicked.connect(self.make_own)
        self.rename = QPushButton("Rename")
        self.rename.clicked.connect(self.do_rename)
        self.steps = StepsEdit(lambda t: c64song.parse_program(kind, t),
                               (*c64song.STEP_HELP[kind], ("loop:", "the end goes back to the next step")))
        self.steps.edited.connect(self.edited)
        box = QVBoxLayout(self)
        box.setContentsMargins(6, 4, 6, 6)
        top = QHBoxLayout()
        top.addWidget(self.choice, 1)
        if kind == "wave":
            arp = QPushButton("Arpeggio ...")
            arp.setToolTip("Draw the pitches instead of typing them")
            arp.clicked.connect(win.show_arpeggio)
            top.addWidget(arp)
        top.addWidget(self.rename)
        top.addWidget(self.own)
        box.addLayout(top)
        box.addWidget(self.users)
        box.addWidget(self.steps)
        box.addWidget(self.steps.message)
        self.curve = None
        if kind != "wave":
            self.curve = Curve(4095 if kind == "pulse" else 255)
            box.addWidget(self.curve)

    def number(self):
        i = self.win.instrument()
        return getattr(i, self.kind) if i else 0

    def refresh(self):
        progs, n = self.win.song.programs[self.kind], self.number()
        self.choice.blockSignals(True)
        self.choice.clear()
        self.choice.addItem("none" if self.kind == "wave" else "none: leave it as it is")
        self.choice.addItems([f"{i}: {p.name or 'unnamed'}" for i, p in enumerate(progs, 1)])
        self.choice.addItem("new ...")
        self.choice.setCurrentIndex(n)
        self.choice.blockSignals(False)
        prog = progs[n - 1] if n else None
        others = [u for u in self.win.song.program_users(self.kind, n)] if n else []
        me = self.win.instrument()
        if me:
            others = [u for u in others if u != (me.name or f"instrument {self.win.current}")]
        self.users.setText("also: " + ", ".join(others[:6]) + (" ..." if len(others) > 6 else ""))
        self.users.setVisible(bool(others))
        self.own.setEnabled(bool(others))
        self.rename.setEnabled(prog is not None)
        self.steps.setVisible(prog is not None)
        if prog is not None:
            self.steps.show_value((prog.steps, prog.loop), c64song.program_text(prog))
        else:
            self.steps.valid = None
            self.steps.message.hide()
        if self.curve:
            self.curve.setVisible(prog is not None)
            self.curve.show_program(prog)

    def chosen(self, n):
        progs = self.win.song.programs[self.kind]

        def change(song):
            if n > len(progs):
                steps = {"wave": [("wave", 0x41, 0)], "pulse": [("set", 2048)],
                         "filter": [("mode", 1, 15, 1), ("cutoff", 80)]}[self.kind]
                song.programs[self.kind].append(Program(self.kind, self.win.instrument().name, steps))
            setattr(song.instruments[self.win.current - 1], self.kind, n)
        if self.win.instrument():
            self.win.edit(f"{self.kind} program", change)

    def make_own(self):
        def change(song):
            i = song.instruments[self.win.current - 1]
            prog = clone(song.programs[self.kind][getattr(i, self.kind) - 1])
            prog.name = i.name
            song.programs[self.kind].append(prog)
            setattr(i, self.kind, len(song.programs[self.kind]))
        self.win.edit("copy program", change)

    def do_rename(self):
        prog = self.win.song.programs[self.kind][self.number() - 1]
        name, ok = QInputDialog.getText(self, "Rename program", "Name:", QLineEdit.Normal, prog.name)
        if ok:
            n = self.number()
            self.win.edit("rename program", lambda s: setattr(s.programs[self.kind][n - 1], "name", name.strip()))

    def edited(self, value):
        n = self.number()

        def change(song):
            prog = song.programs[self.kind][n - 1]
            prog.steps, prog.loop = list(value[0]), value[1]
        self.win.edit(f"{self.kind} program", change, key=(self.kind, n))


class ArpeggioGrid(QWidget):
    """A step a column, a semitone a row.  Drag to draw; the arrow keys do it too."""
    edited = Signal(list)
    picked = Signal(str)
    LOW, HIGH = -12, 24
    LEFT, CELL_H = 34, 13

    def __init__(self, fewest=1):
        super().__init__()
        self.fewest = fewest
        self.pitches, self.at = [0], 0
        self.stroke = 0                     # counts what undo should take back one by one
        self.low, self.high = self.LOW, self.HIGH
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.show_pitches([0])

    def show_pitches(self, pitches, beside=()):
        """beside: the pitches of a grid next to this one, which has to have the same rows."""
        self.pitches = list(pitches)
        self.at = min(self.at, len(pitches) - 1)
        self.low, self.high = min(self.LOW, *pitches, *beside), max(self.HIGH, *pitches, *beside)
        self.setFixedHeight((self.high - self.low + 1) * self.CELL_H)
        self.setMinimumWidth(self.LEFT + 12 * len(pitches))
        self.update()

    def cell_w(self):
        return min(44.0, (self.width() - self.LEFT) / len(self.pitches))

    def y(self, pitch):
        return (self.high - pitch) * self.CELL_H

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), PANE)
        w, end = self.cell_w(), self.LEFT + self.cell_w() * len(self.pitches)
        f = p.font()
        f.setPixelSize(10)
        p.setFont(f)
        for pitch in range(self.low, self.high + 1):
            r = QRectF(self.LEFT, self.y(pitch), end - self.LEFT, self.CELL_H)
            if pitch % 12 == 0:
                p.fillRect(r, BAR.lighter(125))
            elif pitch % 12 in (1, 3, 6, 8, 10):    # as on a piano, with the played note for a C
                p.fillRect(r, QColor(19, 20, 23))
            p.setPen(TEXT if pitch % 12 == 0 else DIM)
            p.drawText(QRectF(0, self.y(pitch), self.LEFT - 6, self.CELL_H), Qt.AlignRight | Qt.AlignVCenter, f"{pitch:+d}")
        p.setPen(LINE)
        for n in range(len(self.pitches) + 1):
            p.drawLine(QPointF(self.LEFT + n * w, 0), QPointF(self.LEFT + n * w, self.height()))
        for n, pitch in enumerate(self.pitches):
            r = QRectF(self.LEFT + n * w + 1, self.y(pitch) + 1, w - 2, self.CELL_H - 2)
            p.fillRect(r, FX_INK)
            if n == self.at and self.hasFocus():
                p.setPen(QPen(QColor(255, 255, 255), 1.5))
                p.drawRect(r)

    def set(self, n, pitch):
        pitch = min(max(pitch, self.low), self.high)
        self.at = n
        if self.pitches[n] != pitch:
            self.pitches[n] = pitch
            self.edited.emit(list(self.pitches))
        self.update()

    def hit(self, pos):
        n = int((pos.x() - self.LEFT) // self.cell_w())
        return n, self.high - int(pos.y() // self.CELL_H)

    def mousePressEvent(self, e):
        self.stroke += 1
        n, pitch = self.hit(e.position())
        if 0 <= n < len(self.pitches):
            if e.button() == Qt.LeftButton:
                self.set(n, pitch)
            elif e.button() == Qt.RightButton and len(self.pitches) > self.fewest:
                del self.pitches[n]
                self.at = min(n, len(self.pitches) - 1)
                self.edited.emit(list(self.pitches))

    def mouseMoveEvent(self, e):
        n, pitch = self.hit(e.position())
        if e.buttons() & Qt.LeftButton:     # every column the mouse went over, however fast
            n = min(max(n, 0), len(self.pitches) - 1)
            step = 1 if n > self.at else -1
            for k in range(self.at + step, n, step):
                self.set(k, pitch)
            self.set(n, pitch)
        if self.low <= pitch <= self.high:
            self.picked.emit(f"{pitch:+d}: a {note_name(48 + pitch)} when a {note_name(48)} is played")

    def keyPressEvent(self, e):
        moves = {Qt.Key_Left: -1, Qt.Key_Right: 1}
        turns = {Qt.Key_Up: 1, Qt.Key_Down: -1, Qt.Key_PageUp: 12, Qt.Key_PageDown: -12}
        if e.key() in moves:
            self.at = min(max(self.at + moves[e.key()], 0), len(self.pitches) - 1)
            self.update()
        elif e.key() in turns:
            self.stroke += 1
            self.set(self.at, self.pitches[self.at] + turns[e.key()])
        else:
            super().keyPressEvent(e)


class ArpeggioDialog(QDialog):
    """The current instrument's wave program as an arpeggio.  It writes the steps one could type as well."""
    PICKS = ("None", "Noise", "Saw", "Its own")

    def __init__(self, win):
        super().__init__(win)
        self.win, self.arp, self.showing = win, None, False
        self.setWindowTitle("Arpeggio")
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.grid = ArpeggioGrid()
        self.grid.edited.connect(lambda p: self.change(pitches=p))
        self.grid.picked.connect(lambda t: self.hint.setText(t))
        self.hint = QLabel()
        self.length = spin(1, c64song.ARPEGGIO_STEPS, self.set_length)
        self.speed = spin(1, 50, lambda v: self.change(frames=v))
        self.speed.setToolTip("How long each step lasts; a frame is a 50th of a second.  1 is the bubbling chord.")
        self.repeat = QCheckBox("Repeat")
        self.repeat.setToolTip("Off: it runs through once and stays on the last pitch")
        self.repeat.toggled.connect(lambda v: self.change(repeat=v))
        self.listen = QPushButton("Listen")
        self.listen.setCheckable(True)
        self.listen.setToolTip("Hold a note and hear every change; without it a change plays a short note")
        self.listen.toggled.connect(self.set_listen)

        self.body = QWidget()
        box = QVBoxLayout(self.body)
        box.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        for text, w in (("Chord: steps", self.length), ("  Frames each", self.speed)):
            row.addWidget(QLabel(text))
            row.addWidget(w)
        row.addWidget(self.repeat)
        row.addStretch(1)
        row.addWidget(self.listen)
        box.addLayout(row)
        chords = QGridLayout()
        chords.setSpacing(3)
        for n, (name, pitches) in enumerate(c64song.CHORDS):
            b = self.button(name, lambda _=False, p=pitches: self.change(pitches=list(p), repeat=True),
                            " ".join(f"{x:+d}" for x in pitches))
            chords.addWidget(b, n // 5, n % 5)
        for n, (name, slot, tip) in enumerate((
                ("Backwards", lambda: self.turn(lambda p: p[::-1]), "The same pitches from the end"),
                ("Up and down", lambda: self.turn(lambda p: p + p[-2:0:-1]), "... and back again, without the ends twice"),
                ("+ Octave", lambda: self.turn(lambda p: p + [x + 12 for x in p]), "The same again an octave higher"),
                ("Double", lambda: self.turn(lambda p: [x for x in p for _ in (0, 1)]), "Every step twice"),
                ("Bloop", lambda: self.change(pitches=[0, 3, 6, 9, 12, 15], repeat=False, frames=1),
                 "Once quickly upwards, like a drop of water; try a short decay and no sustain"))):
            chords.addWidget(self.button(name, slot, tip), 2, n)
        box.addLayout(chords)
        self.make_strum(box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        grids = QWidget()
        row = QHBoxLayout(grids)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.strings, 1, Qt.AlignTop)
        row.addWidget(self.grid, 1, Qt.AlignTop)
        scroll.setWidget(grids)
        box.addWidget(scroll, 1)
        box.addWidget(self.hint)
        self.keep = self.button("Keep a copy for patterns", self.keep_copy,
                                "Adds this arpeggio as a program of its own, for the effect wprog: with it a pattern\n"
                                "changes the chord without another instrument")
        keep = QHBoxLayout()
        keep.addWidget(self.keep)
        keep.addWidget(self.up)
        box.addLayout(keep)
        self.replace = self.button("Make it an arpeggio", self.make, "Undo brings the old program back")
        outer = QVBoxLayout(self)
        outer.addWidget(self.title)
        outer.addWidget(self.replace)
        outer.addWidget(self.body, 1)
        self.quiet = QTimer(self, singleShot=True, interval=700)
        self.quiet.timeout.connect(self.release)
        self.again = QTimer(self, interval=1500)        # an instrument that fades away has to be struck again
        self.again.timeout.connect(self.strike)
        self.resize(620, 800)

    def make_strum(self, box):
        """What goes over the strings once before the chord repeats."""
        self.strings = ArpeggioGrid(2)
        self.strings.edited.connect(lambda p: self.change_strum(pitches=p))
        self.strings.picked.connect(lambda t: self.hint.setText(t))
        self.strummed = QCheckBox("Strum first")
        self.strummed.setToolTip("Goes over the strings once, in the grid at the left, before the chord at the right repeats")
        self.strummed.toggled.connect(self.set_strummed)
        self.string_count = spin(2, c64song.STRUM_STEPS, self.set_strings)
        self.string_speed = spin(1, 8, lambda v: self.change_strum(frames=v))
        self.string_speed.setToolTip("How long until the next string: 1 is a quick stroke, 3 a slow one")
        self.pick = QComboBox()
        self.pick.addItems(self.PICKS)
        self.pick.setToolTip("The one frame before the first string")
        self.pick.activated.connect(self.set_pick)
        self.reverse = self.button("Turn", lambda: self.change_strum(pitches=self.arp.strum().pitches[::-1]),
                                   "From the other side: down or up")
        row = QHBoxLayout()
        row.addWidget(self.strummed)
        for text, w in (("  Strings", self.string_count), ("  Frames each", self.string_speed), ("  Pick", self.pick)):
            row.addWidget(QLabel(text))
            row.addWidget(w)
        row.addWidget(self.reverse)
        row.addStretch(1)
        box.addLayout(row)
        guitar = QGridLayout()
        guitar.setSpacing(3)
        for name, frets in c64song.GUITAR_CHORDS:
            strings, ring = c64song.guitar_chord(frets)
            guitar.addWidget(self.button(name, lambda _=False, s=strings, r=ring: self.guitar_chord(s, r),
                                         f"Strum it as a guitar's {name}, {frets}: {' '.join(f'{x:+d}' for x in strings)}\n"
                                         "The shape counts, not the key: your note is its lowest string"),
                             ("", "m", "7").index(name[1:]), "EADCG".index(name[0]))
        box.addLayout(guitar)
        self.up = self.button("Upstroke for patterns", self.keep_upstroke,
                              "Adds the way back over the high strings as a program of its own.  Write its wprog next to a note,\n"
                              "and that note is strummed upwards")

    def button(self, text, slot, tip):
        b = QPushButton(text)
        b.setAutoDefault(False)
        b.setToolTip(tip)

        def clicked():
            self.grid.stroke += 1
            slot()
        b.clicked.connect(clicked)
        return b

    # --- the program ---------------------------------------------------------------------------------------

    def program(self):
        i = self.win.instrument()
        return self.win.song.programs["wave"][i.wave - 1] if i and i.wave else None

    def refresh(self):
        i, prog = self.win.instrument(), self.program()
        self.arp = c64song.Arpeggio.read(prog.steps, prog.loop) if prog else None
        fits = self.arp is not None and len(self.arp.pitches) <= c64song.ARPEGGIO_STEPS
        self.body.setVisible(fits)
        self.replace.setVisible(not fits)
        self.replace.setEnabled(i is not None)
        name = f"<b>{i.name}</b>" if i else "No instrument"
        if not fits:
            self.title.setText(f"{name}: its wave program is more than an arpeggio on one waveform." if prog else
                               f"{name} has no wave program.")
            return
        users = [u for u in self.win.song.program_users("wave", i.wave) if u != (i.name or f"instrument {self.win.current}")]
        strum = self.arp.strum()
        head = len(strum.pick if strum else self.arp.head)
        self.title.setText(f"{name}, {c64song.waveform_text(self.arp.wave)}"
                           + (f", after {head} step{'s' * (head > 1)} that start the note" if head else "")
                           + (f"<br>This also changes: {', '.join(users[:5])}{' ...' if len(users) > 5 else ''}" if users else ""))
        self.showing = True
        self.grid.show_pitches(self.arp.pitches, strum.pitches if strum else ())
        for w in (self.strings, self.string_count, self.string_speed, self.pick, self.reverse, self.up):
            (w.setVisible if w is self.strings else w.setEnabled)(strum is not None)
        self.strummed.setChecked(strum is not None)
        if strum:
            self.strings.show_pitches(strum.pitches, self.arp.pitches)
            self.string_count.setValue(len(strum.pitches))
            self.string_speed.setValue(strum.frames)
            self.pick.setCurrentIndex(self.pick_of(strum))
        self.length.setValue(len(self.arp.pitches))
        self.speed.setValue(self.arp.frames)
        self.repeat.setChecked(self.arp.repeat)
        self.showing = False

    def change(self, **fields):
        if self.showing or self.arp is None:
            return
        arp = clone(self.arp)
        arp.__dict__.update(fields)
        number = self.win.instrument().wave

        def apply(song):
            prog = song.programs["wave"][number - 1]
            prog.steps, prog.loop = arp.steps()
        self.win.edit("arpeggio", apply, key=("arpeggio", number, self.grid.stroke, self.strings.stroke, *fields))
        # a single step says nothing about speed and repeating, so what was set is kept for the next ones
        self.arp = arp
        self.showing = True
        self.speed.setValue(arp.frames)
        self.repeat.setChecked(arp.repeat)
        self.showing = False
        if not self.listen.isChecked() and not self.win.audio.playing:
            self.strike()
            self.quiet.start()

    # --- the strum -----------------------------------------------------------------------------------------

    def pick_of(self, strum):
        p = strum.pick
        return (0 if not p else 1 if p == list(c64song.Strum.NOISE) else
                2 if len(p) == 1 and p[0][:2] == ("wave", 0x21) else 3)

    def change_strum(self, **fields):
        strum = self.arp.strum() if self.arp and not self.showing else None
        if strum:
            saw = self.pick_of(strum) == 2 and "pick" not in fields
            strum.__dict__.update(fields)
            if saw:                         # it belongs to the first string
                strum.pick = [("wave", 0x21, strum.pitches[0])]
            self.change(head=strum.steps(self.arp.wave))

    def set_strummed(self, on):
        if self.arp is None or self.showing:
            return
        strum = self.arp.strum()
        if on and strum is None:
            strings = sorted(set(self.arp.pitches))[:c64song.STRUM_STEPS - 1]
            strings = sorted({*strings, strings[0] + 12 if strings[0] < 84 else strings[0] - 12})
            self.change(head=c64song.Strum(strings, 1, self.arp.head).steps(self.arp.wave))
        elif not on and strum:
            self.change(head=strum.pick)

    def set_strings(self, n):
        if self.arp and self.arp.strum():
            p = self.arp.strum().pitches
            self.change_strum(pitches=p[:n] + [p[-1]] * (n - len(p)))

    def set_pick(self, n):
        strum = self.arp.strum() if self.arp else None
        if strum and n < 3:
            self.grid.stroke += 1
            self.change_strum(pick=[[], list(c64song.Strum.NOISE), [("wave", 0x21, strum.pitches[0])]][n])

    def guitar_chord(self, strings, ring):
        """The chord, strummed as it was before: how fast, from which side and with what pick."""
        old = self.arp.strum()
        strum = old or c64song.Strum([0, 12], 1, c64song.Strum.NOISE)
        if strum.pitches[0] > strum.pitches[-1]:
            strings = strings[::-1]
        if self.pick_of(strum) == 2:
            strum.pick = [("wave", 0x21, strings[0])]
        strum.pitches = strings
        self.change(pitches=ring, repeat=True, frames=1, head=strum.steps(self.arp.wave))

    def keep_upstroke(self):
        number, arp = [0], self.arp.upstroke()
        name = self.program().name or self.win.instrument().name or "strum"

        def apply(song):
            number[0] = songscore.add_program(song, f"{name} up", arp)
        try:
            self.win.edit("keep upstroke", apply)
        except FormatError as e:
            self.hint.setText(str(e))
            return
        self.hint.setText(f"wprog {number[0]} next to a note strums it upwards")

    def set_length(self, n):
        if self.arp:
            p = self.arp.pitches
            self.change(pitches=p[:n] + [p[-1]] * (n - len(p)))

    def turn(self, f):
        pitches = f(self.arp.pitches)
        if len(pitches) > c64song.ARPEGGIO_STEPS or not all(-32 <= p <= 95 for p in pitches):
            self.hint.setText("That would be too much")
        else:
            self.change(pitches=pitches)

    def make(self):
        """Out of whatever there is now: its start and its waveform stay."""
        def apply(song):
            i = song.instruments[self.win.current - 1]
            if not i.wave:
                song.programs["wave"].append(Program("wave", i.name))
                i.wave = len(song.programs["wave"])
            prog = song.programs["wave"][i.wave - 1]
            # noise has no pitch to speak of, so the first waveform that does
            n = next((n for n, s in enumerate(prog.steps) if s[0] == "wave" and (s[1] or 0) & 0x70), None)
            head, wave = (prog.steps[:n], prog.steps[n][1] | 1) if n is not None else (prog.steps[:0], 0x41)
            prog.steps, prog.loop = c64song.Arpeggio([0, 4, 7], 1, True, wave, head).steps()
        self.win.edit("make an arpeggio", apply)

    def keep_copy(self):
        if len(self.win.song.programs["wave"]) >= c64song.PROGRAMS:
            self.hint.setText(f"A song has room for {c64song.PROGRAMS} wave programs")
            return
        chord = next((n.lower() for n, p in c64song.CHORDS if list(p) == self.arp.pitches),
                     " ".join(map(str, self.arp.pitches[:6])))
        prog = clone(self.program())
        prog.name = f"arpeggio {chord}"
        self.win.edit("keep arpeggio", lambda s: s.programs["wave"].append(prog))
        self.hint.setText(f"wprog {len(self.win.song.programs['wave'])} in a pattern plays it")

    # --- sound ---------------------------------------------------------------------------------------------

    def strike(self):
        self.win.try_instrument()

    def release(self):
        self.win.release_note(self.win.patterns.voice)

    def set_listen(self, on):
        self.win.audio.hold(on)
        self.quiet.stop()
        if on:
            self.strike()
            self.again.start()
        else:
            self.again.stop()
            self.release()

    def hideEvent(self, e):
        self.listen.setChecked(False)
        super().hideEvent(e)


class InstrumentPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.list = QListWidget()
        self.list.setFixedHeight(150)
        self.list.currentRowChanged.connect(lambda r: r >= 0 and win.choose_instrument(r + 1))
        self.list.itemDoubleClicked.connect(lambda _: win.try_instrument())
        buttons = QHBoxLayout()
        for text, slot, tip in (("New", win.new_instrument, "A new instrument"),
                                ("Presets ...", win.show_presets, "Ready-made drums, guitars, basses, keys, leads, bowed strings and pads"),
                                ("Copy", win.copy_instrument, "A copy of this one; it shares the programs"),
                                ("Import ...", win.import_instrument, "From another song or a GoatTracker .ins file"),
                                ("Remove", win.remove_instrument, "Remove it, if no pattern uses it")):
            b = QPushButton(text)
            b.clicked.connect(slot)
            b.setToolTip(tip)
            buttons.addWidget(b)
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda t: self.set(name=t))
        self.env = Envelope()
        self.env.edited.connect(lambda ad, sr: self.set(ad=ad, sr=sr))
        self.restart = combo(("hard: silence the old note, then start", "soft: only release the old note",
                              "legato: let the old note run into this one"),
                             lambda n: self.set(restart=c64song.RESTARTS[n]))
        self.gate = spin(1, 63, lambda v: self.set(gate_timer=v), " frames early")
        self.gate.setToolTip("How long before the next note this one is let go.  Less than the frames of a row.")
        self.first = QLineEdit()
        self.first.setToolTip("The waveform of the frame before the wave program starts; gate+test is a clean start.\n"
                              "keep: no change, open or close: only the gate")
        self.first.editingFinished.connect(self.first_done)
        self.vib = QLineEdit()
        self.vib.setPlaceholderText("none, or 3:64, or 3:st/16")
        self.vib.setToolTip("Frames one way, and how far each frame.\nst/16, a 16th of a semitone, is the same for all notes.")
        self.vib.editingFinished.connect(self.vib_done)
        self.delay = spin(0, 254, lambda v: self.set(vibrato_delay=v), " frames delay")
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow(self.env)
        form.addRow("New note", self.restart)
        form.addRow("Let go", self.gate)
        form.addRow("First frame", self.first)
        row = QHBoxLayout()
        row.addWidget(self.vib)
        row.addWidget(self.delay)
        form.addRow("Vibrato", row)
        self.programs = [ProgramBox(win, k) for k in KINDS]
        self.body = QWidget()
        inner = QVBoxLayout(self.body)
        inner.setContentsMargins(4, 4, 4, 4)
        inner.addLayout(form)
        for b in self.programs:
            inner.addWidget(b)
        inner.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.body)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        box = QVBoxLayout(self)
        box.setContentsMargins(4, 4, 4, 4)
        box.addWidget(self.list)
        box.addLayout(buttons)
        box.addWidget(scroll, 1)

    def set(self, **fields):
        n = self.win.current

        def change(song):
            for k, v in fields.items():
                setattr(song.instruments[n - 1], k, v)
        if self.win.instrument():
            self.win.edit("instrument", change, key=("instrument", n, *fields))

    def vib_done(self):
        i = self.win.instrument()
        text = self.vib.text().strip()
        try:
            value = c64song.parse_vibrato(text) if text not in ("", "none") else 0
        except FormatError as e:
            self.win.status(str(e))
            return
        if i and value != i.vibrato:
            self.set(vibrato=value)

    def first_done(self):
        i = self.win.instrument()
        text = self.first.text().strip()
        try:
            value = c64song.FIRST_WAVES[text] if text in c64song.FIRST_WAVES else c64song.parse_waveform(text)
        except FormatError as e:
            self.win.status(str(e))
            return
        if i and value != i.first_wave:
            self.set(first_wave=value)

    def refresh(self):
        song, i = self.win.song, self.win.instrument()
        self.list.blockSignals(True)
        self.list.clear()
        for n, x in enumerate(song.instruments, 1):
            item = QListWidgetItem(f"{n:02d}  {x.name}")
            item.setForeground(instrument_color(n).darker(130) if self.palette().base().color().value() > 128
                               else instrument_color(n))
            self.list.addItem(item)
        self.list.setCurrentRow(self.win.current - 1)
        self.list.blockSignals(False)
        self.body.setEnabled(i is not None)
        if i:
            if self.name.text() != i.name:
                quietly(self.name, "setText", i.name)
            self.env.show_value(i.ad, i.sr)
            quietly(self.restart, "setCurrentIndex", c64song.RESTARTS.index(i.restart))
            quietly(self.gate, "setValue", i.gate_timer)
            quietly(self.delay, "setValue", i.vibrato_delay)
            self.vib.setText(c64song.vibrato_text(i.vibrato) if i.vibrato else "")
            names = {v: k for k, v in c64song.FIRST_WAVES.items()}
            self.first.setText(names.get(i.first_wave) or c64song.waveform_text(i.first_wave))
        for b in self.programs:
            b.refresh()
        if self.win.arpeggio is not None:
            self.win.arpeggio.refresh()


def parse_effect_steps(text):
    steps = []
    for n, line in enumerate(text.splitlines()):
        if line.strip():
            try:
                steps.append(c64song.parse_effect_step(line))
            except FormatError as e:
                e.line = n
                raise
    if not 1 <= len(steps) <= c64song.SFX_STEPS:
        raise FormatError(f"an effect has 1 to {c64song.SFX_STEPS} steps")
    return steps


class EffectsPanel(QWidget):
    """The game's sound effects.  They play over the song, if that is playing."""

    def __init__(self, win):
        super().__init__()
        self.win, self.current = win, 0
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.choose)
        self.list.itemActivated.connect(lambda _: self.play())
        buttons = QHBoxLayout()
        for text, slot in (("▶ Play", self.play), ("New", self.new), ("Copy", self.copy), ("Remove", self.remove)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda t: self.set(name=t))
        self.constant = QLabel()
        self.constant.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.priority = spin(1, 9, lambda v: self.set(priority=v))
        self.priority.setToolTip("When two effects want the same voice the higher one gets it, or the later one if they are equal")
        self.voice = combo([f"SID {s + 1}, voice {v + 1}" for s in (0, 1) for v in range(3)], lambda n: self.set(voice=n + 1))
        self.mono = combo([f"voice {v + 1}" for v in range(3)], lambda n: self.set(mono=n + 1))
        self.env = Envelope()
        self.env.edited.connect(lambda ad, sr: self.set(ad=ad, sr=sr))
        self.steps = StepsEdit(parse_effect_steps, c64song.EFFECT_HELP, 8)
        self.steps.edited.connect(lambda v: self.set(steps=v))
        self.body = QWidget()
        form = QFormLayout(self.body)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Name", self.name)
        form.addRow("In the source", self.constant)
        form.addRow("Priority", self.priority)
        form.addRow("With two SIDs", self.voice)
        form.addRow("With one SID", self.mono)
        form.addRow(self.env)
        form.addRow(QLabel("Frames, waveform, note, slide a frame, pulse width:"))
        form.addRow(self.steps)
        form.addRow(self.steps.message)
        box = QVBoxLayout(self)
        box.setContentsMargins(4, 4, 4, 4)
        box.addWidget(self.list, 1)
        box.addLayout(buttons)
        box.addWidget(self.body)
        box.addStretch(0)

    def effect(self):
        fx = self.win.effects.effects
        return fx[self.current] if self.current < len(fx) else None

    def choose(self, n):
        if n >= 0:
            self.current = n
            self.steps.valid = None
            self.refresh()

    def set(self, **fields):
        n = self.current

        def change(effects):
            for k, v in fields.items():
                setattr(effects.effects[n], k, v)
        if self.effect():
            self.win.edit("sound effect", change, self.win.effects, key=("effect", n, *fields))

    def play(self):
        if self.effect():
            self.win.audio.effect(self.win.effects.number(self.effect()))

    def new(self):
        self.win.edit("new sound effect", lambda e: e.effects.append(c64song.Effect(f"effect{len(e.effects) + 1}")),
                      self.win.effects)
        self.list.setCurrentRow(self.list.count() - 1)

    def copy(self):
        def change(e):
            new = clone(e.effects[self.current])
            new.name += "2"
            e.effects.append(new)
        if self.effect():
            self.win.edit("copy sound effect", change, self.win.effects)
            self.list.setCurrentRow(self.list.count() - 1)

    def remove(self):
        if self.effect():
            self.win.edit("remove sound effect", lambda e: e.effects.pop(self.current), self.win.effects)

    def refresh(self):
        fx = self.win.effects.effects
        self.current = min(self.current, max(0, len(fx) - 1))
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([e.name for e in fx])
        self.list.setCurrentRow(self.current)
        self.list.blockSignals(False)
        e = self.effect()
        self.body.setEnabled(e is not None)
        if e:
            if self.name.text() != e.name:
                quietly(self.name, "setText", e.name)
            self.constant.setText("SFX_" + c64song._constant(e.name))
            quietly(self.priority, "setValue", e.priority)
            quietly(self.voice, "setCurrentIndex", e.voice - 1)
            quietly(self.mono, "setCurrentIndex", e.mono - 1)
            self.env.show_value(e.ad, e.sr)
            self.steps.show_value(e.steps, "\n".join(map(c64song.effect_step_text, e.steps)))


def shortcuts():
    """(rows of where, input and effect, the text below) of the table in README.md, which is the only list of them."""
    with open(os.path.join(c64song.ROOT, "README.md"), encoding="utf-8") as f:
        text = f.read().split("### Lauschangriff", 1)[1]
    table, notes = text[text.index("| where"):].split("\n\n", 2)[:2]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()[2:]], notes


class ShortcutsDialog(QDialog):
    """All keys.  It can stay open next to the window."""

    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Keys and mouse")
        self.resize(900, 800)

        def show(text):
            return re.sub("`(.+?)`", r"<b>\1</b>", html.escape(text))
        rows, notes = shortcuts()
        out = []
        for where, keys, effect in rows:
            new = f"<tr><td colspan=2><h3>{show(where.replace('...', 'pattern,'))}</h3></td></tr>" if where else ""
            out.append(f"{new}<tr><td>{show(keys)}</td><td>{show(effect)}</td></tr>")
        self.text = QTextBrowser()
        self.text.setHtml(f"<table cellpadding=3>{''.join(out)}</table><p>{show(notes)}</p>")
        QVBoxLayout(self).addWidget(self.text)


class PresetsDialog(QDialog):
    """The presets by group.  Choosing one plays it, a double click takes it; it stays open for more."""
    OCTAVES = {"Bass": 2, "Guitars": 3}     # where a group is usually played; the others at 4

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Instrument presets")
        self.resize(360, 600)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemDoubleClicked.connect(lambda *_: self.add())
        self.tree.itemClicked.connect(lambda *_: self.play())
        self.tree.currentItemChanged.connect(lambda *_: self.select())
        self.octave = spin(-3, 3, lambda _: self.play())
        self.octave.setPrefix("Octave ")
        self.octave.setToolTip("Hear it higher or lower than usual; drums are always the same")
        add = QPushButton("Add to the song")
        add.clicked.connect(self.add)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        for b in (add, close):
            b.setAutoDefault(False)
        self.quiet = QTimer(self, singleShot=True, interval=600)
        self.quiet.timeout.connect(win.audio.preview_off)
        self.played = None
        keep = QPushButton("Keep the current instrument as a preset ...")
        keep.setAutoDefault(False)
        keep.clicked.connect(self.keep)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.menu)
        note = QLabel("Click or use the arrow keys to listen, double click to add.  Right click removes one.")
        note.setWordWrap(True)
        row = QHBoxLayout()
        for w in (self.octave, add, close):
            row.addWidget(w)
        box = QVBoxLayout(self)
        box.addWidget(note)
        box.addWidget(self.tree)
        box.addLayout(row)
        box.addWidget(keep)
        self.fill()

    def fill(self, select=None):
        """Read the presets and list them; select: the full name of one."""
        self.presets = c64song.load_presets()
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = {}
        for n, i in enumerate(self.presets.instruments):
            group, name = i.name.split(": ", 1)
            if group not in groups:
                groups[group] = QTreeWidgetItem(self.tree, [group])
                groups[group].setExpanded(True)
            item = QTreeWidgetItem(groups[group], [name])
            item.setData(0, Qt.UserRole, n)
            if i.name == select:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
        self.groups = list(groups)
        self.tree.blockSignals(False)

    def keep(self):
        i = self.win.instrument()
        if i is None:
            return
        d = QDialog(self)
        d.setWindowTitle("Keep as a preset")
        name, group = QLineEdit(i.name), QComboBox()
        group.addItems(self.groups + ["Mine"] * ("Mine" not in self.groups))
        group.setEditable(True)
        group.setCurrentText("Mine")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        form = QFormLayout(d)
        form.addRow("Name", name)
        form.addRow("Group", group)
        form.addRow(buttons)
        if d.exec() == QDialog.Accepted:
            self.keep_as(group.currentText(), name.text())

    def keep_as(self, group, name):
        group, name = group.replace(":", "").strip(), name.strip()
        if not group or not name:
            self.win.status("A preset needs a name and a group")
            return
        full = f"{group}: {name}"
        if any(i.name == full for i in self.presets.instruments) and QMessageBox.question(
                self, "Presets", f"Replace the preset {name!r} in {group}?") != QMessageBox.Yes:
            return
        self.change(lambda: c64song.save_preset(self.win.song, self.win.current, group, name), full)

    def menu(self, pos):
        item = self.tree.itemAt(pos)
        n = item.data(0, Qt.UserRole) if item else None
        if n is not None:
            m = QMenu(self)
            m.addAction(f"Remove {item.text(0)!r} from the presets", lambda: self.remove(n))
            m.exec(self.tree.viewport().mapToGlobal(pos))

    def remove(self, n):
        full = self.presets.instruments[n].name
        if QMessageBox.question(self, "Presets", f"Remove {full!r}?  Songs that use it keep theirs.") == QMessageBox.Yes:
            self.change(lambda: c64song.remove_preset(full))

    def change(self, what, select=None):
        try:
            what()
        except (FormatError, OSError) as e:
            QMessageBox.warning(self, "Presets", str(e))
        self.fill(select)

    def chosen(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def select(self):
        self.play()
        self.played = self.chosen()

    def play(self):
        n = self.chosen()
        if n is None:
            return
        if self.played is not None:         # the click that selected it has played it already
            self.played = None
            if self.quiet.isActive():
                return
        octave = self.OCTAVES.get(self.presets.instruments[n].name.split(":")[0], 4) + self.octave.value()
        alone = Song("preset")              # all presets together do not fit the player's tables
        c64song.take_instrument(alone, self.presets, n, 0)
        try:
            self.win.audio.preview(alone, 1, FIRST + 12 * octave, self.win.song.chip)
        except (FormatError, sidemu.EmulatorError) as e:
            self.win.status(str(e))
        self.quiet.start()

    def add(self):
        n = self.chosen()
        if n is not None:
            voice = self.win.patterns.voice % 3
            self.win.add_instrument("preset", lambda s: c64song.take_instrument(s, self.presets, n, voice))
            self.win.status(f"{self.win.instrument().name} is instrument {self.win.current}")

    def closeEvent(self, e):
        self.win.audio.preview_off()
        super().closeEvent(e)


class SongPanel(QWidget):
    """Title and the like, the tunes, and what the song costs the game."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        form = QFormLayout()
        self.texts = {}
        for field in ("title", "author", "released"):
            e = self.texts[field] = QLineEdit()
            e.setMaxLength(31)
            e.textEdited.connect(lambda t, f=field: win.edit("song", lambda s: setattr(s, f, t), key=("song", f)))
            form.addRow(field.capitalize(), e)
        self.chip = combo(("6581, the old SID", "8580, the new SID"),
                          lambda n: win.edit("chip", lambda s: setattr(s, "chip", (6581, 8580)[n])))
        form.addRow("Sounds like", self.chip)
        self.sids = combo(("one SID", "two SIDs"), self.set_sids)
        form.addRow("Written for", self.sids)
        self.tune_name = QLineEdit()
        self.tune_name.textEdited.connect(lambda t: win.edit("tune name", lambda s: setattr(s.tunes[win.tune], "name", t),
                                                             key=("tune", win.tune)))
        form.addRow("Tune", self.tune_name)
        self.tempo = spin(3, 127, lambda v: win.edit("tempo", lambda s: setattr(s.tunes[win.tune], "tempo", v),
                                                     key=("tempo", win.tune)), " frames a row")
        form.addRow("Tempo", self.tempo)
        row = QHBoxLayout()
        for text, slot in (("New tune", self.new_tune), ("Remove tune", self.remove_tune)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        form.addRow(row)
        self.cost = QLabel()
        self.cost.setTextFormat(Qt.RichText)
        self.problems = QLabel()
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet("color:#d08040")
        self.problems.setAlignment(Qt.AlignTop)
        box = QVBoxLayout(self)
        box.addLayout(form)
        box.addWidget(self.cost)
        box.addWidget(self.problems, 1)

    def set_sids(self, n):
        win = self.win
        if n == 0 and any(t.tracks[v].order for t in win.song.tunes for v in range(3, 6)):
            win.status("The second SID's tracks stay in the song, but only the version for one SID is shown")
        win.edit("SIDs", lambda s: setattr(s, "sids", n + 1))
        win.set_version(n + 1)

    def new_tune(self):
        self.win.edit("new tune", lambda s: s.tunes.append(Tune(f"tune {len(s.tunes)}")))
        self.win.set_tune(len(self.win.song.tunes) - 1)

    def remove_tune(self):
        if len(self.win.song.tunes) > 1:
            n = self.win.tune
            self.win.edit("remove tune", lambda s: s.tunes.pop(n))

    def refresh(self):
        s = self.win.song
        for f, e in self.texts.items():
            if e.text() != getattr(s, f):
                quietly(e, "setText", getattr(s, f))
        quietly(self.chip, "setCurrentIndex", (6581, 8580).index(s.chip))
        quietly(self.sids, "setCurrentIndex", s.sids - 1)
        t = s.tunes[self.win.tune]
        if self.tune_name.text() != t.name:
            quietly(self.tune_name, "setText", t.name)
        quietly(self.tempo, "setValue", t.tempo)

    def show_cost(self, sizes, worst):
        rows = "".join(f"<tr><td>{n} SID{'s' * (n - 1)}:&nbsp;</td><td align=right>{size} bytes</td></tr>"
                       for n, size in sizes)
        lines = f"{worst / sidemu.LINE_CYCLES:.0f} raster lines" if worst else "not played yet"
        self.cost.setText(f"<table>{rows}<tr><td>Worst frame:&nbsp;</td><td>{lines}</td></tr></table>")
        self.cost.setToolTip("Without the player, which takes about 2k.  The worst frame is that of what was played\n"
                             "since the song was opened or the number of SIDs changed.")
        self.problems.setText("\n".join(text for _, text in self.win.song.problems()[:12]))


class ExportDialog(QDialog):
    """Write the song and the sound effects for the engine, and have the game built with them."""
    # What the player may take is not a number of its own: the rest of the frame counts too.  This is where the scrolling's
    # worst frames came out at their limit, see "Music" in CLAUDE.md; `make budget` measures it.
    LINES = 50

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Export to the game")
        self.costs = QLabel()
        self.costs.setTextFormat(Qt.RichText)
        self.problems = QLabel()
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet("color:#d08040")
        self.save = QCheckBox("Save the song and the sound effects too")
        self.save.setChecked(True)
        self.save.setToolTip("make test fails as long as what is exported and what is saved differ")
        self.use = QCheckBox()
        self.use.setChecked(True)
        self.use.toggled.connect(lambda _: self.update_use())
        self.tune = QComboBox()
        self.then = QComboBox()
        self.then.addItems(["do nothing else", "build the cartridge", "build it and run it in VICE"])
        self.sids = QComboBox()
        self.sids.addItems(["for one SID", "for two SIDs"])
        self.then.currentIndexChanged.connect(lambda n: self.sids.setEnabled(n > 0))
        self.sids.setEnabled(False)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.go = QPushButton("Export")
        self.go.setDefault(True)
        self.go.clicked.connect(self.export)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        form = QFormLayout()
        row = QHBoxLayout()
        row.addWidget(self.use)
        row.addWidget(self.tune, 1)
        form.addRow(self.save)
        form.addRow(row)
        row = QHBoxLayout()
        row.addWidget(self.then, 1)
        row.addWidget(self.sids)
        form.addRow("Afterwards", row)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.go)
        buttons.addWidget(close)
        box = QVBoxLayout(self)
        box.addWidget(self.costs)
        box.addWidget(self.problems)
        box.addLayout(form)
        box.addWidget(self.log, 1)
        box.addLayout(buttons)
        self.make = QProcess(self)
        self.make.setWorkingDirectory(c64song.ROOT)
        self.make.setProcessChannelMode(QProcess.MergedChannels)
        self.make.readyReadStandardOutput.connect(
            lambda: self.say(bytes(self.make.readAllStandardOutput()).decode(errors="replace").rstrip()))
        self.make.finished.connect(self.built)
        self.make.errorOccurred.connect(self.not_built)
        self.resize(560, 460)

    def say(self, text):
        self.log.appendPlainText(text)

    def refresh(self):
        """The song as it is now.  Plays both versions through for the worst frame, which takes about a second."""
        song = self.win.song
        name, tune = c64song.used_song()
        self.tune.clear()
        self.tune.addItems([t.name for t in song.tunes])
        constants = [c64song._constant(t.name) for t in song.tunes]
        mine = name == song.name
        self.tune.setCurrentIndex(constants.index(tune) if mine and tune in constants else 0)
        self.use.setText("The game plays this song, starting with" if mine else
                         f"The game plays this song instead of {name}, starting with" if name else
                         "The game plays this song, starting with")
        self.use.setChecked(True)
        self.use.setEnabled(not mine)       # the other way round is to export another one
        self.update_use()
        self.log.clear()
        self.measure()

    def update_use(self):
        self.tune.setEnabled(self.use.isChecked())

    def measure(self):
        song, fx, rows, fits = self.win.song, self.win.effects, "", True
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            room = c64song.room()
            for sids in (1, 2):
                size = c64song.Encoded(song, sids).data_size() + fx.data_size()
                lines = songplay.worst_frame(song, sids) / sidemu.LINE_CYCLES

                def cell(text, good):
                    return f"<td align=right style='{'' if good else 'color:#d04040'}'>&nbsp;&nbsp;{text}</td>"
                fits = fits and size <= room
                rows += (f"<tr><td>{'one SID' if sids == 1 else 'two SIDs'}</td>{cell(f'{size} of {room} bytes', size <= room)}"
                         f"{cell(f'{lines:.0f} of about {self.LINES} raster lines', lines <= self.LINES)}</tr>")
            notes = [t for _, t in song.problems()]
            if not fits:
                notes.insert(0, "The song does not fit: the build will stop. SONG_DATA in src/lib/mem.acme has the room.")
        except (FormatError, sidemu.EmulatorError, OSError) as e:
            notes = [str(e)]
        finally:
            QApplication.restoreOverrideCursor()
        self.costs.setText(f"<b>{song.name}</b> and {len(fx.effects)} sound effects<table>{rows}</table>")
        self.costs.setToolTip("Song and sound effects, without the player, and the player's worst frame.  Whether that fits into the\n"
                              "game's frame is measured by make budget, for two SIDs with SIDS=2.")
        self.problems.setText("\n".join(notes[:8]))
        self.problems.setVisible(bool(notes))

    def export(self):
        if self.make.state() != QProcess.NotRunning:
            return
        win = self.win
        self.log.clear()
        try:
            if self.save.isChecked():
                win.project.save()
                win.undo.setClean()
                win.drop_backup()
                self.say(f"saved {win.song.name}")
            elif not win.undo.isClean():
                self.say("not saved: make test will find the export different from the song")
            paths = [c64song.export(win.song), c64song.export_effects(win.effects)]
            if self.use.isChecked():
                paths.append(c64song.use_song(win.song, self.tune.currentIndex()))
            for p in paths:
                self.say(f"wrote {os.path.relpath(p, c64song.ROOT)}")
        except (FormatError, OSError) as e:
            self.say(f"Failed: {e}")
            return
        if not self.use.isChecked():
            self.say(f"The game still plays {c64song.used_song()[0]}")
        if self.then.currentIndex():
            self.go.setEnabled(False)
            self.make.start("make", ["2sid" if self.sids.currentIndex() else "all"])

    def not_built(self, error):
        if error == QProcess.FailedToStart:
            self.go.setEnabled(True)
            self.say(f"Cannot start make: {self.make.errorString()}")

    def built(self, code, status):
        self.go.setEnabled(True)
        if code or status != QProcess.NormalExit:
            self.say("The build failed.")
            return
        two = self.sids.currentIndex() == 1
        self.say(f"build/engine{'-2sid' if two else ''}.crt is ready")
        if self.then.currentIndex() == 2:
            # on its own, so that the game goes on when the editor is closed
            ok, _ = QProcess.startDetached("make", ["run-2sid" if two else "run"], c64song.ROOT)
            self.say("starting VICE" if ok else "Cannot start make run")


# -------------------------------------------------------------------------------------------------------------
# main window
# -------------------------------------------------------------------------------------------------------------

class Project:
    """The open song and the sound effects."""

    def __init__(self, name=None):
        names = c64song.songs()
        if name is None and names:
            name = names[0]
        self.song = Song.load(name) if name in names else Song.blank(name or "untitled")
        self.effects = c64song.Effects.load()
        self.saved_effects = self.effects.dumps()

    def save(self):
        self.song.save()
        if self.effects.dumps() != self.saved_effects:
            self.effects.save()
            self.saved_effects = self.effects.dumps()


class Main(EditorWindow):
    TITLE = "Lauschangriff"

    def __init__(self, project):
        super().__init__(project)
        self.song, self.effects = project.song, project.effects
        self.sids = self.song.sids          # the version that is shown and heard
        self.tune = 0
        self.current = 1 if self.song.instruments else 0
        self.muted = set()
        self.play_rows, self.levels = None, None
        self.worst = 0
        self.clipboard = None
        self.presets = self.arpeggio = self.exporter = self.help = None             # the dialogs, once they were open
        self.layouts = []
        self.scales = songscore.Scales()    # of this tune
        self.foreign = set()                # (voice, row) of the notes outside their scale
        self.odd_chords = set()             # ... and of those whose arpeggio has notes outside
        self.audio = songaudio.Audio()

        self.build_toolbar()
        self.patterns = PatternView(self)
        self.arrange = ArrangeView(self)
        self.sheets = [songsheet.SheetView(self, tab) for tab in (False, True)]
        self.views = QTabWidget()
        for view, name, tip in ((self.patterns, "Rows", "The tracker (Ctrl+1)"), (self.sheets[0], "Score", "As sheet music (Ctrl+2)"),
                                (self.sheets[1], "Tab", "As guitar or bass tablature (Ctrl+3)")):
            self.views.setTabToolTip(self.views.addTab(view, name), tip)
        self.views.currentChanged.connect(lambda _: self.views.currentWidget().setFocus())
        middle = QSplitter(Qt.Vertical)
        middle.addWidget(self.arrange)
        middle.addWidget(self.views)
        middle.setStretchFactor(1, 1)
        middle.setSizes([200, 600])
        self.setCentralWidget(middle)
        self.instruments = InstrumentPanel(self)
        self.effects_panel = EffectsPanel(self)
        self.song_panel = SongPanel(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.instruments, "Instruments")
        self.tabs.addTab(self.effects_panel, "Sound effects")
        self.tabs.addTab(self.song_panel, "Song")
        self.tabs.setMinimumWidth(370)
        self.dock("Sound", self.tabs, Qt.RightDockWidgetArea)
        self.build_menus()
        self.cost_label = QLabel()
        self.statusBar().addPermanentWidget(self.cost_label)

        self.slow = QTimer(self, singleShot=True, interval=400)     # what is too slow for every key stroke
        self.slow.timeout.connect(self.refresh_cost)
        self.restart = True
        self.refresh()
        self.audio.start()
        self.ticker = QTimer(self, interval=20)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start()
        self.resize(1560, 950)
        self.patterns.setFocus()
        self.kept = None                    # what the backup has, if this editor has written one
        self.keeper = QTimer(self, interval=10000)
        self.keeper.timeout.connect(self.keep_backup)
        self.keeper.start()

    # --- building ------------------------------------------------------------------------------------------

    def build_toolbar(self):
        bar = self.addToolBar("Main")
        bar.setObjectName("Main")
        bar.setMovable(False)

        def button(text, slot, tip):
            a = bar.addAction(text, slot)
            a.setToolTip(tip)
            return a
        button("▶ Play", lambda: self.play(), "From the beginning (F5)")
        button("▶ From here", lambda: self.play(here=True), "From the cursor (F6, or Space)")
        button("⟳ Pattern", lambda: self.play(here=True, loop=True), "The cursor's pattern, over and over (F7)")
        button("■ Stop", self.stop, "F8, or Space")
        bar.addSeparator()
        self.edit_box = QCheckBox("Edit")
        self.edit_box.setChecked(True)
        self.edit_box.setToolTip("Off: keys play notes but do not write them (Esc)")
        self.edit_box.toggled.connect(lambda _: self.views.currentWidget().update())
        self.follow = QCheckBox("Follow")
        self.follow.setChecked(True)
        self.follow.setToolTip("The cursor goes along with the song, and notes are recorded where it is")
        for b in (self.edit_box, self.follow):
            b.setFocusPolicy(Qt.NoFocus)
            bar.addWidget(b)
        self.octave = spin(0, 6)
        self.octave.setValue(3)
        self.octave.setToolTip("Octave of the lower row of keys, or of the notes typed by name.\n"
                               "F1 and F2, the two keys right of P, or - and + of the number pad; by name also 0 to 6")
        self.typing = combo(("Piano", "Names", "Intervals"), lambda _: None)
        self.typing.setToolTip("How keys write notes (F9).\n"
                              "Piano: two rows of keys, by where they are; A is off and F is on.\n"
                              "Names: C writes a C, Shift+C a C sharp, Alt+C a C flat, H is a B; O is off and N is on.\n"
                               "Intervals: 5 is a fifth above the track's note before, T below the 5 a fifth down, 3 and E a third;\n"
                               "Shift and Alt make it a semitone higher or lower, so Alt+3 is a minor third; A is off and F is on.")
        self.step = spin(0, 16)
        self.step.setValue(1)
        self.step.setToolTip("How many rows the cursor goes down after a note")
        self.beat = spin(2, 16)
        self.beat.setValue(4)
        self.beat.valueChanged.connect(lambda _: (self.patterns.viewport().update(), self.arrange.viewport().update(),
                                                  [s.rebuild() for s in self.sheets]))
        self.beat.setToolTip("Rows of a beat, for the look of it: in the score a beat is a quarter note,\nor with 3, 6 and 12 rows a dotted one")
        self.typing.setFocusPolicy(Qt.NoFocus)
        bar.addWidget(self.typing)
        for text, w in (("  Octave ", self.octave), ("  Step ", self.step), ("  Beat ", self.beat)):
            bar.addWidget(QLabel(text))
            w.setFocusPolicy(Qt.ClickFocus)
            bar.addWidget(w)
        bar.addSeparator()
        bar.addWidget(QLabel(" Version "))
        self.version = combo(("1 SID", "2 SIDs"), lambda n: self.set_version(n + 1))
        self.version.setFocusPolicy(Qt.NoFocus)
        bar.addWidget(self.version)
        bar.addWidget(QLabel("  Tune "))
        self.tune_box = combo((), self.set_tune)
        self.tune_box.setFocusPolicy(Qt.NoFocus)
        self.tune_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        bar.addWidget(self.tune_box)
        bar.addWidget(QLabel("  Scale "))
        self.root = combo(songscore.ROOTS, lambda _: self.set_scale())
        self.scale_box = QComboBox()
        self.scale_box.addItem("none")
        for group, names in songscore.SCALES.items():
            self.scale_box.addItem(f"— {group} —")
            self.scale_box.model().item(self.scale_box.count() - 1).setEnabled(False)
            self.scale_box.addItems(names)
        self.scale_box.setMaxVisibleItems(30)
        self.scale_box.setMinimumContentsLength(16)
        self.scale_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.scale_box.view().setMinimumWidth(290)
        self.scale_box.activated.connect(lambda _: self.set_scale())
        self.scale_box.setToolTip("The scale at the cursor.  Choosing one is for the selected rows, or else for the whole section.\n"
                                  "Notes outside are underlined, and the score and the tablature follow it.")
        self.sections = QPushButton("⋯")
        self.sections.setFixedWidth(34)
        self.sections.setToolTip("Sections with scales of their own")
        menu = QMenu(self)
        menu.aboutToShow.connect(lambda: self.fill_section_menu(menu))
        self.sections.setMenu(menu)
        self.in_scale = QCheckBox("Lock")
        self.in_scale.setToolTip("F10.  The white keys play the steps of the scale, from the root on Z and Q; the black ones a semitone more.\n"
                                 "Typed by name, notes get the sharps and flats of the scale, and intervals count its steps.\n"
                                 "Ctrl+Up and Ctrl+Down move notes by steps of the scale.")
        self.chords = QCheckBox("Chords")
        self.chords.setToolTip("F11.  Instruments with an arpeggio play the chord that the scale has on each note: with a major chord in C\n"
                               "major, D becomes D minor.  It is written as another instrument, made when it is first needed.")
        for w in (self.root, self.scale_box, self.sections, self.in_scale, self.chords):
            w.setFocusPolicy(Qt.NoFocus)
            bar.addWidget(w)
        bar.addWidget(QLabel("  Volume "))
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(70)
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.valueChanged.connect(lambda v: setattr(self.audio, "volume", v / 100))
        bar.addWidget(self.volume)
        bar.addWidget(QLabel("  Stereo "))
        self.width_slider = QSlider(Qt.Horizontal)
        self.width_slider.setRange(0, 100)
        self.width_slider.setValue(60)
        self.width_slider.setFixedWidth(45)
        self.width_slider.setFocusPolicy(Qt.NoFocus)
        self.width_slider.setToolTip("How far apart the two SIDs are")
        self.width_slider.valueChanged.connect(lambda v: setattr(self.audio, "width", v / 100))
        bar.addWidget(self.width_slider)

    def build_menus(self):
        m = self.menuBar().addMenu("&File")
        self.act(m, "&New song ...", self.new_song, "Ctrl+N")
        opened = m.addMenu("&Open")
        opened.aboutToShow.connect(lambda: self.fill_open_menu(opened))
        self.act(m, "&Save", self.save, "Ctrl+S")
        self.act(m, "&Export to the game ...", self.export, "Ctrl+E")
        m.addSeparator()
        self.act(m, "&Import GoatTracker song ...", self.import_sng)
        for text, kind in (("Save as GoatTracker song ...", "sng"), ("Save as .sid ...", "sid"), ("Save as .wav ...", "wav")):
            self.act(m, text, lambda _=False, k=kind: self.save_as(k))
        m.addSeparator()
        self.act(m, "&Quit", self.close, "Ctrl+Q")
        m = self.edit_menu()
        self.fill_pattern_menu(m)
        m = self.menuBar().addMenu("&Arrange")
        m.aboutToShow.connect(lambda: (m.clear(), self.fill_arrange_menu(m)))
        m = self.menuBar().addMenu("&View")
        for n, text in enumerate(("&Rows", "&Score", "&Tablature")):
            self.act(m, text, lambda _=False, n=n: self.views.setCurrentIndex(n), f"Ctrl+{n + 1}")
        m = self.menuBar().addMenu("&Play")
        self.act(m, "From the &beginning", lambda: self.play(), "F5")
        self.act(m, "From the &cursor", lambda: self.play(here=True), "F6")
        self.act(m, "&Loop the pattern", lambda: self.play(here=True, loop=True), "F7")
        self.act(m, "&Stop", self.stop, "F8")
        space = self.act(m, "Start or stop here", lambda: self.stop() if self.audio.playing else self.play(here=True), "Space")
        space.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        for w in (self.patterns, self.arrange, *self.sheets):
            w.addAction(space)
        m.addSeparator()
        self.act(m, "Octave down", lambda: self.octave.stepDown(), "F1")
        self.act(m, "Octave up", lambda: self.octave.stepUp(), "F2")
        self.act(m, "Type notes as piano, names or intervals", self.next_typing, "F9")
        self.act(m, "Lock the keys to the scale", lambda: self.toggle_scale(self.in_scale), "F10")
        self.act(m, "Chords that follow the scale", lambda: self.toggle_scale(self.chords), "F11")
        self.act(m, "Previous instrument", lambda: self.choose_instrument(self.current - 1), "F3")
        self.act(m, "Next instrument", lambda: self.choose_instrument(self.current + 1), "F4")
        edit = self.act(m, "Edit on or off", self.edit_box.toggle, "Esc")
        edit.setShortcutContext(Qt.WidgetShortcut)
        for w in (self.patterns, *(s.paper for s in self.sheets)):
            w.addAction(edit)
        m.addSeparator()
        for v in range(6):
            self.act(m, f"Mute track {v + 1}", lambda _=False, v=v: self.toggle_mute(v), f"Alt+{v + 1}")
        self.act(m, "Unmute all", lambda: self.set_muted(set()), "Alt+0")
        m = self.menuBar().addMenu("&Help")
        self.act(m, "&Keys and mouse", self.show_shortcuts, "F12")

    def fill_pattern_menu(self, m):
        permanent = not isinstance(m.parent(), PatternView)

        def add(text, slot, key=None):
            a = m.addAction(text, slot)
            if key and permanent:
                a.setShortcut(key)
                a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
                for w in (self.patterns, *self.sheets):
                    w.addAction(a)
        add("Cu&t", lambda: self.copy(cut=True), "Ctrl+X")
        add("&Copy", self.copy, "Ctrl+C")
        add("&Paste", self.paste, "Ctrl+V")
        add("Select &pattern", self.select_pattern, "Ctrl+A")
        m.addSeparator()
        add("Up a semitone, or a step", lambda: self.transpose(1), "Ctrl+Up")
        add("Down a semitone, or a step", lambda: self.transpose(-1), "Ctrl+Down")
        add("Up an octave, or 10 steps", lambda: self.transpose(12), "Ctrl+Shift+Up")
        add("Down an octave, or 10 steps", lambda: self.transpose(-12), "Ctrl+Shift+Down")
        add("&Fit to the scale", self.fit_to_scale, "Ctrl+Shift+F")
        add("Fit the c&hords to the scale", self.fit_chords, "Ctrl+Shift+H")
        add("Use the current &instrument", self.apply_instrument, "Ctrl+I")
        m.addSeparator()
        add("Pattern &length ...", self.pattern_length, "Ctrl+L")
        add("&Name of the pattern ...", self.name_pattern)
        add("Split the pattern here", self.split_pattern)
        m.addSeparator()
        add("New section for a &scale from here on", self.new_section)
        add("Move the notes to another s&cale ...", self.move_to_scale)

    def fill_arrange_menu(self, m):
        chosen = self.arrange.selected()
        v = self.arrange.voice
        tune = self.song.tunes[self.tune]
        if self.sids == 1 and v < 3:
            follow = m.addMenu(f"Voice {v + 1} plays")
            for t in range(6):
                if self.song.sids == 2 or t < 3:
                    a = follow.addAction(f"track {t + 1}", lambda t=t: self.set_mono(v, t))
                    a.setCheckable(True)
                    a.setChecked(tune.mono[v] == t)
            a = follow.addAction("an order list of its own", lambda: self.set_mono(v, None))
            a.setCheckable(True)
            a.setChecked(isinstance(tune.mono[v], Track))
            m.addSeparator()
        m.addAction("New pattern behind\tIns", self.new_pattern)
        if not chosen:
            return
        m.addAction("Same pattern again\tCtrl+D", self.repeat_entries)
        m.addAction("Other pattern ...\t+ -", self.choose_pattern)
        m.addAction("Make a copy of the pattern for this place\tCtrl+U", self.unique_entries)
        m.addAction("Transpose ...", self.transpose_entries)
        m.addAction("Earlier\tAlt+Left", lambda: self.move_entries(-1))
        m.addAction("Later\tAlt+Right", lambda: self.move_entries(1))
        m.addAction("Remove from the list\tDel", self.remove_entries)
        every = m.addMenu("In all tracks at once")
        every.addAction("Insert as many empty rows before this", lambda: self.all_tracks("insert"))
        every.addAction("Repeat this part behind itself", lambda: self.all_tracks("repeat"))
        every.addAction("Remove this part", lambda: self.all_tracks("remove"))
        m.addSeparator()
        m.addAction("The track goes back to here at its end", lambda: self.set_loop(chosen[1]))
        m.addAction("The track stops at its end", lambda: self.set_loop(None))

    def keyPressEvent(self, e):
        # the arrangement's keys with Ctrl, which its menu only shows
        if self.arrange.hasFocus() and e.modifiers() == Qt.ControlModifier:
            if e.key() == Qt.Key_D:
                return self.repeat_entries()
            if e.key() == Qt.Key_U:
                return self.unique_entries()
        super().keyPressEvent(e)

    # --- what is where -------------------------------------------------------------------------------------

    def tracks(self):
        return self.song.tunes[self.tune].voices(self.sids)

    def voice_name(self, v):
        if self.sids == 2:
            return f"{v + 1}  SID {v // 3 + 1}"
        m = self.song.tunes[self.tune].mono[v]
        if isinstance(m, Track):
            return f"{v + 1}  own list"
        return f"{v + 1}" + (f"  = track {m + 1}" if self.song.sids == 2 else "")

    def make_layout(self):
        self.layouts = []
        for t in self.tracks():
            at, out = 0, []
            for p, _ in t.order:
                out.append((at, len(self.song.patterns[p].rows)))
                at += out[-1][1]
            self.layouts.append(out)

    def layout_of(self, v):
        """(first row, rows) of each entry of a track's order list."""
        return self.layouts[v] if v < len(self.layouts) else []

    def track_rows(self, v):
        out = self.layout_of(v)
        return sum(out[-1]) if out else 0

    def total_rows(self):
        return max([self.track_rows(v) for v in range(len(self.layouts))], default=0)

    def locate(self, v, row):
        """(entry, row in its pattern) of a row of the tune, or None past the track's end."""
        if row >= self.track_rows(v) or row < 0:
            return None
        entry = bisect.bisect_right(self.layouts[v], (row, 1 << 30)) - 1
        return entry, row - self.layouts[v][entry][0]

    def pattern_at(self, v, row):
        at = self.locate(v, row)
        return self.song.patterns[self.tracks()[v].order[at[0]][0]] if at else None

    def pattern_number(self, v, row):
        at = self.locate(v, row)
        return self.tracks()[v].order[at[0]][0] if at else None

    def instrument_before(self, v, row):
        """The instrument a note without one gets, as far as the pattern says."""
        at = self.locate(v, row)
        rows = self.pattern_at(v, row).rows
        return next((rows[r][1] for r in range(at[1], -1, -1) if rows[r][1]), 0)

    # --- the scale -----------------------------------------------------------------------------------------

    def scale(self, row=None):
        """The songscore.Scale of a row, the cursor's without one, or None."""
        return self.scales.at(self.patterns.row if row is None else row)

    def scale_rows(self):
        """(first row, row after the last or None) that a choice of scale is for: the selection, or the cursor's section."""
        p = self.patterns
        if p.anchor and p.anchor[1] != p.row:
            _, r0, _, r1 = p.selection()
            return r0, r1 + 1 if r1 + 1 < self.total_rows() else None
        return self.scales.section(p.row)

    def set_scale(self):
        name = self.scale_box.currentText() if self.scale_box.currentIndex() else ""
        root = self.root.currentIndex() if name else 0
        first, end = self.scale_rows()

        def change(song):
            tune = song.tunes[self.tune]
            tune.scales = songscore.set_scale(tune.scales, first, end, root, name)
        self.edit("scale", change)

    def new_section(self):
        """From the cursor on a scale can be chosen of its own; until then it is the same."""
        row = self.patterns.row
        if row == 0 or row in self.scales.rows:
            self.status("A section starts here already")
            return
        now = self.scale()

        def change(song):
            tune = song.tunes[self.tune]
            tune.scales = sorted([*tune.scales, (row, now.root, now.name) if now else (row, 0, "")])
        self.patterns.anchor = None
        self.edit("new section", change)
        self.status(f"A new section from row {row} on: choose its scale")

    def join_section(self):
        n = self.scales.index(self.patterns.row)
        if n >= 0:
            self.edit("join sections", lambda s: s.tunes[self.tune].scales.pop(n))

    def fill_section_menu(self, m):
        m.clear()
        m.addAction("New section from the cursor on", self.new_section)
        m.addAction("Join with the section before", self.join_section).setEnabled(self.scales.index(self.patterns.row) >= 0)
        m.addAction("Move the notes to another scale ...", self.move_to_scale)
        m.addSeparator()
        for row, scale in zip(self.scales.rows, self.scales.scales):
            m.addAction(f"row {row}: {scale or 'none'}", lambda r=row: self.patterns.move_to(self.patterns.voice, r, centre=True))

    def show_scale(self):
        """The toolbar has the scale of the cursor's section."""
        scale = self.scale()
        quietly(self.scale_box, "setCurrentIndex", self.scale_box.findText(scale.name) if scale else 0)
        quietly(self.root, "setCurrentIndex", scale.root if scale else 0)
        for w in (self.root, self.in_scale, self.chords):
            w.setEnabled(scale is not None)

    def transposed(self, v, row):
        """By how much the order list moves what is written there."""
        at = self.locate(v, row)
        return self.tracks()[v].order[at[0]][1] if at else 0

    def find_foreign(self):
        """{(voice, row)} of the notes that are not in their scale; drums never are and do not count."""
        self.foreign, self.odd_chords, fits = set(), set(), {}
        if any(self.scales.scales):
            for v, t in enumerate(self.tracks()):
                for n in songscore.track_notes(self.song, t, 4)[0]:
                    scale = self.scales.at(n.start)
                    if scale is None or n.drum:
                        continue
                    if n.pitch not in scale:
                        self.foreign.add((v, n.start))
                    key = n.instrument, n.pitch % 12, scale, n.program
                    if key not in fits:
                        fits[key] = songscore.chord_fits(self.song, *key)
                    if not fits[key]:
                        self.odd_chords.add((v, n.start))

    def fit_to_scale(self):
        """Move the notes of the selection that are outside the scale to the nearest one inside."""
        if self.scale() is None:
            self.status("Choose a scale in the toolbar first")
        elif self.editing():
            def change(row, v, at):
                scale = self.scale(at)
                if (v, at) not in foreign or scale is None:
                    return row
                tr = self.transposed(v, at)
                return (min(max(scale.nearest(row[0] - FIRST + tr) - tr + FIRST, FIRST), LAST), *row[1:])
            foreign = set(self.foreign)
            self.edit_rows("fit to the scale", *self.patterns.selection(), change)

    def fit_chords(self):
        """Give the selected notes the instruments whose arpeggios fit the scale."""
        if self.scale() is None:
            self.status("Choose a scale in the toolbar first")
        elif self.editing():
            self.edit("fit chords", lambda s: self.refit(s, *self.patterns.selection()))

    def refit(self, song, v0, r0, v1, r1):
        """fit_chords for a rectangle, within an edit; the scales are those of the song being edited."""
        tune = song.tunes[self.tune]
        try:
            songscore.fit_chords(song, tune, tune.voices(self.sids)[v0:v1 + 1], r0, r1 + 1, songscore.Scales(tune.scales))
        except FormatError as e:
            self.status(str(e))

    def move_to_scale(self):
        """The notes of the selection, or of the cursor's section, to the same steps of another scale."""
        d = QDialog(self)
        d.setWindowTitle("Move the notes to another scale")
        first, end = self.scale_rows()
        old = self.guessed().at(first)
        root, box = QComboBox(), QComboBox()
        root.addItems(songscore.ROOTS)
        for names in songscore.SCALES.values():
            box.addItems(names)
        root.setCurrentIndex(old.root)
        box.setCurrentText(old.name)
        box.setMaxVisibleItems(30)
        row = QHBoxLayout()
        row.addWidget(root)
        row.addWidget(box, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        where = f"Rows {first} to {(end or self.total_rows()) - 1}" if first or end else "The tune"
        text = QLabel(f"{where}, now in {old}{'' if self.scale(first) else ' as far as one can tell'}.  Each note goes to the same step "
                      "of the new scale, or to the nearest note if that has another number of steps.  Drums stay, and so do patterns "
                      "where they play elsewhere: those get a copy here.")
        text.setWordWrap(True)
        layout = QVBoxLayout(d)
        layout.addWidget(text)
        layout.addLayout(row)
        layout.addWidget(buttons)
        if d.exec() == QDialog.Accepted:
            self.translate(first, end, songscore.Scale(box.currentText(), root.currentIndex()))

    def guessed(self):
        """The scales with a guess where there is none."""
        return self.scales.guessed([n for t in self.tracks() for n in songscore.track_notes(self.song, t, 4)[0]])

    def translate(self, first, end, new):
        old, count = self.guessed(), []

        def change(song):
            tune = song.tunes[self.tune]
            count.append(songscore.translate(song, tune, tune.voices(self.sids), first, end or self.total_rows(), old.at, new))
            tune.scales = songscore.set_scale(tune.scales, first, end, new.root, new.name)
            if self.chords.isChecked():
                self.refit(song, 0, first, 5, (end or self.total_rows()) - 1)
        trial = clone(self.song)
        change(trial)
        if len(trial.patterns) > c64song.PATTERNS:
            self.status("That needs more patterns than there is room for")
            return
        self.edit(f"move to {new}", change)
        self.status(f"{count[0]} notes moved to {new}")

    def instrument(self):
        return self.song.instruments[self.current - 1] if 0 < self.current <= len(self.song.instruments) else None

    def editing(self):
        return self.edit_box.isChecked()

    def audible(self, v):
        return v not in self.muted

    def document_name(self):
        return self.song.name

    # --- refreshing ----------------------------------------------------------------------------------------

    def refresh(self, *_):
        self.tune = min(self.tune, len(self.song.tunes) - 1)
        self.current = min(max(self.current, 1), len(self.song.instruments))
        self.make_layout()
        if self.play_rows and len(self.play_rows) != len(self.layouts):
            self.play_rows = None           # the other version's; the next tick knows better
        self.scales = songscore.Scales(self.song.tunes[self.tune].scales)
        self.find_foreign()
        try:
            self.audio.set_song(self.song, self.effects, self.sids, self.restart)
            self.restart = False
        except (FormatError, sidemu.EmulatorError) as e:
            self.status(f"Not played: {e}", 0)
        quietly(self.version, "setCurrentIndex", self.sids - 1)
        self.version.setEnabled(self.song.sids == 2)
        self.version.setToolTip("The version of the song that is shown and played" if self.song.sids == 2 else
                                "This song is written for one SID; the Song tab can change that")
        self.width_slider.setEnabled(self.sids == 2)
        self.tune_box.blockSignals(True)
        self.tune_box.clear()
        self.tune_box.addItems([t.name for t in self.song.tunes])
        self.tune_box.setCurrentIndex(self.tune)
        self.tune_box.blockSignals(False)
        self.show_scale()
        self.patterns.update_bars()
        self.arrange.update_bars()
        p = self.patterns
        p.voice = min(p.voice, len(self.tracks()) - 1)
        p.row = min(p.row, max(0, self.total_rows() - 1))
        p.viewport().update()
        self.arrange.viewport().update()
        for s in self.sheets:
            s.rebuild()
        for panel in (self.instruments, self.effects_panel, self.song_panel):
            panel.refresh()
        self.update_title()
        self.slow.start()

    def refresh_cost(self):
        try:
            sizes = [(n, c64song.Encoded(self.song, n).size()) for n in (1, 2)]
        except FormatError:
            sizes = []
        self.song_panel.show_cost(sizes, self.worst)
        warnings = len(self.song.problems())
        self.cost_label.setText("   ".join([f"{n} SID{'s' * (n - 1)}: {size} bytes" for n, size in sizes]
                                           + [f"⚠ {warnings}, see the Song tab"] * bool(warnings)))

    def tick(self):
        """50 times a second: show where the song is."""
        if self.audio.error:
            self.status(self.audio.error, 0)
            self.audio.error = None
        state = self.audio.state()
        if state is None:
            return
        self.levels = state.levels[:3 * self.sids]
        rows = None
        if state.playing and len(state.positions) == len(self.layouts):
            rows = []
            for v, p in enumerate(state.positions):
                ok = p is not None and p[0] < len(self.layouts[v])
                rows.append(self.layouts[v][p[0]][0] + min(p[1], self.layouts[v][p[0]][1] - 1) if ok else None)
            if state.cycles > self.worst:
                self.worst = state.cycles
                if not self.slow.isActive():
                    self.slow.start()
        if rows != self.play_rows:
            self.play_rows = rows
            p = self.patterns
            shown = self.views.currentWidget()
            if rows and self.follow.isChecked() and not p.fx_edit.isVisible() and rows[p.voice] is not None:
                p.anchor = None
                p.row = rows[p.voice]
                p.show_row(p.row, centre=True)
                self.show_scale()
                if shown is not p:
                    shown.cursor_moved()
            self.arrange.viewport().update()
            if shown is not p:
                shown.paper.viewport().update()
                if shown.tab:
                    shown.board.update()
            p.viewport().update()
        else:
            self.patterns.viewport().update(0, 0, self.patterns.viewport().width(), self.patterns.HEAD)

    def step_text(self, v, row):
        """Which step of the scale the note there is."""
        scale, at = self.scale(row), self.locate(v, row)
        note = self.pattern_at(v, row).rows[at[1]][0] if at else NONE
        if scale is None or not FIRST <= note <= LAST:
            return ""
        n, over = scale.index(note - FIRST + self.transposed(v, row))
        return f"  —  {'above ' * bool(over)}step {n % len(scale.steps) + 1} of {scale}"

    def cursor_moved(self):
        p = self.patterns
        self.show_scale()
        at = self.locate(p.voice, p.row)
        if at:
            number = self.tracks()[p.voice].order[at[0]][0]
            uses = self.song.pattern_uses(number)
            name = self.song.patterns[number].name
            fx = fx_text(*self.song.patterns[number].rows[at[1]][2:])
            self.status(f"pattern {number}{' ' + name if name else ''}, row {at[1]}"
                        + self.step_text(p.voice, p.row) + (f"  —  {fx}" if fx else "") + (f"  —  played in {uses} places" if uses > 1 else ""), 0)
            if not self.arrange.hasFocus():
                self.arrange.select(p.voice, at[0])
        for s in self.sheets:
            s.cursor_moved()
        self.arrange.viewport().update()

    # --- editing -------------------------------------------------------------------------------------------

    def edit(self, text, change, doc=None, key=None):
        """Apply change(document) as one undo step; nothing happens if it changes nothing."""
        doc = doc or self.song
        before, after = clone(doc), clone(doc)
        change(after)
        if after.dumps() != before.dumps():
            self.undo.push(SetState(text, doc, before, after, self.refresh, key))

    def edit_rows(self, text, v0, r0, v1, r1, change, then=None):
        """Set every row of a rectangle to change(row, voice, row of the tune)."""
        targets = {}
        for v in range(v0, v1 + 1):
            for row in range(r0, r1 + 1):
                at = self.locate(v, row)
                if at:
                    targets.setdefault((self.pattern_number(v, row), at[1]), (v, row))

        def apply(song):
            for (number, r), (v, row) in targets.items():
                rows = song.patterns[number].rows
                rows[r] = change(rows[r], v, row)
            if then:
                then(song, v0, r0, v1, r1)
        self.edit(text, apply)

    def set_cell(self, note=None, instr=None, fx=None, text="edit"):
        p = self.patterns

        def change(row, *_):
            n, i, f, q = row
            return (n if note is None else note, i if instr is None else instr, *((f, q) if fx is None else fx))
        self.edit_rows(text, p.voice, p.row, p.voice, p.row, change)

    def enter_note(self, note, heard=None):
        """Write a note at the cursor and go on.  heard: what to play for it, if its pattern is transposed there."""
        p = self.patterns
        writes = self.editing() and self.pattern_at(p.voice, p.row) is not None
        instr = self.write_note(note) if writes else self.current
        if note != ON:
            self.audio.note(p.voice, instr, min(heard or note, LAST))
        if writes and not (self.audio.playing and self.follow.isChecked()):
            p.move_to(p.voice, p.row + self.step.value())

    def write_note(self, note):
        """Write a note at the cursor.  Returns its instrument, which is another than the current one if the chords are to fit."""
        p, instr = self.patterns, [self.current]
        number, at = self.pattern_number(p.voice, p.row), self.locate(p.voice, p.row)
        scale = self.scale() if self.chords.isChecked() else None
        pitch = note - FIRST + self.transposed(p.voice, p.row)

        def change(song):
            instr[0] = self.current
            rows = song.patterns[number].rows
            fx, param = rows[at[1]][2:]
            if scale and FIRST <= note <= LAST:
                try:
                    instr[0] = songscore.chord_instrument(song, self.current, pitch, scale)
                    if fx == songscore.WPROG:
                        param = songscore.chord_program(song, param, pitch, scale)
                except FormatError as e:
                    self.status(str(e))
            rows[at[1]] = (note, instr[0] if FIRST <= note <= LAST else 0, fx, param)
        self.edit("note", change)
        return instr[0]

    def toggle_scale(self, box):
        """Lock or Chords by key; without a scale there is nothing to follow."""
        if not box.isEnabled():
            self.status(f"{box.text()} needs a scale")
            return
        box.toggle()
        self.status(f"{box.text()} is {'on' if box.isChecked() else 'off'}")

    def next_typing(self):
        self.typing.setCurrentIndex((self.typing.currentIndex() + 1) % self.typing.count())
        self.status(("Keys are a piano: A is off, F is on",
                     "Keys are the names of notes: Shift sharp, Alt flat, O off, N on, 0 to 6 the octave",
                     "Digits are intervals up from the note before, the letters under them down: Shift sharp, Alt flat, A off, F on",
                     )[self.typing.currentIndex()])

    def release_note(self, voice):
        self.audio.note(voice, self.current, OFF)

    def try_instrument(self):
        self.audio.note(self.patterns.voice, self.current, FIRST + 12 * (self.octave.value() + 1))

    def clear_cells(self):
        p = self.patterns
        if not self.editing():
            return
        if p.anchor:
            self.edit_rows("clear", *p.selection(), lambda *_: REST_ROW)
            return
        blank = ({"note": NONE, "instr": 0}, {"instr": 0}, {"fx": (0, 0)})[p.col]
        self.set_cell(**blank, text="clear")
        p.move_to(p.voice, p.row + self.step.value())

    def insert_row(self):
        """A rest at the cursor; the pattern keeps its length."""
        p = self.patterns
        at, number = self.locate(p.voice, p.row), self.pattern_number(p.voice, p.row)
        if at and self.editing():
            def change(s):
                rows = s.patterns[number].rows
                rows.insert(at[1], REST_ROW)
                rows.pop()
            self.edit("insert row", change)

    def delete_row(self):
        """Take out the row above the cursor; the pattern keeps its length."""
        p = self.patterns
        at, number = self.locate(p.voice, p.row), self.pattern_number(p.voice, p.row)
        if at and at[1] and self.editing():
            def change(s):
                rows = s.patterns[number].rows
                rows.pop(at[1] - 1)
                rows.append(REST_ROW)
            self.edit("delete row", change)
            p.move_to(p.voice, p.row - 1)

    def copy(self, cut=False):
        v0, r0, v1, r1 = self.patterns.selection()
        out = []
        for v in range(v0, v1 + 1):
            col = []
            for row in range(r0, r1 + 1):
                at = self.locate(v, row)
                col.append(self.pattern_at(v, row).rows[at[1]] if at else REST_ROW)
            out.append(col)
        self.clipboard = out
        self.status(f"{r1 - r0 + 1} rows of {v1 - v0 + 1} tracks copied")
        if cut and self.editing():
            self.edit_rows("cut", v0, r0, v1, r1, lambda *_: REST_ROW)

    def paste(self):
        if not self.clipboard or not self.editing():
            return
        v0, r0, _, _ = self.patterns.selection()
        c = self.clipboard
        v1 = min(v0 + len(c), len(self.tracks())) - 1
        self.edit_rows("paste", v0, r0, v1, r0 + len(c[0]) - 1, lambda _, v, row: c[v - v0][row - r0])

    def select_pattern(self):
        p = self.patterns
        at = self.locate(p.voice, p.row)
        if at:
            start, size = self.layout_of(p.voice)[at[0]]
            p.move_to(p.voice, start)
            p.move_to(p.voice, start + size - 1, select=True)

    def transpose(self, by):
        """Notes up or down; without a selection the value under the cursor."""
        p = self.patterns
        if not self.editing():
            return
        col = 0 if p.anchor else p.col
        small = by if abs(by) == 1 else 10 if by > 0 else -10
        steps = self.in_scale.isChecked() and abs(by) == 1
        drums = {n for n in range(len(self.song.instruments) + 1) if songscore.is_drum(self.song, n)} if steps else ()

        def change(row, v, at):
            note, instr, fx, param = row
            if col == 0 and FIRST <= note <= LAST:
                scale = self.scale(at) if steps else None
                if scale and (instr or self.instrument_before(v, at)) not in drums:
                    tr = self.transposed(v, at)
                    new = scale.move(note - FIRST + tr, by) - tr + FIRST
                    note = new if FIRST <= new <= LAST else note
                else:
                    note = min(max(note + by, FIRST), LAST)
            elif col == 1 and instr:
                instr = min(max(instr + small, 1), len(self.song.instruments))
            elif col == 2 and fx:
                try:                        # only what the text form can say is a parameter
                    lowest = 0 if fx != 15 else 3
                    new = param + small
                    if new >= lowest and parse_fx(fx_text(fx, new)) == (fx, new):
                        param = new
                except FormatError:
                    pass
                if fx in PROGRAM_FX:
                    param = min(param, len(self.song.programs[PROGRAM_FX[fx]]))
            return note, instr, fx, param
        fit = self.refit if col == 0 and steps and self.chords.isChecked() else None
        self.edit_rows("transpose" if col == 0 else "change", *p.selection(), change, fit)
        if col == 0 and not p.anchor:
            pattern = self.pattern_at(p.voice, p.row)
            if pattern:
                note = pattern.rows[self.locate(p.voice, p.row)[1]][0]
                if FIRST <= note <= LAST:
                    self.audio.note(p.voice, self.instrument_before(p.voice, p.row) or self.current, note)

    def apply_instrument(self):
        if self.editing():
            self.edit_rows("instrument", *self.patterns.selection(),
                           lambda row, *_: (row[0], self.current, *row[2:]) if row[1] or FIRST <= row[0] <= LAST else row)

    def pattern_length(self):
        p = self.patterns
        number = self.pattern_number(p.voice, p.row)
        if number is None:
            return
        old = len(self.song.patterns[number].rows)
        n, ok = QInputDialog.getInt(self, "Pattern length", f"Rows of pattern {number}:", old, 1, c64song.ROWS)
        if ok:
            self.set_length(number, n)

    def set_length(self, number, n):
        def change(song):
            old = len(song.patterns[number].rows)
            for k, tune in enumerate(song.tunes):
                leader, starts, at = self.leader(song, k), [], 0
                for p, _ in leader.order if leader else ():
                    if p == number:
                        starts.append(at)
                    at += len(song.patterns[p].rows)
                for start in reversed(starts):
                    tune.scales = self.resized(tune.scales, start, old, n)
            song.patterns[number].rows = (song.patterns[number].rows + [REST_ROW] * n)[:n]
        self.edit("pattern length", change)

    def name_pattern(self):
        p = self.patterns
        number = self.pattern_number(p.voice, p.row)
        if number is not None:
            name, ok = QInputDialog.getText(self, "Pattern", f"Name of pattern {number}:", QLineEdit.Normal,
                                            self.song.patterns[number].name)
            if ok:
                self.edit("pattern name", lambda s: setattr(s.patterns[number], "name", name.strip()))

    def split_pattern(self):
        """Two patterns out of one, wherever it is played."""
        p = self.patterns
        at, number = self.locate(p.voice, p.row), self.pattern_number(p.voice, p.row)
        if not at or not at[1]:
            return

        def change(s):
            rest = s.patterns[number].rows[at[1]:]
            # the player repeats an effect until the next, and a pattern's first row always says what it has
            s.patterns[number].rows = s.patterns[number].rows[:at[1]]
            s.patterns.append(Pattern(rest))
            new = len(s.patterns) - 1
            for t in s.tunes:
                for track in [*t.tracks, *(m for m in t.mono if isinstance(m, Track))]:
                    order, loop = [], track.loop
                    for n, (q, tr) in enumerate(track.order):
                        if n == track.loop:
                            loop = len(order)
                        order += [(q, tr), (new, tr)] if q == number else [(q, tr)]
                    track.order, track.loop = order, loop
        self.edit("split pattern", change)

    # --- arranging -----------------------------------------------------------------------------------------

    def leader(self, song, tune):
        """The track that the scales go by when patterns come and go in one track only: the first that has any."""
        return next((t for t in song.tunes[tune].voices(self.sids) if t.order), None)

    def edit_order(self, text, change, select=None, moved=None):
        """change(song, track of the selected lane, first entry, last entry).

        moved(a, b, starts): (row, rows taken out, rows put in) for the scales, starts being the rows that the entries start at.
        """
        v, a, b = self.arrange.selected() or (self.arrange.voice, 0, -1)
        v = min(v, len(self.tracks()) - 1)
        starts = [start for start, _ in self.layout_of(v)] + [self.track_rows(v)]

        def apply(song):
            tune = song.tunes[self.tune]
            track = tune.voices(self.sids)[v]
            leads = track is self.leader(song, self.tune)
            change(song, track, a, b)
            if moved and leads:
                tune.scales = c64song.shift_scales(tune.scales, *moved(a, b, starts))
            if track.loop is not None:
                track.loop = min(track.loop, max(0, len(track.order) - 1))
        self.edit(text, apply)
        if select is not None:
            n = len(self.tracks()[v].order)
            self.arrange.voice, self.arrange.first, self.arrange.last = v, *(min(max(a + d, 0), max(0, n - 1))
                                                                             for d in select)
            self.arrange.viewport().update()
            layout = self.layout_of(v)
            if layout:
                self.patterns.move_to(v, layout[self.arrange.first][0], centre=True)

    def new_pattern(self):
        chosen = self.arrange.selected()
        tracks = self.tracks()
        like = tracks[chosen[0]].order[chosen[2]][0] if chosen else next((p for t in tracks for p, _ in t.order), None)
        size = len(self.song.patterns[like].rows) if like is not None else 32
        if len(self.song.patterns) >= c64song.PATTERNS:
            self.status("there is no room for another pattern")
            return

        def change(song, track, a, b):
            unused = {n for n, p in enumerate(song.patterns)
                      if not song.pattern_uses(n) and all(r == REST_ROW for r in p.rows)}
            n = min(unused, default=len(song.patterns))
            if n == len(song.patterns):
                song.patterns.append(None)
            song.patterns[n] = Pattern([REST_ROW] * size)
            self.insert(track, b + 1, [(n, 0)])
        d = chosen[2] - chosen[1] + 1 if chosen else 0
        self.edit_order("new pattern", change, (d, d), lambda a, b, starts: (starts[b + 1], 0, size))

    @staticmethod
    def insert(track, at, entries):
        if track.loop is not None and at <= track.loop and track.order:
            track.loop += len(entries)
        track.order[at:at] = entries

    def repeat_entries(self):
        chosen = self.arrange.selected()
        if chosen:
            n = chosen[2] - chosen[1] + 1
            self.edit_order("repeat", lambda s, t, a, b: self.insert(t, b + 1, t.order[a:b + 1]), (n, 2 * n - 1),
                            lambda a, b, starts: (starts[b + 1], 0, starts[b + 1] - starts[a]))

    def remove_entries(self):
        def change(song, track, a, b):
            if track.loop is not None and track.loop > a:
                track.loop = max(a, track.loop - (b - a + 1))
            del track.order[a:b + 1]
        if self.arrange.selected():
            self.edit_order("remove", change, (0, 0), lambda a, b, starts: (starts[a], starts[b + 1] - starts[a], 0))

    def move_entries(self, by):
        def change(song, track, a, b):
            if 0 <= a + by and b + by < len(track.order):
                block = track.order[a:b + 1]
                del track.order[a:b + 1]
                track.order[a + by:a + by] = block
        chosen = self.arrange.selected()
        if chosen and 0 <= chosen[1] + by and chosen[2] + by < len(self.tracks()[chosen[0]].order):
            self.edit_order("move", change, (by, chosen[2] - chosen[1] + by))

    def unique_entries(self):
        def change(song, track, a, b):
            copies = {}
            for n in range(a, b + 1):
                p, tr = track.order[n]
                if p not in copies:
                    copies[p] = len(song.patterns)
                    song.patterns.append(clone(song.patterns[p]))
                track.order[n] = copies[p], tr
        chosen = self.arrange.selected()
        if chosen:
            self.edit_order("copy pattern", change, (0, chosen[2] - chosen[1]))

    def set_entries(self, text, entry):
        def change(song, track, a, b):
            leads = track is self.leader(song, self.tune)
            tune, starts = song.tunes[self.tune], [start for start, _ in self.layout_of(chosen[0])]
            for n in range(b, a - 1, -1):
                old = track.order[n]
                track.order[n] = entry(*old)
                if leads:
                    tune.scales = self.resized(tune.scales, starts[n], *(len(song.patterns[p].rows) for p, _ in (old, track.order[n])))
        chosen = self.arrange.selected()
        if chosen:
            self.edit_order(text, change, (0, chosen[2] - chosen[1]))

    @staticmethod
    def resized(scales, start, old, new):
        """Tune.scales after a pattern that starts at a row got another length."""
        return c64song.shift_scales(scales, start + min(old, new), max(0, old - new), max(0, new - old)) if old != new else scales

    def all_tracks(self, what):
        """Put rows in, take them out or repeat them, in every track at once: the span of the selected entries."""
        v, a, b = self.arrange.selected()
        layout = self.layout_of(v)
        first, end = layout[a][0], sum(layout[b])

        def change(song):
            tune = song.tunes[self.tune]
            if what == "insert":
                c64song.insert_rows(song, tune, first, end - first)
            elif what == "remove":
                c64song.remove_rows(song, tune, first, end)
            else:
                c64song.repeat_rows(song, tune, first, end)
        trial = clone(self.song)
        change(trial)
        if len(trial.patterns) > c64song.PATTERNS:
            self.status("That needs more patterns than there is room for")
            return
        self.edit(f"{what} in all tracks", change)
        row = end if what == "repeat" else first
        at = self.locate(v, row)
        self.arrange.select(v, at[0] if at else 0)
        self.patterns.move_to(v, row, centre=True)

    def change_pattern(self, by):
        last = len(self.song.patterns) - 1
        self.set_entries("other pattern", lambda p, tr: (min(max(p + by, 0), last), tr))

    def choose_pattern(self):
        chosen = self.arrange.selected()
        names = [f"{n:02d}  {p.name}" for n, p in enumerate(self.song.patterns)]
        now = self.tracks()[chosen[0]].order[chosen[1]][0]
        name, ok = QInputDialog.getItem(self, "Other pattern", "Pattern:", names, now, False)
        if ok:
            self.set_entries("other pattern", lambda _, tr: (names.index(name), tr))

    def transpose_entries(self):
        chosen = self.arrange.selected()
        now = self.tracks()[chosen[0]].order[chosen[1]][1]
        n, ok = QInputDialog.getInt(self, "Transpose", "Semitones:", now, *c64song.TRANSPOSE)
        if ok:
            self.set_entries("transpose", lambda p, _: (p, n))

    def set_loop(self, entry):
        v = self.arrange.voice
        self.edit("loop", lambda s: setattr(s.tunes[self.tune].voices(self.sids)[v], "loop", entry))

    def set_mono(self, v, track):
        """What a voice of the version for one SID plays: a track, or with None a copy of what it plays now."""
        def change(song):
            t = song.tunes[self.tune]
            if track is not None:
                t.mono[v] = track
            elif isinstance(t.mono[v], int):
                t.mono[v] = clone(t.tracks[t.mono[v]])
        if track is not None and isinstance(self.song.tunes[self.tune].mono[v], Track):
            if QMessageBox.question(self, "Order list", f"Give up voice {v + 1}'s own order list?") != QMessageBox.Yes:
                return
        self.edit("voice for one SID", change)

    # --- instruments ---------------------------------------------------------------------------------------

    def choose_instrument(self, n):
        if 1 <= n <= len(self.song.instruments) and n != self.current:
            self.current = n
            for b in self.instruments.programs:
                b.steps.valid = None
            self.instruments.refresh()

    def add_instrument(self, text, change):
        if len(self.song.instruments) >= c64song.INSTRUMENTS:
            self.status(f"a song has room for {c64song.INSTRUMENTS} instruments")
            return
        self.edit(text, change)
        self.choose_instrument(len(self.song.instruments))

    def new_instrument(self):
        def change(s):
            i = Instrument(f"instrument {len(s.instruments) + 1}")
            i.sr = 0xa8
            s.programs["wave"].append(Program("wave", i.name, [("wave", 0x21, 0)]))
            i.wave = len(s.programs["wave"])
            s.instruments.append(i)
        self.add_instrument("new instrument", change)

    def show_presets(self):
        if self.presets is None:
            try:
                self.presets = PresetsDialog(self)
            except (FormatError, OSError) as e:
                QMessageBox.warning(self, "Presets", str(e))
                return
        self.presets.show()
        self.presets.raise_()

    def show_shortcuts(self):
        if self.help is None:
            try:
                self.help = ShortcutsDialog(self)
            except (OSError, IndexError, ValueError):
                QMessageBox.warning(self, "Keys and mouse", "The list is in README.md, and cannot be read")
                return
        self.help.show()
        self.help.raise_()

    def show_arpeggio(self):
        if self.arpeggio is None:
            self.arpeggio = ArpeggioDialog(self)
        self.arpeggio.refresh()
        self.arpeggio.show()
        self.arpeggio.raise_()

    def copy_instrument(self):
        def change(s):
            i = clone(s.instruments[self.current - 1])
            i.name += " 2"
            s.instruments.append(i)
        if self.instrument():
            self.add_instrument("copy instrument", change)

    def remove_instrument(self):
        n = self.current
        users = [str(k) for k, p in enumerate(self.song.patterns) if any(r[1] == n for r in p.rows)]
        if not self.instrument():
            return
        if users:
            QMessageBox.information(self, "Remove instrument", f"It is used in pattern {', '.join(users[:12])}.")
            return

        def change(s):
            s.instruments.pop(n - 1)
            for p in s.patterns:
                p.rows = [(a, i - 1 if i > n else i, f, q) for a, i, f, q in p.rows]
        self.edit("remove instrument", change)

    def import_instrument(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import instrument", c64song.SONG_DIR,
                                              "Instruments and songs (*.ins *.song *.sng)")
        if not path:
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
            if path.endswith(".ins"):
                self.add_instrument("import instrument", lambda s: c64song.import_ins(data, s))
                return
            other = (c64song.import_sng(data, "x") if path.endswith(".sng")
                     else Song.loads(os.path.basename(path)[:-5], data.decode()))
        except (FormatError, OSError, UnicodeDecodeError) as e:
            QMessageBox.warning(self, "Import instrument", str(e))
            return
        names = [f"{n:02d}  {i.name}" for n, i in enumerate(other.instruments, 1)]
        name, ok = QInputDialog.getItem(self, "Import instrument", "Instrument:", names, 0, False)
        if ok:
            self.add_instrument("import instrument", lambda s: c64song.take_instrument(s, other, names.index(name)))

    # --- playing -------------------------------------------------------------------------------------------

    def play(self, here=False, loop=False):
        position = None
        if here:
            p = self.patterns
            at = self.locate(p.voice, p.row)
            if at:
                position = p.voice, at[0], 0 if loop else at[1]
            elif loop:
                self.status("there is no pattern here to loop")
                return
        if not self.audio.play(self.tune, position, loop):
            self.status("the tune does not get there")

    def stop(self):
        self.audio.stop()

    def toggle_mute(self, v, solo=False):
        every = set(range(3 * self.sids))
        if solo:
            self.set_muted(set() if self.muted == every - {v} else every - {v})
        elif v in every:
            self.set_muted(self.muted ^ {v})

    def set_muted(self, muted):
        self.muted = muted
        self.audio.voices(sum(1 << v for v in range(6) if v not in muted))
        self.patterns.viewport().update()
        self.arrange.viewport().update()

    def set_version(self, sids):
        """Show and play the version for one SID or two."""
        sids = min(sids, self.song.sids)
        if sids != self.sids:
            self.sids, self.worst = sids, 0
            self.set_muted(set())
            self.arrange.select(0, 0)
            self.refresh()

    def set_tune(self, n):
        self.audio.stop()
        self.tune = n
        self.refresh()
        self.patterns.move_to(0, 0)

    # --- files ---------------------------------------------------------------------------------------------

    def save(self):
        try:
            super().save()
            self.drop_backup()
        except OSError as e:
            QMessageBox.warning(self, "Save", str(e))

    def export(self):
        if self.exporter is None:
            self.exporter = ExportDialog(self)
        self.exporter.refresh()
        self.exporter.show()
        self.exporter.raise_()

    # --- backups -------------------------------------------------------------------------------------------

    def keep_backup(self):
        """Every few seconds, if something has changed that is not saved."""
        now = self.song.dumps(), self.effects.dumps()
        if self.undo.isClean():
            if self.kept:
                self.drop_backup()
        elif now != self.kept:
            try:
                if not self.kept:
                    songbackup.set_aside(self.song.name)
                songbackup.write(self.song, self.effects)
                self.kept = now
            except OSError as e:
                self.status(f"No backup: {e}")

    def drop_backup(self):
        songbackup.remove(self.song.name)
        self.kept = None

    def offer_backups(self, only=None):
        """Ask about what an editor left behind that did not end well.  True if one was opened."""
        for name in songbackup.names():
            if only not in (None, name):
                continue
            found = songbackup.read(name)
            if found is None:
                songbackup.remove(name)
                continue
            box = QMessageBox(QMessageBox.Question, "Unsaved work",
                              f"The editor ended without saving {name!r}.  There is a backup from {songbackup.when(name)}.", parent=self)
            restore = box.addButton("Restore it", QMessageBox.AcceptRole)
            discard = box.addButton("Throw it away", QMessageBox.DestructiveRole)
            box.addButton("Later", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is restore:
                self.restore_backup(*found)
                return True
            if box.clickedButton() is discard:
                songbackup.remove(name)
        return False

    def restore_backup(self, song, effects):
        self.open_song(song, effects)
        self.undo.resetClean()              # not saved yet
        self.update_title()
        self.status(f"restored {song.name}; save it to keep it", 0)

    def may_leave(self):
        """Ask about unsaved changes; False to stay."""
        if self.undo.isClean():
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save before opening another song?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            self.save()
        leave = r == QMessageBox.Save and self.undo.isClean() or r == QMessageBox.Discard
        if leave:
            self.drop_backup()
        return leave

    def open_song(self, song, effects=None):
        self.audio.stop()
        self.project.song = self.song = song
        saved = c64song.Effects.load()
        self.project.effects = self.effects = effects or saved
        self.project.saved_effects = saved.dumps()
        self.kept = None
        self.undo.clear()
        for s in self.sheets:
            s.wanted = {}
        self.sids, self.tune, self.current, self.worst = song.sids, 0, 1, 0
        self.set_muted(set())
        for b in self.instruments.programs:
            b.steps.valid = None
        self.restart = True
        self.refresh()
        self.patterns.move_to(0, 0, 0)

    def fill_open_menu(self, m):
        m.clear()
        for name in c64song.songs():
            m.addAction(name, lambda n=name: self.open_named(n))

    def open_named(self, name):
        if self.may_leave() and not self.offer_backups(name):
            try:
                self.open_song(Song.load(name))
            except (FormatError, OSError) as e:
                QMessageBox.warning(self, "Open", str(e))

    def taken(self):
        return [*c64song.songs(), *c64song.RESERVED, *songbackup.names()]

    def new_song(self):
        if self.may_leave():
            name = self.ask_name("New song", self.taken())
            if name:
                self.open_song(Song.blank(name))

    def import_sng(self):
        if not self.may_leave():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import GoatTracker song", c64song.ROOT, "GoatTracker 2 songs (*.sng)")
        if not path:
            return
        name = self.ask_name("Name of the song here", self.taken())
        if name:
            try:
                with open(path, "rb") as f:
                    self.open_song(c64song.import_sng(f.read(), name))
                self.undo.resetClean()      # it exists nowhere yet
                self.update_title()
            except (FormatError, OSError) as e:
                QMessageBox.warning(self, "Import", str(e))

    def save_as(self, kind):
        path, _ = QFileDialog.getSaveFileName(self, f"Save as .{kind}", f"{self.song.name}.{kind}", f"*.{kind}")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            files = [(path, None)]
            if kind == "sng":
                files = [(path, c64song.export_sng(self.song, self.sids))]
                if self.sids == 2:          # GoatTracker has one SID, so this takes two files
                    stem, ext = os.path.splitext(path)
                    files.append((stem + "-sid2" + ext, c64song.export_sng(self.song, 2, second=True)))
            elif kind == "sid":
                files = [(path, songplay.psid(self.song, self.sids))]
            else:
                files = [(path, songplay.wav(self.song, self.sids, self.tune, 600))]
            for name, data in files:
                with open(name, "wb") as f:
                    f.write(data)
            self.status("wrote " + " and ".join(name for name, _ in files))
        except (FormatError, sidemu.EmulatorError, OSError) as e:
            QMessageBox.warning(self, "Save", str(e))
        finally:
            QApplication.restoreOverrideCursor()

    def closeEvent(self, e):
        super().closeEvent(e)
        if e.isAccepted():
            self.drop_backup()              # saved, or given up on purpose
            self.keeper.stop()
            self.ticker.stop()
            self.audio.close()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("song", nargs="?", help="a name out of assets/songs/; a new one starts a new song")
    a = p.parse_args()
    app = QApplication(sys.argv[:1])
    try:
        sidemu.build()                      # the first time this takes a few seconds
        win = Main(Project(a.song))
    except (FormatError, sidemu.EmulatorError, OSError) as e:
        QMessageBox.critical(None, Main.TITLE, str(e))
        return 1
    win.show()
    win.offer_backups()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
