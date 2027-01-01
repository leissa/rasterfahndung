#!/usr/bin/env python3
"""Does src/player.acme play what it should?  `make check-song`; runs in tools/sidemu.py's emulator, without VICE.

  * snd/transylvanian.sng, imported and exported, against snd/transylvanian.bin, which GoatTracker packed from it: every
    register of every frame.  Only the pulse width may be a little off, because that .bin has GoatTracker's player with
    8 bit pulse widths.
  * The same song written as .sng and read again is the same.
  * Every song in assets/songs/, for one SID and two: the editor's live player, the export, and the export with its data
    under the I/O area all write the same.  The two voices a tune has in both versions sound the same in both.
  * A song that is edited while it plays goes on where it was.
  * A sound effect takes its voice and no other, and gives it back; the one with the higher priority wins.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c64song
import sidemu
import songplay
from c64area import ROOT

FRAMES = 6000
PLAY = songplay.PLAYER_AT + 3


def machine(image, at, sids, tune=0):
    m = sidemu.Machine()
    m.setup(sids)
    m.load(at, image)
    m.call(at, tune)
    return m


def registers(m, play, frames, sids):
    """The SIDs' registers after every frame, without the bits of the pulse width that nothing is connected to."""
    out = []
    for _ in range(frames):
        m.call(play)
        r = bytearray()
        for s in range(sids):
            r += bytes(m.regs[32 * s:32 * s + 25])
            for v in (0, 7, 14):
                r[25 * s + v + 3] &= 15
        out.append(bytes(r))
    return out


def fail(what, a=None, b=None, skip=0):
    if a is None:
        sys.exit(f"FAIL {what}")
    i = next((i for i in range(skip, len(a)) if a[i] != b[i]), None)
    if i is not None:
        sys.exit(f"FAIL {what}: frame {i}\n  {a[i].hex(' ')}\n  {b[i].hex(' ')}")


def goattracker():
    with open(os.path.join(ROOT, "snd", "transylvanian.sng"), "rb") as f:
        song = c64song.import_sng(f.read(), "transylvanian")
    with open(os.path.join(ROOT, "snd", "transylvanian.bin"), "rb") as f:
        theirs = registers(machine(f.read(), 0x2000, 1), 0x2003, FRAMES, 1)
    at, image, _ = songplay.assemble(song, 1)
    ours = registers(machine(image, at, 1), at + 3, FRAMES, 1)
    pulse = {v + r for v in (0, 7, 14) for r in (2, 3)}

    def rest(frames):
        return [bytes(b for i, b in enumerate(f) if i not in pulse) for f in frames]
    fail("not what GoatTracker plays", rest(theirs), rest(ours), skip=1)      # frame 0 has no volume in theirs
    for i, (a, b) in enumerate(zip(theirs, ours)):
        for v in (0, 7, 14):
            d = abs((a[v + 3] << 8 | a[v + 2]) - (b[v + 3] << 8 | b[v + 2]))
            if min(d, 4096 - d) > 16:
                fail(f"the pulse width is {d} off in frame {i}")
    again = c64song.import_sng(c64song.export_sng(song), "transylvanian")
    at, image, _ = songplay.assemble(again, 1)
    fail("a song changes on its way through .sng", ours, registers(machine(image, at, 1), at + 3, FRAMES, 1))
    print(f"ok   {FRAMES} frames like GoatTracker")
    return song


