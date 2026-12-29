# eta-tui in Blood

An experiment: `eta-tui`, the terminal status view for eta-rx, etad and eta-send, ported from Rust to
[Blood](https://github.com/anomalyco/blood) 0.0.26 to see what that gains. The results are in [BENCHMARKS.md](BENCHMARKS.md).

- `rust/`: the original (ratatui), unchanged.
- `blood/`: the port. `cd blood && blood test && blood build -o eta-tui`
- `mock_status.py`: a fake status server for both, `python3 mock_status.py --role sender /tmp/eta.sock`, then
  `eta-tui --socket /tmp/eta.sock`.
- `tools/parity.py`: checks that both show the same, cell by cell and colour by colour.
- `bench/`: the benchmark, and a profile of where each side spends its time.
