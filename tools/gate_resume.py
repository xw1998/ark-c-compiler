#!/usr/bin/env python3
"""Resumable runner for the full `make test` gate suite.

Every make target's result is written to build/gate_resume/state.json as soon
as the target finishes, so a run that is interrupted (Ctrl+C, closed terminal,
killed process) resumes at the first target that has not passed yet.

A stored pass is only reused while its inputs are unchanged.  The fingerprint
of a target covers:

  * arkcc.exe (the compiler under test),
  * the Makefile,
  * the test files named in the target's recipe,
  * the shared test helpers/oracles under tests/ (any *.py not named by a
    recipe).

Editing a single run_*_tests.py therefore invalidates only the targets that
call it; rebuilding the compiler or editing an oracle invalidates everything.

Usage:
  python tools/gate_resume.py                 # run or resume the whole suite
  python tools/gate_resume.py --status        # show recorded results
  python tools/gate_resume.py --list          # list targets in make order
  python tools/gate_resume.py --only test-bytefold,test-cmphoist
  python tools/gate_resume.py --from test-reg16
  python tools/gate_resume.py --fail-fast
  python tools/gate_resume.py --reset         # forget recorded results
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "build" / "gate_resume"
STATE_FILE = STATE_DIR / "state.json"
LOCK_FILE = STATE_DIR / "lock.json"
LOG_DIR = STATE_DIR / "logs"
STATE_VERSION = 1

TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_./\-])"
    r"((?:tests|examples|tools|port|include|stdlib)/[A-Za-z0-9_./\-]+)"
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _join_continuations(text):
    return text.replace("\\\r\n", "").replace("\\\n", "")


def parse_makefile(path):
    """Return (ordered test targets, {target: [recipe lines]})."""
    text = _join_continuations(path.read_text(encoding="utf-8", errors="replace"))
    lines = text.splitlines()
    order = []
    for line in lines:
        m = re.match(r"^test\s*:(.*)$", line)
        if m:
            order = m.group(1).split()
            break
    recipes = {}
    cur = []
    for line in lines:
        if line.startswith("\t"):
            for t in cur:
                recipes.setdefault(t, []).append(line[1:])
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+(?:\s+[A-Za-z0-9_.\-]+)*)\s*:(?!=)", line)
        if m:
            cur = m.group(1).split()
        else:
            cur = []
    return order, recipes


def referenced_files(recipe_lines):
    out = set()
    for line in recipe_lines:
        for tok in TOKEN_RE.findall(line):
            if (ROOT / tok).is_file():
                out.add(tok)
    return sorted(out)


def _all_test_py():
    tests = ROOT / "tests"
    out = []
    for p in sorted(tests.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        out.append(p.relative_to(ROOT).as_posix())
    return out


def _hash_pairs(pairs):
    h = hashlib.sha256()
    for rel in sorted(pairs):
        h.update(rel.encode("utf-8") + b"\0")
        try:
            h.update(sha256_file(ROOT / rel).encode("ascii") + b"\0")
        except OSError:
            h.update(b"missing\0")
    return h.hexdigest()


def compute_fingerprints(order, recipes):
    """Return (bin_hash, make_hash, shared_hash, {target: fp})."""
    arkcc = ROOT / ("arkcc.exe" if os.name == "nt" else "arkcc")
    bin_hash = sha256_file(arkcc) if arkcc.is_file() else "missing"
    makefile = ROOT / "Makefile"
    make_hash = sha256_file(makefile)

    referenced_any = set()
    ref_by_target = {}
    for t in order:
        refs = referenced_files(recipes.get(t, []))
        ref_by_target[t] = refs
        referenced_any.update(refs)

    shared = [p for p in _all_test_py() if p not in referenced_any]
    shared_hash = _hash_pairs(shared)

    fps = {}
    for t in order:
        h = hashlib.sha256()
        h.update(b"gate-resume-v1\0")
        h.update(b"bin\0" + bin_hash.encode() + b"\0")
        h.update(b"make\0" + make_hash.encode() + b"\0")
        h.update(b"shared\0" + shared_hash.encode() + b"\0")
        for rel in ref_by_target[t]:
            h.update(b"file\0" + rel.encode() + b"\0")
            try:
                h.update(sha256_file(ROOT / rel).encode("ascii") + b"\0")
            except OSError:
                h.update(b"missing\0")
        for line in recipes.get(t, []):
            h.update(b"recipe\0" + line.encode("utf-8") + b"\0")
        fps[t] = h.hexdigest()
    return bin_hash, make_hash, shared_hash, fps


def load_state():
    if not STATE_FILE.is_file():
        return {"version": STATE_VERSION, "targets": {}}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if data.get("version") != STATE_VERSION or not isinstance(data.get("targets"), dict):
            raise ValueError("unsupported state")
        return data
    except Exception as exc:  # corrupt state must not block a resume
        backup = STATE_FILE.with_suffix(".json.corrupt")
        try:
            shutil.move(str(STATE_FILE), str(backup))
            print("warning: unreadable state moved to %s (%s)" % (backup, exc))
        except OSError:
            pass
        return {"version": STATE_VERSION, "targets": {}}


def save_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp), str(STATE_FILE))


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong(0)
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire_lock():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.is_file():
        try:
            old = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        pid = old.get("pid")
        if pid and _pid_alive(pid):
            print("another gate_resume run is active (pid %s); refusing to start" % pid)
            return False
        print("removing stale lock (pid %s is gone)" % pid)
        try:
            LOCK_FILE.unlink()
        except OSError:
            pass
    try:
        with open(LOCK_FILE, "x", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "started": datetime.now().isoformat(timespec="seconds")}, f)
    except FileExistsError:
        print("another gate_resume run just took the lock; refusing to start")
        return False
    return True


def release_lock():
    try:
        LOCK_FILE.unlink()
    except OSError:
        pass


def make_env(cc=None):
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["PYTHON"] = sys.executable
    # MSYS bash only sets OS as a shell variable; a native Python child does
    # not inherit it, and without it the Makefile selects `arkcc` instead of
    # `arkcc.exe`, which the Windows Python gate scripts cannot find.
    if os.name == "nt" and "OS" not in env:
        env["OS"] = "Windows_NT"
    # The gate scripts print compiler messages decoded with errors='replace'.
    # A scratch path outside ASCII yields U+FFFD there, and a redirected
    # stdout in the Windows code page (cp936 on a Chinese UI) cannot encode
    # it: the check dies on its own print.  Fix the child's stdio encoding.
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if cc:
        env["CC"] = cc
    return env


def _kill_tree(proc):
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), 9)
        except OSError:
            proc.kill()


def run_make(target, log_path, env, timeout):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    timed_out = False
    with open(log_path, "wb") as f:
        kwargs = dict(cwd=str(ROOT), stdout=f, stderr=subprocess.STDOUT, env=env)
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        cmd = ["make", "--no-print-directory"]
        if os.name == "nt":
            # MSYS make drops TMP/TEMP/TMPDIR when it starts a native child
            # (the gate scripts then fall back to C:\Windows\Temp, where
            # cleanup of a scratch file can be refused).  Command-line
            # variables are exported to the recipe, so pass them through.
            # If the runner itself has no usable Windows temp path (an MSYS2
            # env.exe in front of a native Python drops it), use a scratch
            # directory under build/.
            tmp = None
            for name in ("TMPDIR", "TEMP", "TMP"):
                val = env.get(name)
                if val and len(val) >= 3 and val[1] == ":" and val[2] in "\\/":
                    tmp = val
                    break
            if not tmp:
                d = STATE_DIR / "tmp"
                d.mkdir(parents=True, exist_ok=True)
                tmp = str(d)
            for name in ("TMPDIR", "TEMP", "TMP"):
                cmd.append("%s=%s" % (name, tmp))
        cmd.append(target)
        proc = subprocess.Popen(cmd, **kwargs)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            try:
                rc = proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                rc = -9
        except BaseException:
            # Ctrl+C (or any abort): do not leave a make child writing outputs
            # behind the saved state.
            _kill_tree(proc)
            try:
                proc.wait(timeout=15)
            except Exception:
                pass
            raise
    return rc, time.time() - t0, timed_out


def tail_lines(path, n=15):
    try:
        data = path.read_bytes().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line.encode("ascii", "replace").decode("ascii") if _is_ascii_console() else line
            for line in data[-n:]]


def _is_ascii_console():
    enc = (getattr(sys.stdout, "encoding", None) or "").lower()
    return enc in ("ascii", "cp1252", "latin-1")


def fmt_secs(secs):
    if secs < 60:
        return "%.1fs" % secs
    m, s = divmod(int(round(secs)), 60)
    return "%dm%02ds" % (m, s)


def cmd_list(order):
    for i, t in enumerate(order, 1):
        print("%3d  %s" % (i, t))
    print("total: %d" % len(order))


def cmd_status(order, fps, state):
    targets = state["targets"]
    passed = failed = pending = stale = 0
    for t in order:
        st = targets.get(t)
        if not st:
            pending += 1
            continue
        if st.get("status") == "pass":
            if st.get("fp") == fps[t]:
                passed += 1
            else:
                stale += 1
        elif st.get("status") == "fail":
            failed += 1
        else:
            pending += 1
    print("total %d | passed %d | failed %d | pending %d | stale %d"
          % (len(order), passed, failed, pending, stale))
    for t in order:
        st = targets.get(t)
        if not st:
            continue
        mark = st.get("status", "?")
        if mark == "pass" and st.get("fp") != fps[t]:
            mark = "stale-pass"
        if mark in ("fail", "running", "interrupted", "timeout", "stale-pass"):
            print("  %-22s %-11s rc=%s %s %s"
                  % (t, mark, st.get("rc"), fmt_secs(st.get("secs", 0)),
                     st.get("when", "")))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Resumable runner for `make test` targets.")
    ap.add_argument("--list", action="store_true", help="list test targets in make order")
    ap.add_argument("--status", action="store_true", help="show recorded results")
    ap.add_argument("--only", action="append", default=[], help="comma-separated targets to run")
    ap.add_argument("--from", dest="start", default=None, help="start at this target (in make order)")
    ap.add_argument("--force", action="store_true", help="rerun targets that already passed")
    ap.add_argument("--fail-fast", action="store_true", help="stop at the first failing target")
    ap.add_argument("--reset", action="store_true", help="forget recorded results for the selected targets")
    ap.add_argument("--timeout", type=float, default=1800.0, help="per-target timeout in seconds (0 = none)")
    ap.add_argument("--cc", default=None, help="CC passed to make (default: make's own default)")
    ap.add_argument("--no-build", action="store_true", help="do not run `make arkcc` before the gates")
    args = ap.parse_args(argv)

    order, recipes = parse_makefile(ROOT / "Makefile")
    if not order:
        print("error: could not find the `test:` target list in Makefile")
        return 2

    bin_hash, make_hash, shared_hash, fps = compute_fingerprints(order, recipes)

    if args.list:
        cmd_list(order)
        return 0

    state = load_state()
    if args.status:
        cmd_status(order, fps, state)
        return 0

    selected = list(order)
    if args.only:
        wanted = []
        for item in args.only:
            wanted.extend(x.strip() for x in item.split(",") if x.strip())
        known = set(order)
        for w in wanted:
            if w not in known:
                print("error: unknown test target: %s" % w)
                return 2
        selected = [t for t in order if t in set(wanted)]
    if args.start:
        if args.start not in order:
            print("error: unknown test target: %s" % args.start)
            return 2
        idx = order.index(args.start)
        selected = [t for t in selected if order.index(t) >= idx]

    if args.reset:
        for t in selected:
            state["targets"].pop(t, None)
        save_state(state)
        print("reset %d target(s)" % len(selected))
        if not args.only and not args.start:
            return 0

    if not acquire_lock():
        return 2
    env = make_env(args.cc)
    try:
        if not args.no_build:
            build_log = LOG_DIR / "_build.log"
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(build_log, "wb") as f:
                rc = subprocess.call(
                    ["make", "--no-print-directory", "arkcc.exe" if os.name == "nt" else "arkcc"],
                    cwd=str(ROOT), stdout=f, stderr=subprocess.STDOUT, env=env,
                )
            if rc != 0:
                print("error: building the compiler failed (rc=%d); log: %s" % (rc, build_log))
                for line in tail_lines(build_log):
                    print("  " + line)
                return 2
            # the compiler may have just been rebuilt
            bin_hash, make_hash, shared_hash, fps = compute_fingerprints(order, recipes)

        total = len(selected)
        passed = failed = cached = skipped_stale = 0
        failures = []
        started = time.time()
        interrupted = False
        timeout = args.timeout if args.timeout and args.timeout > 0 else None

        for i, target in enumerate(selected, 1):
            prefix = "[%3d/%3d] %-24s" % (i, total, target)
            st = state["targets"].get(target)
            if (not args.force and st and st.get("status") == "pass"
                    and st.get("fp") == fps[target]):
                cached += 1
                print(prefix + " cached", flush=True)
                continue
            if st and st.get("status") == "pass" and st.get("fp") != fps[target]:
                skipped_stale += 1
            log_path = LOG_DIR / (target + ".log")
            state["targets"][target] = {
                "status": "running",
                "fp": fps[target],
                "bin": bin_hash[:16],
                "when": datetime.now().isoformat(timespec="seconds"),
                "attempts": int((st or {}).get("attempts", 0)) + 1,
            }
            save_state(state)
            try:
                rc, secs, timed_out = run_make(target, log_path, env, timeout)
            except KeyboardInterrupt:
                state["targets"][target].update(status="interrupted", rc=None, secs=None)
                save_state(state)
                interrupted = True
                print("\ninterrupted during %s; state saved, rerun the same command to resume" % target)
                break
            entry = state["targets"][target]
            entry.update(rc=rc, secs=round(secs, 1),
                         when=datetime.now().isoformat(timespec="seconds"))
            if timed_out:
                entry["status"] = "timeout"
                print(prefix + " TIMEOUT %s  log: %s" % (fmt_secs(secs), log_path), flush=True)
                failed += 1
                failures.append((target, "timeout", secs, log_path))
                save_state(state)
                if args.fail_fast:
                    break
                continue
            if rc == 0:
                entry["status"] = "pass"
                passed += 1
                print(prefix + " PASS  %s" % fmt_secs(secs), flush=True)
            else:
                entry["status"] = "fail"
                failed += 1
                print(prefix + " FAIL  rc=%d %s  log: %s" % (rc, fmt_secs(secs), log_path), flush=True)
                failures.append((target, "rc=%d" % rc, secs, log_path))
                save_state(state)
                if args.fail_fast:
                    break
                continue
            save_state(state)

        elapsed = time.time() - started
        print()
        print("summary: total %d | passed %d | cached %d | failed %d | stale-rerun %d | %s"
              % (total, passed, cached, failed, skipped_stale, fmt_secs(elapsed)))
        if failures:
            print("failures:")
            for target, why, secs, log_path in failures:
                print("  %-24s %-8s %s  log: %s" % (target, why, fmt_secs(secs), log_path))
                for line in tail_lines(log_path, 12):
                    print("      " + line)
        if interrupted:
            return 130
        if failures:
            print("resume after fixing: python tools/gate_resume.py")
            return 1
        return 0
    finally:
        release_lock()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted; state saved, rerun the same command to resume")
        sys.exit(130)
