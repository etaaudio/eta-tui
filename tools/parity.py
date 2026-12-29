#!/usr/bin/env python3
"""Checks that two eta-tui binaries show the same thing, against mock_status.py.

usage: python3 tools/parity.py <rust eta-tui> <blood eta-tui> [text|screen]

text:    the output, exit code and SVG (which holds every colour) of the one-frame views and the `group` command,
         byte for byte, over many statuses.
screen:  both run in a terminal at several sizes, get the same keys, and must show the same cells and colours after
         each one (needs `pip install pyte`). The history bars are left out: their number depends on when each started.
"""
import atexit, faulthandler, fcntl, itertools, json, multiprocessing, os, pty, select, shutil, signal, struct, subprocess, sys, tempfile, termios, time

# Crossterm reads NO_COLOR once. With it set, ratatui writes CSI ; m after bold, which resets the attribute.
os.environ.pop("NO_COLOR", None)
os.environ.pop("FORCE_COLOR", None)

# On macOS "play" runs `eta play`. A real one must never be reached from here: this one always fails.
STUB = tempfile.mkdtemp(prefix="eta-parity-stub-")
atexit.register(shutil.rmtree, STUB, ignore_errors=True)
with open(f"{STUB}/eta", "w") as f:
    f.write("#!/bin/sh\necho 'no eta in this comparison' >&2\nexit 1\n")
os.chmod(f"{STUB}/eta", 0o755)
os.environ["PATH"] = f"{STUB}:/usr/bin:/bin"

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIEWS = ["--once", "--once-pairing", "--once-outputs", "--once-buffer", "--once-cycle", "--once-group", "--once-picker"]
LONG = "A name far too long for any box it is shown in, with 漢字 and é in it"

RECEIVER = [
    {}, {"state": "IDLE", "stream": None}, {"state": "UNPAIRED", "peer": None}, {"state": "NO_DAC"}, {"state": "OPENING"}, {"state": None},
    {"sync": None}, {"sync": {"role": "leader", "lag_ns": 51200000, "slips": 0}}, {"sync": {"role": "follower", "slips": 9, "error_ns": -2500000}},
    {"verify": None}, {"verify": {"synced": True, "checked": 7, "mismatches": 2, "missing": 1}}, {"verify": {"synced": False}},
    {"arrival_us": {"p999": 760, "count": 9}}, {"arrival_us": {"count": 0}}, {"arrival_us": {"p999": 300, "count": 1}},
    {"name": LONG, "dac": {"name": LONG, "output": "simulated"}}, {"peer": {"name": "", "address": "02:00:00:00:00:07"}, "senders": [1, 2, 3]},
    {"buffer_ms": 12.5, "buffer_min_ms": 0.35, "stream": {"output_running": True, "buffered_ms": 3.25, "rate": 44100, "format": "S32_LE", "cycle_us": 3000}},
    {"buffer_ms": 0.35, "buffer_min_ms": 0.35, "stream": {"output_running": False, "buffered_ms": 900, "rate": 768000, "cycle_us": 125}},
    {"buffer_ms": 20, "stream": {"output_running": True, "buffered_ms": None, "rate": 88200, "format": "DSD_U32_BE", "played_pos": 88200000}},
    {"counters": {"gaps": 0, "underruns": 0, "late": 0}}, {"net": None, "uptime_s": 360000.9, "counters": None},
]
SENDER = [
    {}, {"player": None}, {"state": "READY", "player": None, "playing": False, "io_running": False}, {"state": "DISCOVERING", "paths": []},
    {"state": "DISCOVERING", "paired": False}, {"state": "PROBING"}, {"state": "CLOSING"}, {"state": "FAULT", "last_error": LONG},
    {"switched_from": "Beta-OS"}, {"notice": "Using ETA's default settings: 20 ms, 0.5 ms"}, {"sender_mode": "standby"}, {"sender_mode": "priority"},
    {"receiver": LONG, "dac": LONG}, {"source": "ETA speaker", "player": None, "driver": {"level_ms": 10.25, "silent": 0, "resyncs": 3}},
    {"player": {"state": "paused", "track": LONG + ".flac", "index": 0, "count": 1, "dsd_rate": 11289600, "dop": True}},
    {"player": {"track": "01 - Paper Lanterns.dsf", "index": 1, "count": 2, "dsd_rate": 3072000}, "wire_format": "DSD_U32_BE"},
    {"cycle_us": 3000, "cycle_setting_us": 3000, "buffer_ms": 20, "buffer_min_ms": 1, "rate": 768000}, {"cycle_us": 4000, "buffer_ms": 0.5, "level_ms": 0.4},
    {"cycle_us": 500, "cycle_setting_us": 500, "buffer_ms": 20, "ppm": -0.04, "rx": {"output_running": True, "arrival_us": [0, 0, 0]}},
    {"buffer_ms": 300, "cycle_setting_us": 4000, "packets_per_cycle": 3, "level_ms": 290.05, "ppm": None, "rx": None}, {"rate": 0, "player": None, "failover": True},
    {"auto_switch": True}, {"auto_switch": False, "rx_outputs": []}, {"group": [{"select": "den-rx", "role": "leader", "state": "STREAMING", "sync_error_us": 0}] * 3},
    {"group": [{"name": LONG, "role": "follower", "sync_error_us": -250.05, "slips": 12345678}, {"select": "attic", "role": "waiting", "state": "FAULT", "last_error": "busy"}]},
]


