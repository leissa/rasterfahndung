"""The C64 that tools/c64song.py and tools/lauschangriff.py run src/player.acme on.

tools/sidemu.cpp is a 6510 with reSID's emulation of the SID.  Both are C++, so the first use builds a shared library
in build/sidemu/, which takes a few seconds and needs a C++ compiler ($CXX, or g++).
reSID is not in this repository: like the EAPI it is fetched once, at a pinned revision, and checked.
"""
import ctypes
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build", "sidemu")
SOURCE = os.path.join(ROOT, "tools", "sidemu.cpp")

RESID_REV = "3bf8eff22bc81743d2d5fa089eaf2414bf3ed6e4"
RESID_URL = f"https://codeload.github.com/libsidplayfp/resid/tar.gz/{RESID_REV}"
RESID_FILES = "5ed61a75560b3865687bf2becc06bb6d3ccc295dbc64c81dd7fcf9812cc038ba"                 # sha256 over the names and contents of the files below
RESID_SRC = ("dac.cc envelope.cc extfilt.cc filter8580new.cc pot.cc sid.cc version.cc voice.cc wave.cc").split()
RESID_WAVES = [f"wave{chip}_{w}" for chip in (6581, 8580) for w in ("_ST", "P_T", "PS_", "PST")]
RESID_HEADERS = ("dac.h envelope.h extfilt.h filter8580new.h pot.h resid-config.h sid.h siddefs.h.in spline.h voice.h "
                 "wave.h").split()

FRAME_CYCLES = 312 * 63
LINE_CYCLES = 63
RATE = 48000


class EmulatorError(Exception):
    pass


def _fetch(where):
    """Get reSID's sources into `where`, with the two files its configure script would generate."""
    try:
        with urllib.request.urlopen(RESID_URL, timeout=60) as r:
            archive = r.read()
    except OSError as e:
        raise EmulatorError(f"cannot fetch reSID, the SID emulation, from {RESID_URL}: {e}")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for name in sorted(RESID_SRC + RESID_HEADERS + [w + ".dat" for w in RESID_WAVES]):
            files[name] = tar.extractfile(f"resid-{RESID_REV}/{name}").read()
    digest = hashlib.sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode() + b"\0" + data)
    if digest.hexdigest() != RESID_FILES:
        raise EmulatorError(f"the reSID sources from {RESID_URL} are not the expected ones: {digest.hexdigest()}")

    os.makedirs(where, exist_ok=True)
    for name, data in files.items():
        if name.endswith(".dat"):       # what samp2src.pl does
            name = name[:-4] + ".h"
            data = ("{" + ",".join(str(b << 4) for b in data) + "},\n").encode()
        elif name == "siddefs.h.in":
            name = "siddefs.h"
            text = data.decode().replace("@RESID_INLINE@", "inline")
            data = re.sub(r"@\w+@", "1", text).encode()
        with open(os.path.join(where, name), "wb") as f:
            f.write(data)


def build():
    """The library's path; builds it if it is missing or older than its source."""
    lib = os.path.join(BUILD, "sidemu.so")
    if os.path.exists(lib) and os.path.getmtime(lib) >= max(map(os.path.getmtime, (SOURCE, __file__))):
        return lib
    print("building the SID emulation, once ...", file=sys.stderr, flush=True)
    resid = os.path.join(BUILD, "resid-" + RESID_REV[:10])
    if not os.path.exists(os.path.join(resid, "siddefs.h")):
        _fetch(resid)
    cmd = [os.environ.get("CXX", "g++"), "-O2", "-shared", "-fPIC", "-w", '-DVERSION="1.0"', "-I", resid, SOURCE,
           *(os.path.join(resid, f) for f in RESID_SRC), "-o", lib + ".tmp"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as e:
        raise EmulatorError(f"cannot run the C++ compiler {cmd[0]}: {e}")
    if r.returncode:
        raise EmulatorError(f"building the SID emulation failed:\n{r.stderr[-2000:]}")
    os.replace(lib + ".tmp", lib)
    return lib


_lib = None


def _load():
    global _lib
    if _lib is None:
        _lib = ctypes.CDLL(build())
        P, I = ctypes.c_void_p, ctypes.c_int
        buf = ctypes.POINTER(ctypes.c_short)
        for name, result, *args in (
                ("new", P), ("free", None, P), ("setup", I, P, I, I, I, ctypes.c_double), ("reset_sids", None, P),
                ("voices", None, P, I), ("ram", P, P), ("regs", P, P), ("error", I, P), ("call", I, P, I, I),
                ("seek", I, P, I, ctypes.c_char_p, ctypes.c_char_p, I, I),
                ("frame", I, P, I, buf, buf, I, ctypes.POINTER(I)), ("levels", None, P, ctypes.c_char_p)):
            f = getattr(_lib, "machine_" + name)
            f.restype, f.argtypes = result, args
    return _lib


class Machine:
    """One C64.  ram is its memory as a writable buffer; regs the last value written to each SID register."""
    ROOM = 2 * RATE // 50               # samples a frame may have

    def __init__(self):
        self.lib = _load()
        self.m = self.lib.machine_new()
        self.ram = (ctypes.c_ubyte * 0x10000).from_address(self.lib.machine_ram(self.m))
        self.regs = (ctypes.c_ubyte * 0x40).from_address(self.lib.machine_regs(self.m))
        self.left, self.right = (ctypes.c_short * self.ROOM)(), (ctypes.c_short * self.ROOM)()
        self._cycles = ctypes.c_int()
        self._levels = ctypes.create_string_buffer(6)
        self.cycles = 0                 # what the last call took

    def __del__(self):
        if getattr(self, "m", None):
            self.lib.machine_free(self.m)
            self.m = None

    def setup(self, sids=1, sid2=0xd420, model=6581, rate=RATE):
        if not self.lib.machine_setup(self.m, sids, sid2, model, rate):
            raise EmulatorError(f"reSID cannot do {rate} samples a second")

    def reset_sids(self):
        self.lib.machine_reset_sids(self.m)

    def voices(self, mask):
        self.lib.machine_voices(self.m, mask)

    def load(self, at, data):
        ctypes.memmove(ctypes.addressof(self.ram) + at, bytes(data), len(data))

    def peek(self, at, n):
        return ctypes.string_at(ctypes.addressof(self.ram) + at, n)

    def snapshot(self):
        return self.peek(0, 0x10000)

    def _check(self, result):
        if result < 0:
            e = self.lib.machine_error(self.m)
            raise EmulatorError("the player does not return" if e == -1 else f"the player ran into data at ${e:04x}"
                                if e else "not found")
        return result

    def call(self, pc, a=0):
        self.cycles = self._check(self.lib.machine_call(self.m, pc, a))
        return self.cycles

    def seek(self, pc, want, frames):
        """Call pc until ram holds {address: value}, without sound.  The number of calls, or None."""
        at = b"".join(a.to_bytes(2, "little") for a in want)
        n = self.lib.machine_seek(self.m, pc, at, bytes(want.values()), len(want), frames)
        if n < 0 and self.lib.machine_error(self.m):
            self._check(n)
        return n if n > 0 else None

    def frame(self, pc):
        """Call pc and let the SIDs run for a frame.  (left, right), 16 bit samples; right is the second SID."""
        n = self._check(self.lib.machine_frame(self.m, pc, self.left, self.right, self.ROOM, self._cycles))
        self.cycles = self._cycles.value
        return ctypes.string_at(self.left, 2 * n), ctypes.string_at(self.right, 2 * n)

    def levels(self):
        self.lib.machine_levels(self.m, self._levels)
        return self._levels.raw
