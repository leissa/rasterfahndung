"""Sound for tools/lauschangriff.py: a thread that runs the players of tools/songplay.py and feeds the sound card.

One machine plays the song, another the notes that are tried out, so neither disturbs the other.
Everything the window does to them goes through the methods of Audio, which are safe to call while they play.
Without a sound card it still plays, in silence, because the window follows the song either way.
"""
import collections
import threading
import time

import numpy as np
from PySide6.QtCore import QThread
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

import c64song
import sidemu
import songplay
from c64area import FormatError

LATENCY = 4                                 # frames the sound card may have in its buffer
BACKLOG = 12                                # ... and how many states are kept to find the one that is heard


class State:
    """What the window shows of one frame."""
    def __init__(self, playing, positions, levels, cycles):
        self.playing, self.positions, self.levels, self.cycles = playing, positions, levels, cycles


def _jam_song(song):
    """The song with a tune in which nothing happens, for trying out its instruments."""
    s = object.__new__(c64song.Song)
    s.__dict__ = dict(song.__dict__)
    s.patterns = song.patterns + [c64song.Pattern([c64song.REST_ROW] * 128)]
    s.instruments = song.instruments or [c64song.Instrument()]
    tune = c64song.Tune()
    tune.tracks = [c64song.Track([(len(song.patterns), 0)]) for _ in range(c64song.TRACKS)]
    s.tunes = [tune]
    return s


