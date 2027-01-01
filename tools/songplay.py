"""Plays songs: src/player.acme in the emulator of tools/sidemu.py, for the editor, the .wav files and the tests.

There are two ways to get a song into it.
assemble() builds player and exported song with acme, the way the engine does.
Live has the player alone, with every table at a fixed address with room to grow, and writes the song there itself:
that takes milliseconds, so an edit is heard at once, and the player goes on where it was.
"""
import os
import re
import shutil
import subprocess
import tempfile

import c64song
import sidemu
from c64area import ROOT, FormatError
from sidemu import EmulatorError

PLAYER_SRC = os.path.join(ROOT, "src", "player.acme")
SID2 = 0xd420
STRIDE = 25
CHANNELS = [s * STRIDE + v * 7 for s in (0, 1) for v in range(3)]


def acme():
    """The assembler: $ACME_BIN, the one in config.default, or the one in the path."""
    config = os.path.join(ROOT, "config.default")
    if os.environ.get("ACME_BIN"):
        return os.environ["ACME_BIN"]
    if os.path.exists(config):
        with open(config) as f:
            m = re.search(r"^ACME\s*[:?]?=\s*(\S+)", f.read(), re.M)
        if m:
            return m[1]
    return shutil.which("acme") or "acme"


def _assemble(text):
    """(start address, bytes, {symbol: value}) of a source text, which includes files from the top of the tree."""
    with tempfile.TemporaryDirectory() as tmp:
        src, out, syms = (os.path.join(tmp, n) for n in ("s.acme", "s.prg", "s.sym"))
        with open(src, "w") as f:
            f.write(text)
        try:
            r = subprocess.run([acme(), "-f", "cbm", "--symbollist", syms, "-o", out, src], cwd=ROOT,
                               capture_output=True, text=True)
        except OSError as e:
            raise EmulatorError(f"cannot run acme: {e}")
        if r.returncode:
            raise EmulatorError(f"acme: {(r.stderr or r.stdout).strip()[-1500:]}")
        with open(out, "rb") as f:
            image = f.read()
        symbols = {}
        with open(syms) as f:
            for m in re.finditer(r"^\s*(\w+)\s*=\s*\$([0-9a-fA-F]+)", f.read(), re.M):
                symbols[m[1]] = int(m[2], 16)
    return image[0] | image[1] << 8, image[2:], symbols


def _preamble(sids, sid2, under_io):
    return f"""!cpu 6510
!source "src/lib/std.acme"
PLAY_SONG_SCRATCH_1 = $fb
PLAY_SONG_SCRATCH_2 = $fc
SIDS = {sids}
SID2 = {sid2}
SONG_UNDER_IO = {int(under_io)}
"""


def assemble(song, sids, at=0x1000, data_at=None, sid2=SID2, effects=None):
    """Player and song as the engine links them; the song at data_at, or right behind the player."""
    # $d000-$dfff is not the only way to be under the I/O area, but the only one anybody asks for here
    under_io = data_at is not None and 0xd000 <= data_at < 0xe000
    return _assemble(_preamble(sids, sid2, under_io) + c64song.song_acme(song)
                     + (effects or c64song.Effects()).acme()
                     + f"*={at}\n!source \"src/player.acme\"\n"
                     + (f"*={data_at}\n" if data_at is not None else "") + "+song_data\n+effects_data\nSONG_END\n")


def psid(song, sids):
    """A .sid file."""
    at, image, _ = assemble(song, sids)

    def text(t):
        return t.encode("latin-1", "replace")[:31].ljust(32, b"\0")
    flags = 1 << 2 | (2 if song.chip == 8580 else 1) << 4               # PAL, and the chip
    if sids == 2:
        flags |= (2 if song.chip == 8580 else 1) << 6
    head = (b"PSID" + (3 if sids == 2 else 2).to_bytes(2, "big") + (0x7c).to_bytes(2, "big") + bytes(2)
            + at.to_bytes(2, "big") + (at + 3).to_bytes(2, "big") + len(song.tunes).to_bytes(2, "big")
            + (1).to_bytes(2, "big") + bytes(4) + text(song.title or song.name) + text(song.author) + text(song.released)
            + flags.to_bytes(2, "big") + bytes(2) + bytes([SID2 >> 4 & 0xff if sids == 2 else 0, 0]))
    return head + at.to_bytes(2, "little") + image


# --- live --------------------------------------------------------------------------------------------------------

PLAYER_AT = 0x1000
DATA_AT = 0x3000                            # order lists, patterns and effects, one behind the other
DATA_END = 0xd000
_COLUMNS = ("ins_ad ins_sr ins_wave ins_pulse ins_filter ins_vibrato ins_vibrato_delay ins_gate ins_first_wave").split()
LAYOUT = {"tune_tempo": 0x0400, "effect_channel": 0x0500, "effect_lo": 0x0600, "effect_hi": 0x0700,
          "tune_orders_lo": 0x0800, "tune_orders_hi": 0x0900,
          **{n: 0x0a00 + 64 * i for i, n in enumerate(_COLUMNS)},
          "pattern_lo": 0x2400, "pattern_hi": 0x2500, "wave_left": 0x2600, "wave_right": 0x2700,
          "pulse_left": 0x2800, "pulse_right": 0x2900, "filter_left": 0x2a00, "filter_right": 0x2b00,
          "speed_left": 0x2c00, "speed_right": 0x2d00}