class Mock:
    def __init__(self, role, over=None, freeze="75"):
        self.dir = tempfile.mkdtemp(prefix="eta-parity-", dir="/tmp")
        self.path = f"{self.dir}/rx.sock"
        self.p = subprocess.Popen([sys.executable, f"{HERE}/mock_status.py", "--role", role, "--freeze", freeze, "--set", json.dumps(over or {}), self.path], stdout=subprocess.DEVNULL)
        while not os.path.exists(self.path):
            time.sleep(0.01)
        time.sleep(0.02)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.p.kill()
        self.p.wait()
        shutil.rmtree(self.dir)


def run(exe, args, **kw):
    r = subprocess.run([exe, *args], capture_output=True, timeout=20, **kw)
    return r.returncode, r.stdout, r.stderr


def text(bins):
    n, bad = 0, 0

    def same(what, results):
        nonlocal n, bad
        n += 1
        if results[0] != results[1]:
            bad += 1
            print(f"DIFFERENT: {what}")
            for a, b in itertools.zip_longest(*[b"\n".join(map(lambda x: str(x).encode() if isinstance(x, int) else x, r)).splitlines() for r in results]):
                if a != b:
                    print(f"  rust  {(a or b'').decode(errors='replace')[:300]}\n  blood {(b or b'').decode(errors='replace')[:300]}")

    with tempfile.TemporaryDirectory() as d:
        for role, statuses in (("receiver", RECEIVER), ("sender", SENDER)):
            for over in statuses:
                with Mock(role, over) as m:
                    for view in VIEWS:
                        out = []
                        for exe in bins:
                            r = run(exe, ["--socket", m.path, view])
                            svg = f"{d}/frame.svg"
                            run(exe, ["--socket", m.path, view, "--svg", svg])
                            out.append((*r, open(svg, "rb").read()))
                        same(f"{role} {json.dumps(over)[:120]} {view}", out)
                    same(f"{role} {json.dumps(over)[:120]} group", [run(e, ["--socket", m.path, "group"]) for e in bins])
        for args in (["group", "den-rx, eta-rx"], ["group", "den-rx,eta-rx"], ["group", "--off"], ["group", "solo"], ["--once", "--once-group", "--once-buffer"], ["--wait", "0.5", "--once"]):
            with Mock("sender") as m:
                same(" ".join(args), [run(e, ["--socket", m.path, *args]) for e in bins])
        for args in (["--what"], ["--socket"], ["--wait", "x"], ["play"], ["--socket", "/nowhere/eta.sock", "--once"], ["--socket", "/nowhere/eta.sock", "group"], ["--socket", "/nowhere/etad.sock", "play", d]):
            same(" ".join(args).replace(d, "<empty folder>"), [run(e, args) for e in bins])
    print(f"text: {n} compared, {bad} different", flush=True)
    return bad


