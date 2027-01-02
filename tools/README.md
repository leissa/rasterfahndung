# The tools

Everything in `tools/`: what each tool is for, how to call it, what it reads and writes, and what to watch out for.
For a guided tour of making content, and the editors' keys, see [Making Content](../README.md#making-content).
For why the checks measure what they measure, see _Testing_ in [`CLAUDE.md`](../CLAUDE.md).

- [Overview](#overview)
- [Setup](#setup)
- [Common tasks](#common-tasks)
- [Editors](#editors): [`tatort.py`](#tatortpy), [`phantombild.py`](#phantombildpy), [`lauschangriff.py`](#lauschangriffpy)
- [Sources and exports](#sources-and-exports): [`c64area.py`](#c64areapy), [`c64actor.py`](#c64actorpy),
  [`c64sprite.py`](#c64spritepy), [`c64song.py`](#c64songpy)
- [Making tiles](#making-tiles): [`mktiles.py`](#mktilespy), [`gentile.py`](#gentilepy),
  [`sheet2tiles.py`](#sheet2tilespy), [`img2area.py`](#img2areapy)
- [Checking the art and the camera](#checking-the-art-and-the-camera): [`ringcheck.py`](#ringcheckpy),
  [`ringphase.py`](#ringphasepy), [`camcheck.py`](#camcheckpy)
- [Building the cartridge](#building-the-cartridge): [`mkcart.py`](#mkcartpy)
- [Tests](#tests): [`regress.sh`](#regresssh), [`budget.sh`](#budgetsh), [`difftest.sh`](#difftestsh),
  [`cartboot.py`](#cartbootpy), [`songtest.py`](#songtestpy), [`editortest.py`](#editortestpy),
  [`vsptest.py`](#vsptestpy), [`ci-deps.sh`](#ci-depssh)
- [Modules](#modules): `c64gfx`, `editorkit`, `sidemu`, `songplay`, `songaudio`, `songbackup`, `songscore`, `songsheet`
- [File formats](#file-formats)
- [Environment variables](#environment-variables)

## Overview

| tool                             | kind    | purpose                                                         | run by                |
| -------------------------------- | ------- | --------------------------------------------------------------- | --------------------- |
| [`tatort.py`](#tatortpy)         | editor  | tilesets, areas, and the actors in them                         | you                   |
| [`phantombild.py`](#phantombildpy) | editor | sprites                                                        | you                   |
| [`lauschangriff.py`](#lauschangriffpy) | editor | music and sound effects                                    | you                   |
| [`c64area.py`](#c64areapy)       | command | tilesets and areas: import, export, smooth, check               | `make check-assets`   |
| [`c64actor.py`](#c64actorpy)     | command | actor types: export, check                                      | `make check-assets`   |
| [`c64sprite.py`](#c64spritepy)   | command | sprite sets: import, export, check                              | `make check-assets`   |
| [`c64song.py`](#c64songpy)       | command | songs and sound effects: import, export, convert, check         | `make check-assets`   |
| [`mktiles.py`](#mktilespy)       | command | compiles a `.tiles` text source                                 | you                   |
| [`gentile.py`](#gentilepy)       | command | draws tiles with a local image model                            | you                   |
| [`sheet2tiles.py`](#sheet2tilespy) | command | cuts a tile sheet into a `.tiles` source                      | you                   |
| [`img2area.py`](#img2areapy)     | command | turns one picture into an area                                  | you                   |
| [`ringcheck.py`](#ringcheckpy)   | command | which cells of the exported area blink, and which tiles do it   | you                   |
| [`ringphase.py`](#ringphasepy)   | command | ranks the values of `RING_PHASE`                                | you                   |
| [`camcheck.py`](#camcheckpy)     | command | measures whether the camera stops exactly at the area's edges   | you                   |
| [`mkcart.py`](#mkcartpy)         | command | packs the EasyFlash cartridge                                   | `make`, `make dev`    |
| [`regress.sh`](#regresssh)       | test    | a scripted run: raster overruns, and rendering against a reference | `make regress`     |
| [`budget.sh`](#budgetsh)         | test    | the raster line the worst frame ends on                         | `make budget`         |
| [`difftest.sh`](#difftestsh)     | test    | rendering after long runs, against another revision             | `make difftest`       |
| [`cartboot.py`](#cartbootpy)     | test    | the cartridge boots                                             | `make cartboot`       |
| [`songtest.py`](#songtestpy)     | test    | the player plays what it should                                 | `make check-song`     |
| [`editortest.py`](#editortestpy) | test    | Lauschangriff works                                             | `make check-editor`   |
| [`vsptest.py`](#vsptestpy)       | test    | the test program for the VSP bug finds it                       | `make check-vsptest`  |
| [`ci-deps.sh`](#ci-depssh)       | setup   | builds ACME and a headless VICE for CI                          | CI                    |
| `c64gfx.py`, `editorkit.py`, `sidemu.py`, `sidemu.cpp`, `song*.py` | module | see [Modules](#modules)     | the tools above       |

## Setup

| to run                                                          | you need                                                         |
| --------------------------------------------------------------- | ---------------------------------------------------------------- |
| `mkcart.py`, and so the build                                   | Python 3 only                                                    |
| everything else in Python                                       | numpy and Pillow                                                 |
| the three editors, and all of `editortest.py`                   | PySide6 as well                                                  |
| `lauschangriff.py`, `songtest.py`, `editortest.py`, `c64song.py wav` | a C++ compiler, `acme`, and the network the first time      |
| `c64song.py sid`                                                | `acme`                                                           |
| `regress.sh`, `budget.sh`, `difftest.sh`                        | `acme` and VICE's `x64sc`                                        |
| `cartboot.py` / `vsptest.py`                                    | VICE's `x64` / `x64sc`                                           |
| `gentile.py`, unless it only converts                           | `sd-cli` and three model files, see [there](#gentilepy)          |

The network is for reSID, the SID emulation, which is fetched once at a pinned revision, checked against a hash and built in
`build/sidemu/`.

**Run everything from the top of the repository.**
Some tools find the tree by themselves, but the shell scripts, and the `data` defaults of `mktiles.py`, `img2area.py`, `ringcheck.py` and
`ringphase.py`, go by the current directory.

`mkcart.py`, `mktiles.py` and `ringcheck.py` are not marked executable: call them with `python3` in front.
The modules are not meant to be run at all.

## Common tasks

```bash
# put an area, a sprite set or a song into the game
tools/c64area.py export woods
tools/c64sprite.py export hero
tools/c64song.py export transylvanian --use

# have the actor types or the sound effects follow an edit of their text files
tools/c64actor.py export
tools/c64song.py export-effects

# is everything valid, and every export up to date?
make check-assets

# a new tileset from a .tiles source, which Tatort then edits
tools/c64area.py import-tiles assets/tiles/village.tiles --name village

# the same from a recipe, drawn by an image model
tools/gentile.py --recipe assets/tiles/village.recipe
tools/c64area.py import-tiles assets/tiles/village.tiles --name village

# has a change to the engine changed the picture?
make regress && cp -r build/regress regress-before      # before it
make regress REGRESS_REF=regress-before                 # after it
```

The sources in `assets/` and the exports in `data/`, `snd/` and `spr/` are both checked in.
Edit the sources only: the next export overwrites the other side, and `make check-assets` fails while the two differ.

| source                                          | exported by              | to                                                                                   |
| ----------------------------------------------- | ------------------------ | ------------------------------------------------------------------------------------ |
| `assets/areas/<name>.area`, `.map`, and its `.tileset` | `c64area.py export` | `data/`: `map.bin`, `colors.bin`, `screen.bin`, `pixels.bin`, `ground.bin`, `area.acme`, `placed.acme` |
| `assets/actors.types`                           | `c64actor.py export`     | `data/types.acme`                                                                    |
| `assets/sprites/<name>.sprites`                 | `c64sprite.py export`    | `spr/<name>.raw`, `spr/<name>.acme`                                                  |
| `assets/songs/<name>.song`                      | `c64song.py export`      | `snd/<name>.acme`, and with `--use` `snd/music.acme`                                 |
| `assets/sounds.effects`                         | `c64song.py export-effects` | `snd/effects.acme`                                                                |

## Editors

What all three have in common:

- `Ctrl+S` saves, `Ctrl+E` exports, and undo and redo work on everything.
  A star in the title means something is not saved, and closing the window asks about it.
- Names of new things are letters, digits, `-` and `_`.
- `QT_QPA_PLATFORM=offscreen` runs them without a display, for scripts and tests.

In Tatort and Phantombild, `Ctrl+S` saves every document, not only the one on show.
`Ctrl+E` exports the one on show as it is in the editor, and does not save it.
A new or imported tileset, area or sprite set is written to `assets/` right away.

### `tatort.py`

```
tools/tatort.py
```

The tileset and area editor, "crime scene".
Keys and mouse are in [the main README](../README.md#tatort-tilesets-areas-and-actors); this is the rest.

**It refuses** what the hardware cannot show.
A char cell has the tileset's `%00` and three colors of its own, so a stroke, fill or paste that needs a fourth is refused.
Changing the background is refused for the same reason if any cell would then have four.

**It shows, but allows**, tiles on the [sprite-pointer cells](#ringcheckpy): these have a faint outline, magenta where the tile will blink.

- Moving tiles on the sheet renumbers every area that uses the tileset, in one undo step.
- Tiles can be copied from one tileset to another: pick another area in between.
  The colors are kept, so it can fail if the backgrounds differ.
- _Tileset > New_ and _Import .tiles source_ also create an area of the same name to edit the tileset in, unless there is one.
- Export writes `data/types.acme` too, with the actor types **as they were when Tatort started**.
  After editing `assets/actors.types`, restart it, or the export puts the old types back.
- Export refuses an area with an actor whose type does not exist.

### `phantombild.py`

```
tools/phantombild.py
```

The sprite editor, "police composite sketch".
Keys and mouse are in [the main README](../README.md#phantombild-sprites).

- `Ctrl`+arrows shift the selected sprites, which the tables there leave out.
  What leaves on one side comes back on the other; sideways it goes by 2 pixels, so that both halves can follow.
- Every transformation treats each selected sprite on its own.
- A quarter turn cuts off what lies outside the middle 21 columns.
  Any other angle costs detail each time, so turn the original once instead of the result again.
- `%01` and `%11` belong to the whole set, and in the game to all sprites on the screen.
  `%10` and the overlay's color are the sprite's own.
- Moving sprites on the sheet renumbers the animations.
  A named sprite keeps its name in the engine's source; one without a name is known by its slot and gets a new one.
- _Set > Import_ reads SpritePad 1.x `.spd` files and raw frames, see [`c64sprite.py`](#c64spritepy).
- The engine loads the set `hero`.
  For another one, change the `!bin` and the `!source` in `src/engine.acme`.

### `lauschangriff.py`

```
tools/lauschangriff.py [song]
```

The music and sound effect editor, a tracker.
`song` is a name out of `assets/songs/`; one that is not there starts a new song, and without one the first in the alphabet opens.
This is how to work with it; [the main README](../README.md#lauschangriff-music-and-sound-effects) has all keys in one table.

- [How a song is put together](#how-a-song-is-put-together)
- [Reading the rows](#reading-the-rows)
- [Reading the arrangement](#reading-the-arrangement)
- [A first tune](#a-first-tune)
- [Writing notes and effects](#writing-notes-and-effects)
- [Instruments](#instruments)
- [Arpeggios](#arpeggios)
- [Scale, Lock and Chords](#scale-lock-and-chords)
- [Score and Tab](#score-and-tab)
- [One SID or two](#one-sid-or-two)
- [Sound effects for the game](#sound-effects-for-the-game)
- [Saving and exporting](#saving-and-exporting)
- [If something is not as expected](#if-something-is-not-as-expected)

#### How a song is put together

- A **pattern** is a numbered list of rows for a single voice, mostly 32 or 64 of them.
- A **track** is what one voice plays: a list of patterns, one after the other.
  The same pattern can be in it several times, in other tracks too, and transposed.
- A **tune** is three tracks for one SID or six for two, all starting together.
  A song can have several tunes that share patterns and instruments.
- An **instrument** is the sound of a note.
  Its waveforms and pitches, its pulse width and its filter are **programs**, short lists of steps that several instruments can share.

So the arrangement at the top has the tracks' lists, the rows below show what is in those patterns, and the panel at the right has the instruments.
**Editing a pattern changes it everywhere it is played.**
The status bar says "played in 3 places" when that matters; `Ctrl+U` in the arrangement makes a copy for this place first.

Time is counted in frames, 50 a second.
The tempo is _frames a row_, so a smaller number is faster: with tempo 6 and 4 rows a beat it is 3000 / (6 · 4) = 125 beats a minute.

#### Reading the rows

```
         1                       2
   0  │ 00 A-4 01 tempo 7     │ 01 off ··  fprog 4
   1  │ +5 ··· ·· ·           │    E-4 01  ·
   2  │    C-5 01 ·           │    ··· ··  ·
```

From left to right:

| what you see                | what it is                                                                                              |
| --------------------------- | ------------------------------------------------------------------------------------------------------- |
| `0` `1` `2`, far left       | the row within the cursor's pattern, so it starts over with each pattern                                |
| `1`, `2` in the heading     | the track, and a bar for how loud it is; click to mute, `Shift`+click for solo                          |
| colored stripe, `00`        | the pattern's color and its number, in its first row                                                    |
| `+5` in the row below       | the pattern is transposed here: it sounds 5 semitones higher than the notes say                         |
| `A-4`                       | the note, A in octave 4; `C#4` is a C sharp                                                             |
| `off`, `on`                 | the note is let go and fades with its release; or it is held again                                      |
| `···`                       | nothing new: what sounds goes on                                                                        |
| `01`                        | the instrument, its number in the list at the right; the note has the same color as it has there         |
| `tempo 7`                   | an effect, see [`.song`](#song) for all of them                                                         |

All numbers are decimal.

- A slightly lighter row is a beat and a lighter one still is four beats, by _Beat_ in the toolbar.
  That is for the eye, it does not change the music.
- The frame is the cursor: red if keys write, blue if they only play (`Esc`, or _Edit_), and thin if the keyboard is somewhere else.
- The green row in each track is what is playing.
- A note or an instrument's number underlined in orange is outside the [scale](#scale-lock-and-chords).
  An orange line across all tracks is where another scale starts.

The status bar has the cursor's pattern and its name, the row, the whole effect if it was too long for its column, and how often the pattern is played.
At its right are the song's size for one SID and for two, and a ⚠ if the Song tab has warnings.

#### Reading the arrangement

Each lane is a track and each block a pattern, as long as it has rows.

| what you see             | what it is                                                                         |
| ------------------------ | ---------------------------------------------------------------------------------- |
| `0` `64` `128`, above    | rows of the tune, not of a pattern                                                 |
| `07+5 chorus`            | pattern 7, 5 semitones up, called "chorus"                                         |
| white frame              | the selected blocks; `Shift`+click or `Shift`+arrows for several                   |
| orange corner            | where the track goes on after its end                                              |
| ↺ or ■, behind the end   | it repeats from there, or it stops                                                 |
| thin lines               | the cursor, and in each lane where it is playing                                   |
| name on orange, above    | the scale from here on                                                             |

**Every track repeats on its own.**
If one is shorter than the others it starts over earlier, and they drift apart.
Give all of them the same number of rows and a corner at the same place.

Most is in the right click's menu.
What you insert or remove there is in this one track, and moves only its later patterns.
For a part of the whole tune use _In all tracks at once_: it inserts, repeats or removes the rows of the selected blocks everywhere, and splits
patterns where it has to.

`Ctrl`+wheel zooms, the wheel scrolls.

#### A first tune

1. Start with a new name, `tools/lauschangriff.py mytune`.
   There are six tracks with an empty pattern of 32 rows each, and an instrument, `lead`.
   For one SID, set _Written for_ in the Song tab.
2. Take sounds from _Presets ..._ in the Instruments tab: click to listen, double click to add.
   For a start, a bass, a lead, a kick and a snare.
3. Choose the bass in the list, **then click into the note column of track 1**, and type: `Z` is a C, `X` a D, `S` the C sharp between them.
   Each note goes into the row with the cursor, which then moves down by _Step_ rows.
   Set _Step_ to 2 or 4 for a steady rhythm.
4. Press `F7`, which plays the pattern over and over, while you go on writing.
   You hear a change at once.
   Switch _Follow_ off for that, or the cursor runs along with the music.
5. Do the same in track 2 with another instrument, `F3` and `F4` switch.
   Drums sound the same on every note.
6. In the arrangement, `Ins` adds an empty pattern behind the selected one and `Ctrl+D` repeats it.
   Repeat the bass, and write something new above it.
7. The tempo is in the Song tab.
   `Ctrl+S` saves.

To play in live instead of step by step: leave _Edit_ and _Follow_ on, start with `F5`, and play.
Notes go into the row that is playing, in the cursor's track.

#### Writing notes and effects

A row has three columns, and what a key does depends on the one the cursor is in.

- **Note**: there are three ways to type one, and the box _Piano_ in the toolbar or `F9` changes between them.
  - _Piano_: two rows of piano keys, `Z` to `M` and an octave higher `Q` to `U` and on, with the black keys above them.
    _Octave_ is that of the lower one.
    They go by the keys' position, so on a German keyboard the lowest is `Y`.
    `A` writes `off` and `F` writes `on`.
  - _Names_: `A` writes an A, `Shift+A` an A sharp, `Alt+A` an A flat, all in the octave of the toolbar; `H` is a `B`.
    They go by what is printed on the keys.
    `0` to `6` choose the octave for the notes that follow (in the tablature they stay frets), `O` writes `off` and `N` writes `on`.
    With _Lock_ on, a letter has the sharp or flat of the scale: `F` is an F sharp in D major.
  - _Intervals_: a digit is an interval up from the note before it in the track, so after an A a `5` writes the E above.
    The row of letters under the digits goes down: `T`, the fifth one, writes the D below. `1` and `Q` repeat the note, `8` is an octave, `0` a tenth.
    They go by the keys' position, and are major or perfect.
    `Shift` makes the note a semitone higher and `Alt` lower: `Alt+3` is a minor third up, and a minor third down is `Shift+E`.
    Where there is no note yet they count from the C of the toolbar's octave.
    `A` writes `off` and `F` writes `on`.
    With _Lock_ on they count the steps of the scale, and begin at its root: `3` after an A in A minor is a C.
    In this mode digits are intervals in the tablature too, not frets.

  While `Alt` makes flats, it does not open menus or mute tracks from the note column.

  Either way the two keys right of `P` are an octave down and up, `[` and `]` or `Ü` and `+` on a German keyboard.
  So are `F1` and `F2`, and `-` and `+` of the number pad.
- **Instrument**: type its number, which also selects it.
  `Ctrl+I` gives the current instrument to all selected notes.
- **Effect**: type its first letter and choose from the list, `Tab` completes the word, `Enter` writes it, `Esc` gives up.
  `Enter` on an effect edits it.

`Ctrl+Up` and `Ctrl+Down` change what is under the cursor, a note, an instrument's number or an effect's.
With a selection they always move the notes.

How long an effect lasts:

| effect                                                                    | lasts                                                                       |
| ------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `up`, `down`, `glide`, `vib`                                              | **this row only**; write it into each row in which it is to go on           |
| `tie`                                                                     | happens once                                                                |
| `ad`, `sr`, `wprog`                                                       | until the voice's next note, which brings what its instrument has           |
| `wave`                                                                    | the same, or until the wave program's next step with a waveform             |
| `pprog`, `fprog`                                                          | until a note whose instrument has a pulse or filter program of its own      |
| `route`, `cutoff`, `vol`, `tempo`, `swing`, `mytempo`                     | until something else changes it                                             |

A glide from C to E is a C, and some rows later an E with `glide 64`, and `glide 64` again in the empty rows after it until it has arrived.

#### Instruments

The list chooses the instrument that keys play, and the panel below changes it, for all its notes.
A double click plays it.

| field             | what it does                                                                                                     |
| ----------------- | ---------------------------------------------------------------------------------------------------------------- |
| Attack to Release | the volume: how fast it comes, falls to the sustain level, and fades once the note is let go                      |
| New note          | `hard` silences the old note before the new one, so that every note starts the same way; `legato` runs into it   |
| Let go            | how many frames before the next note this one is released; has to be less than the tempo                          |
| First frame       | the waveform before the wave program starts; `gate+test` is good for nearly everything                           |
| Vibrato           | `3:64` is 3 frames each way, 64 each frame; `3:st/16` is as strong on all notes; and the frames before it starts |
| Wave and pitch    | the waveforms, and what is added to the note's pitch                                                             |
| Pulse width       | for the waveform `pulse`, which needs one: without, it has whatever width the voice had before                   |
| Filter            | each SID has only one, so one instrument at a time should have a filter program                                  |

A **program** is text, a step a line; a right click offers all steps.
The player does a step each frame, unless the step says how many it takes, and stops at the end.
If there is a line `loop:`, it goes back there instead.
In the wave program of a snare:

```
noise+gate A-6        a frame of noise, always at A-6 whatever note is played
pulse+gate +0         then pulse, at the note's own pitch
noise +0              then noise, without gate: the note is let go
```

A line that makes no sense is underlined and the last good version goes on playing.

**"also: Flute, Lead 2"** in orange means that they use the same program, and change with it.
_Own copy_ gives this instrument one for itself.
_Copy_ below the list does not do that: the new instrument shares its programs.

#### Arpeggios

A SID voice plays one note at a time.
An arpeggio runs through the notes of a chord so fast that it sounds like one, and it belongs to the _instrument_, not to the pattern: you write
one note, its lowest as a rule, and the instrument adds the others.

**To make one:**

1. Choose the instrument, and if _Wave and pitch_ says "also: ...", press _Own copy_ first.
2. Press _Arpeggio ..._ there.
   If its wave program is something else so far, the window offers only _Make it an arpeggio_; that keeps its waveform and its
   beginning, such as a click of noise, and replaces the rest.
3. Press _Listen_, which holds a note and lets you hear every change.
4. Press a chord, _Major_ for example, or draw one.
5. Close the window, click into the rows, and write a note with the instrument.
   A `C-4` now is a C major chord, and a `D-4` D major.

**The grid** has a column for each step, in the order they are played, and a row for each semitone.
The numbers at the left are semitones above the note you write: `+0` is that note, `+12` an octave higher.
A major chord is three columns at `+0`, `+4` and `+7`.
Drag to draw; a right click removes a column; the arrow keys move a step once you have clicked into the grid.

| control                        | what it does                                                                                          |
| ------------------------------ | ----------------------------------------------------------------------------------------------------- |
| Steps                          | how many columns; new ones repeat the last pitch                                                      |
| Frames each                    | how long each step lasts: 1 is the typical shimmering chord, 2 or 3 a rougher one, from about 4 on you hear single notes |
| Repeat                         | off: it runs through once and stays on the last pitch                                                 |
| Major ... Octave               | replaces the steps by that chord                                                                      |
| Backwards                      | the same steps from the end                                                                           |
| Up and down                    | adds the way back: `0 4 7` becomes `0 4 7 4`                                                          |
| + Octave                       | adds the same steps an octave higher: `0 4 7` becomes `0 4 7 12 16 19`                                |
| Double                         | every step twice                                                                                      |
| Bloop                          | not a chord but a quick run upwards, for drops and blips; wants a short decay and a sustain of 0       |
| Keep a copy for patterns       | see below                                                                                             |

There is no OK: every change is in the song at once, and `Ctrl+Z` in the main window takes it back.
The window shows the same thing as the text under _Wave and pitch_, where _Major_ is

```
pulse+gate +0
loop:
= +4
= +7
= +0
```

The `+0` is at the end because the first one comes with the waveform, and the loop starts behind it.
With 3 _Frames each_ the steps in the loop are `wait 2 +4` and so on.

**Slides and vibrato** do not go with an arpeggio: each of its steps sets the pitch anew, so at 1 _Frames each_ nothing is left of them.

**Different chords in one track.**
An instrument has one chord, so for C major and then A minor there are three ways:

- **Two instruments**, one major and one minor.
  The simplest, and you see in the rows which is which.
  _Copy_ the first, _Own copy_ of its wave program, and then _Minor_ in the arpeggio window.
- **_Chords_ in the toolbar**, which makes those instruments for you; see [below](#scale-lock-and-chords).
- **The effect `wprog`**, with one instrument.
  Set the chord, press _Keep a copy for patterns_, and the window says for example "wprog 3 in a pattern plays it".
  That adds a program and leaves the instrument as it is.
  Write `wprog 3` next to a note to play that note with the other chord, or into an empty row to change the chord while the note goes on.
  It is for one note: the next has its instrument's chord again.

**A strumming guitar** is an arpeggio with a stroke in front of it: over each string once, low to high, and then the chord repeats
as what rings on.
The window has a grid for each, the strings at the left.

1. Add _Guitars: Strum major_ from the presets, or switch on _Strum first_ for an instrument of your own.
   It wants a quick attack, a long decay and little sustain, like the preset's `0:10` and `3:9`.
2. Press one of the guitar chords, _E_ to _G7_.
   They are shapes: the note you write is the lowest string, so with the shape of _E_ an `E-2` is E major and a `G-2` is G major.
   All shapes of a kind are the same chord in another voicing, and one is enough for a song.
3. Press _Upstroke for patterns_.
   The window says for example "wprog 3 next to a note strums it upwards".
4. Write the rhythm, here down, down-up, up-down-up in eighths, with tempo 12 and a row for each:

   ```
   G-2 02
   ··· ··
   G-2 02
   G-2 02 wprog 3
   ··· ··
   G-2 02 wprog 3
   G-2 02
   G-2 02 wprog 3
   ```

5. Copy that for the other chords and change the notes: `D-3`, `E-2`, `C-3`.
   With the scale set to G major, select it all and press `Ctrl+Shift+H`: E becomes E minor, its upstrokes too.

| control               | what it does                                                                                                   |
| --------------------- | -------------------------------------------------------------------------------------------------------------- |
| Strum first           | off: only the chord that repeats                                                                               |
| Strings               | how many; fewer are a tighter stroke                                                                           |
| Frames each           | until the next string: 1 is a quick stroke, 3 a slow one to end a song with                                    |
| Pick                  | the frame before the first string: a click of noise, a scratch of sawtooth or nothing                          |
| Turn                  | the strings from the other side                                                                                |
| E ... G7              | the strings of that chord in the first frets, and what rings; speed, direction and pick stay                   |
| Upstroke for patterns | adds a program that goes over the four highest strings downwards, without the pick; make it anew after changing the chord |

All wave programs of a song share 255 rows, and both strokes of a chord take about 21.
Only the kinds count, since G, C and D major are the same program: major, minor and 7 are about 65 rows.

#### Scale, Lock and Chords

These are aids for writing, the game knows nothing of them.
Choosing a scale changes no note; it only underlines what is outside.

- **The two boxes**: root and scale, for the selected rows or else for the section the cursor is in.
  They show the scale at the cursor, so they change as it moves.
- **⋯**: start a new section at the cursor, join it with the one before, or jump to one.
- **Lock**: the white keys are the steps of the scale, with the root on `Z` and `Q`, so that you cannot hit a wrong note.
  The black ones are a semitone above the key to their left.
  `Ctrl+Up` and `Ctrl+Down` move by steps of the scale.
- **Chords**: changes only what instruments with an arpeggio do.
  Their chord is fitted to the scale on each note you write, and so is that of a `wprog` next to it.

An example for _Chords_: the scale is C major, and instrument 2, `strum`, has a major arpeggio.
Play C and `C-3 02` is written.
Play D, and it is `D-3 03`: the editor has made an instrument 3, `strum m`, with a minor arpeggio, because D minor is the chord in that scale.
The next D uses it again.
Keep instrument 2 selected, and the right one is found each time.

If only the number of the instrument is underlined, the note is in the scale but its chord is not.

For notes that are there already, select them, and then:

| menu Edit                                            | changes                                                                       |
| ---------------------------------------------------- | ----------------------------------------------------------------------------- |
| _Fit to the scale_, `Ctrl+Shift+F`                   | notes that are outside, to the nearest inside                                 |
| _Fit the chords to the scale_, `Ctrl+Shift+H`        | instruments whose chords are outside, as _Chords_ does                        |
| _Move the notes to another scale ..._                | all notes, to the same step of another scale or key, and the scale itself     |

#### Score and Tab

`Ctrl+2` and `Ctrl+3` show the same rows as sheet music and as tablature, with the same cursor, and you can write in them.
Left and right go by rows here.
The boxes above the tablature are for the cursor's track and are saved with it.

- **Beat** in the toolbar decides what the score looks like: as many rows as it says are a quarter note.
  If all notes look twice too long or too short, change that.
- **Tuning**: "guess" goes by how low the track is; "easiest for the notes" tries them all.
- **Play**: "freely" has the hand move as little as it can; the two others keep it in the positions of the scale, of which the third box
  chooses one.
- **Neck**: large dots are the position, small ones the rest of the scale, squares the root, green what sounds.
  Click to write a note at the cursor.
- Which string you chose for a note is not saved.
  Everything else there follows from the notes.

#### One SID or two

The song is written for one or two, in the Song tab.
A song for two has six tracks _and_ a version with three voices, for a C64 with one SID, and _Version_ in the toolbar says which you see and hear.
In the version for one SID, the three voices play tracks 1 to 3, unless you right click a lane and choose another track for it, or an order list of its own.

Both play the same patterns, so an edit in one is in the other.
A `tempo` in a track that the small version leaves out is lost there; the Song tab warns about it.

_Stereo_ is only for your ears: how far apart the two SIDs are.

#### Sound effects for the game

They are in their own tab and belong to the game, not to the song.
Each takes one voice from the music while it plays, so choose one that is missed the least.
If two want the same voice, the higher priority wins.

A step is `3 noise+gate C-6 +1400`: for 3 frames, noise at C-6, rising by 1400 each frame.
A fifth value is the pulse width.
_In the source_ is the name for the engine: `+play_sfx SFX_SWORD`.
Start the song and press _▶ Play_ to hear it over the music.

#### Saving and exporting

- `Ctrl+S` saves the song and the sound effects in `assets/`.
  The game does not change by that.
- `Ctrl+E` writes them for the game, and can build and run it.
  The boxes: save as well, have the game play this song and which of its tunes, and what to do afterwards.
- It shows the size, and the player's worst frame in raster lines, for one SID and for two.
  About 50 lines is where the scrolling's worst frames reach their limit; `make budget`, or `make budget SIDS=2`, measures it.
- _Save as GoatTracker song_ writes two files when the version for two SIDs is shown, the other one called `-sid2`.
- _Import ..._ in the instruments reads GoatTracker's `.ins`, and takes single instruments out of a `.sng` or `.song`.
- What is not saved is written to `build/backup/<song>.json` every 10 seconds, and removed when you save or discard it.
  If one is left at the next start, the editor offers to restore it.

#### If something is not as expected

| what happens                                           | why                                                                                                |
| ------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| keys do not play or write notes                        | the keyboard is in another part of the window: click into the note column                          |
| notes sound but are not written                        | _Edit_ is off, the cursor is blue: `Esc`                                                           |
| the cursor runs away while you write                   | _Follow_ is on                                                                                     |
| a change is heard elsewhere too                        | the pattern is played in several places, `Ctrl+U`; or the program is shared, _Own copy_             |
| a pattern sounds higher or lower than written          | it is transposed there, see the number under the pattern's                                         |
| an instrument with `pulse` is silent or differs each time | it has no pulse program                                                                         |
| a slide or glide stops after a row                     | it has to be in each row                                                                           |
| tracks drift apart                                     | they have different lengths, or one has `mytempo`                                                  |
| a chord is wrong on some notes                         | the arpeggio is always the same chord: see _Chords_                                                |
| a change to `src/player.acme` is not heard             | restart the editor, it assembles the player when it starts                                         |
| no sound at all                                        | without a sound card it plays in silence; the window follows the song all the same                 |

## Sources and exports

These four are the models behind the editors: they load, check and save the sources and write the exports, without a window.
An error is a line on stderr and exit status 1.
They find the repository by themselves, so the current directory does not matter.

### `c64area.py`

```
tools/c64area.py export AREA [-o DIR]
tools/c64area.py check
tools/c64area.py import-tiles SOURCE --name NAME
tools/c64area.py import-bins DIRECTORY --name NAME [--bg COLOR]
tools/c64area.py import-map MAP --name NAME --tileset TILESET
tools/c64area.py smooth TILESET [TILE ...] [--skip A,B] [-n]
```

| command        | what it does                                                                                                     |
| -------------- | ---------------------------------------------------------------------------------------------------------------- |
| `export`       | Writes the area, its tileset and its actors to `data/`, or to `DIR`.  The engine has one area: the last exported.  |
| `check`        | Loads every tileset and area, and lists the cells of each area that [blink](#ringcheckpy).  Blinking is not an error.  |
| `import-tiles` | Compiles a [`.tiles`](#mktilespy) source into `assets/tilesets/NAME.tileset`, keeping slots and block names.       |
| `import-bins`  | Makes a tileset out of `colors.bin`, `screen.bin`, `pixels.bin` and, if it is there, `ground.bin`.                |
| `import-map`   | Makes an area out of a `map.bin` of 1024 bytes.                                                                    |
| `smooth`       | Anti-aliases a tileset in place wherever a char cell has a color to spare.                                         |

- **The imports overwrite** a tileset or area of the same name without asking, edits made in Tatort included.
  `import-map` also leaves the area without actors.
- `import-bins` takes `%00` from `--bg`, a name such as `GREEN`; otherwise from the build's `data/area.acme`, **not** from an
  `area.acme` in `DIRECTORY`.
- `smooth` takes tiles by name.
  A block's name means all of its tiles, `--skip` leaves some out, and `-n` only says what would change.
  It looks at each tile alone, so steps right at a tile's edge stay.
  Running it twice finds a few pixels more the second time.
  A source with `smooth` in it does not need this.
- `check` does not compare `data/` with the sources; `make check-assets` exports `AREA`, by default `woods`, and does that.

### `c64actor.py`

```
tools/c64actor.py export [-o DIR]
tools/c64actor.py check
```

`export` writes `assets/actors.types` to `data/types.acme`.
`check` validates the types, makes sure that every area's actors have a type that exists, and that `data/types.acme` is up to date.

The columns are described under [Actor types](../README.md#actor-types).
A type's `routine` has to be a label `act_<routine>` in `src/actors.acme`, and its sprite has to be in a set in `assets/sprites/`, or
`test.<n>`, which needs both colors given.

### `c64sprite.py`

```
tools/c64sprite.py export SET [-o DIR]
tools/c64sprite.py check
tools/c64sprite.py import SOURCE --name NAME
```

`export` writes `spr/SET.raw` and `spr/SET.acme`.
`check` loads every set and compares it with its files in `spr/`.

`import` reads bare frames of 64 bytes, in turn a multicolor one and its overlay, or a SpritePad 1.x `.spd`, which is the same behind three
bytes of colors.
For SpritePad 2 and later, export raw frames there and import those.
It overwrites a set of the same name.

The `.acme` has the colors and frame numbers as constants.
In the set `hero`, a sprite called `walk` gives:

```
SPRITE_MULTICOLOR_01, SPRITE_MULTICOLOR_11     %01 and %11, for all sprites on the screen
HERO_WALK_FRAME                                for ACTOR_FRAME
HERO_WALK_COLOR_A                              %10, for ACTOR_COLOR_A
HERO_WALK_COLOR_B                              the overlay's color, for ACTOR_COLOR_B
```

Anything but letters and digits becomes `_`, and two names that come out the same are an error.
Without a name it is the slot, `HERO_1_FRAME`.
Two sets in one build have to agree on `%01` and `%11`.

### `c64song.py`

```
tools/c64song.py export NAME [-o DIR] [--use [TUNE]]
tools/c64song.py export-effects
tools/c64song.py check
tools/c64song.py import FILE.sng --name NAME
tools/c64song.py sng NAME -o FILE [--sids 1|2]
tools/c64song.py sid NAME -o FILE [--sids 1|2]
tools/c64song.py wav NAME -o FILE [--sids 1|2] [--tune N] [--seconds S]
```

| command          | what it does                                                                                                |
| ---------------- | ----------------------------------------------------------------------------------------------------------- |
| `export`         | Writes `snd/NAME.acme`, with the versions for one SID and for two.                                          |
| `export-effects` | Writes `assets/sounds.effects` to `snd/effects.acme`.                                                       |
| `check`          | Loads all songs, the presets and the effects, prints sizes and warnings, and compares `snd/` with them.     |
| `import`         | Makes a song out of a GoatTracker 2 `.sng`.  Refuses if there is a song of that name.                       |
| `sng`            | Writes a GoatTracker 2 song.                                                                                |
| `sid`            | Writes a PSID file with all tunes.                                                                          |
| `wav`            | Writes tune `N`, from 0 and by default the first, as 48 kHz stereo: once through, `S` seconds at most, by default 180.  |

- `export --use` also makes it the game's song, by writing `snd/music.acme`.
  `TUNE` is the name of the tune it starts with, by default the first.
  Put `--use` last, or it takes `NAME` for the tune.
- `--sids` is by default what the song is written for.
- **`sng` with two SIDs writes only the second SID's three voices**, because GoatTracker has one SID.
  That is also what a song written for two gives without `--sids`.
  The editor's _Save as GoatTracker song_ writes both halves.
- `check` does not mind a song that was never exported, only an export that is out of date.
- A song cannot be exported as `effects` or `music`, which are taken in `snd/`.

## Making tiles

There are four ways to a tileset besides drawing it in Tatort:

| you have                    | use                                                   | you get                                  |
| --------------------------- | ----------------------------------------------------- | ---------------------------------------- |
| a text editor               | [`mktiles.py`](#mktilespy)'s format                   | a `.tiles` source                        |
| an idea of what to draw     | [`gentile.py`](#gentilepy)                            | a `.tiles` source, and previews          |
| a tile sheet on a grid      | [`sheet2tiles.py`](#sheet2tilespy)                    | a `.tiles` source                        |
| one picture of a whole scene | [`img2area.py`](#img2areapy)                         | the exported files                       |

A `.tiles` source becomes a tileset with `tools/c64area.py import-tiles`, or Tatort's Tileset menu.
Editing the tileset does not change the source, and importing the source again overwrites the edits: at some point, decide which of the two you go on with.

No art from existing games, please, nor any whose license would bind this repository.

Colors are named as in `src/lib/vic.acme`; where an option wants a palette index, this is the order, from 0:
`BLACK WHITE RED CYAN PURPLE GREEN BLUE YELLOW ORANGE BROWN LIGHT_RED DARK_GREY GREY LIGHT_GREEN LIGHT_BLUE LIGHT_GREY`.

`--palette` is `colodore` (the default), `pepto` or a VICE `.vpl` file.
Use what your VICE shows if you want to compare the two.

### `mktiles.py`

```
python3 tools/mktiles.py SOURCE [-o DIR] [--sheet PNG] [--zoom N] [--palette P]
```

Compiles a `.tiles` source into the engine's tileset files, draws a preview, and prints which slot each block got.

| option       | default                | meaning                                                                             |
| ------------ | ---------------------- | ----------------------------------------------------------------------------------- |
| `-o`, `--out` | `data`                | where `colors.bin`, `screen.bin`, `pixels.bin`, `ground.bin` and `area.acme` go     |
| `--sheet`    | `<source>-sheet.png`   | the preview                                                                         |
| `--zoom`     | 2                      | its magnification                                                                   |
| `--palette`  | `colodore`             | its colors                                                                          |

**Without `-o` it overwrites the game's tileset in `data/`.**
To try a source out, write somewhere else; to use it, import it with `c64area.py`:

```bash
python3 tools/mktiles.py assets/tiles/woods.tiles -o build/woods --sheet build/woods.png
```

#### The `.tiles` format

One character is one multicolor pixel, so a tile is 16 rows of 12.
Directives start in the first column, what belongs to them is indented, and a line starting with `#` is a comment, so `#` is no good
as a palette character.

```
palette
    g  GREEN
    G  LIGHT_GREEN
    b  BLUE

background g
smooth

ground grass
    gggggggggggg
    gggGgggggggg
    gggggggggggg
    gggggggggggg
    ggggggggGggg
    gggggggggggg
    gggggggggggg
    gGgggggggggg
    gggggggggggg
    gggggggggggg
    ggggggGggggg
    gggggggggggg
    gggggggggggg
    gggggggggGgg
    gggggggggggg
    gggggggggggg

ground lake water
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb
    bbbbbbbbbbbb

wang grass lake edge BLACK
```

| directive                                                | meaning                                                                                  |
| -------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `palette`                                                | a character and a color name per line; `_` is reserved                                   |
| `background CHAR`                                        | the `%00` of the whole tileset; best the color most of the area is made of               |
| `smooth`                                                 | anti-aliases everything but the grounds, where a cell has a color to spare               |
| `ground NAME [KIND]`                                     | a tile that others can stand on or blend into                                            |
| `tile NAME [on GROUND] [KIND]`                           | a single tile                                                                            |
| `object NAME WxH [on GROUND] [KIND]`                     | a picture of W×H tiles, cut up                                                           |
| `wang A B [edge COLOR] [jitter F] [drop FACE]`           | the 16 transitions between two grounds                                                   |
| `foot A B`                                               | the 5 tiles below a `wang` with a `drop`, which has to come before it                    |
| `stack BACK FRONT rows N [shift N]`                      | the tiles where one object, further up in the file, stands in front of another           |

- `_` in a tile or object shows its `GROUND` there.
- `KIND` is `wall`, `water` or `hurts`, and marks the chars that are more than 65% covered.
  `free` makes a block walkable even on water.
- In a `wang`, `edge` is a color name, not a palette character, and outlines `B`; `jitter`, by default 0.10, makes the border irregular.
  The set is 4×4 tiles; in row `r` and column `c`, the bits of `4r + c` say which corners are `B`, in the order NW, NE, SW, SE.
- With `drop`, `B` stands higher, and the ground `FACE` shows below its southern edge.
  The `foot` makes that one and a half tiles high and goes in the row below: 1, 2 and 3 are the face's left end, middle and right end, and 0 and 4
  replace the `wang` tile at an inner corner.
- `stack oak oak rows 2 shift 2` is for a closed forest: rows of trees two tiles apart, every other one moved by two.

Blocks stay rectangles in the sheet, which is 8 tiles wide, so a block can be 8 wide at most and gaps cost slots.
There are 128.
A cell that wants a fourth color is an error that names the block and the cell, except in what is generated, where the least
missed color gives way.

### `gentile.py`

```
tools/gentile.py PROMPT --name NAME [options]
tools/gentile.py --from PNG ... --name NAME [options]
tools/gentile.py --recipe FILE [--only A,B] [-n N] [--models DIR]
```

Draws objects with a local image model, FLUX.2 klein, and converts them to `.tiles`.
The first form draws variants of one object, the second converts pictures that are already there, and the third draws a whole set.

It needs `sd-cli` from [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) in the path, and in `--models` the files `flux-2-klein-4b-*.gguf`, `Qwen3-4B-*.gguf` and
`full_encoder_small_decoder.safetensors`.
Use the 4B model: it is Apache 2.0, the 9B is not free.

| option          | default        | meaning                                                                                 |
| --------------- | -------------- | --------------------------------------------------------------------------------------- |
| `--name`        |                | the object's name and the directory's; required without a recipe                        |
| `-n`, `--count` | 4              | how many variants                                                                       |
| `--size`        | `2x2`          | in tiles                                                                                |
| `--of`          | `leaf,wood`    | the materials it is made of                                                             |
| `--style`       | `round`        | or `fine`, which has more detail and suits big things only                              |
| `--fill`        | 100            | how much of its tiles it may take up, in percent                                        |
| `--back`        | `magenta`      | the color to draw it on; say `green` for red or purple things                           |
| `--seed`        | random         | another one draws other pictures                                                        |
| `--bg`          | 5, green       | palette index of `%00`                                                                  |
| `--only`        |                | with a recipe: just preview these objects, and do not write the `.tiles`                |
| `--models`      | `~/models/sd`  | where the model files are                                                               |

The materials are `leaf needle wood stone white dark red yellow blue purple plant sandstone bone glow fire black_stone`, and for a
white background `fir snow snowy_stone ice`.
Each is a ramp of VIC colors from dark to light, `MATERIALS` in the source.

Everything goes to `build/gentile/<name>/`.
Look at `preview.png` there first: every variant, the picture above and its tiles below.
One object also gets a `.tiles` per variant.

#### Recipes

A recipe is a `.tiles` source with one directive more:

```
draw fountain 2x2 on road wall
    prompt round grey stone fountain with blue water
    of     stone blue
    pick   1
```

| line     | default      | meaning                                             |
| -------- | ------------ | --------------------------------------------------- |
| `prompt` |              | what to draw, in a few words                        |
| `of`     | `leaf wood`  | its materials                                       |
| `seed`   | 1            | of the first variant                                |
| `pick`   | 0            | which variant to take, from 0                       |
| `style`, `fill`, `back` |  | as the options above                             |

`draw` takes `on GROUND` and a kind, like `object`.
The palette has to have every color the objects come out with, or it stops and names the missing ones.

The result is a `.tiles` file next to the recipe, **overwritten each time**: edit the recipe, or stop using it once you draw in the
`.tiles` by hand.
Pictures are kept, and drawn again only if the prompt, style, back, size or seed changes, or more variants are wanted; trying another
`pick`, `of` or `fill` is quick.

### `sheet2tiles.py`

```
tools/sheet2tiles.py SHEET [-o FILE] [--cell WxH] [options]
```

Cuts a tile sheet on a strict grid into a `.tiles` source, meant to be touched up by hand.

| option                      | default     | meaning                                                                                   |
| --------------------------- | ----------- | ----------------------------------------------------------------------------------------- |
| `-o`, `--out`               | stdout      | the `.tiles` file                                                                         |
| `--cell WxH`                | `16x16`     | a cell of the sheet, in pixels                                                            |
| `--offset X,Y`              | `0,0`       | where the first cell is                                                                   |
| `--spacing X,Y`             | `0,0`       | the gap between cells                                                                     |
| `--region R,C WxH`          | everything  | only these cells, from row `R` and column `C` on                                          |
| `--object R,C WxH NAME`     |             | make these cells one object; can be repeated                                              |
| `--key`                     | `none`      | the transparent color: `none`, `auto` for the most common one at the border, or `R,G,B`   |
| `--bg`                      | `auto`      | palette index of `%00`; `auto` is the color in the most cells                             |
| `--colors`                  | all         | palette indices it may use, separated by commas                                           |
| `--chroma`                  | 1           | below 1, lightness counts more than hue, which often reads better                         |
| `--filter`                  | `box`       | `box`, `lanczos`, `bilinear` or `nearest`; `box` smooths contours, `nearest` steps them   |
| `--name`                    | `t`         | prefix of the blocks' names, `t_00_03` for row 0, column 3                                |
| `--palette`                 | `colodore`  | see above                                                                                 |

```bash
tools/sheet2tiles.py sheet.png --cell 48x32 --key auto --object 0,0 2x2 house -o assets/tiles/hamlet.tiles
```

- A tile is 24×16 pixels, so cells of 3:2 keep their shape, and square ones come out stretched.
- Transparent pixels become `_`.
  Such a block needs an `on GROUND` added by hand before it compiles.
  An alpha channel is always used, whatever `--key` says; cells that are all transparent are left out.
- A sheet with one dominant color converts best, because that becomes `%00` and leaves every cell its three others.

### `img2area.py`

```
tools/img2area.py IMAGE [-o DIR] [--cols N] [--rows N] [options]
```

Turns one picture into an area: the map and a tileset of at most 128 tiles.
It suits field-like terrain only, because a scene that never repeats has no tiles to share.

| option         | default        | meaning                                                                            |
| -------------- | -------------- | ---------------------------------------------------------------------------------- |
| `-o`, `--out`  | `data`         | where the files go                                                                 |
| `--cols`       | 32             | how many tiles wide the picture is; 13 is about a screen                           |
| `--rows`       | by its aspect  | ... and how many high                                                              |
| `--bg`         | 0, black       | palette index of `%00`, or `auto`                                                  |
| `--colors`     | all            | palette indices it may use, at least four                                          |
| `--filter`     | `box`          | `box`, `lanczos` or `bilinear`                                                     |
| `--chroma`     | 1              | above 1 keeps hue, below 1 keeps shape                                             |
| `--dither`     | 0              | 0 to 1, ordered dithering                                                          |
| `--palette`    | `colodore`     | see above                                                                          |
| `--preview`    | the image's    | prefix of the two previews                                                         |

A picture smaller than the area is repeated to fill it.
`<prefix>-quant.png` shows the picture in C64 colors and `<prefix>-area.png` the area after the reduction to 128 tiles, so you can see
which of the two steps hurt.

**Without `-o` it overwrites the game's area in `data/`**, and leaves that area's actors in place.
It writes no source to edit either; to get one, write elsewhere and import it, naming the background it was made with:

```bash
tools/img2area.py scene.jpg --bg 5 -o build/scene
tools/c64area.py import-bins build/scene --name scene --bg GREEN
tools/c64area.py import-map build/scene/map.bin --name scene --tileset scene
```

Everything can be walked on at first; mark the ground in Tatort.

## Checking the art and the camera

### `ringcheck.py`

```
python3 tools/ringcheck.py [-d DIR] [--phase N]
```

Lists the cells of the exported area that blink, and the tiles to blame.

The VIC reads the sprite pointers from inside the screen memory that scrolls, so some char cells of the map take their `%01` and `%10` from
bytes that change every frame.
Which cells is decided by `RING_PHASE`; whether one shows it, by the tile there.
A cell with **at most one color besides `%00`** is safe, because that color goes to `%11`.

`-d` is a directory with `map.bin` and `pixels.bin`, by default `data`, and `--phase` another phase than the one in `src/config.acme`.
`--all` has no effect at present, as every cell of the map can be seen.
The exit status is 1 if anything can blink, which is normal: in `woods`, 16 of 32 cells do.

`tools/c64area.py check` lists the cells for all areas, without the tiles.

### `ringphase.py`

```
tools/ringphase.py [--art] [--top N]
tools/ringphase.py --phase N [--art]
```

Ranks all 1024 values of `RING_PHASE` by how many of these cells land on the map: 32 to 64.
With `--art` it also counts how many blink with the area in `data/`, and breaks ties by that.
`--top` is how many to list, by default 10.

With `--phase` it prints the cells of that phase as a table instead, the source of the one in
[the main README](../README.md#features).

Changing `RING_PHASE` in `src/config.acme` is all it takes, the scroll positions derive from it.
Regenerate the table afterwards.

### `camcheck.py`

```
tools/camcheck.py build DIR
tools/camcheck.py measure PNG ...
```

Measures whether the camera shows the area up to its edges and not beyond.
Run it after changing the AGSP band, the borders or `init_screen`; `VISIBLE_W`, `VISIBLE_H` and `CAMERA_*_INIT_PX` in `src/config.acme` come from it.

`build` writes an area with a border of another color on each side: red left, cyan right, yellow at the top, purple at the bottom, light grey inside.
`measure` reads screenshots taken with the camera in a corner, and prints the colors from each edge inwards.

1. Copy the tree, and in the copy run `tools/camcheck.py build data`.
2. In its `src/actors.acme`, change `lda CIA1_DATA_PORT_A` to `lda #$fa`, which is up and left.
3. Assemble it, and take a screenshot once the camera has stopped:

   ```bash
   acme -DSYSTEM=64 -f cbm -o build/cal.prg src/engine.acme
   x64sc -default -warp -sounddev dummy -autostartprgmode 1 +drive8truedrive -limitcycles 14000000 \
         -exitscreenshot ul.png -autostart build/cal.prg
   ```

4. Do the same with `lda #$f5`, down and right, for `dr.png`.
5. Run `tools/camcheck.py measure ul.png dr.png`.

`ul.png` should start with red at the left and yellow at the top, `dr.png` with cyan at the right and purple at the bottom, each followed by grey.
The opposite side's color first means the camera goes too far, by that many pixels.
A run shorter than a tile, 24 pixels across and 16 down, means that part of the map stays hidden; one pixel of that is expected.

## Building the cartridge

### `mkcart.py`

```
python3 tools/mkcart.py --engine OBJ --boot BIN --eapi BIN --name NAME [--skip LO:HI ...] [-v] -o CRT
```

Packs the assembled engine and the boot stub into a 1 MiB EasyFlash `.crt`.
`make` calls it, so you only need this for a cartridge of your own.

| option            | meaning                                                                                                     |
| ----------------- | ----------------------------------------------------------------------------------------------------------- |
| `--engine`        | the engine, with its load address (`acme -f cbm`)                                                           |
| `--boot`          | the boot stub, `build/efboot.bin`: 1024 bytes for `$fc00`-`$ffff`, without a load address                   |
| `--eapi`          | the EasyFlash driver, `build/eapi/eapi-am29f040-14`                                                         |
| `--name`          | the name in the EasyFlash menu, 16 characters at most                                                       |
| `--skip LO:HI`    | addresses to leave out because the engine fills them itself, without `HI`; can be repeated                  |
| `-v`              | say what went where                                                                                         |
| `-o`, `--output`  | the cartridge                                                                                               |

`make` skips `0xc000:0xe400`, the bitmap and the screen, which is `CART_SKIP` in the `Makefile` and has to match `src/lib/mem.acme`.

Bank 0 has the EAPI, the name and the boot stub.
From bank 1 on there is a page with a table of chunks, where to and how long, and then their data, each chunk padded to a page.
`src/easyflash.acme` is the other side of this.

## Tests

`make test` runs `check-assets`, `check-song`, `check-editor`, `cartboot` and `regress`, and so does CI.
Call the tests through `make`, which passes the paths in `config.default` on; the scripts themselves take them from the
[environment](#environment-variables).

`regress.sh`, `budget.sh`, `difftest.sh`, `cartboot.py` and `vsptest.py` run VICE in warp mode, without sound, for a fixed number of cycles.
VICE's exit status says nothing, so they go by the screenshot it leaves, and all but `vsptest.py` by a `JAM` in its log.

### `regress.sh`

```
make regress [REGRESS_REF=DIR] [SIDS=2]
tools/regress.sh OUTDIR [REFERENCE]
```

Plays a scripted joystick pattern, stops at eight places, and fails if a frame took too long.
With a reference, the directory of an earlier run, it also fails where a screenshot differs.

`OUTDIR`, by default `build/regress`, gets `n<stop>.png`, `run<stop>.log` and `build<stop>.log`.
`STOPS` changes the places, a list of frames, and `CYCLES` how long each run is, by default 12000000.

If several pictures differ at once, look at one before believing it: a light blue border means VICE had not started the program yet.
Run it again.

### `budget.sh`

```
make budget [SIDS=2]
tools/budget.sh [OUTDIR]
```

Measures the raster line on which the worst frame ends, scrolling along all four diagonals.
It runs one emulator for each limit from `LO` to `HI`, and the lowest without an overrun is the answer.
Above `LIMIT` it fails.
Run it after touching the copy, scroll or raster code, or with a new song.

| variable     | default     | meaning                                                                          |
| ------------ | ----------- | -------------------------------------------------------------------------------- |
| `CYCLES`     | 200         | how long each run is, in **millions**; the worst frame is rare, so not much less  |
| `LO`, `HI`   | 20, 52      | the limits to try                                                                |
| `LIMIT`      | 44          | the last line that is allowed                                                    |
| `JOBS`       | all cores   | how many emulators at once                                                       |

It warns if a limit above the answer failed, which is a spurious reading, so run it again; and if the lowest one passed, as the
answer may then be lower still.
`OUTDIR/results.txt` has the result for every limit.

### `difftest.sh`

```
make difftest [DIFF_REF=REV]
tools/difftest.sh REFERENCE [OUTDIR]
```

Compares what this tree draws with what another one does, after up to 5000 frames of diagonal scrolling.
`regress.sh` is too short to reach the rare cases of the copy code; this is for refactoring it.

`REFERENCE` is a directory or a git revision, with `make` by default `HEAD`; it has to have `-DSTICK_DIAGONALS`.
`FRAMES` is the list of frames to stop at, twenty by default, and `JOBS` how many emulators run at once.
The screenshots are in `OUTDIR/new` and `OUTDIR/ref`.

**`OUTDIR` is deleted first**, by default `build/difftest`.

### `cartboot.py`

```
make cartboot
tools/cartboot.py [--x64 PATH] [--cycles N] [--shot PNG] CRT
```

Boots a cartridge and looks at the screenshot: the border has to be black, and the middle has to have at least three colors.
It uses `x64` and not `x64sc`, because that one shows the bugs of a boot stub that leaves registers unset.

`--cycles` is by default 22000000, and `--shot` keeps the screenshot.
If it stalls, the color of the border says where: assemble `src/easyflash.acme` with `-DEFDEBUG=1`.

### `songtest.py`

```
make check-song
```

Takes no options, and no VICE: it runs the player in [`sidemu`](#modules) and compares the SID's registers frame by frame.

- `snd/transylvanian.sng`, imported, plays like GoatTracker's own packing of it, `snd/transylvanian.bin`.
  This is all those two files are for.
- A song survives being written as `.sng` and read again.
- Every song sounds the same in the editor, in the export, and with its data under the I/O area.
- Editing a song while it plays does not disturb it.
- A sound effect takes its voice only, gives it back, and the one with the higher priority wins.

It also prints each song's size and its most expensive frame.

### `editortest.py`

```
make check-editor
tools/editortest.py [--seeds N]
tools/editortest.py --seed N
```

Tests Lauschangriff without a display or a sound card: first the theory, then every view and dialog, then `N` runs of random input, by
default 8, each in a process of its own.
In a random run nothing may raise, and undoing everything has to give back the song as it was.

After a change to the editor, try `--seeds 100`; `--seed` repeats one that failed.
It writes to a temporary directory only.
Without PySide6 it tests the theory and says so, except in CI, where that is a failure.

### `vsptest.py`

```
make check-vsptest
tools/vsptest.py [--x64sc PATH] [--cycles N] [--out DIR] PRG
```

Tests `build/vsptest.prg`, the program that finds out whether a C64 has the VSP bug.
It has to show red in an emulator with the bug and green in one without, and must not use the addresses the bug corrupts.

`--cycles` is in millions, by default 100, and `--out` keeps the two screenshots.
It is not part of `make test`.

### `ci-deps.sh`

```
tools/ci-deps.sh PREFIX
```

Builds the ACME and the headless VICE that CI uses into `PREFIX/bin`, because Ubuntu's are too old or come without ROMs.
It takes several packages, listed at the top of the script.
On a desktop you do not need it, but it is the way to run exactly what CI runs: point `config.default` at the result.

`ACME_REV`, `VICE_VERSION` and `VICE_SHA256` choose other versions.
CI caches the result under this script's hash, so any change to it means a new build there.

## Modules

What the tools share.
None has a command line; to use one in a script, put `tools/` in `sys.path`.

```mermaid
graph LR
    tatort --> editorkit & c64area & c64actor
    phantombild --> editorkit & c64sprite
    lauschangriff --> editorkit & songaudio & songsheet & songbackup
    songaudio --> songplay
    songsheet --> songscore
    songplay --> c64song & sidemu
    c64actor --> c64sprite --> c64area --> c64gfx
```

### `c64gfx.py`

The one place that knows the engine's tile format, the palette and the color math.
The sizes, `TILES`, `AREA_COLS` and so on, repeat those in `src/config.acme`; exporting warns where they disagree.

| function                                   | what it does                                                                                |
| ------------------------------------------ | ------------------------------------------------------------------------------------------- |
| `configure(palette, chroma)`               | sets the palette, before anything else is called                                            |
| `oklab(rgb)`                               | RGB to Oklab, in which all distances are measured                                           |
| `cell_pixels`, `cell_distances`, `solve_cells`, `encode_cells` | a picture to char cells: the three best colors of each, found by trying all |
| `order_by_use`                             | puts a cell's most used color in `%11`, where no sprite pointer can spoil it                |
| `fit_cells(idx, bg)`                       | takes the least missed colors out of cells that have too many                               |
| `smooth(idx, bg)`                          | anti-aliases where a cell has a color to spare                                              |
| `cut_tiles`, `tile_colors`                 | cells to tiles in the engine's order, and tiles back to colors                              |
| `write_tileset(dir, ...)`                  | writes the four `.bin` files and `area.acme`                                                |
| `render(area, ...)`                        | a picture of some tiles                                                                     |

### `editorkit.py`

The widgets and the window's plumbing for the editors; it knows neither tiles nor sprites.
Tatort and Phantombild use all of it, Lauschangriff the window, so try a change in all three.

| class          | what it is                                                                             |
| -------------- | -------------------------------------------------------------------------------------- |
| `EditorWindow` | undo, docks, menus, the question about saving; subclasses add `export`, `refresh` and `document_name` |
| `SheetView`    | a grid of numbered slots with a selection that can be moved                            |
| `PixelEditor`  | the selection as one picture to paint on                                               |
| `SwatchBar`    | colors to choose from, a primary and a secondary one                                   |
| `DocumentList` | the documents, by name                                                                 |
| `Snapshot`     | an undo step: the values before and after                                              |

`run(window, project)` starts an editor.

### `sidemu.py` and `sidemu.cpp`

A 6510 with 64k of RAM and one or two SIDs, just enough of a C64 to run `src/player.acme`.
There is no VIC and no CIA, and illegal opcodes are an error.
The library is built on first use, and again when either file is newer than it.

`Machine` is one such C64: `setup(sids, sid2, model)`, `load(address, data)`, `call(address, a)` without sound, `frame(address)` for a frame with its samples, and `ram`, `regs`
and `cycles` to look at.
A call that takes more than 2,000,000 cycles counts as an endless loop.
Errors are `EmulatorError`.

### `songplay.py`

Plays songs on a `Machine`.

| name                                | what it does                                                                                     |
| ----------------------------------- | ------------------------------------------------------------------------------------------------ |
| `assemble(song, sids, ...)`         | player and song, built with `acme` like the engine does it                                       |
| `Live`                              | the player with a song that can change while it plays; what the editor uses                      |
| `psid(song, sids)`, `wav(song, sids, tune, seconds)` | the files' contents                                                             |
| `length(song, sids, tune, limit)`   | frames until every voice was through its order list                                              |
| `worst_frame(song, sids)`           | the most cycles the player takes in a frame                                                      |

The player's entry points are its first address with the tune in `A`, or `$7f` to stop; 3 behind it, once a frame; and 6 behind it, with the
number of a sound effect in `A`.

### `songaudio.py`

`Audio`, the thread between the players and the sound card: one machine for the song, another for the notes you try out.
Its methods can be called at any time.
With `Audio.CARD = False` it never opens the sound card, for tests.

### `songbackup.py`

Keeps what Lauschangriff has not saved in `build/backup/`: `write`, `read`, `remove`, `names`.
`read` gives `None` for a backup that has nothing new in it.

### `songscore.py`

Music theory without a window, all worked out from a song's patterns.

| for                | look at                                                                                            |
| ------------------ | -------------------------------------------------------------------------------------------------- |
| notes and rhythm   | `track_notes`, `Meter`                                                                             |
| keys and spelling  | `spell`, `name`, `signature`, `find_clef`                                                          |
| scales             | `SCALES`, `Scale`, `Scales` for a tune's sections, `find_scale`, `set_scale`, `translate`          |
| chords             | `chord_of`, `fit_chord`, `chord_instrument`, `chord_program`, `fit_chords`                         |
| strings            | `TUNINGS`, `find_tuning`, `positions`, `finger`                                                    |

To add a scale or a tuning, add it to `SCALES`, or to `GUITARS` or `BASSES`.

### `songsheet.py`

Draws what `songscore` works out.
`Sheet` lays a tune out, on the screen or for `write_pdf`; `SheetView` is the widget around it, and `Fretboard` the neck below the tablature.

## File formats

The sources are text, so they can be compared and merged, and edited by hand in a pinch; `make check-assets` says what is wrong with them.
All but `actors.types` and the `.map` are JSON with a `"format": 1`.

### `.tileset`

```json
{
 "format": 1,
 "background": "GREEN",
 "tiles": {
  "32": {"name": "oak.00", "ground": ["###", "..."], "rows": ["555555555555", "..."]}
 }
}
```

- The key is the slot, 0 to 127, which is the place on a sheet 8 tiles wide, and what a map refers to.
  Slots that are missing are empty.
- `rows` are 16 rows of 12 hex digits, a VIC color for each multicolor pixel.
  Which bit pair a color gets is decided by the export.
  A char cell, 4×8 of these, may have three colors besides `background`.
- `ground` are two rows of three, one for each char: `.` free, `#` wall, `~` water, `!` hurts.
  A tile has one kind.
  Without it, all of the tile is free.

### `.area` and `.map`

```json
{
 "format": 1,
 "tileset": "woods",
 "actors": [
  {"type": "wanderer", "x": 120, "y": 96, "dir": "R"}
 ]
}
```

- `x`, 0 to 372, and `y`, 4 to 245, are the sprite's top left corner in units of 2 pixels.
- `dir` is `U`, `UR`, `R`, `DR`, `D`, `DL`, `L`, `UL`, or empty to stand still.
- There can be 15 actors.

The `.map` next to it is 1024 bytes, 32 rows of 32 slots.

### `.sprites`

```json
{
 "format": 1,
 "%01": "BROWN",
 "%11": "GREY",
 "sprites": {
  "0": {"name": "walk", "%10": "LIGHT_RED", "overlay": "BLACK",
        "multicolor_rows": ["....1221....", "..."],
        "overlay_rows": ["........####............", "..."]}
 },
 "animations": {"walking": {"frames": [0, 1, 2], "rate": 8, "pingpong": true}}
}
```

- There are 48 slots, each of 21 rows.
  `multicolor_rows` have 12 characters, `.` or the bit pair `1`, `2` or `3`; `overlay_rows` have 24, `.` or `#`.
- `rate` is how many frames each sprite stays, 1 to 100.
  Animations are for the editor only and are not exported.

### `actors.types`

A line for each type, its columns separated by spaces; see [Actor types](../README.md#actor-types).

### `.song`

| key                                             | value                                                                                        |
| ----------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `title`, `author`, `released`                   | text                                                                                         |
| `sids`, `chip`                                  | 1 or 2; 6581 or 8580                                                                         |
| `instruments`                                   | up to 63, referred to by number from 1                                                       |
| `wave_programs`, `pulse_programs`, `filter_programs` | up to 127 each, by number from 1: a `name`, `steps`, and `loop`, the step to go back to from 0, or `null` |
| `tunes`                                         | 1 to 32                                                                                      |
| `patterns`                                      | up to 207, by number from 0: a `name` and 1 to 128 `rows`                                    |

**An instrument** has `ad` and `sr` as `attack:decay` and `sustain:release`, 0 to 15 each; the programs `wave`, `pulse` and `filter`, 0 for none;
`vibrato`, as in the effect below or empty, and `vibrato_delay`; `gate_timer`, the frames before the next note that this one is let go;
`restart`, which is `hard`, `soft` or `legato`; and `first_wave`, the waveform of its first frame, or `keep`, `close` or `open`.

**A tune** has a `name`, a `tempo` in frames a row, six `tracks` and three `mono` voices for the version with one SID, each the number of a
track, from 1, or a track of its own.
A track has an `order`, such as `"0 3 6+12"`: patterns, with a transposition of -16 to +14 semitones; and a `loop`, the entry it goes back to, or `null` to stop.
`scales`, such as `"64 D Dorian"`, and a track's `tab` are for the editor only.

**A row** is a note, an instrument and an effect, `"C-4 1 vib 3:64"`, with dots for what is not there and what is missing at the end left out.
Notes go from `C-0` to `G#7`; `off` lets the note go, and `on` holds it again.

| effect             | meaning                                                                               |
| ------------------ | ------------------------------------------------------------------------------------- |
| `up 64`, `down 64` | slide the pitch, by that much each frame; `st/16` is a 16th of a semitone             |
| `glide 64`         | slide to this row's note, which is not struck again                                   |
| `tie`              | go to this row's note at once, without striking it                                    |
| `vib 3:64`         | vibrato: frames one way, and how far each frame; `3:st/16` is the same for all notes  |
| `ad 0:9`, `sr 8:7` | attack and decay; sustain and release                                                 |
| `wave pulse+gate`  | waveform, out of `tri saw pulse noise gate sync ring test`                            |
| `wprog 3`, `pprog 2`, `fprog 1` | start a wave, pulse or filter program; 0 stops                           |
| `route 15:1+3`     | filter resonance, and the voices that are filtered; or `route off`                    |
| `cutoff 90`        | filter cutoff, 0 to 255                                                               |
| `vol 12`           | master volume, 0 to 15                                                                |
| `tempo 6`, `mytempo 6` | frames a row, for all tracks or for this one                                      |
| `swing 9:6`        | two tempos in turn, for all tracks                                                    |

| program | step                 | meaning                                                                       |
| ------- | -------------------- | ----------------------------------------------------------------------------- |
| wave    | `pulse+gate +0`      | a waveform, and semitones from the note                                       |
|         | `noise+gate A-6`     | ... or always the same note                                                   |
|         | `= +4`, `tri+gate =` | change only the pitch, or only the waveform                                   |
|         | `wait 3 +7`          | let 3 frames pass, then the pitch                                             |
|         | `do cutoff 60`       | an effect; not `wprog`, `swing`, `tempo` or `mytempo`                         |
| pulse   | `set 2048`           | the pulse width, 0 to 4095                                                    |
|         | `slide 32 +64`       | for 32 frames, change it by that much                                         |
| filter  | `low 15 1+2`         | `low`, `band`, `high` or several; the resonance; the voices                   |
|         | `cutoff 64`          | 0 to 255                                                                      |
|         | `slide 127 +1`       | for 127 frames, change it by that much                                        |

In the editor there is also `to 3072 by 16`, which turns into the `slide` that gets there.

`assets/presets.song` is a song without patterns; its instruments, called `Group: name`, are the editor's presets.

### `sounds.effects`

```json
{
 "format": 1,
 "effects": [
  {"name": "sword", "priority": 3, "voice": 6, "mono_voice": 3, "ad": "0:0", "sr": "10:5",
   "steps": ["3 noise+gate C-6 +1400", "4 noise+gate G#6 -2600"]}
 ]
}
```

- `voice`, 1 to 6, is the one it takes with two SIDs, and `mono_voice`, 1 to 3, with one.
- `priority` is 1 to 9; the higher one wins.
- A step is frames, a waveform, a note, how much its frequency changes each frame, and for `pulse` the pulse width.
  There can be 42.
- `sword` is `SFX_SWORD` in the engine's source.
  Its number is its rank by priority, so it can change with any export: always use the name.

## Environment variables

`make` sets the first three, from `config.default` and its own variables.

| variable                  | used by                                              | meaning                                                                                       |
| ------------------------- | ---------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `ACME_BIN`                | the shell scripts, and whatever plays a song         | the assembler.  Not `ACME`: `acme` takes that for the path of its library                     |
| `X64SC`                   | the shell scripts                                    | VICE's `x64sc`                                                                                |
| `SIDS`                    | `regress.sh`, `budget.sh`                            | 1 or 2, the version to test                                                                   |
| `X64`                     | `cartboot.py`                                        | VICE's `x64`; `make` passes `--x64` instead                                                   |
| `CYCLES`                  | `regress.sh`, `budget.sh`                            | the length of a run: in cycles for the first, in millions of them for the second              |
| `STOPS`                   | `regress.sh`                                         | frames to stop at                                                                             |
| `FRAMES`                  | `difftest.sh`                                        | frames to stop at                                                                             |
| `LO`, `HI`, `LIMIT`       | `budget.sh`                                          | see [there](#budgetsh)                                                                        |
| `JOBS`                    | `budget.sh`, `difftest.sh`                           | emulators at once                                                                             |
| `CXX`                     | `sidemu.py`                                          | the C++ compiler, by default `g++`                                                            |
| `CI`                      | `editortest.py`                                      | if set, a missing PySide6 is a failure                                                        |
| `XDG_STATE_HOME`          | everything that runs VICE                            | where VICE's log directory is created, which VICE 3.10 crashes without                        |
| `ACME_REV`, `VICE_VERSION`, `VICE_SHA256` | `ci-deps.sh`                         | versions to build                                                                             |

Whatever plays a song looks for the assembler in `ACME_BIN`, then in `config.default`, then in the path.
