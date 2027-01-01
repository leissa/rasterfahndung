"""The sheets of tools/lauschangriff.py: the tune as a score or as tablature, drawn from what tools/songscore.py works out.

Sheet lays a tune out on paper of some width and draws it, on the screen or into a PDF; rows are evenly spaced, which makes any
place on the paper a row of the tune.  SheetView is the widget around it.  It has no cursor of its own but moves the
pattern view's, and what is typed goes the same way as there.
"""
import bisect
import math
import time

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

import songscore as score
from c64song import FIRST, LAST, note_name

PAPER, INK, GREY = QColor(250, 248, 242), QColor(25, 25, 28), QColor(150, 148, 142)
PLAY, CURSOR, EDIT = QColor(90, 190, 110, 90), QColor(80, 120, 200, 60), QColor(210, 90, 90, 60)
CHORD = QColor(130, 70, 40)
S = 7.0                                     # the distance of two staff lines at normal size; everything is in these


def spline(points, closed=False):
    """A smooth path through the points."""
    p = QPainterPath(QPointF(*points[0]))
    n = len(points)
    for i in range(n if closed else n - 1):
        a, b, c, d = (points[(i + k) % n] if closed else points[min(max(i + k, 0), n - 1)] for k in (-1, 0, 1, 2))
        p.cubicTo(b[0] + (c[0] - a[0]) / 6, b[1] + (c[1] - a[1]) / 6, c[0] - (d[0] - b[0]) / 6, c[1] - (d[1] - b[1]) / 6, *c)
    return p


# y goes down, one is the distance of two lines, 0 the line the clef is about
TREBLE = spline([(.05, .55), (-.4, .25), (-.3, -.35), (.25, -.6), (.85, -.2), (.8, .6), (.15, 1.02), (-.75, .8), (-1.2, -.1),
                 (-.85, -1.15), (-.1, -2.0), (.5, -2.9), (.55, -3.9), (.25, -4.5), (-.12, -4.0), (-.18, -2.9), (.05, -1.0),
                 (.35, 1.2), (.4, 2.1), (.0, 2.65), (-.5, 2.35)])
BASS = spline([(-.75, .1), (-.6, -.6), (.05, -1.0), (.75, -.55), (.85, .35), (.35, 1.4), (-.85, 2.4)])


