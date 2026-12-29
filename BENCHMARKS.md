# Blood against Rust

**Verdict: on this hosted Ubuntu runner, Blood uses about 62% less CPU per status update than Rust.** A user still would not notice.
At five updates a second, Rust uses 0.17% of one core and Blood 0.11%. Most of the gain is in drawing.

The Linux numbers are from [run 52637586918](https://github.com/etaaudio/eta-tui/actions/runs/52637586918) on `ubuntu-latest`, 29 Dec 2026.
Rust release builds had overflow checks on, matching Blood 0.0.26. Load average was 3.29 before the run and 0.02 after, on 4 cores.
Sides alternated. The macOS table is the earlier M1 run. Intel Macs ship the Rust copy of eta-tui, and Blood is not built for macOS x86_64.

## Results on Linux x86-64

Median, with the lowest and highest run in brackets. Smaller is better everywhere.

| | Rust | Blood | Difference |
|---|---|---|---|
| CPU time per update, many updates | 149 µs (146 to 152) | 57 µs (52 to 58) | 62% less |
| Status reply to drawn frame, median | 171 µs (163 to 181) | 89 µs (86 to 169) | 48% less |
| Status reply to drawn frame, 99th percentile | 413 µs (363 to 446) | 302 µs (285 to 402) | ranges overlap |
| CPU while idle, of one core | 0.17% (0.17 to 0.18) | 0.11% (0.10 to 0.12) | 36% less |
| Resident memory, idle | 3.98 MB (3.85 to 4.03) | 3.17 MB (3.15 to 3.17) | 20% less |
| Start to exit, `--once` | 1.33 ms (1.25 to 1.60) | 0.81 ms (0.74 to 0.98) | 0.52 ms less |
| Start to first frame | 1.48 ms (1.38 to 1.70) | 1.01 ms (0.92 to 1.15) | 0.47 ms less |
| Binary size, stripped | 1.25 MB | 1.23 MB | 1% smaller |
| Build from scratch | 12.3 s (12.2 to 12.7) | 7.3 s (7.3 to 7.5) | 40% less |
| Build after changing one string | 2.39 s (2.39 to 2.42) | 0.44 s (0.43 to 0.44) | 82% less |

Runs per side: 100 for start to exit, 30 for start to first frame, 5 for the rest.

`/usr/bin/true` took 0.48 ms (0.41 to 0.60) to start and exit. That leaves about 0.85 ms for Rust and 0.33 ms for Blood
after process start.

## Results on Windows x86-64

Blood can't build eta-tui: poll is unavailable on Windows.

## Why the numbers are what they are

**CPU per update.** Fetching and parsing the status costs 42 µs (35 to 50) for Rust and 31 µs (28 to 39) for Blood,
measured with `--wait`, which draws nothing. The rest is drawing: about 107 µs for Rust and 27 µs for Blood.

A Callgrind profile, run separately from the timed measurement, counted 1.85 M instructions per update for Rust and
0.40 M for Blood.

**Frame time** follows that CPU time. The 99th percentile ranges overlap, so that row is inconclusive.
Every high-rate update in this run had a frame in its window.

**Idle CPU.** Idle means the program stays open, asks for status, and draws five times a second. Each idle update
costs 348 µs for Rust and 222 µs for Blood.

**Memory.** Both stay under 4 MB resident. Blood is about 0.8 MB smaller. Linux reports resident size only.

**Start.** Blood reaches the first frame about 0.47 ms sooner. Both times include the mock status server.

**Binary size.** Blood's binary carries its runtime, JSON, Unicode, and terminal code. Link-time optimisation takes
Rust from 1.25 MB to 1.07 MB and leaves Blood at 1.27 MB.

**Build time.** Cargo compiles eta-tui's dependency tree. Blood compiles two packages and the used standard library.
Downloads are not timed.

## Checklist

The claim under test: Blood draws a status update with less CPU than Rust on this hosted Ubuntu runner, and a user would not
notice the idle difference.

1. **Limiter.** Drawing. Poll-only CPU is closer than the full update. Callgrind counts fewer instructions on the Blood side.
2. **Tuning.** Both sides are release builds with overflow checks on. The shipped binaries are the ones timed. LTO variants are in
   the run artifact. They do not change the verdict.
3. **Limits.** 149 µs and 57 µs per update sit well under the 5 ms poll. Idle CPU under 0.2% of one core matches
   five updates a second times those costs.
4. **Errors.** A run stops if the status screen is missing. High-rate runs record updates with no frame in their
   window. The timed run finished with no missed frames.
5. **Repeatability.** Sides alternate. Medians and ranges are in the table. The CPU gap is larger than the run-to-run
   spread. The p99 frame-time gap is not.
6. **Relevance.** The path a user waits on is idle drawing at five updates a second, plus start to first frame.
   Both stay in the same few milliseconds or tenths of a percent of one core.
7. **Work happened.** The mock changes a counter every reply, so each update draws a new screen. The harness checks
   for the status screen and counts updates.

The verdict is that Blood is faster on this runner for CPU, frame time median, memory, and start. The p99 frame time is
inconclusive. Nobody using the default 200 ms poll would see the CPU gap. The runner was busy when the job started.

## Results on macOS arm64

These figures are from the earlier M1 run. The Mac was in use. Load average was 18.8 at the start and 4.8 at the
end, on 8 cores. They were not remeasured in this change. Apple Silicon is a supported Blood host. Intel Mac is not.

| | Rust | Blood | Difference |
|---|---|---|---|
| CPU time per update, many updates | 749 µs (718 to 794) | 299 µs (281 to 335) | 60% less |
| Instructions per update | 2.45 M (2.43 to 2.47) | 0.51 M (0.51 to 0.52) | 79% fewer |
| Status reply to drawn frame, median | 659 µs (619 to 674) | 230 µs (215 to 251) | 65% less |
| Status reply to drawn frame, 99th percentile | 3.1 ms (1.8 to 4.7) | 1.0 ms (0.7 to 1.7) | less; very noisy |
| CPU while idle, of one core | 0.38% (0.37 to 0.42) | 0.18% (0.15 to 0.20) | 53% less |
| Memory footprint, idle | 2.29 MB (2.28 to 2.34) | 1.51 MB (1.49 to 1.51) | 34% less |
| Resident memory (RSS), idle | 2.75 MB (2.70 to 2.82) | 2.23 MB (2.00 to 2.83) | too noisy to call |
| Start to exit, `--once` | 3.4 ms (2.8 to 8.2) | 3.0 ms (2.4 to 5.9) | 0.4 ms, ranges overlap |
| Start to first frame | 4.5 ms (4.0 to 7.2) | 4.1 ms (3.6 to 14.4) | 0.5 ms, ranges overlap |
| Binary size, stripped | 1.08 MB | 1.20 MB | 11% larger |
| Build from scratch | 12.6 s (10.3 to 14.6) | 6.0 s (4.6 to 6.1) | 52% less |
| Build after changing one string | 2.3 s (2.1 to 2.5) | 0.61 s (0.57 to 0.71) | 73% less |

## How it was measured

- **This Linux run:** GitHub-hosted `ubuntu-latest`, 4 cores, Linux 7.0, rustc 1.85.0, Blood 0.0.26. Rust overflow checks were on.
  Load average 3.29 before and 0.02 after. `NO_COLOR` was unset. Crossterm treats that variable as a reason to emit `CSI ; m`, which resets bold.
- **Work:** both read `mock_status.py` and draw on a 110 x 30 terminal. In the high-rate test they ask every 5 ms
  instead of every 200 ms. That is the only source change. Each update shows a new number, because Blood writes
  nothing when the screen stays the same.
- **Same output:** `tools/parity.py` compared 389 one-frame outputs and 291 live screens, with 0 differences, after
  `NO_COLOR` was unset.
- **Repeat:** `python3 bench/bench.py build <dir>`, then `python3 bench/bench.py run <dir> <dir>/results.json`,
  with `<dir>` outside this repo. `python3 bench/profile.py <dir>` shows where the time goes. Unset `NO_COLOR`
  first.

## What Blood 0.0.26 lacked

No compiler crash or wrong code turned up. These are the gaps the port ran into:

- **Windows:** Blood can't build eta-tui: poll is unavailable on Windows. Blood's Unix sockets also fail there
  with `ENOSYS`. The Rust version uses the `uds_windows` package.
- **No read timeout for a socket:** the one-second limit is written by hand around `poll` (`blood/link.blood`).
- **No widgets like ratatui's in `terminal`:** boxes, wrapped text, the gauge, the history graph and the layout are
  written in `blood/widgets.blood`.
- **`ui.tokens.Area` holds 16-bit numbers,** so the port has its own rectangle.
- **`IoError` has no error number,** so messages that end in "(os error 2)" are put together by hand.
- **JSON error texts differ from serde's.** Only the empty-reply case a user meets is matched.
- **The in-memory test file system does not sort a folder's files,** though the real one does. The port sorts them.
- **Closures that capture cannot be stored,** and character literals are accepted in some places and not in others.
- **Terminal sequences:** `terminal` repeats characters and scrolls regions with sequences that not every terminal
  emulator knows. The Python emulator in `tools/parity.py` needed three added.

Two differences from the Rust version remain. Blood strips control characters from text it shows, and the file
browser remembers which entries are folders instead of asking again for each frame.
