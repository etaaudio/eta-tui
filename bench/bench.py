#!/usr/bin/env python3
"""Measures the Rust eta-tui against the Blood one, both fed by mock_status.py.

usage: python3 bench/bench.py build <dir> [rounds]         build every variant into <dir>, and time the builds;
                                                            <dir> outside the repo, as Blood's cache must be
       python3 bench/bench.py run <dir> <out.json> [scale]  measure them; scale 0.1 is a quick look

Variants: `rust` and `blood` are the shipped builds. `rust-lto` and `blood-lto` turn on what each compiler still offers.
A `-fast` binary asks for the status every 5 ms, not every 200 ms: one constant, changed in a copy of the source.
Sides alternate, run by run. A run that drew too few updates, or showed an error screen, stops the benchmark.
On Windows the Blood build is tried first. If the compiler rejects the port, the run records that error and measures Rust.
"""
import ctypes, json, os, platform, re, shutil, signal, statistics, subprocess, sys, tempfile, threading, time

# Crossterm reads NO_COLOR once. With it set, ratatui writes CSI ; m after bold, which resets the attribute.
os.environ.pop("NO_COLOR", None)
os.environ.pop("FORCE_COLOR", None)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = sys.platform == "darwin"
WIN = sys.platform == "win32"
EXE = ".exe" if WIN else ""
SIDES = ["rust", "blood", "rust-lto", "blood-lto"]
FAST_MS = 5
COLS, ROWS = 110, 30

if not WIN:
    import fcntl, pty, select, struct, termios


# Building

def sh(cmd, cwd, **env):
    t = time.perf_counter()
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(f"{' '.join(cmd)}\n{r.stdout}{r.stderr}")
    return time.perf_counter() - t


def try_sh(cmd, cwd, **env):
    t = time.perf_counter()
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return time.perf_counter() - t, r


def edit(path, old, new):
    text = open(path, encoding="utf-8").read()
    if text.count(old) != 1:
        sys.exit(f"{path}: expected one {old!r}, found {text.count(old)}")
    open(path, "w", encoding="utf-8").write(text.replace(old, new))


def built(path):
    if os.path.exists(path):
        return path
    if WIN and os.path.exists(path + ".exe"):
        return path + ".exe"
    sys.exit(f"missing {path}")


RUST_LTO = {"CARGO_PROFILE_RELEASE_LTO": "fat", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "1", "CARGO_PROFILE_RELEASE_PANIC": "abort"}