class Audio(QThread):
    CARD = True                             # False: never open the sound card, for the tests

    def __init__(self):
        super().__init__()
        self.lock = threading.RLock()
        self.live, self.jam = songplay.Live(), songplay.Live()
        self.song = self.effects = None
        self.sids = None
        self.width = 0.6                    # how far apart the two SIDs are, 0-1
        self.volume = 0.8
        self.mask = 0x3f
        self.states = collections.deque(maxlen=BACKLOG)
        self.loop = None                    # ((voice, entry), the machine's memory where it starts)
        self.awake = 0                      # frames to go on after the last sound that was asked for
        self.jam_stale = True
        self.jam_awake = 0
        self.previewing = False
        self.holding = False                # a note of the jam machine goes on through edits
        self.running = True
        self.error = None                   # a text, once
        self.silent = False                 # there is no sound card

    # --- called by the window ------------------------------------------------------------------------------

    def set_song(self, song, effects, sids, restart=False):
        """The song as it is now.  Raises FormatError if it cannot be played, and plays on with the old one."""
        with self.lock:
            if restart or sids != self.sids or song.chip != self.live.chip:
                self.previewing = False
                for live, n in ((self.live, sids), (self.jam, 1)):
                    live.setup(n, song.chip)
                self.loop = None
                self.sids = sids
                self.live.update(song, effects)
                self.live.stop()
                self._voices()
            else:
                if self.loop:               # the place to go back to has to know the new song too
                    now, enc = self.live.machine.snapshot(), self.live.enc
                    self.live.machine.load(0, self.loop[1])
                    try:
                        self.live.update(song, effects)
                        snapshot = self.live.machine.snapshot()
                        self.loop = self.loop[0], snapshot
                    finally:
                        self.live.machine.load(0, now)
                        self.live.enc = enc
                self.live.update(song, effects)
            self.song, self.effects = song, effects
            self.jam_stale = True
            if self.holding and self.jam.playing and not self.previewing:
                self.jam.update(_jam_song(song))
                self.jam_stale = False

    def play(self, tune, position=None, loop=False):
        """Play from a position (voice, entry, row), or from the start; loop: only that voice's entry, over and over."""
        with self.lock:
            self.loop = None
            ok = self.live.start(tune, position)
            if ok and loop:
                self.loop = position[:2], self.live.machine.snapshot()
            self.awake = 1
            return ok

    def stop(self):
        with self.lock:
            self.loop = None
            self.live.stop()
            self.awake = 150

    @property
    def playing(self):
        return self.live.playing

    def note(self, voice, instrument, note):
        with self.lock:
            if self.song is None or not 0 < instrument <= len(self.song.instruments):
                return
            if self.previewing:             # its machine has the other song
                self.previewing, self.jam_stale = False, True
                self.jam.setup(1, self.song.chip)
            if self.jam_stale:
                try:
                    self.jam.update(_jam_song(self.song))
                except FormatError:         # the window says so; until it is mended the old sounds have to do
                    if not self.jam.playing or instrument > len(self.jam.enc.tables["ins_gate"]):
                        return
                else:
                    if not self.jam.playing:
                        self.jam.start()
                    self.jam_stale = False
            self.jam.note(voice % 3, instrument, note)
            self.jam_awake = 1000

    def hold(self, on):
        """While on, edits reach the note that is being tried out too, and it does not end by itself."""
        with self.lock:
            self.holding = on

    def preview(self, song, instrument, note, chip):
        """Play a note with an instrument of another song, such as the presets."""
        with self.lock:
            self.jam.setup(1, chip)
            self.jam.update(_jam_song(song))
            self.jam.start()
            self.jam.note(0, instrument, note)
            self.jam_awake, self.previewing = 300, True

    def preview_off(self):
        with self.lock:
            if self.previewing:
                self.jam.note(0, 1, c64song.OFF)

    def effect(self, number):
        with self.lock:
            self.live.effect(number)
            self.awake = max(self.awake, 300)

    def voices(self, mask):
        with self.lock:
            self.mask = mask
            self._voices()

    def _voices(self):
        self.live.machine.voices(self.mask)

    def state(self):
        """The state of the frame that is heard now."""
        with self.lock:
            if not self.states:
                return None
            return self.states[0 if len(self.states) <= LATENCY else -LATENCY - 1]

    def close(self):
        self.running = False
        self.wait(2000)

    # --- the thread ----------------------------------------------------------------------------------------

    def render(self):
        """The next frame, as bytes of 16 bit stereo."""
        with self.lock:
            n = sidemu.RATE // 50
            mix = np.zeros((n, 2), np.float32)
            levels, positions, cycles = bytes(6), [], 0
            if self.sids and (self.live.playing or self.awake > 0):
                left, right = self.live.frame()
                cycles, levels = self.live.machine.cycles, self.live.machine.levels()
                positions = self.live.positions()
                if self.loop:
                    (voice, entry), memory = self.loop
                    if positions[voice] is None or positions[voice][0] != entry:
                        self.live.machine.load(0, memory)
                        positions = self.live.positions()
                a = np.frombuffer(left, np.int16).astype(np.float32)
                mix = np.zeros((len(a), 2), np.float32)
                if self.sids == 2:
                    b = np.frombuffer(right, np.int16).astype(np.float32)
                    far = 1 - self.width
                    mix[:, 0], mix[:, 1] = (a + far * b) * .7, (b + far * a) * .7
                else:
                    mix[:, 0] = mix[:, 1] = a
                self.awake -= not self.live.playing
            if self.jam_awake > 0:
                left, _ = self.jam.frame()
                j = np.frombuffer(left, np.int16).astype(np.float32)
                m = min(len(j), len(mix))
                mix[:m] += j[:m, None]
                self.jam_awake -= not self.holding
            self.states.append(State(self.live.playing, positions, levels, cycles))
            return np.clip(mix * self.volume, -32768, 32767).astype(np.int16).tobytes()

    def run(self):
        fmt = QAudioFormat()
        fmt.setSampleRate(sidemu.RATE)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.Int16)
        device = QMediaDevices.defaultAudioOutput()
        sink = out = None
        if self.CARD and not device.isNull():
            sink = QAudioSink(device, fmt)
            sink.setBufferSize(LATENCY * sidemu.RATE // 50 * 4)
            out = sink.start()
        self.silent = out is None
        pending = b""
        due = time.monotonic()
        while self.running:
            try:
                if out is None:
                    due = max(due + .02, time.monotonic() - .1)
                    self.render()
                    time.sleep(max(0, due - time.monotonic()))
                    continue
                if not pending:
                    pending = self.render()
                written = out.write(pending)
                pending = pending[max(0, written):]
                if pending:
                    time.sleep(.003)
                if sink.state() == QAudio.State.StoppedState:
                    out, self.silent = None, True       # the device went away
            except (sidemu.EmulatorError, c64song.FormatError) as e:
                with self.lock:
                    self.error = str(e)
                    self.live.playing, self.awake, self.jam_awake = False, 0, 0
        if sink is not None:
            sink.stop()