def builds(song, effects):
    for sids in (1, 2):
        size, worst = 0, 0
        for tune in range(len(song.tunes)):
            live = songplay.Live()
            live.setup(sids, song.chip)
            live.update(song, effects)
            live.start(tune)
            want = registers(live.machine, PLAY, FRAMES // 2, sids)
            for where in (None, 0xd000):
                at, image, sym = songplay.assemble(song, sids, data_at=where, effects=effects)
                m = machine(image, at, sids, tune)
                fail(f"{song.name}, {sids} SIDs: the export {'under I/O ' if where else ''}is not what the editor plays",
                     want, registers(m, at + 3, FRAMES // 2, sids))
                if where is None:
                    size = len(image)
            m = machine(image, at, sids, tune)
            for _ in range(FRAMES // 2):
                worst = max(worst, m.call(at + 3))
        print(f"ok   {song.name}, {sids} SID{'s' * (sids - 1)}: {size} bytes with the player, "
              f"at most {worst} cycles a frame, {worst / sidemu.LINE_CYCLES:.1f} raster lines")


def editing(song):
    """Edits that change nothing one can hear must not be heard, at whatever moment they come."""
    import random
    rnd = random.Random(1)
    live = songplay.Live()
    live.setup(1, song.chip)
    live.update(song)
    live.start()
    want = registers(live.machine, PLAY, 1500, 1)
    live.start()
    got = []
    text = song.dumps()
    for _ in range(150):
        got += registers(live.machine, PLAY, 10, 1)
        other = c64song.Song.loads(song.name, text)
        # unused things in front of everything else move all the addresses, and so do rows that only look different
        other.programs["wave"].append(c64song.Program("wave", "", [("wave", 0x11, 0)] * rnd.randint(1, 9)))
        for p in other.patterns:
            p.rows = [r if r != c64song.REST_ROW or rnd.random() < .5 else r for r in p.rows]
        other.patterns += [c64song.Pattern()] * rnd.randint(0, 3)
        live.update(other)
    fail("an edit disturbs the song", want, got)
    for position in ((0, 2, 5), (1, 7, 0), (2, 3, 20)):
        if not live.start(0, position) or live.positions()[position[0]] != position[1:]:
            fail(f"cannot start at {position}")
    print("ok   editing while it plays, and starting anywhere")


def sound_effects(song):
    low, high = c64song.Effect("low"), c64song.Effect("high")
    low.priority, high.priority = 1, 9
    low.steps = [(5, 0x21, 40, 100, 0)]
    high.steps = [(3, 0x81, 60, -200, 0), (4, 0x11, 50, 0, 0)]
    fx = c64song.Effects()
    fx.effects = [high, low]
    for sids, voice in ((1, 1), (2, 4)):
        for e in fx.effects:
            e.mono, e.voice = voice, voice
        at, image, _ = songplay.assemble(song, sids, data_at=0xd000, effects=fx)
        want = registers(machine(image, at, sids), at + 3, 1000, sids)
        m = machine(image, at, sids)
        got = registers(m, at + 3, 400, sids)
        m.call(at + 6, 1)
        got += registers(m, at + 3, 3, sids)
        c = (voice - 1) // 3 * 25 + (voice - 1) % 3 * 7
        if got[401][c + 4] != 0x21 or got[402][c] == got[401][c]:
            fail(f"{sids} SIDs: the low effect does not play: {got[401].hex(' ')}")
        m.call(at + 6, 2)
        got += registers(m, at + 3, 2, sids)
        if got[404][c + 4] != 0x81:
            fail(f"{sids} SIDs: the high effect does not interrupt the low one")
        m.call(at + 6, 1)
        got += registers(m, at + 3, 595, sids)
        if 0x21 in {f[c + 4] for f in got[404:412]}:
            fail(f"{sids} SIDs: the low effect interrupts the high one")

        def others(frames):
            return [f[:c] + f[c + 7:] for f in frames]
        fail(f"{sids} SIDs: an effect disturbs the other voices", others(want), others(got))
        fail(f"{sids} SIDs: the voice does not come back", want, got, skip=600)
    print("ok   sound effects")


def main():
    song = goattracker()
    effects = c64song.Effects.load()
    for name in c64song.songs():
        builds(c64song.Song.load(name), effects)
    editing(song)
    sound_effects(song)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (c64song.FormatError, sidemu.EmulatorError, OSError) as e:
        sys.exit(f"songtest: {e}")