def build(out, rounds):
    out = os.path.abspath(out)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    src = f"{out}/src"
    for side in ("rust", "blood"):
        shutil.copytree(f"{HERE}/{side}", f"{src}/{side}", ignore=shutil.ignore_patterns("target", ".blood*"))
    rust, blood = f"{src}/rust", f"{src}/blood"
    rust_bin = f"eta-tui{EXE}"

    def cargo(target, **env):
        return sh(["cargo", "build", "--release", "--offline", "--quiet"], rust, CARGO_TARGET_DIR=target, CARGO_PROFILE_RELEASE_OVERFLOW_CHECKS="true", **env)

    def bloodc(exe, cache, *flags):
        return sh(["blood", "build", "-o", exe, *flags], blood, BLOOD_CACHE_DIR=cache, BLOOD_PKG_CACHE=f"{out}/pkgs")

    times = {k: [] for k in ("rust cold", "blood cold", "rust edit", "blood edit")}
    sh(["cargo", "fetch", "--quiet"], rust)
    blood_ok = True
    _, warm = try_sh(["blood", "build", "-o", f"{out}/warm"], blood, BLOOD_CACHE_DIR=f"{out}/bc", BLOOD_PKG_CACHE=f"{out}/pkgs")
    if warm.returncode:
        log = f"{warm.stdout}{warm.stderr}"
        open(f"{out}/blood-build.log", "w", encoding="utf-8").write(log)
        if not WIN:
            sys.exit(f"blood build -o {out}/warm\n{log}")
        blood_ok = False
        print(log, flush=True)
    for i in range(rounds):
        for d in (f"{out}/rt", f"{out}/bc"):
            shutil.rmtree(d, ignore_errors=True)
        times["rust cold"].append(cargo(f"{out}/rt"))
        if blood_ok:
            times["blood cold"].append(bloodc(f"{out}/blood", f"{out}/bc"))
    for i in range(rounds):   # one changed string
        files = [f"{rust}/src/main.rs"] + ([f"{blood}/view.blood"] if blood_ok else [])
        for f in files:
            edit(f, f"Retrying{'!' * i}.", f"Retrying{'!' * (i + 1)}.")
        times["rust edit"].append(cargo(f"{out}/rt"))
        if blood_ok:
            times["blood edit"].append(bloodc(f"{out}/edited", f"{out}/bc"))
        checks = [f"{out}/rt/release/{rust_bin}"] + ([built(f"{out}/edited")] if blood_ok else [])
        for exe in checks:
            assert f"Retrying{'!' * (i + 1)}.".encode() in open(exe, "rb").read(), "the edit is not in the build"
    for f in files:
        edit(f, f"Retrying{'!' * rounds}.", "Retrying.")

    # The rest isn't timed.
    def rust_builds(suffix):
        cargo(f"{out}/rt")
        shutil.copy(f"{out}/rt/release/{rust_bin}", f"{out}/rust{suffix}{EXE}")
        cargo(f"{out}/rl", **RUST_LTO)
        shutil.copy(f"{out}/rl/release/{rust_bin}", f"{out}/rust-lto{suffix}{EXE}")

    def blood_builds(suffix):
        bloodc(f"{out}/blood{suffix}", f"{out}/bc")
        bloodc(f"{out}/blood-lto{suffix}", f"{out}/bc", "--lto", "thin")
        for name in (f"blood{suffix}", f"blood-lto{suffix}"):
            src_exe = built(f"{out}/{name}")
            if src_exe != f"{out}/{name}{EXE}":
                shutil.copy(src_exe, f"{out}/{name}{EXE}")

    def both(suffix):
        rust_builds(suffix)
        if blood_ok:
            blood_builds(suffix)

    both("")

    edit(f"{rust}/src/main.rs", "const POLL: Duration = Duration::from_millis(200);", f"const POLL: Duration = Duration::from_millis({FAST_MS});")
    if blood_ok:
        edit(f"{blood}/app.blood", "pub const POLL_NS: u64 = 200_000_000", f"pub const POLL_NS: u64 = {FAST_MS}_000_000")
    both("-fast")
    json.dump(times, open(f"{out}/build.json", "w", encoding="utf-8"))
    print(json.dumps({k: spread(v) for k, v in times.items() if v}, indent=1))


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
elif WIN:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    class FILETIME(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    def filetime_ns(ft):
        return ((ft.high << 32) | ft.low) * 100

    def usage_handle(handle):
        create, exit_, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetProcessTimes(handle, ctypes.byref(create), ctypes.byref(exit_), ctypes.byref(kernel), ctypes.byref(user)):
            raise OSError(ctypes.get_last_error(), "GetProcessTimes")
        mem = PROCESS_MEMORY_COUNTERS()
        mem.cb = ctypes.sizeof(mem)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(mem), mem.cb):
            raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo")
        sys_ns = filetime_ns(kernel)
        return {"cpu": sys_ns + filetime_ns(user), "sys": sys_ns, "rss": mem.WorkingSetSize, "footprint": 0, "instructions": 0, "wakeups": 0}

    def usage(pid):
        handle = kernel32.OpenProcess(0x0410, False, pid)  # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
        if not handle:
            raise ProcessLookupError(pid)
        try:
            return usage_handle(handle)
        finally:
            kernel32.CloseHandle(handle)
