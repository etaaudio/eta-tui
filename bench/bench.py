#!/usr/bin/env python3
"""Measures the Rust eta-tui against the Blood one, both fed by mock_status.py.

usage: python3 bench/bench.py build <dir> [rounds]         build every variant into <dir>, and time the builds;
                                                            <dir> outside the repo, as Blood's cache must be
       python3 bench/bench.py run <dir> <out.json> [scale]  measure them; scale 0.1 is a quick look

Variants: `rust` and `blood` are the shipped builds. `rust-lto` and `blood-lto` turn on what each compiler still offers.
A `-fast` binary asks for the status every 5 ms, not every 200 ms: one constant, changed in a copy of the source.
Sides alternate, run by run. A run that drew too few updates, or showed an error screen, stops the benchmark.
"""
import ctypes, fcntl, json, os, platform, pty, re, select, shutil, signal, statistics, struct, subprocess, sys, tempfile, termios, threading, time
from concurrent.futures import ThreadPoolExecutor

# Crossterm reads NO_COLOR once. With it set, ratatui writes CSI ; m after bold, which resets the attribute.
os.environ.pop("NO_COLOR", None)
os.environ.pop("FORCE_COLOR", None)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = sys.platform == "darwin"
SIDES = ["rust", "blood", "rust-lto", "blood-lto"]
FAST_MS = 5
COLS, ROWS = 110, 30


# Building

def sh(cmd, cwd, **env):
    t = time.perf_counter()
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"{' '.join(cmd)}\n{r.stdout}{r.stderr}")
    return time.perf_counter() - t


def edit(path, old, new):
    text = open(path).read()
    if text.count(old) != 1:
        sys.exit(f"{path}: expected one {old!r}, found {text.count(old)}")
    open(path, "w").write(text.replace(old, new))


RUST_LTO = {"CARGO_PROFILE_RELEASE_LTO": "fat", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "1", "CARGO_PROFILE_RELEASE_PANIC": "abort"}


def build(out, rounds):
    out = os.path.abspath(out)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    src = f"{out}/src"
    for side in ("rust", "blood"):
        shutil.copytree(f"{HERE}/{side}", f"{src}/{side}", ignore=shutil.ignore_patterns("target", ".blood*"))
    rust, blood = f"{src}/rust", f"{src}/blood"

    def cargo(target, **env):
        return sh(["cargo", "build", "--release", "--offline", "--quiet"], rust, CARGO_TARGET_DIR=target, **env)

    def bloodc(exe, cache, *flags):
        return sh(["blood", "build", "-o", exe, *flags], blood, BLOOD_CACHE_DIR=cache, BLOOD_PKG_CACHE=f"{out}/pkgs")

    times = {k: [] for k in ("rust cold", "blood cold", "rust edit", "blood edit")}
    sh(["cargo", "fetch", "--quiet"], rust)
    bloodc(f"{out}/warm", f"{out}/bc")   # downloads are not timed
    for i in range(rounds):
        for d in (f"{out}/rt", f"{out}/bc"):
            shutil.rmtree(d, ignore_errors=True)
        times["rust cold"].append(cargo(f"{out}/rt"))
        times["blood cold"].append(bloodc(f"{out}/blood", f"{out}/bc"))
    for i in range(rounds):   # one changed string
        for f in (f"{rust}/src/main.rs", f"{blood}/view.blood"):
            edit(f, f"Retrying{'!' * i}.", f"Retrying{'!' * (i + 1)}.")
        times["rust edit"].append(cargo(f"{out}/rt"))
        times["blood edit"].append(bloodc(f"{out}/edited", f"{out}/bc"))
        for exe in (f"{out}/edited", f"{out}/rt/release/eta-tui"):
            assert f"Retrying{'!' * (i + 1)}.".encode() in open(exe, "rb").read(), "the edit is not in the build"
    for f in (f"{rust}/src/main.rs", f"{blood}/view.blood"):
        edit(f, f"Retrying{'!' * rounds}.", "Retrying.")

    # The rest isn't timed: both compilers at once.
    def rust_builds(suffix):
        cargo(f"{out}/rt")
        shutil.copy(f"{out}/rt/release/eta-tui", f"{out}/rust{suffix}")
        cargo(f"{out}/rl", **RUST_LTO)
        shutil.copy(f"{out}/rl/release/eta-tui", f"{out}/rust-lto{suffix}")

    def blood_builds(suffix):
        bloodc(f"{out}/blood{suffix}", f"{out}/bc")
        bloodc(f"{out}/blood-lto{suffix}", f"{out}/bc", "--lto", "thin")

    def both(suffix):
        with ThreadPoolExecutor() as pool:
            for job in [pool.submit(f, suffix) for f in (rust_builds, blood_builds)]:
                job.result()

    both("")

    edit(f"{rust}/src/main.rs", "const POLL: Duration = Duration::from_millis(200);", f"const POLL: Duration = Duration::from_millis({FAST_MS});")
    edit(f"{blood}/app.blood", "pub const POLL_NS: u64 = 200_000_000", f"pub const POLL_NS: u64 = {FAST_MS}_000_000")
    both("-fast")
    json.dump(times, open(f"{out}/build.json", "w"))
    print(json.dumps({k: spread(v) for k, v in times.items()}, indent=1))