NAMES = {"black": 0, "red": 1, "green": 2, "brown": 3, "blue": 4, "magenta": 5, "cyan": 6, "white": 7,
         "brightblack": 8, "brightred": 9, "brightgreen": 10, "brightbrown": 11, "brightyellow": 11, "brightblue": 12, "brightmagenta": 13, "brightcyan": 14, "brightwhite": 15}


def emulator(cols, rows):
    """pyte, plus the sequences Blood's `terminal` sends that it lacks: REP (`CSI n b`, the last character n times
    more), SU and SD (`CSI n S` and `CSI n T`, scroll the region)."""
    import pyte

    class Screen(pyte.Screen):
        last = " "

        def draw(self, data):
            self.last = data[-1:] or self.last
            super().draw(data)

        def repeat(self, n=1, **_):
            super().draw(self.last * max(n, 1))

        def scroll(self, move, n):
            x, y = self.cursor.x, self.cursor.y
            self.cursor.y = self.margins.top if self.margins else 0
            move(max(n, 1))
            self.cursor.x, self.cursor.y = x, y

        def scroll_up(self, n=1, **_):
            self.scroll(self.delete_lines, n)

        def scroll_down(self, n=1, **_):
            self.scroll(self.insert_lines, n)

    class Stream(pyte.ByteStream):
        csi = {**pyte.ByteStream.csi, "b": "repeat", "S": "scroll_up", "T": "scroll_down"}
        events = pyte.ByteStream.events | {"repeat", "scroll_up", "scroll_down"}

    s = Screen(cols, rows)
    return s, Stream(s)


class Term:
    """An eta-tui in a terminal of its own, with its own mock server."""

    def __init__(self, exe, role, cols, rows, over, env):
        self.mock = Mock(role, over)
        self.screen, self.stream = emulator(cols, rows)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            time.sleep(0.05)   # until the size is set
            os.chdir(self.mock.dir)   # both show the same socket path
            os.execve(exe, [exe, "--socket", "rx.sock"], {**os.environ, "TERM": "xterm-256color", **env})
        # Else the other program of the pair holds this terminal open, and on macOS a killed one stays until it closes.
        os.set_inheritable(self.fd, False)
        self.resize(cols, rows)

    def resize(self, cols, rows):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.screen.resize(rows, cols)

    def pump(self, s):
        end = time.monotonic() + s
        while (left := end - time.monotonic()) > 0:
            if select.select([self.fd], [], [], left)[0]:
                try:
                    self.stream.feed(os.read(self.fd, 65536))
                except OSError:
                    return

    def cells(self):
        from pyte.graphics import FG_BG_256
        index = {c: i for i, c in reversed(list(enumerate(FG_BG_256)))}

        def color(c):
            return NAMES.get(c, index.get(c, c))
        out = []
        for y in range(self.screen.lines):
            row = []
            for x in range(self.screen.columns):
                c = self.screen.buffer[y][x]
                fg = color(c.fg)
                if c.data == " " or fg == 6 and c.data in "▁▂▃▄▅▆▇█":
                    row.append((" ", None, color(c.bg), False))
                else:
                    row.append((c.data, fg, color(c.bg), c.bold))
            out.append(row)
        return out

    def end(self):
        # Closed before the wait: on macOS a killed program stays while its output is unread.
        os.kill(self.pid, signal.SIGKILL)
        os.close(self.fd)
        os.waitpid(self.pid, 0)
        self.mock.__exit__()