else:
    def usage(pid):
        rss = int(open(f"/proc/{pid}/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        sw = re.search(r"^voluntary_ctxt_switches:\s*(\d+)", open(f"/proc/{pid}/status").read(), re.M)
        return {"cpu": int(open(f"/proc/{pid}/schedstat").read().split()[0]), "sys": 0, "rss": rss, "footprint": 0, "instructions": 0, "wakeups": int(sw[1])}


# Running

class Mock:
    def __init__(self, *args):
        self.dir = tempfile.mkdtemp(prefix="eta-", dir=None if WIN else "/tmp")
        self.path = f"{self.dir}/s"
        self.stamps = f"{self.dir}/stamps"
        open(self.stamps, "w").close()
        self.p = subprocess.Popen([sys.executable, f"{HERE}/mock_status.py", "--stamps", self.stamps, *args, self.path], stdout=subprocess.DEVNULL)
        while not os.path.exists(self.path):
            time.sleep(0.01)
        time.sleep(0.05)

    def stop(self):
        """The time of every status reply, in ns."""
        if WIN:
            self.p.kill()
        else:
            self.p.send_signal(signal.SIGTERM)
        self.p.wait()
        stamps = [int(x) for x in open(self.stamps) if x.strip()]
        shutil.rmtree(self.dir)
        return stamps


class Shown:
    """The program in a terminal, everything it writes read at once and noted with its time."""

    def __init__(self, exe, sock):
        self.reads = []
        self.start = time.monotonic_ns()
        if WIN:
            self.open_conpty(exe, sock)
        else:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
            self.fd = master
            self.p = subprocess.Popen([exe, "--socket", sock], stdin=slave, stdout=slave, stderr=slave, start_new_session=True, env={**os.environ, "TERM": "xterm-256color"})
            os.close(slave)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def open_conpty(self, exe, sock):
        from ctypes import wintypes

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class SECURITY_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]

        kernel32.CreatePipe.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD]
        kernel32.CreatePseudoConsole.argtypes = [COORD, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        kernel32.CreatePseudoConsole.restype = ctypes.HRESULT
        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        in_r, in_w, out_r, out_w = wintypes.HANDLE(), wintypes.HANDLE(), wintypes.HANDLE(), wintypes.HANDLE()
        if not kernel32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), ctypes.byref(sa), 0):
            sys.exit("CreatePipe input failed")
        if not kernel32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), ctypes.byref(sa), 0):
            sys.exit("CreatePipe output failed")
        kernel32.SetHandleInformation(in_w, 1, 0)
        kernel32.SetHandleInformation(out_r, 1, 0)
        self.hout = out_r
        self.hin = in_w
        self.hpc = wintypes.HANDLE()
        hr = kernel32.CreatePseudoConsole(COORD(COLS, ROWS), in_r, out_w, 0, ctypes.byref(self.hpc))
        kernel32.CloseHandle(in_r)
        kernel32.CloseHandle(out_w)
        if hr:
            sys.exit(f"CreatePseudoConsole failed: {hr}")

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                        ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                        ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        attr_size = ctypes.c_size_t(0)
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
        buf = (ctypes.c_byte * attr_size.value)()
        si.lpAttributeList = ctypes.cast(buf, ctypes.c_void_p)
        if not kernel32.InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, ctypes.byref(attr_size)):
            sys.exit("InitializeProcThreadAttributeList failed")
        kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
        if not kernel32.UpdateProcThreadAttribute(si.lpAttributeList, 0, 0x00020016, self.hpc, ctypes.sizeof(wintypes.HANDLE), None, None):
            sys.exit("UpdateProcThreadAttribute failed")
        pi = PROCESS_INFORMATION()
        cmd = ctypes.create_unicode_buffer(f'"{exe}" --socket "{sock}"')
        if not kernel32.CreateProcessW(None, cmd, None, None, False, 0x00080000, None, None, ctypes.byref(si), ctypes.byref(pi)):
            sys.exit(f"CreateProcessW failed: {ctypes.get_last_error()}")
        kernel32.CloseHandle(pi.hThread)
        self.handle = pi.hProcess
        self.p = type("P", (), {"pid": pi.dwProcessId, "returncode": None})()
        self._attr = buf
        self._si = si

    def read(self):
        if WIN:
            buf = ctypes.create_string_buffer(65536)
            n = ctypes.c_uint32()
            while kernel32.ReadFile(self.hout, buf, 65536, ctypes.byref(n), None) and n.value:
                self.reads.append((time.monotonic_ns(), buf.raw[:n.value]))
            return
        while True:
            try:
                b = os.read(self.fd, 65536)
            except OSError:
                return
            if not b:
                return
            self.reads.append((time.monotonic_ns(), b))

    def quit(self):
        if WIN:
            written = ctypes.c_uint32()
            kernel32.WriteFile(self.hin, b"q", 1, ctypes.byref(written), None)
            kernel32.WaitForSingleObject(self.handle, 5000)
            code = ctypes.c_uint32()
            kernel32.GetExitCodeProcess(self.handle, ctypes.byref(code))
            self.p.returncode = code.value
            kernel32.ClosePseudoConsole(self.hpc)
            self.reader.join(2)
            kernel32.CloseHandle(self.handle)
            kernel32.CloseHandle(self.hin)
            kernel32.CloseHandle(self.hout)
            if self.p.returncode:
                sys.exit(f"exit code {self.p.returncode}")
        else:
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
    if WIN:
        p.wait()
        cpu_ms = usage_handle(int(p._handle))["cpu"] / 1e6
        status = p.returncode
    else:
        _, status, ru = os.wait4(p.pid, 0)
        p.returncode = status
        cpu_ms = (ru.ru_utime + ru.ru_stime) * 1000
    n = len(m.stop())
    if status or n < 0.4 * seconds * 1000 / FAST_MS:
        sys.exit(f"{exe}: status {status}, {n} updates")
    return {"cpu us/update": cpu_ms / n * 1000}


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
    if WIN:
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        p.wait()
        status = p.returncode
        cpu_ms = usage_handle(int(p._handle))["cpu"] / 1e6
    else:
        pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=[(os.POSIX_SPAWN_OPEN, 1, "/dev/null", os.O_WRONLY, 0)])
        _, status, ru = os.wait4(pid, 0)
        cpu_ms = (ru.ru_utime + ru.ru_stime) * 1000
    if status:
        sys.exit(f"{argv}: status {status}")
    return {"ms": (time.perf_counter_ns() - t) / 1e6, "cpu ms": cpu_ms}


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


