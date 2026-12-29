# Blood against Rust

**Verdict: Blood draws a status update for about 40% of the CPU time, but nobody using eta-tui would notice.** At the
normal five updates a second, the Rust version uses 0.38% of one core and the Blood version 0.18%. Most of the gain
comes from the terminal library, not the language. That alone doesn't justify moving eta-tui to a pre-alpha language.

## Results on macOS arm64

Median, with the lowest and highest run in brackets. Smaller is better everywhere.

| | Rust | Blood | Difference |
|---|---|---|---|
| CPU time per update, many updates | 749 µs (718–794) | 299 µs (281–335) | 60% less |
| Instructions per update | 2.45 M (2.43–2.47) | 0.51 M (0.51–0.52) | 79% fewer |
| Status reply to drawn frame, median | 659 µs (619–674) | 230 µs (215–251) | 65% less |
| Status reply to drawn frame, 99th percentile | 3.1 ms (1.8–4.7) | 1.0 ms (0.7–1.7) | less; very noisy |
| CPU while idle, of one core | 0.38% (0.37–0.42) | 0.18% (0.15–0.20) | 53% less |
| Memory footprint, idle | 2.29 MB (2.28–2.34) | 1.51 MB (1.49–1.51) | 34% less |
| Resident memory (RSS), idle | 2.75 MB (2.70–2.82) | 2.23 MB (2.00–2.83) | too noisy to call |
| Start to exit, `--once` | 3.4 ms (2.8–8.2) | 3.0 ms (2.4–5.9) | 0.4 ms, ranges overlap |
| Start to first frame | 4.5 ms (4.0–7.2) | 4.1 ms (3.6–14.4) | 0.5 ms, ranges overlap |
| Binary size, stripped | 1.08 MB | 1.20 MB | 11% larger |
| Build from scratch | 12.6 s (10.3–14.6) | 6.0 s (4.6–6.1) | 52% less |
| Build after changing one string | 2.3 s (2.1–2.5) | 0.61 s (0.57–0.71) | 73% less |

Runs per side: 100 for start to exit, 30 for start to first frame, 5 for the rest.

**The Mac was in use.** Its load average was 18.8 when the measurements began and 4.8 when they ended, on 8 cores. The
two sides took turns, so both met the same noise, but the times are higher than on a quiet Mac. The instruction counts
hardly depend on load, and they point the same way.

## Why the numbers are what they are

**CPU per update.** Fetching and parsing the status costs both sides about the same: 205 µs (200–229) for Rust and 184 µs
(165–209) for Blood, measured with `--wait`, which draws nothing. The difference is in drawing, about 540 µs against
115 µs. A profile on Linux shows where it goes:

- Rust runs 1.80 M instructions of its own per update. ratatui's `Buffer::diff`, which compares the new screen with the
  last one, takes 59% of them. It looks up the display width of the text in every cell, on every frame.
- Blood runs 0.40 M. Its `terminal` package keeps a cell in packed integers, so comparing two screens needs no text work.
- Blood is now bound by the kernel: 155 of its 299 µs are system time (Rust: 246 of 749).

ratatui 0.30.2 brings Rust to 1.54 M instructions, 14% fewer. A Rust program with packed cells should get most of
Blood's gain, but that is a guess: it wasn't built.

**Status reply to drawn frame** follows the CPU time. It also includes the wake-up of the program that reads the terminal,
which is the same for both. The 99th percentile mostly shows when macOS gave the core to something else.

**Idle CPU.** "Idle" is the program left open: it asks for the status and draws five times a second. Each update costs more
here than at a high rate (758 µs and 356 µs), as one would expect with colder caches and lower clocks. Those two causes
weren't measured.

**Memory.** Both are small, and about 1.5 to 2.5 MB of either is hard to notice. Where the 0.8 MB comes from wasn't traced.

**Start.** Starting any program took 1.4 ms (`/usr/bin/true`). That leaves about 2.0 ms for Rust and 1.6 ms for Blood.

