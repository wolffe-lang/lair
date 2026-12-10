# lair

The wolf games collection, and the engine they share. Every game the org writes in wolf runs on this one
engine: the cell grid and its diff renderer, the two glyph tiers, the terminal (raw mode, the alternate
screen, restored on every exit path), the key decoder and the inferred/exact held-key models, the fixed 30 Hz clock, replay
files, the prepared-PCM sound mixer, the forest's seeded noise, the headless goldens, the pty runner, the perf gate, the memory gate and
the CI tier planner. The games are their own repositories and pin this one by commit: `pack` (lead a pack
of wolves up a forest path) `cub` (a cub finds its way home through Thornmere, a souls-like), `trail` (a growing trail of wolves)
and `fugue` (a counterpoint tutor). The
installer row for PAX and the collection's documents will live here too.

## Where it runs

| machine | what runs | state |
|---|---|---|
| macOS, Terminal.app or iTerm2 (arm64) | the engine's tests and selftest; the games' rich tier | playtested; macOS CI in opted-in full runs and nightly |
| Linux, any UTF-8 terminal emulator (x86-64) | the same, in a container | Linux CI in opted-in full runs and nightly, plus pack and cub on the engine under test |
| a Linux virtual terminal (`TERM=linux`) | the games' plain tier (code points 0-255, sixteen colours) | conservative detection from `TERM` |
| PAX's console | rich where the console covers the games' glyphs | launch existing games with `--tier rich`; the pure host-override API is available for game adoption |

## What is engine and what is game

`docs/ENGINE.md` draws the line, module by module: the engine puts cells on a grid, turns a grid into
bytes, reads bytes into keys, waits for the next tick and writes a frame to disk; a game decides what a
cell means. A game's sprite table, its simulation, its key vocabulary and every tuning number are the
game's. Nothing is in both repositories; the extraction from pack was proven by pack's 39 golden
directories staying byte-identical and its eight pty rows green on both hosts.

The modules under `src/`: `grid` (the cell, the grid, the diff renderer, the dumps, the terminal model),
`tier` (rich and plain, detection, the dialect, the nearest 256-colour index and the blend), `draw` (text,
fill, frame, a sprite blitted from rows), `term`, `input` (legacy keys, kitty events, `KeyState` and `Hold`), `clock`, `replay` (the
`.pk` file with a game's vocabulary), `world` (the noise, the hash, the density, the forest's cover),
`headless` (frames as text and styles, a capture through the model, the diff property) and `probe` (the
glyph-width probe), and `sound` (the part reader, integer orchestra, prepared cue mixing and WAV playback).
`src/lair.lu` is the engine's own small binary: `lair --selftest` on the shipped tier
and `lair --apply`, plus `--play`, `--render` and `--wav` for original musical parts. Game-specific sound wiring lives in the games;
the WAV adapter does not stream live mixed transitions (`docs/SOUND.md`). Optional
`slot_gains` with `cue_gain`/`tick_gain` adds sample-count duck/rise ramps without
changing the legacy mixer layout or its default PCM. `--sound-gain-replay PART OUT`
exports a deterministic gain witness checked on both compiled backends.

`tier.detect_override(term, locale, override)` accepts a host's explicit rich/plain
assertion while keeping detection pure. Games can pass `LAIR_TIER` when no `--tier`
was given; a pin bump alone does not add environment-variable handling to a game.

Kitty keyboard input is opt-in: `term.open_input(cols, rows)` queries for at most
150 ms, enables flags 11 only on a reply, and restores the stack on exit.
`input.events_all` supplies press/repeat/release; `input.key_hold` and the existing
`input.held` query a registered key. `input.exact` distinguishes this from legacy
inference. Existing games and their `Term` layout remain compatible; a pin bump
alone does not switch their input mode. See `docs/KEYS.md` for adoption and the
live terminal witness. The headless terminal model recognises the query, push,
pop and set controls without rendering them; unrelated controls still count as
unknown. Input-loop captures and the retained cub capture must replay with
`unknown 0` and restored alternate-screen/cursor state (`docs/SOURCES.md`).

## How a game holds it

```
lair.pin                 the engine's commit, forty hex digits on the first line
tools/fetch-lair         stage that tree into .lair/ (refused on a mismatch)
src/grid -> ../.lair/src/grid    a symlink per engine module; `use grid` in the game as in the engine
.lair/tools/...          the engine's tools, run from the game's root
```