def binary(d, side):
    return f"{d}/{side}{EXE}"


def run(d, out, scale):
    d = os.path.abspath(d)
    rounds = lambda n: max(2, round(n * scale))
    say = lambda what: print(f"{time.strftime('%H:%M:%S')} {what}", flush=True)
    raw = {}
    sides = [s for s in SIDES if os.path.exists(binary(d, s))]
    if not sides:
        sys.exit(f"no binaries in {d}")
    cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip() if MAC else platform.processor()
    load = None if WIN else os.getloadavg()
    blood_ver = subprocess.run(["blood", "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    info = {"system": platform.platform(), "machine": platform.machine(), "cpu": cpu, "cores": os.cpu_count(), "load before": load,
            "rustc": subprocess.run(["rustc", "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip(),
            "blood": (blood_ver.stdout or blood_ver.stderr).strip(), "sides": sides, "rust overflow checks": "on"}
    err = f"{d}/blood-build.log"
    if os.path.exists(err):
        info["blood build"] = open(err, encoding="utf-8").read()
    say(info)

    m = Mock("--role", "sender", "--freeze", "75")
    for s in sides + [f"{s}-fast" for s in sides]:   # macOS checks a new binary at its first start
        measure_once([binary(d, s), "--socket", m.path, "--once"])
    say("start to exit")
    baseline = ["cmd", "/c", "exit", "0"] if WIN else ["/usr/bin/true"]
    raw["once"] = alternate(["true", *sides], rounds(100), lambda s: measure_once(baseline if s == "true" else [binary(d, s), "--socket", m.path, "--once"]))
    say("start to first frame")
    raw["first frame"] = alternate(sides, rounds(30), lambda s: measure_first_frame(binary(d, s), m.path))
    m.stop()
    say("many updates")
    raw["fast, receiver"] = alternate(sides, rounds(5), lambda s: measure_fast(binary(d, f"{s}-fast"), 5, "receiver"))
    pair = [s for s in sides if s in ("rust", "blood")]
    raw["fast, sender"] = alternate(pair, rounds(5), lambda s: measure_fast(binary(d, f"{s}-fast"), 5, "sender"))
    raw["poll only"] = alternate(pair, rounds(5), lambda s: measure_poll_only(binary(d, f"{s}-fast"), 3))
    say("idle")
    raw["idle"] = alternate(pair, rounds(5), lambda s: measure_idle(binary(d, s), 10))
    info["load after"] = None if WIN else os.getloadavg()
    result = {"info": info, "size": {s: os.path.getsize(binary(d, s)) for s in sides}, **{k: table(v) for k, v in raw.items()}}
    result["build s"] = {k: spread(v) for k, v in json.load(open(f"{d}/build.json", encoding="utf-8")).items() if v}
    json.dump({"result": result, "raw": raw}, open(out, "w", encoding="utf-8"), indent=1)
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
