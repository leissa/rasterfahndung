"""What tools/lauschangriff.py has not saved yet, kept in case it does not get to.

There is a file for every song in build/backup/, written a few seconds after a change and removed when the song is saved or its
changes are thrown away.  So one that is there when the editor starts is from an editor that did not end the way it should.
"""
import json
import os
import time

from c64song import ROOT, Effects, FormatError, Song, write_file

DIR = os.path.join(ROOT, "build", "backup")


def _path(name):
    return os.path.join(DIR, name + ".json")


def write(song, effects):
    write_file(_path(song.name), json.dumps({"song": song.dumps(), "effects": effects.dumps()}))


def set_aside(name):
    """One that is still there is from another time, and somebody may want it yet: keep it under another name."""
    if os.path.exists(_path(name)):
        os.replace(_path(name), _path(name + "-older"))


def remove(name):
    try:
        os.remove(_path(name))
    except FileNotFoundError:
        pass


def names():
    """Songs with a backup, the newest first."""
    try:
        found = [f[:-5] for f in os.listdir(DIR) if f.endswith(".json")]
    except FileNotFoundError:
        return []
    return sorted(found, key=lambda n: -os.path.getmtime(_path(n)))


def when(name):
    return time.strftime("%d.%m. %H:%M", time.localtime(os.path.getmtime(_path(name))))


def read(name):
    """(Song, Effects) of a backup, or None if it cannot be read or has nothing that is not saved."""
    try:
        with open(_path(name), encoding="utf-8") as f:
            d = json.load(f)
        song, effects = Song.loads(name, d["song"]), Effects.loads(d["effects"])
        saved = Song.load(name).dumps() if os.path.exists(song.path) else None
        if song.dumps() == saved and effects.dumps() == Effects.load().dumps():
            return None
        return song, effects
    except (OSError, ValueError, KeyError, TypeError, FormatError):
        return None