# What the kernel counted for a process: CPU ns, resident bytes, footprint, instructions, idle wakeups

if MAC:
    libc = ctypes.CDLL(None)
    tb = (ctypes.c_uint32 * 2)()
    libc.mach_timebase_info(tb)

    def usage(pid):
        class Info(ctypes.Structure):
            _fields_ = [("uuid", ctypes.c_uint8 * 16), ("v", ctypes.c_uint64 * 64)]
        i = Info()
        if libc.proc_pid_rusage(pid, 4, ctypes.byref(i)):
            raise ProcessLookupError(pid)
        return {"cpu": (i.v[0] + i.v[1]) * tb[0] // tb[1], "sys": i.v[1] * tb[0] // tb[1], "rss": i.v[6], "footprint": i.v[7], "instructions": i.v[29], "wakeups": i.v[2] + i.v[3]}
else:
    def usage(pid):
        rss = int(open(f"/proc/{pid}/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        sw = re.search(r"^voluntary_ctxt_switches:\s*(\d+)", open(f"/proc/{pid}/status").read(), re.M)
        return {"cpu": int(open(f"/proc/{pid}/schedstat").read().split()[0]), "sys": 0, "rss": rss, "footprint": 0, "instructions": 0, "wakeups": int(sw[1])}


# Running

class Mock:
    def __init__(self, *args):
        self.dir = tempfile.mkdtemp(prefix="eta-", dir="/tmp")
        self.path = f"{self.dir}/s"
        self.p = subprocess.Popen([sys.executable, f"{HERE}/mock_status.py", "--stamps", f"{self.dir}/stamps", *args, self.path], stdout=subprocess.DEVNULL)
        while not os.path.exists(self.path):
            time.sleep(0.01)
        time.sleep(0.05)

    def stop(self):
        """The time of every status reply, in ns."""
        self.p.send_signal(signal.SIGTERM)
        self.p.wait()
        stamps = [int(x) for x in open(f"{self.dir}/stamps")]
        shutil.rmtree(self.dir)
        return stamps


class Shown:
    """The program in a terminal, everything it writes read at once and noted with its time."""

    def __init__(self, exe, sock):
        self.reads = []
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        self.fd = master
        self.start = time.monotonic_ns()
        self.p = subprocess.Popen([exe, "--socket", sock], stdin=slave, stdout=slave, stderr=slave, start_new_session=True, env={**os.environ, "TERM": "xterm-256color"})
        os.close(slave)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        while True:
            try:
                b = os.read(self.fd, 65536)
            except OSError:
                return
            if not b:
                return
            self.reads.append((time.monotonic_ns(), b))

    def quit(self):
        os.write(self.fd, b"q")
        if self.p.wait(5):
            sys.exit(f"exit code {self.p.returncode}")
        out = b"".join(b for _, b in self.reads)
        if b"not connected" in out or "STREAMING" not in out.decode(errors="replace") and "IDLE" not in out.decode(errors="replace"):
            sys.exit(f"not the status screen: {out[-2000:]!r}")


def window(exe, sock, seconds, settle):
    s = Shown(exe, sock)
    time.sleep(settle)
    a, t0 = usage(s.p.pid), time.monotonic_ns()
    time.sleep(seconds)
    b, t1 = usage(s.p.pid), time.monotonic_ns()
    s.quit()
    return s, t0, t1, a, b


def measure_fast(exe, seconds, role):
    """Many updates a second. Per update: CPU time, bytes written, and the time from the reply to the drawn screen."""
    m = Mock("--role", role, "--count")
    s, t0, t1, a, b = window(exe, m.path, seconds, 1)
    stamps = m.stop()
    asked = [t for t in stamps if t0 <= t < t1]
    n = len(asked)
    delay, i, nothing = [], 0, 0
    ends = asked[1:] + [t1]
    for t, end in zip(asked, ends):
        while i < len(s.reads) and s.reads[i][0] < t:
            i += 1
        last = None
        while i < len(s.reads) and s.reads[i][0] < end:   # a frame may come in several reads
            last = s.reads[i][0]
            i += 1
        if last is None:
            nothing += 1
        else:
            delay.append(last - t)
    if n < 0.4 * seconds * 1000 / FAST_MS:
        sys.exit(f"{exe}: {n} updates in {seconds} s, {nothing} without a frame")
    # A 5 ms poll is shorter than this VM's p99 frame time, so a few updates land in the next window.
    # Count those misses. Stop only when drawing mostly did not happen.
    if nothing > 0.10 * n:
        sys.exit(f"{exe}: {n} updates in {seconds} s, {nothing} without a frame")
    if nothing > 0.02 * n:
        print(f"{exe}: {nothing} of {n} updates had no frame in their window", flush=True)
    delay.sort()
    wrote = sum(len(x) for t, x in s.reads if t0 <= t < t1)
    return {"updates/s": n / (t1 - t0) * 1e9, "no frame": nothing, "cpu us/update": (b["cpu"] - a["cpu"]) / n / 1000, "system us/update": (b["sys"] - a["sys"]) / n / 1000,
            "instructions/update": (b["instructions"] - a["instructions"]) / n, "bytes/update": wrote / n,
            "frame us p50": delay[len(delay) // 2] / 1000, "frame us p99": delay[len(delay) * 99 // 100] / 1000,
            "rss MB": b["rss"] / 1e6, "footprint MB": b["footprint"] / 1e6}


def measure_poll_only(exe, seconds):
    """The same updates without a screen (`--wait`): the socket and the JSON alone."""
    m = Mock("--role", "receiver", "--count")
    p = subprocess.Popen([exe, "--socket", m.path, "--wait", str(seconds), "--once"], stdout=subprocess.DEVNULL)
    _, status, ru = os.wait4(p.pid, 0)
    p.returncode = status
    n = len(m.stop())
    if status or n < 0.4 * seconds * 1000 / FAST_MS:
        sys.exit(f"{exe}: status {status}, {n} updates")
    return {"cpu us/update": (ru.ru_utime + ru.ru_stime) / n * 1e6}


def measure_idle(exe, seconds):
    m = Mock("--role", "receiver", "--freeze", "75", "--set", '{"state": "IDLE", "stream": null}')
    s, t0, t1, a, b = window(exe, m.path, seconds, 1)
    n = len([t for t in m.stop() if t0 <= t < t1])
    if n < 4 * seconds:
        sys.exit(f"{exe}: only {n} updates in {seconds} s")
    return {"cpu %": (b["cpu"] - a["cpu"]) / (t1 - t0) * 100, "cpu us/update": (b["cpu"] - a["cpu"]) / n / 1000, "wakeups/s": (b["wakeups"] - a["wakeups"]) / (t1 - t0) * 1e9,
            "rss MB": b["rss"] / 1e6, "footprint MB": b["footprint"] / 1e6}


def measure_once(argv):
    t = time.perf_counter_ns()
    pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=[(os.POSIX_SPAWN_OPEN, 1, "/dev/null", os.O_WRONLY, 0)])
    _, status, ru = os.wait4(pid, 0)
    if status:
        sys.exit(f"{argv}: status {status}")
    return {"ms": (time.perf_counter_ns() - t) / 1e6, "cpu ms": (ru.ru_utime + ru.ru_stime) * 1000}


def measure_first_frame(exe, sock):
    s = Shown(exe, sock)
    while not any(b"STREAMING" in b for _, b in s.reads):
        if time.monotonic_ns() - s.start > 5e9:
            sys.exit(f"{exe}: no first frame")
        time.sleep(0.001)
    at = next(t for t, b in s.reads if b"STREAMING" in b)
    s.quit()
    return {"ms": (at - s.start) / 1e6}


def spread(v):
    return [round(x, 4) for x in (statistics.median(v), min(v), max(v))] + [len(v)]


def table(runs):
    return {side: {k: spread([r[k] for r in rs]) for k in rs[0]} for side, rs in runs.items()}


def alternate(sides, rounds, f):
    runs = {s: [] for s in sides}
    for i in range(rounds):
        for s in (sides if i % 2 == 0 else sides[::-1]):
            runs[s].append(f(s))
    return runs


def run(d, out, scale):
    d = os.path.abspath(d)
    rounds = lambda n: max(2, round(n * scale))
    say = lambda what: print(f"{time.strftime('%H:%M:%S')} {what}", flush=True)
    raw = {}
    cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip() if MAC else platform.processor()
    info = {"system": platform.platform(), "machine": platform.machine(), "cpu": cpu, "cores": os.cpu_count(), "load before": os.getloadavg(),
            "rustc": subprocess.run(["rustc", "--version"], capture_output=True, text=True).stdout.strip(), "blood": subprocess.run(["blood", "--version"], capture_output=True, text=True).stdout.strip()}
    say(info)

    m = Mock("--role", "sender", "--freeze", "75")
    for s in SIDES + [f"{s}-fast" for s in SIDES]:   # macOS checks a new binary at its first start
        measure_once([f"{d}/{s}", "--socket", m.path, "--once"])
    say("start to exit")
    raw["once"] = alternate(["true", *SIDES], rounds(100), lambda s: measure_once(["/usr/bin/true"] if s == "true" else [f"{d}/{s}", "--socket", m.path, "--once"]))
    say("start to first frame")
    raw["first frame"] = alternate(SIDES, rounds(30), lambda s: measure_first_frame(f"{d}/{s}", m.path))
    m.stop()
    say("many updates")
    raw["fast, receiver"] = alternate(SIDES, rounds(7), lambda s: measure_fast(f"{d}/{s}-fast", 5, "receiver"))
    raw["fast, sender"] = alternate(SIDES[:2], rounds(5), lambda s: measure_fast(f"{d}/{s}-fast", 5, "sender"))
    raw["poll only"] = alternate(SIDES[:2], rounds(5), lambda s: measure_poll_only(f"{d}/{s}-fast", 3))
    say("idle")
    raw["idle"] = alternate(SIDES[:2], rounds(5), lambda s: measure_idle(f"{d}/{s}", 10))
    info["load after"] = os.getloadavg()
    result = {"info": info, "size": {s: os.path.getsize(f"{d}/{s}") for s in SIDES}, **{k: table(v) for k, v in raw.items()}}
    result["build s"] = {k: spread(v) for k, v in json.load(open(f"{d}/build.json")).items()}
    json.dump({"result": result, "raw": raw}, open(out, "w"), indent=1)
    say("done; [median, lowest, highest, runs]")
    for k, v in result.items():
        print(f"RESULT {json.dumps({k: v})}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"] and len(sys.argv) in (3, 4):
        build(sys.argv[2], int(sys.argv[3]) if len(sys.argv) == 4 else 5)
    elif sys.argv[1:2] == ["run"] and len(sys.argv) in (4, 5):
        run(sys.argv[2], sys.argv[3], float(sys.argv[4]) if len(sys.argv) == 5 else 1.0)
    else:
        sys.exit(__doc__)