UP, DOWN, RIGHT, LEFT = "\x1b[A", "\x1b[B", "\x1b[C", "\x1b[D"
SENDER_KEYS = ["d", DOWN, "\r", "c", DOWN, UP, "\x1b", "b", DOWN, RIGHT, LEFT, "q", "o", DOWN, " ", " ", "\x1b", "i", DOWN, DOWN, "\r", "n", "\x1b",
               "p", DOWN, "\r", "n", DOWN, "\r", "u", "n", "\x1b", "g", DOWN, " ", "\r", "g", "\x1b", " ", ">", LEFT, "s", "f", DOWN, "\r", "\x7f", "\x1b", "u", "y"]
RECEIVER_KEYS = ["o", DOWN, "\r", "b", UP, "\r", "p", "\r", "n", DOWN, "\r", "y", DOWN, "\r", "\x1b", "u", "y", "i", "x"]


def show(cells):
    return "\n".join("".join(c[0] for c in row).rstrip() for row in cells)


def screen(bins):
    with tempfile.TemporaryDirectory() as home:
        for f in ("Atlas of Small Rooms/01 - Paper Lanterns.flac", "Atlas of Small Rooms/02 - Blue Shift.flac", "Ultramarine/notes.txt", "loose.wav", ".hidden.flac"):
            os.makedirs(os.path.dirname(f"{home}/Music/{f}"), exist_ok=True)
            open(f"{home}/Music/{f}", "w").close()
        runs = [("sender", c, r, {}, SENDER_KEYS, {}) for c, r in ((110, 30), (80, 24), (140, 50))] + [("receiver", c, r, {}, RECEIVER_KEYS, {}) for c, r in ((110, 24), (80, 24))]
        runs += [(role, c, r, over, ["p", "\x1b", "b"], {}) for role in ("sender", "receiver") for over in ({}, {"last_error": "busy: another sender has it"})
                 for c, r in ((40, 12), (60, 15), (20, 6), (200, 60), (79, 17), (97, 21))]
        runs += [("sender", 100, 24, {}, ["b"], {"COLORTERM": "truecolor"}), ("sender", 100, 24, {"player": {"track": LONG, "index": 0, "count": 1}}, ["resize", "resize"], {})]
        with multiprocessing.get_context("spawn").Pool(min(8, 2 * os.cpu_count())) as pool:
            results = pool.starmap_async(one_screen, [(bins, home, *r) for r in runs], chunksize=1).get(240)
    n, bad = sum(r[0] for r in results), sum(r[1] for r in results)
    print(f"screen: {len(runs)} terminals, {n} screens compared, {bad} different", flush=True)
    return bad


def one_screen(bins, home, role, cols, rows, over, keys, env):
    faulthandler.dump_traceback_later(60, exit=True)   # stuck: say where
    n, bad = 0, 0
    pair = [Term(e, role, cols, rows, over, {"HOME": home, **env}) for e in bins]
    try:
        for k in ["", *keys]:
            for t in pair:
                if k == "resize":
                    t.resize(cols - 13 * (1 + n % 2), rows - 3 * (n % 2))
                elif k:
                    os.write(t.fd, k.encode())
                t.pump(0.06)
            end = time.monotonic() + 3
            time.sleep(0.1)
            while True:
                for t in pair:
                    t.pump(0.05)
                a, b = (t.cells() for t in pair)
                if a == b and any(c[0] != " " for row in a for c in row) or time.monotonic() > end:
                    break
            n += 1
            if a != b:
                bad += 1
                at = next((x, y) for y, (r, s) in enumerate(zip(a, b)) for x, (c, d) in enumerate(zip(r, s)) if c != d)
                print(f"DIFFERENT: {role} {cols}x{rows} {over} after {k!r}, first at {at}: rust {a[at[1]][at[0]]} blood {b[at[1]][at[0]]}\n--- rust\n{show(a)}\n--- blood\n{show(b)}")
                break
    finally:
        for t in pair:
            t.end()
        faulthandler.cancel_dump_traceback_later()
    return n, bad


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    bins = [os.path.abspath(p) for p in sys.argv[1:3]]
    faulthandler.dump_traceback_later(300, exit=True)
    which = sys.argv[3:] or ["text", "screen"]
    sys.exit(1 if sum({"text": text, "screen": screen}[w](bins) for w in which) else 0)
