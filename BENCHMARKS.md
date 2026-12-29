# Blood against Rust

**Verdict: on this Linux VM, Blood uses about 37% less CPU per status update than Rust.** A user still would not notice.
At five updates a second, Rust uses 0.35% of one core and Blood 0.24%. Most of the gain is in drawing, not in the
language. That does not justify moving eta-tui to a pre-alpha language.

The numbers below are from one quiet run on 29 Dec 2026. They replace the earlier Linux table, which came from a
different machine. The macOS table is the earlier M1 run. It was not repeated here.

## Results on Linux x86-64

Median, with the lowest and highest run in brackets. Smaller is better everywhere.

| | Rust | Blood | Difference |
|---|---|---|---|
| CPU time per update, many updates | 744 µs (721–769) | 471 µs (458–502) | 37% less |
| Status reply to drawn frame, median | 868 µs (746–927) | 561 µs (488–681) | 35% less |
| Status reply to drawn frame, 99th percentile | 6.7 ms (5.3–8.9) | 6.4 ms (3.6–8.0) | ranges overlap |
| CPU while idle, of one core | 0.35% (0.31–0.36) | 0.24% (0.22–0.24) | 32% less |
| Resident memory, idle | 3.69 MB (3.63–3.72) | 3.17 MB (3.15–3.17) | 14% less |
| Start to exit, `--once` | 4.67 ms (3.50–10.82) | 3.24 ms (2.43–6.13) | 1.4 ms less |
| Start to first frame | 5.28 ms (3.46–7.54) | 3.97 ms (2.65–6.35) | 1.3 ms less |
| Binary size, stripped | 1.23 MB | 1.30 MB | 6% larger |
| Build from scratch | 28.4 s (27.7–31.2) | 17.3 s (16.5–19.5) | 39% less |
| Build after changing one string | 6.53 s (6.24–6.84) | 1.55 s (1.52–1.64) | 76% less |

Runs per side: 100 for start to exit, 30 for start to first frame, 5 for the rest.

`/usr/bin/true` took 1.35 ms (0.84–3.80) to start and exit. That leaves about 3.3 ms for Rust and 1.9 ms for Blood
after process start.

## Why the numbers are what they are

**CPU per update.** Fetching and parsing the status costs 290 µs (283–301) for Rust and 255 µs (249–267) for Blood,
measured with `--wait`, which draws nothing. The rest is drawing: about 453 µs for Rust and 216 µs for Blood.

A Callgrind profile, run separately from the timed measurement, counted 1.86 M instructions per update for Rust and
0.40 M for Blood. Rust spends 21% of its own instructions in ratatui `Buffer::diff`, and more in the iterator and
Unicode width work that diff calls. Blood spends its time in `terminal` cell writes and row damage marks.

**Frame time** follows that CPU time. The 99th percentile is several milliseconds on both sides. On this VM a 5 ms
poll is close to that tail, so some updates have no terminal write inside their own window. The median miss count
was 6 for Rust and 8 for Blood, out of about 700 updates in a 5 s window.

**Idle CPU.** Idle means the program stays open, asks for status, and draws five times a second. Each idle update
costs 704 µs for Rust and 475 µs for Blood.

**Memory.** Both stay under 4 MB resident. Blood is about 0.5 MB smaller. Linux reports resident size only.

**Start.** Blood reaches the first frame about 1.3 ms sooner. Both times include the mock status server.

**Binary size.** Blood's binary carries its runtime, JSON, Unicode, and terminal code. Link-time optimisation takes
Rust from 1.23 MB to 1.06 MB and leaves Blood at 1.31 MB.

**Build time.** Cargo compiles eta-tui's dependency tree. Blood compiles two packages and the used standard library.
Downloads are not timed.

## Checklist

The claim under test: Blood draws a status update with less CPU than Rust on this Linux VM, and a user would not
notice the idle difference.

1. **Limiter.** Drawing. Poll-only CPU is close on both sides. Callgrind puts the extra Rust work in buffer diff and
   Unicode width. Blood's hot path is cell writes.
2. **Tuning.** Both sides are release builds. The shipped binaries are the ones timed. LTO variants are in
   `results.json` from the same run. They do not change the verdict.
3. **Limits.** 744 µs and 471 µs per update sit well under the 5 ms poll. Idle CPU under 0.4% of one core matches
   five updates a second times those costs.
4. **Errors.** A run stops if the status screen is missing. High-rate runs record updates with no frame in their
   window. The timed run finished. Some windows missed a frame, as the frame-time note says.
5. **Repeatability.** Sides alternate. Medians and ranges are in the table. The CPU gap is larger than the run-to-run
   spread. The p99 frame-time gap is not.
6. **Relevance.** The path a user waits on is idle drawing at five updates a second, plus start to first frame.
   Both stay in the same few milliseconds or tenths of a percent of one core.
7. **Work happened.** The mock changes a counter every reply, so each update draws a new screen. The harness checks
   for the status screen and counts updates.

The verdict is that Blood is faster on this VM for CPU, frame time median, memory, and start. The p99 frame time is
inconclusive. Nobody using the default 200 ms poll would see the CPU gap.

## Results on macOS arm64

These figures are from the earlier M1 run. The Mac was in use. Load average was 18.8 at the start and 4.8 at the
end, on 8 cores. They were not remeasured in this change.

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

## How it was measured

- **This Linux run:** 4-core Intel Xeon VM, Linux 6.12, rustc 1.85.0, Blood 0.0.26. Load average 0.50 before and
  0.19 after. `NO_COLOR` was unset. Crossterm treats that variable as a reason to emit `CSI ; m`, which resets bold.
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

- **Windows:** the port does not build for it. `poll` is missing on Windows, and Blood's Unix sockets fail there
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