**Binary size.** Blood's binary has its own runtime, JSON, Unicode and terminal code in it, as Rust's has.
Link-time optimisation takes Rust to 0.84 MB and Blood to 1.25 MB.

**Build time.** From scratch, Cargo compiles the packages eta-tui depends on (the lock file lists 88, some for other
systems). Blood compiles two packages and the parts of its standard library that are used. Downloads aren't counted.

**Was either side held back?** Both are plain release builds. Full link-time optimisation with one codegen unit and
`panic=abort` for Rust, and thin link-time optimisation for Blood, made no measurable difference to the CPU time: 833 µs
(681–883) and 314 µs (288–335).

## On Linux x86-64

The same benchmark on a quiet 4-core virtual machine, seven runs for the high rate:

| | Rust | Blood |
|---|---|---|
| CPU time per update, many updates | 391 µs (371–398) | 217 µs (212–222) |
| Status reply to drawn frame, median | 512 µs (494–559) | 375 µs (349–395) |
| CPU while idle, of one core | 0.28% (0.27–0.28) | 0.18% (0.18–0.19) |
| Resident memory, idle | 3.42 MB (3.42–3.43) | 3.16 MB (3.13–3.18) |
| Start to first frame | 3.1 ms (2.5–3.8) | 2.5 ms (1.9–3.3) |
| Binary size, stripped | 1.14 MB | 1.23 MB |
| Build from scratch | 12.6 s (12.5–13.3) | 8.3 s (7.7–9.3) |

Blood gains less here because it makes 21 system calls per update to Rust's 11, and the kernel takes a larger share.

## How it was measured

- **Hardware:** Apple M1, 8 GB, macOS 27.3, rustc 1.100.1, Blood 0.0.26, commit `318916b`.
- **Work:** both read `mock_status.py` and draw on a 110 x 30 terminal. In the high-rate test they ask every 5 ms instead of
  every 200 ms, the only change to either source. That gave 161 updates a second for Rust and 177 for Blood, so the
  results are per update. Each update shows a new number, because Blood writes nothing when the screen stays the same.
- **Checks:** a run stops the benchmark if it shows an error screen, or if over 2% of updates draw nothing. The most seen
  in a run was one update.
- **Same output:** `tools/parity.py` compares 389 one-frame outputs byte for byte and 291 live screens cell by cell.
- **Limits:** one Mac, one session. The figures above are the receiver's view. The sender's gave 789 µs against 316 µs.

To repeat it: `python3 bench/bench.py build <dir>`, then `python3 bench/bench.py run <dir> <dir>/results.json`, with
`<dir>` outside this repo. `python3 bench/profile.py <dir>` shows where the time goes.

## What Blood 0.0.26 lacked

No compiler crash or wrong code turned up. These are the gaps the port ran into:

- **Windows:** the port doesn't build for it. `poll` isn't there on Windows, and Blood's Unix sockets always fail there
  with `ENOSYS`, so eta-tui can't reach a status server. Blood itself calls Windows experimental. The Rust version uses
  the `uds_windows` package.
- **No read timeout for a socket:** the one-second limit is written by hand around `poll` (`blood/link.blood`).
- **No widgets like ratatui's in `terminal`:** boxes, wrapped text, the gauge, the history graph and the layout are
  written in `blood/widgets.blood`, about 330 lines.
- **`ui.tokens.Area` holds 16-bit numbers,** so the port has its own rectangle.
- **`IoError` has no error number,** so messages that end in "(os error 2)" are put together by hand.
- **JSON error texts differ from serde's.** Only the case a user meets, an empty reply, is matched.
- **The in-memory test file system doesn't sort a folder's files,** though the real one does. The port sorts them itself.
- **Closures that capture can't be stored,** and character literals are accepted in some places and not in others. Both
  only cost some rewriting.
- **Terminal sequences:** `terminal` repeats characters and scrolls regions with sequences that not every terminal
  emulator knows. The Python emulator in `tools/parity.py` needed three added.

Two differences from the Rust version remain. Blood strips control characters from text it shows, and the file browser
remembers which entries are folders instead of asking again for each frame.
