#!/usr/bin/env python3
"""Shows where each side spends its time while it draws many updates: builds with symbols, sampled. Not a measurement.

usage: python3 bench/profile.py <dir>   the folder `bench.py build` filled; macOS (`sample`) or Linux (`valgrind`)
"""
import os, re, subprocess, sys, time

import bench


def main(d):
    src = f"{d}/src"
    bench.sh(["cargo", "build", "--release", "--offline", "--quiet"], f"{src}/rust", CARGO_TARGET_DIR=f"{d}/rs", CARGO_PROFILE_RELEASE_STRIP="false")
    bench.sh(["blood", "build", "--symbols", "-o", f"{d}/blood-symbols"], f"{src}/blood")
    for exe in (f"{d}/rs/release/eta-tui", f"{d}/blood-symbols"):
        m = bench.Mock("--role", "receiver", "--count")
        print(f"\n== {exe}", flush=True)
        if bench.MAC:
            s = bench.Shown(exe, m.path)
            time.sleep(1)
            subprocess.run(["sample", str(s.p.pid), "5", "1", "-mayDie", "-file", f"{d}/sample.txt"], capture_output=True)
            text = open(f"{d}/sample.txt").read()
            graph, _, rest = text.partition("Total number in stack")
            for line in graph.splitlines():
                n = re.match(r"^[ +!:|]*(\d+) ", line)
                if n and int(n[1]) >= 25:
                    print(line[:170])
            print("\n".join(l[:150] for l in rest.split("Binary Images")[0].splitlines()[:75]))
            s.quit()
            m.stop()
        else:
            with open(f"{d}/counted", "w") as f:
                f.write(f'#!/bin/sh\nexec valgrind --tool=callgrind --callgrind-out-file={d}/callgrind --log-file=/dev/null {exe} "$@"\n')
            os.chmod(f"{d}/counted", 0o755)
            s = bench.Shown(f"{d}/counted", m.path)
            time.sleep(12)
            s.quit()
            updates = len(m.stop())
            text = subprocess.run(["callgrind_annotate", f"{d}/callgrind"], capture_output=True, text=True).stdout
            total = int(re.search(r"([\d,]+) \(100.0%\)  PROGRAM TOTALS", text)[1].replace(",", ""))
            print(f"{total / updates:,.0f} instructions for each of {updates} updates, the program's own (not the kernel's)")
            print("\n".join(l[:200] for l in text.partition("file:function")[2].splitlines()[:20]))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(os.path.abspath(sys.argv[1]))