class Sheet:
    """A tune laid out for a width.  voices: which tracks get a staff."""

    def __init__(self, song, tracks, names, beat, width, tab=False, voices=None, key=None, tuning=None, wanted=None, scale=1.0):
        self.s, self.tab, self.width = S * scale, tab, width
        self.meter = score.Meter(beat)
        self.voices = [v for v in range(len(tracks)) if voices is None or v in voices]
        self.names = names
        self.notes, self.ends = {}, {}
        for v in self.voices:
            self.notes[v], self.ends[v] = score.track_notes(song, tracks[v], beat)
        self.rows = max(self.ends.values(), default=0)
        every = [n for v in self.voices for n in self.notes[v]]
        self.key = score.find_key(every) if key is None else key
        self.instruments = [i.name.lower() for i in song.instruments]
        self.usual = {v: score.find_clef(self.notes[v]) for v in self.voices}       # clefs
        self.tunings, self.fingers = {}, {}
        for v in self.voices:
            self.tunings[v] = tuning or score.find_tuning(self.notes[v])
            self.fingers[v] = score.finger(self.notes[v], self.tunings[v], (wanted or {}).get(v)) if tab else None
        self.starts = {v: [n.start for n in self.notes[v]] for v in self.voices}

        # how wide a row wants to be: room for a note head each, or half of that if the next ones are never that near
        near = min((b.start - a.start for v in self.voices for a, b in zip(self.notes[v], self.notes[v][1:])), default=1)
        wanted_w = self.s * (2.3 if near <= 1 else 1.5)
        self.left = self.s * (12 + (0 if tab else 1.1 * abs(self.key)))
        bar = self.meter.bar
        self.pad = self.s * 1.5             # before the first note of every bar
        self.bars = max(1, int((width - self.left - self.s * 2) / (wanted_w * bar + self.pad)))
        self.row_w = ((width - self.left - self.s * 2) / self.bars - self.pad) / bar
        self.per = self.bars * bar          # rows a system
        self.count = max(1, -(-self.rows // self.per))
        self.clefs = {(v, k): score.find_clef(self.notes[v][slice(*self.within(v, k))], self.usual[v])
                      for v in self.voices for k in range(self.count)}
        self.places = {v: [self.place(v, n) for n in self.notes[v]] for v in self.voices}
        self.make_systems()
        self.pieces = {}                    # (system, voice) -> what to draw, made when it is first seen

    # --- layout --------------------------------------------------------------------------------------------

    def lines(self, v):
        return len(score.TUNINGS[self.tunings[v]]) if self.tab else 5

    def line_gap(self):
        return self.s * (1.5 if self.tab else 1)

    def place(self, v, note):
        """Steps above the bottom line; a drum's depends on what its instrument is called."""
        if not note.drum:
            return score.spell(note.pitch, self.key)[0] - score.CLEFS[self.clefs[v, note.start // self.per]]
        name = self.instruments[note.instrument - 1] if note.instrument <= len(self.instruments) else ""
        for words, place in ((("kick", "bass", "bd"), 1), (("hat", "cymbal", "crash", "shaker", "ride"), 9),
                             (("tom",), 7), (("snare", "clap", "rim", "sd"), 5)):
            if any(w in name for w in words):
                return place
        return 4

    def make_systems(self):
        """For each system its y and height, and each staff's top line."""
        self.systems, y = [], self.s * 2
        for k in range(self.count):
            tops, at = {}, y
            for v in self.voices:
                high = low = 0
                if not self.tab:
                    a, b = self.within(v, k)
                    here = self.places[v][a:b]
                    high, low = max([0, *(p - 8 for p in here)]), max([0, *(-p for p in here)])
                at += self.s * (4 + high / 2)
                tops[v] = at
                at += (self.lines(v) - 1) * self.line_gap() + self.s * (2.5 + low / 2)
            self.systems.append((y, at - y, tops))
            y = at + self.s * 3
        self.height = y

    def within(self, v, k):
        """The notes of a voice that start in system k, as a range."""
        return bisect.bisect_left(self.starts[v], k * self.per), bisect.bisect_left(self.starts[v], (k + 1) * self.per)

    def x(self, row):
        """Of a row in its system."""
        row %= self.per
        return self.left + row * self.row_w + row // self.meter.bar * self.pad

    def bar_x(self, n):
        """Of the line before bar n of a system."""
        return self.left + n * (self.meter.bar * self.row_w + self.pad) - self.pad * .95 - self.s * .2

    def end_x(self, row, k):
        """Where something that ends with a row ends, which may be the system's end."""
        return self.x(row - 1) + self.row_w if row > k * self.per else self.left

    def system_of(self, row):
        return min(row // self.per, self.count - 1)

    def hit(self, x, y):
        """(voice, row, steps above the bottom line or string) of a place on the paper, or None."""
        for k, (top, height, tops) in enumerate(self.systems):
            if y < top + height + self.s * 1.5:
                break
        gap = self.line_gap()

        def middle(v):
            return tops[v] + (self.lines(v) - 1) * gap / 2
        if not tops:
            return None
        v = min(tops, key=lambda v: abs(y - middle(v)))
        wide = self.meter.bar * self.row_w + self.pad
        bar = min(int(max(0, x - self.left + self.s) // wide), self.bars - 1)
        row = k * self.per + bar * self.meter.bar + min(
            int(max(0, x - self.left - bar * wide + self.row_w * .2) // self.row_w), self.meter.bar - 1)
        bottom = tops[v] + (self.lines(v) - 1) * gap
        step = round((bottom - y) / gap) if self.tab else round((bottom - y) / gap * 2)
        return v, row, step

    def note_at(self, v, row):
        """(index, note) that starts on a row, or None."""
        n = bisect.bisect_left(self.starts.get(v, []), row)
        return (n, self.notes[v][n]) if n < len(self.starts.get(v, [])) and self.starts[v][n] == row else None

    # --- a staff's contents --------------------------------------------------------------------------------

    def segments(self, k, v):
        """The notes and rests of one staff in one system: (row, value, dotted, index or None for a rest, tied to the next)."""
        if (k, v) in self.pieces:
            return self.pieces[k, v]
        first, last, out = k * self.per, min((k + 1) * self.per, self.ends[v]), []
        notes = self.notes[v]
        n = max(0, bisect.bisect_right(self.starts[v], first) - 1)
        at = first
        while at < last:
            while n < len(notes) and notes[n].start + notes[n].length <= at:
                n += 1
            if n < len(notes) and notes[n].start <= at:
                end, index = notes[n].start + notes[n].length, n
            else:
                end, index = notes[n].start if n < len(notes) else last, None
            until = min(end, last)
            # a rest of whole bars is counted in bars, or a track that waits would be a row of crumbs
            parts = self.meter.split(at, until - at, index is None)
            for m, (row, value, dotted) in enumerate(parts):
                more = m < len(parts) - 1 or until < end
                out.append((row, value, dotted, index, index is not None and more))
            at = until
        self.pieces[k, v] = out
        return out

    # --- drawing -------------------------------------------------------------------------------------------

    def font(self, size, bold=False, italic=False, family="serif"):
        f = QFont(family)
        f.setPixelSize(max(1, round(size * self.s)))
        f.setBold(bold)
        f.setItalic(italic)
        return f

    def draw(self, p, k):
        """System k, where it is on the endless paper."""
        s = self.s
        top, height, tops = self.systems[k]
        p.setRenderHint(QPainter.Antialiasing)
        rows = min(self.per, self.rows - k * self.per) if self.rows else self.per
        rows = -(-rows // self.meter.bar) * self.meter.bar
        right = self.bar_x(rows // self.meter.bar)
        for v in self.voices:
            y, gap, n = tops[v], self.line_gap(), self.lines(v)
            bottom = y + (n - 1) * gap
            p.setPen(QPen(INK if not self.tab else GREY, s * .11))
            for i in range(n):
                p.drawLine(QPointF(s * 4.6, y + i * gap), QPointF(right, y + i * gap))
            p.setPen(QPen(INK, s * .16))
            for bar in range(1, rows // self.meter.bar + 1):
                p.drawLine(QPointF(self.bar_x(bar), y), QPointF(self.bar_x(bar), bottom))
            p.setPen(INK)
            p.setFont(self.font(1.35))
            p.drawText(QRectF(0, y, s * 4.1, bottom - y), Qt.AlignRight | Qt.AlignVCenter, self.names[v])
            if self.tab:
                self.draw_tab(p, k, v, y)
            else:
                self.draw_score(p, k, v, y)
        if tops:
            ys = list(tops.values())
            last = ys[-1] + (self.lines(self.voices[-1]) - 1) * self.line_gap()
            p.setPen(QPen(INK, s * .16))
            p.drawLine(QPointF(s * 4.6, ys[0]), QPointF(s * 4.6, last))
            p.setPen(GREY)
            p.setFont(self.font(1.2))
            p.drawText(QPointF(s * 4.6, ys[0] - s * 1.9), str(k * self.bars + 1))
            if k == self.count - 1:
                p.setPen(QPen(INK, s * .45, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(QPointF(right, ys[0]), QPointF(right, last))

    def draw_chord(self, p, v, index, x, y, before):
        """The chord symbol over a note whose instrument plays one, where it changes."""
        note = self.notes[v][index]
        if note.chord is None:
            return None
        text = score.name(note.pitch, self.key) + note.chord
        if text != before:
            p.setPen(CHORD)
            p.setFont(self.font(1.7, bold=True, family="sans-serif"))
            p.drawText(QPointF(x - self.s * .5, y), text)
        return text

    def draw_tab(self, p, k, v, y):
        s, gap, n = self.s, self.line_gap(), self.lines(v)
        p.setPen(INK)
        p.setFont(self.font(1.5, bold=True, family="sans-serif"))
        for i, open_ in enumerate(reversed(score.TUNINGS[self.tunings[v]])):
            p.drawText(QRectF(s * 5, y + i * gap - s, s * 3, s * 2), Qt.AlignCenter, note_name(open_)[0])
        # beats as ticks under the staff, since numbers have no lengths
        p.setPen(QPen(GREY, s * .1))
        for row in range(0, self.per, self.meter.beat):
            x = self.x(row)
            p.drawLine(QPointF(x, y + (n - 1) * gap + s * .5), QPointF(x, y + (n - 1) * gap + s * .9))
        a, b = self.within(v, k)
        chord = None
        f = self.font(1.55, bold=True, family="sans-serif")
        for i in range(a, b):
            note, place = self.notes[v][i], self.fingers[v][i]
            x = self.x(note.start)
            string, text = (n // 2, "×") if place is None else (place[0], str(place[1]))
            cy = y + (n - 1 - string) * gap
            end = min(note.start + note.length, (k + 1) * self.per)
            tail = self.end_x(end, k) - s * .9
            w = s * (.95 * len(text) + .35)
            if place is not None and tail > x + w:          # how long it lasts
                p.setPen(QPen(QColor(200, 190, 170), s * .5, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(QPointF(x + w * .5, cy), QPointF(tail, cy))
            p.fillRect(QRectF(x - w / 2, cy - s * .7, w, s * 1.4), PAPER)
            p.setPen(INK)
            p.setFont(f)
            p.drawText(QRectF(x - s * 2, cy - s, s * 4, s * 2), Qt.AlignCenter, text)
            if place and place[2]:
                p.setFont(self.font(1.0))
                p.drawText(QPointF(x + w / 2, cy - s * .4), f"{place[2]:+d}")
            if note.slur and i:
                self.slur(p, max(x - s * 4, self.x(self.notes[v][i - 1].start)) if self.notes[v][i - 1].start >= k * self.per else x - s * 2, x, cy - s * .9, -1)
            chord = self.draw_chord(p, v, i, x, y - s * 1.2, chord)

    def draw_score(self, p, k, v, y):
        s = self.s
        bottom = y + 4 * s
        clef = self.clefs[v, k]
        self.draw_clef(p, clef, y)
        base = score.CLEFS[clef]
        if clef != "drums":
            # sharps and flats stand in an order of their own, at the height nearest to where the treble clef has them
            letters = (3, 0, 4, 1, 5, 2, 6) if self.key > 0 else (6, 2, 5, 1, 4, 0, 3)
            heights = (8, 5, 9, 6, 3, 7, 4) if self.key > 0 else (4, 7, 3, 6, 2, 5, 1)
            for i in range(abs(self.key)):
                want = heights[i] - (2 if "bass" in clef else 0)
                place = next(q for q in range(want - 3, want + 4) if (q + base) % 7 == letters[i])
                self.accidental(p, s * (8.3 + 1.05 * i), bottom - place * s / 2, 1 if self.key > 0 else -1)
        if k == 0:
            p.setPen(INK)
            p.setFont(self.font(2.5 if max(self.meter.signature) < 10 else 2.0, bold=True))
            x = self.left - s * 3.5
            for i, number in enumerate(self.meter.signature):
                p.drawText(QRectF(x, y + i * 2 * s - s * .5, s * 2.6, s * 3), Qt.AlignCenter, str(number))

        notes, places = self.notes[v], self.places[v]
        segs = self.segments(k, v)
        beat, group, accidentals, bar, chord = self.meter.beat, [], {}, None, None

        def flush():
            if group:
                self.beam(p, group, bottom)
                group.clear()
        for n, (row, value, dotted, index, tied) in enumerate(segs):
            x = self.x(row)
            if row // self.meter.bar != bar:
                bar, accidentals = row // self.meter.bar, {}
            if index is None:
                flush()
                whole = value * (1.5 if dotted else 1) >= self.meter.bar64
                self.rest(p, (self.bar_x(row % self.per // self.meter.bar) + self.bar_x(row % self.per // self.meter.bar + 1)) / 2 if whole else x, y, value, dotted)
                continue
            note, place = notes[index], places[index]
            if note.start < k * self.per and not note.drum:
                place = score.spell(note.pitch, self.key)[0] - base
            cy = bottom - place * s / 2
            p.setPen(QPen(INK, s * .13))
            for step in [*range(10, place + 1, 2), *range(-2, place - 1, -2)]:
                p.drawLine(QPointF(x - s * .95, bottom - step * s / 2), QPointF(x + s * .95, bottom - step * s / 2))
            if row == note.start:
                if not note.drum:
                    step, acc = score.spell(note.pitch, self.key)
                    if accidentals.get(step, score.signature(self.key, step % 7)) != acc:
                        self.accidental(p, x - s * 1.35, cy, acc)
                        accidentals[step] = acc
                chord = self.draw_chord(p, v, index, x, y - s * 2.6, chord)
                if note.slur and index and notes[index - 1].start >= k * self.per:
                    before = bottom - places[index - 1] * s / 2
                    self.slur(p, self.x(notes[index - 1].start), x, max(cy, before) + s * .9, 1)
            self.head(p, x, cy, value, note.drum)
            if dotted:
                p.setBrush(INK)
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(x + s * 1.15, cy - (s / 2 if place % 2 == 0 else 0)), s * .2, s * .2)
            if tied:
                end = self.x(segs[n + 1][0]) if n + 1 < len(segs) else self.bar_x(self.bars) + s * .5
                self.slur(p, x + s * .5, end - s * .5, cy + s * .6, 1)
            if value >= 16 or group and (row // beat != group[-1][0] // beat or abs(place - group[-1][2]) > 10):
                flush()
            if value < 64:
                group.append((row, x, place, value))
                if value >= 16:
                    flush()
        flush()

    # --- symbols -------------------------------------------------------------------------------------------

    def draw_clef(self, p, clef, y):
        s = self.s
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(INK)
        if clef == "drums":
            for x in (6.0, 6.9):
                p.drawRect(QRectF(s * x, y + s, s * .45, s * 2))
        else:
            treble = clef.startswith("treble")
            p.translate(s * 6.5, y + s * (3 if treble else 1))
            p.scale(s, s)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(INK, .22 if treble else .3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(TREBLE if treble else BASS)
            p.setPen(Qt.NoPen)
            p.setBrush(INK)
            if treble:
                p.drawEllipse(QPointF(-.4, 2.2), .3, .3)
            else:
                p.drawEllipse(QPointF(-.55, .05), .33, .33)
                p.drawEllipse(QPointF(1.35, -.5), .17, .17)
                p.drawEllipse(QPointF(1.35, .5), .17, .17)
            if "8" in clef:
                f = QFont("serif")
                f.setPixelSize(100)
                f.setItalic(True)
                p.scale(.016, .016)
                p.setFont(f)
                p.setPen(INK)
                p.drawText(QPointF(-20, -290) if treble else QPointF(-20, 290), "8")
        p.restore()

    def head(self, p, x, y, value, drum):
        s = self.s
        p.save()
        p.translate(x, y)
        if drum:
            p.setPen(QPen(INK, s * .2))
            r = s * .45
            p.drawLine(QPointF(-r, -r), QPointF(r, r))
            p.drawLine(QPointF(-r, r), QPointF(r, -r))
        else:
            p.rotate(-22 if value < 64 else 0)
            p.setPen(QPen(INK, s * .2) if value >= 32 else Qt.NoPen)
            p.setBrush(Qt.NoBrush if value >= 32 else INK)
            p.drawEllipse(QPointF(0, 0), s * (.62 if value < 64 else .75), s * (.45 if value < 32 else .38))
        p.restore()

    def beam(self, p, group, bottom):
        """Stems for notes that belong together, and what joins them: nothing, a flag or beams."""
        s = self.s
        up = sum(place - 4 for _, _, place, _ in group) < 0
        ys = [bottom - place * s / 2 for _, _, place, _ in group]
        levels = [{32: 0, 16: 0, 8: 1, 4: 2, 2: 3, 1: 4}[value] for *_, value in group]
        reach = s * (3.3 + .5 * max(0, max(levels) - 2))
        end = min(ys) - reach if up else max(ys) + reach
        middle = bottom - 2 * s             # a stem reaches the middle line at least
        end = min(end, middle) if up else max(end, middle)
        xs = [x + s * (.55 if up else -.55) for _, x, _, _ in group]
        p.setPen(QPen(INK, s * .15))
        for x, y in zip(xs, ys):
            p.drawLine(QPointF(x, y), QPointF(x, end))
        d = 1 if up else -1
        if len(group) == 1:
            for i in range(levels[0]):
                y = end + d * i * s * .85
                flag = QPainterPath(QPointF(xs[0], y))
                flag.cubicTo(xs[0] + s * .1, y + d * s * .9, xs[0] + s * 1.25, y + d * s * 1.1, xs[0] + s * .75, y + d * s * 2.3)
                flag.cubicTo(xs[0] + s * .95, y + d * s * 1.4, xs[0] + s * .3, y + d * s * 1.1, xs[0], y + d * s * .75)
                p.fillPath(flag, INK)
            return
        for level in range(1, max(levels) + 1):
            y = end + d * (level - 1) * s * .75
            i = 0
            while i < len(group):
                j = i
                while j + 1 < len(group) and levels[j] >= level and levels[j + 1] >= level:
                    j += 1
                if levels[i] >= level:
                    a, b = xs[i], xs[j]
                    if i == j:              # alone at this level: a stub towards its neighbour
                        a, b = (a, a + s * .9) if i == 0 else (a - s * .9, a)
                    p.fillRect(QRectF(a - s * .07, y if up else y - s * .45, b - a + s * .14, s * .45), INK)
                i = j + 1

    def rest(self, p, x, y, value, dotted):
        s = self.s
        p.setPen(Qt.NoPen)
        p.setBrush(INK)
        if value == 64:
            p.drawRect(QRectF(x - s * .6, y + s, s * 1.3, s * .5))
        elif value == 32:
            p.drawRect(QRectF(x - s * .6, y + s * 1.5, s * 1.3, s * .5))
        elif value == 16:
            p.save()
            p.translate(x, y + s * 2)
            p.scale(s, s)
            z = QPainterPath(QPointF(-.3, -1.4))
            z.lineTo(.35, -.55)
            z.quadTo(-.1, -.1, .45, .6)
            z.quadTo(-.35, .35, .1, 1.4)
            z.quadTo(-.9, .7, .05, .4)
            z.lineTo(-.4, -.3)
            z.quadTo(.1, -.75, -.3, -1.4)
            p.drawPath(z)
            p.restore()
        else:
            n = {8: 1, 4: 2, 2: 3, 1: 4}[value]
            top, low = y + s * (1.5 if n < 3 else .5), y + s * (2.5 + .5 * n)
            p.setPen(QPen(INK, s * .15))
            lean = s * .28
            p.drawLine(QPointF(x + s * .5, top), QPointF(x + s * .5 - lean * (low - top) / s, low))
            for i in range(n):
                cy = top + i * s
                cx = x + s * .5 - lean * i
                p.setPen(QPen(INK, s * .15))
                p.setBrush(Qt.NoBrush)
                curve = QPainterPath(QPointF(cx - s * .75, cy + s * .05))
                curve.quadTo(cx - s * .4, cy + s * .6, cx, cy)
                p.drawPath(curve)
                p.setPen(Qt.NoPen)
                p.setBrush(INK)
                p.drawEllipse(QPointF(cx - s * .7, cy), s * .24, s * .24)
        if dotted:
            p.setPen(Qt.NoPen)
            p.setBrush(INK)
            p.drawEllipse(QPointF(x + s * 1.15, y + s * 1.5), s * .2, s * .2)

    def accidental(self, p, x, y, acc):
        s = self.s
        p.save()
        p.translate(x, y)
        p.scale(s, s)
        thin, thick = QPen(INK, .13), QPen(INK, .3, Qt.SolidLine, Qt.FlatCap)
        for i in range(max(1, abs(acc))):
            dx = -.75 * i
            p.setBrush(Qt.NoBrush)
            p.setPen(thin)
            if acc > 0:
                p.drawLine(QPointF(dx - .18, -1.2), QPointF(dx - .18, 1.3))
                p.drawLine(QPointF(dx + .18, -1.3), QPointF(dx + .18, 1.2))
                p.setPen(thick)
                for h in (-.42, .42):
                    p.drawLine(QPointF(dx - .45, h + .13), QPointF(dx + .45, h - .13))
            elif acc < 0:
                p.drawLine(QPointF(dx - .3, -1.7), QPointF(dx - .3, .6))
                bowl = QPainterPath(QPointF(dx - .3, .6))
                bowl.cubicTo(dx + .75, -.05, dx + .35, -.75, dx - .3, -.2)
                p.setPen(QPen(INK, .2))
                p.drawPath(bowl)
            else:
                p.drawLine(QPointF(-.25, -1.3), QPointF(-.25, .6))
                p.drawLine(QPointF(.25, -.6), QPointF(.25, 1.3))
                p.setPen(thick)
                for h in (-.45, .45):
                    p.drawLine(QPointF(-.25, h + .08), QPointF(.25, h - .08))
        p.restore()

    def slur(self, p, a, b, y, d):
        """A tie or a slur from a to b; d is 1 to hang below the notes."""
        if b <= a:
            return
        s, bend = self.s, min(self.s * 1.3, (b - a) * .3) * d
        path = QPainterPath(QPointF(a, y))
        path.quadTo((a + b) / 2, y + bend * 1.4, b, y)
        path.quadTo((a + b) / 2, y + bend * 1.4 - d * s * .3, a, y)
        p.fillPath(path, INK)


def write_pdf(path, title, subtitle, make):
    """Print a sheet on A4.  make(width, scale) lays it out."""
    pdf = QPdfWriter(path)
    pdf.setTitle(title)
    pdf.setResolution(300)
    pdf.setPageSize(QPageSize(QPageSize.A4))
    pdf.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Millimeter)
    p = QPainter(pdf)
    if not p.isActive():
        raise OSError(f"cannot write {path}")
    w, h = pdf.width(), pdf.height()
    sheet = make(w, 2.9)                    # 1.7 mm between two lines
    f = QFont("serif")
    f.setPixelSize(80)
    p.setFont(f)
    p.drawText(QRectF(0, 0, w, 110), Qt.AlignCenter, title)
    f.setPixelSize(40)
    p.setFont(f)
    p.drawText(QRectF(0, 110, w, 60), Qt.AlignRight, subtitle)
    y = 200.0
    for k, (top, height, _) in enumerate(sheet.systems):
        if y + height > h and y > 210:
            pdf.newPage()
            y = 0.0
        p.save()
        p.translate(0, y - top)
        sheet.draw(p, k)
        p.restore()
        y += height + sheet.s * 3
    p.end()


# -------------------------------------------------------------------------------------------------------------
# the widget
# -------------------------------------------------------------------------------------------------------------

class Paper(QAbstractScrollArea):
    """The sheet itself, with the cursor and the playing position on it."""

    def __init__(self, view):
        super().__init__()
        self.view, self.win = view, view.win
        self.string = 0                     # the cursor's, in a tablature
        self.typed = (None, 0, 0.0)         # where a fret's first digit went, the digit and when
        self.setFocusPolicy(Qt.StrongFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self.images = {}                    # system -> picture, until the sheet changes

    def resizeEvent(self, _):
        self.view.rebuild()

    def scrollContentsBy(self, *_):
        self.viewport().update()

    def new_sheet(self, sheet):
        self.sheet, self.images = sheet, {}
        bar = self.verticalScrollBar()
        bar.setRange(0, max(0, int(sheet.height - self.viewport().height())))
        bar.setPageStep(self.viewport().height())
        bar.setSingleStep(30)
        self.viewport().update()

    def show_row(self, row):
        top, height, _ = self.sheet.systems[self.sheet.system_of(row)]
        bar, h = self.verticalScrollBar(), self.viewport().height()
        if top < bar.value() or top + height > bar.value() + h:
            bar.setValue(int(top - self.sheet.s if height + 40 > h else top - h * .15))

    def image(self, k):
        """A system as a picture: while the song plays only the markers move."""
        if k not in self.images:
            top, height, _ = self.sheet.systems[k]
            ratio = self.devicePixelRatioF()
            margin = self.sheet.s * 3
            img = QPixmap(math.ceil(self.viewport().width() * ratio), math.ceil((height + margin) * ratio))
            img.setDevicePixelRatio(ratio)
            img.fill(PAPER)
            p = QPainter(img)
            p.translate(0, -top + margin / 2)
            self.sheet.draw(p, k)
            p.end()
            if len(self.images) > 12:
                self.images.clear()
            self.images[k] = img
        return self.images[k]

    def paintEvent(self, _):
        sheet, win = self.sheet, self.win
        p = QPainter(self.viewport())
        p.fillRect(self.viewport().rect(), PAPER)
        scroll, h = self.verticalScrollBar().value(), self.viewport().height()
        pat = win.patterns
        for k, (top, height, tops) in enumerate(sheet.systems):
            if top + height + sheet.s * 2 < scroll or top - sheet.s * 2 > scroll + h:
                continue
            p.drawPixmap(QPointF(0, top - scroll - sheet.s * 1.5), self.image(k))
            for v, y in tops.items():
                y -= scroll
                tall = (sheet.lines(v) - 1) * sheet.line_gap()
                where = win.play_rows[v] if win.play_rows else None
                if where is not None and where // sheet.per == k:
                    p.fillRect(QRectF(sheet.x(where) - sheet.s * .9, y - sheet.s, sheet.s * 1.8, tall + 2 * sheet.s), PLAY)
                if v == pat.voice and pat.row // sheet.per == k:
                    c = QRectF(sheet.x(pat.row) - sheet.s, y - sheet.s * 1.5, sheet.s * 2, tall + 3 * sheet.s)
                    p.fillRect(c, EDIT if win.editing() else CURSOR)
                    if sheet.tab:
                        cy = y + tall - min(self.string, sheet.lines(v) - 1) * sheet.line_gap()
                        c = QRectF(c.x(), cy - sheet.s * .8, c.width(), sheet.s * 1.6)
                    if self.hasFocus():
                        p.setPen(QPen((EDIT if win.editing() else CURSOR).darker(130), 1.5))
                        p.drawRect(c)

    # --- mouse ---------------------------------------------------------------------------------------------

    def hit(self, e):
        return self.sheet.hit(e.position().x(), e.position().y() + self.verticalScrollBar().value())

    def mousePressEvent(self, e):
        self.setFocus()
        hit = self.hit(e)
        if hit and e.button() == Qt.LeftButton:
            v, row, step = hit
            note = self.sheet.note_at(v, row) or self.sheet.note_at(v, row - 1)
            # a click is meant for the note it is on, and notes are wider than a row
            if note and abs(self.sheet.x(note[1].start) - e.position().x()) < self.sheet.s:
                row = note[1].start
            self.string = min(max(step, 0), self.sheet.lines(v) - 1) if self.sheet.tab else 0
            self.win.patterns.move_to(v, row, 0)

    def mouseDoubleClickEvent(self, e):
        """Write a note where the staff is hit, in the key."""
        hit = self.hit(e)
        sheet = self.sheet
        clef = hit and sheet.clefs[hit[0], sheet.system_of(hit[1])]
        if not hit or sheet.tab or not self.win.editing() or clef == "drums":
            return
        self.win.patterns.move_to(hit[0], hit[1], 0)
        place = hit[2] + score.CLEFS[clef]
        pitch = place // 7 * 12 + (0, 2, 4, 5, 7, 9, 11)[place % 7] + score.signature(sheet.key, place % 7)
        self.write(pitch)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.view.zoom(1.1 if e.angleDelta().y() > 0 else 1 / 1.1)
        else:
            super().wheelEvent(e)

    # --- keys ----------------------------------------------------------------------------------------------

    def write(self, pitch):
        """Put a note that sounds like this at the cursor."""
        win, pat = self.win, self.win.patterns
        at = win.locate(pat.voice, pat.row)
        if not at or not win.editing():
            return
        note = pitch - win.tracks()[pat.voice].order[at[0]][1] + FIRST
        if not FIRST <= note <= LAST:
            win.status(f"a pattern cannot have {note_name(pitch) if 0 <= pitch < 96 else 'that note'} here")
            return
        win.set_cell(note=note, instr=win.current, text="note")
        win.audio.note(pat.voice, win.current, note)
        self.view.quiet()

    def keyPressEvent(self, e):
        win, pat, key = self.win, self.win.patterns, e.key()
        plain = not e.modifiers() & ~Qt.KeypadModifier
        if plain and key in (Qt.Key_Left, Qt.Key_Right):
            pat.move_to(pat.voice, pat.row + (1 if key == Qt.Key_Right else -1), 0)
        elif plain and key in (Qt.Key_PageUp, Qt.Key_PageDown):
            pat.move_to(pat.voice, pat.row + self.sheet.per * (1 if key == Qt.Key_PageDown else -1), 0)
        elif plain and key in (Qt.Key_Home, Qt.Key_End):
            row = pat.row // self.sheet.per * self.sheet.per
            pat.move_to(pat.voice, row if key == Qt.Key_Home else row + self.sheet.per - 1, 0)
        elif plain and key in (Qt.Key_Up, Qt.Key_Down):
            self.up_down(1 if key == Qt.Key_Up else -1)
        elif plain and key == Qt.Key_Delete:
            pat.col, pat.anchor = 0, None
            win.clear_cells()
        elif plain and key == Qt.Key_Insert:
            win.insert_row()
        elif plain and key == Qt.Key_Backspace:
            win.delete_row()
        elif plain and self.sheet.tab and Qt.Key_0 <= key <= Qt.Key_9:
            self.fret(key - Qt.Key_0)
        elif not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier) and e.text():
            pat.note_key(e)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        self.win.patterns.keyReleaseEvent(e)

    def up_down(self, d):
        """To the next string, and from the last one to the next staff."""
        pat, sheet = self.win.patterns, self.sheet
        if sheet.tab and 0 <= self.string + d < sheet.lines(pat.voice):
            self.string += d
            self.viewport().update()
            return
        voices = sheet.voices
        at = voices.index(pat.voice) - d if pat.voice in voices else 0
        if 0 <= at < len(voices):
            pat.move_to(voices[at], pat.row, 0)
            self.string = 0 if d > 0 else sheet.lines(voices[at]) - 1
            if d > 0 and sheet.tab:
                self.string = 0
            self.viewport().update()

    def fret(self, digit):
        """A digit on a string.  A second one soon after it makes a number of two."""
        pat, sheet = self.win.patterns, self.sheet
        if pat.voice not in sheet.voices or not self.win.editing():
            return
        here = pat.voice, pat.row, self.string
        where, before, when = self.typed
        fret = before * 10 + digit if where == here and before and time.monotonic() - when < 1.2 else digit
        if fret > score.FRETS:
            fret = digit
        self.typed = here, fret, time.monotonic()
        # which string is not in the song, so the sheet remembers it for as long as the editor is open
        self.view.wanted.setdefault(pat.voice, {})[pat.row] = self.string
        self.write(score.TUNINGS[sheet.tunings[pat.voice]][self.string] + fret)

    def focusInEvent(self, _):
        self.viewport().update()

    def focusOutEvent(self, e):
        self.win.patterns.focusOutEvent(e)
        self.viewport().update()


class SheetView(QWidget):
    """A sheet with what there is to choose about it."""

    def __init__(self, win, tab):
        super().__init__()
        self.win, self.tab, self.scale = win, tab, 1.0
        self.wanted = {}                    # tablature: voice -> {row: string} where somebody has chosen
        self.stale = True
        row = QHBoxLayout()
        row.setContentsMargins(6, 3, 6, 0)

        def choose(label, items, slot):
            c = QComboBox()
            c.addItems(items)
            c.setFocusPolicy(Qt.NoFocus)
            c.currentIndexChanged.connect(slot)
            row.addWidget(QLabel(label))
            row.addWidget(c)
            return c
        self.tracks = choose("Tracks", ["all with notes", "the cursor's"], lambda _: self.rebuild())
        if tab:
            self.tuning = choose("  Tuning", ["guess", *score.TUNINGS], lambda _: self.rebuild())
        else:
            self.keys = choose("  Key", ["guess", *(f"{n} major" for n in score.KEYS.values())], lambda _: self.rebuild())
        row.addStretch(1)
        self.info = QLabel()
        row.addWidget(self.info)
        pdf = QPushButton("Save as PDF ...")
        pdf.setFocusPolicy(Qt.NoFocus)
        pdf.clicked.connect(self.save_pdf)
        row.addWidget(pdf)
        self.paper = Paper(self)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)
        box.addLayout(row)
        box.addWidget(self.paper, 1)
        self.setFocusProxy(self.paper)
        self.paper.new_sheet(self.make(600, 1.0))
        self.voice = None

    def voices(self):
        win = self.win
        if self.tracks.currentIndex() == 1:
            return [win.patterns.voice]
        used = [v for v, t in enumerate(win.tracks())
                if any(FIRST <= r[0] <= LAST for p in {p for p, _ in t.order} for r in win.song.patterns[p].rows)]
        # the cursor needs a staff to be on
        return sorted({*used, win.patterns.voice})

    def make(self, width, scale):
        win = self.win
        key = None if self.tab or not self.keys.currentIndex() else list(score.KEYS)[self.keys.currentIndex() - 1]
        tuning = self.tuning.currentText() if self.tab and self.tuning.currentIndex() else None
        names = [str(v + 1) for v in range(len(win.tracks()))]
        return Sheet(win.song, win.tracks(), names, win.beat.value(), width, self.tab, self.voices(), key, tuning, self.wanted,
                     scale)

    def rebuild(self):
        """The song, the size or a choice is another one; a sheet nobody sees waits."""
        self.stale = True
        if not self.isVisible():
            return
        self.stale = False
        self.voice = self.win.patterns.voice
        sheet = self.make(max(300, self.paper.viewport().width() - 8), self.scale)
        self.paper.new_sheet(sheet)
        m = sheet.meter.signature
        self.info.setText(("" if self.tab else f"{score.KEYS[sheet.key]} major / {score.name(sheet.key * 7 % 12 + 9, sheet.key)} minor   ")
                          + f"{m[0]}/{m[1]}, {self.win.beat.value()} rows a beat")

    def showEvent(self, e):
        super().showEvent(e)
        self.rebuild()
        self.paper.show_row(self.win.patterns.row)

    def zoom(self, by):
        self.scale = min(2.5, max(.6, self.scale * by))
        self.rebuild()

    def cursor_moved(self):
        if not self.isVisible():
            return
        if self.win.patterns.voice != self.voice and (self.tracks.currentIndex() == 1
                                                      or self.win.patterns.voice not in self.paper.sheet.voices):
            self.rebuild()
        self.voice = self.win.patterns.voice
        if self.win.patterns.row < max(1, self.win.total_rows()):
            self.paper.show_row(self.win.patterns.row)
        note = self.paper.sheet.note_at(self.voice, self.win.patterns.row)
        if self.tab and note:
            finger = self.paper.sheet.fingers[self.voice][note[0]]
            if finger and not self.paper.hasFocus():
                self.paper.string = finger[0]
        self.paper.viewport().update()

    def quiet(self):
        """Let go of a note that no key holds."""
        voice = self.win.patterns.voice
        QTimer.singleShot(400, lambda: self.win.release_note(voice))

    def save_pdf(self):
        win = self.win
        path, _ = QFileDialog.getSaveFileName(self, "Save as PDF", f"{win.song.name}{'-tab' if self.tab else ''}.pdf", "*.pdf")
        if not path:
            return
        try:
            write_pdf(path, win.song.title or win.song.name, win.song.author, self.make)
            win.status(f"wrote {path}")
        except OSError as e:
            QMessageBox.warning(self, "Save as PDF", str(e))