The symlinks are the shape because a `wolf.pkg` path dependency's child modules cannot import their own
siblings at wolf 0.2.35, nor at 0.2.36 (`docs/ENGINE.md` has the reproducer's place); the package form waits on the fix.

## Build and test

The toolchain is pinned by digest in `wolf-toolchain.toml` (wolf 0.2.42, lupin 0.1.63, the std tree the
compiler bundles) for the engine and for every game that pins it.

```
tools/fetch-toolchain    stage the pinned toolchain into .wolf-bin/
tools/check             planner/tool proofs, fmt, 90 checked tests, both builds, PCM/gain oracles, sound/input pty rows, both selftests
tools/build --release    target/release/lair
tools/keyprobe --kitty   query the terminal, inspect press/repeat/release and held keys
```

In a game the same tools run from `.lair/tools/` and add the game's goldens (`goldens`), its pty rows
(`pty`, the engine's five rows plus the game's own from `tests/pty_rows.py`) and the perf gate (`perf`).
The pty runner's rows: `quit`, `ctrl-c` (the byte 0x03 through the line discipline), `trap` (a planted
trap), `agree-rich` and `agree-plain` (a replayed case's captured bytes, through the terminal model, equal
its headless final frame). The memory gate (`tools/memgate.py`, `tools/lib-mem.sh`) is the maintainer's
Mac's rule and nobody else's.

`pty --capture-all` (or `LAIR_PTY_CAPTURE_ALL=1`) retains every nested session,
not only the session a row returns, under `target/pty/sessions/run-*`.
Each session has raw `.bin`/`.err` captures and JSON with monotonic input/output
observations, byte offsets, arguments, dimensions and exit/restore reports.
Input events cover `Session.type` and terminal replies, not direct master writes.
`environment.json` measures OS, Python, CPU and memory and records an explicit
runner-image allowlist, never the whole environment or hostname. Pack's macOS
job enables this mode; `pack-macos-evidence` includes it even on green.
No sleeps, retries or assertion changes are added. Collection has observation
overhead; a green diagnostic run does not explain an earlier failure.

CI (`.github/workflows/ci.yml`, `ci/tiers.py`): unlabelled PRs run one cheap
job. The `ci` or `full-matrix` label runs the full set: planner, memory,
check-entrypoint and perf-status proofs, the engine's Linux leg, pack's
engine/golden/pty leg, cub's complete Linux suite, and the engine and pack on
macOS, including pack's tests, both builds, goldens and pty rows. Consumers
are cloned from `ci/games.conf` and this checkout is staged as their `.lair`.
Trunk pushes run the full set only on cross-cutting paths; the nightly still
runs it. The engine's own
`tools/check` and `tools/check-linux` also run the planner proofs; they are not
imposed on a game's workflow. The games' workflows use the same planner from
their staged engine. `tools/perf` preserves a failing idle/latency runner's exit
status as well as its diagnostics, even on a POSIX shell without pipefail.

The Linux leg's container (`ci/Containerfile`) is built with no network: every
package it installs is a file of `ci/image-inputs.lock`, named by its size and
SHA512 from Ubuntu's signed package indexes, and `tools/in-container` has
`ci/image-inputs` fetch the files before it builds a missing image. Each file
comes from the first source that gives exactly those bytes: the Actions cache;
the archive's pool, which holds every version still current, is mirrored apart
from the others and says at once when it has a file no more; Launchpad's
librarian, which keeps every version ever published; and Ubuntu's snapshot
archive. The pool goes first because it stayed fast and whole through the
snapshot archive's outage of December 2026, when the librarian was slow too. A
source that fails two files in a row is asked last until it gives one again; one
that answers that it has no such file has not failed. A file no source gives
ends with `FETCH-FAILURE`, exit 75, and no build runs; a failed build exits 1.
Each Linux job makes the image in a step of its own, bounded at 40 minutes, from
inputs it caches by the lock's digest.

## Documents

`docs/ENGINE.md` what is engine and what is game, and how a game holds the engine; `docs/REPLAY.md` the
`.pk` replay file; `docs/KEYS.md` keyboard negotiation, events, held keys and terminal minima; `docs/SOUND.md` the musical format, cue API, output boundary and port authorship. The games' own documents (the design constants, the sprites, the glyph lists, the
palettes, the keys) are in the games.

## Licence

GNU GPL v3 with the wolf Training Data Permission (see LICENSE and LICENSE-TRAINING-DATA).