_players = {}


def _live_player(sids):
    key = sids, os.path.getmtime(PLAYER_SRC)
    if key not in _players:
        at, image, symbols = _assemble(
            _preamble(sids, SID2, False) + "PLAYER_LIVE = 1\n" + "".join(f"{n} = {a}\n" for n, a in LAYOUT.items())
            + f"!macro song_near {{}}\n!macro effects_near {{}}\n*={PLAYER_AT}\n!source \"src/player.acme\"\n")
        if at + len(image) > LAYOUT["pattern_lo"]:
            raise EmulatorError("src/player.acme has outgrown its place in tools/songplay.py")
        _players[key] = image, {k[12:].lower(): v for k, v in symbols.items() if k.startswith("PLAYER_LIVE_")}
    return _players[key]


class Live:
    """A machine that plays a song while it is edited.

    update() gives it the song as it is now.  A position is (voice, entry in its order list, row).
    """

    def __init__(self):
        self.machine = sidemu.Machine()
        self.sids = self.chip = None
        self.enc = None
        self.tune = 0
        self.playing = False

    def setup(self, sids, chip):
        """One SID or two; starts the machine afresh."""
        image, self.var = _live_player(sids)
        self.machine.setup(sids, SID2, chip)
        self.machine.load(0, bytes(0x10000))
        self.machine.load(1, b"\x35")
        self.machine.load(PLAYER_AT, image)
        self.sids, self.chip, self.enc, self.playing = sids, chip, None, False
        self.voices = 3 * sids

    def _byte(self, name, channel):
        return self.machine.ram[self.var[name] + channel]

    def _poke(self, name, channel, value):
        self.machine.ram[self.var[name] + channel] = value

    def update(self, song, effects=None):
        """Play this song from now on, at the same place as far as there still is one."""
        new = c64song.Encoded(song, self.sids, live=True)
        channels, fx = effects.encode(self.sids) if effects else (b"", [])
        m, at, addresses = self.machine, DATA_AT, []
        blobs = new.orders + new.patterns + fx
        if DATA_AT + sum(map(len, blobs)) > DATA_END:
            raise FormatError("the song is too big for the editor's player, 40k")
        for b in blobs:
            addresses.append(at)
            at += len(b)
        n, k = len(new.orders), len(new.orders) + len(new.patterns)
        ids = [i for t in new.tune_orders for i in t]
        tables = dict(new.tables, tune_tempo=new.tune_tempo, effect_channel=channels)
        for name, adr in (("tune_orders", [addresses[i] for i in ids]), ("pattern", addresses[n:k]),
                          ("effect", addresses[k:])):
            tables[name + "_lo"], tables[name + "_hi"] = bytes(a & 255 for a in adr), bytes(a >> 8 for a in adr)

        old = self.enc
        if self.playing and self.tune >= len(new.tune_orders):
            self.stop()                     # the tune is gone
        if self.playing:
            for v, c in enumerate(CHANNELS[:self.voices]):
                self._move(song, old, new, v, c, addresses)
        for name, data in tables.items():
            m.load(LAYOUT[name], data)
        m.load(DATA_AT, b"".join(blobs))
        self.enc, self.song = new, song

    def _move(self, song, old, new, v, c, addresses):
        """Carry the player's pointers over from one encoding to the next."""
        for name, kind, at in (("wave_ptr", "wave", c), ("pulse_ptr", "pulse", c), ("filter_ptr", "filter", c // 25 * 25)):
            if kind == "filter" and c % 25:
                continue
            ptr = self._byte(name, at)
            for number, rows in old.pointers[kind].items():
                if ptr and rows[0] <= ptr <= rows[-1] + 128 and ptr >= rows[0]:
                    following = [r[0] for r in old.pointers[kind].values() if r[0] > rows[0]]
                    if following and ptr >= min(following):
                        continue
                    step = max(i for i, r in enumerate(rows) if r <= ptr)
                    there = new.pointers[kind].get(number)
                    self._poke(name, at, 0 if not there else there[min(step, len(there) - 1)]
                               + (ptr - rows[step] if old.tables[kind + "_left"] == new.tables[kind + "_left"] else 0))
                    break
        order = addresses[new.tune_orders[self.tune][v]]
        self._poke("orders_lo", c, order & 255)
        self._poke("orders_hi", c, order >> 8)
        where = new.positions[self.tune][v]
        for pos, rep in (("order_pos", "repeats_now"), ("fetched_order", "fetched_repeats"), ("order", "repeats")):
            entry = self._entry(old, v, self._byte(pos, c), self._byte(rep, c))
            if entry is None or not where:
                p, r = (0, 0) if where else (self._byte(pos, c) if len(old.positions[self.tune][v]) == 0 else 0, 0)
            else:
                p, r = where[min(entry, len(where) - 1)]
            self._poke(pos, c, p)
            self._poke(rep, c, r)
            if pos == "order_pos" and entry is not None and where:
                track = song.tunes[self.tune].voices(self.sids)[v]
                pattern, transpose = track.order[min(entry, len(track.order) - 1)]
                self._poke("pattern", c, pattern)
                self._poke("transpose", c, transpose & 255)
        pattern = self._byte("pattern", c)
        if pattern == old.silence or pattern >= len(new.offsets):
            self._poke("pattern", c, new.silence)
            return                          # its bytes are always the same, so the place in it still fits
        row = self._byte("next_row", c)
        offsets = new.offsets[pattern]
        self._poke("pattern_pos", c, offsets[row] if row < len(offsets) else 0)

    def _entry(self, enc, v, pos, repeats):
        where = enc.positions[self.tune][v]
        return where.index((pos, repeats)) if (pos, repeats) in where else None

    # --- playing -------------------------------------------------------------------------------------------

    def start(self, tune=0, position=None):
        """Start a tune, at a position if there is one: the song is played up to there without a sound."""
        self.tune = tune
        self.machine.call(PLAYER_AT, tune)
        self.playing = True
        if position is None:
            return True
        v, entry, row = position
        where = self.enc.positions[tune][v]
        if entry >= len(where):
            return False
        c = CHANNELS[v]
        want = {self.var["order"] + c: where[entry][0], self.var["repeats"] + c: where[entry][1],
                self.var["row"] + c: row}
        if self.machine.seek(PLAYER_AT + 3, want, 30 * 60 * 50) is None:
            self.stop()                     # a place the tune never gets to
            return False
        return True

    def stop(self):
        self.machine.call(PLAYER_AT, 0x7f)
        self.playing = False

    def frame(self):
        """(left, right) for the next frame."""
        return self.machine.frame(PLAYER_AT + 3)

    def positions(self):
        """(entry, row) that each voice plays, None for a silent one."""
        out = []
        for v, c in enumerate(CHANNELS[:self.voices]):
            entry = self._entry(self.enc, v, self._byte("order", c), self._byte("repeats", c)) if self.playing else None
            row = self._byte("row", c)
            out.append(None if entry is None or row == 0xff else (entry, row))
        return out

    def effect(self, number):
        self.machine.call(PLAYER_AT + 6, number)

    def note(self, voice, instrument, note):
        """Play a note on a stopped machine, or over a playing voice: note as in a pattern's row."""
        c = CHANNELS[voice]
        if note == c64song.OFF:
            self._poke("gate", c, 0xfe)
            return
        gate = self.enc.tables["ins_gate"][instrument - 1]
        self._poke("instr", c, instrument)
        self._poke("new_note", c, 0x60 + note - 1)
        self._poke("new_fx", c, 0)
        if not gate & 0x40:
            self._poke("gate", c, 0xfe)
            if not gate & 0x80:
                self._poke("out", c + 5, 0x0f)
                self._poke("out", c + 6, 0x00)
        self._poke("counter", c, 2)


def length(song, sids, tune, limit):
    """Frames until every voice has been through its order list, or limit."""
    live = Live()
    live.setup(sids, song.chip)
    live.update(song)
    live.start(tune)
    waiting = {v for v, t in enumerate(song.tunes[tune].voices(sids)) if t.order}
    seen = {v: -1 for v in waiting}
    for f in range(limit):
        live.machine.call(PLAYER_AT + 3)
        for v, p in enumerate(live.positions()):
            if v in waiting:
                if p is not None and p[0] < seen[v] or p is None and seen[v] >= 0:
                    waiting.discard(v)
                elif p is not None:
                    seen[v] = p[0]
        if not waiting:
            return f
    return limit


def worst_frame(song, sids, limit=15000):
    """The most cycles the player takes for a frame, over every tune once through, `limit` frames at most."""
    at, image, _ = assemble(song, sids)
    worst = 0
    for tune in range(len(song.tunes)):
        m = sidemu.Machine()
        m.setup(sids, SID2, song.chip)
        m.load(at, image)
        m.call(at, tune)
        for _ in range(length(song, sids, tune, limit) + 1):
            worst = max(worst, m.call(at + 3))
    return worst


def wav(song, sids, tune=0, seconds=180):
    """A stereo .wav file of the tune, once through, `seconds` at most; the first SID is on the left."""
    import array
    import io
    import wave
    live = Live()
    live.setup(sids, song.chip)
    live.update(song)
    live.start(tune)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((2, 2, sidemu.RATE, 0, "NONE", ""))
        for _ in range(length(song, sids, tune, int(seconds * 50))):
            left, right = live.frame()
            both = array.array("h", bytes(2 * len(left)))
            both[::2] = array.array("h", left)
            both[1::2] = array.array("h", right if sids == 2 else left)
            w.writeframes(both.tobytes())
    return out.getvalue()
