# S210: a resumable runner for `make test`

## 1. Why

The `make test` aggregate contains 142 targets. On this development machine every `arkcc` launch takes about 9 seconds because the executable carries a large `.ark_buf` section that is loaded on each start, so the full suite runs for hours. When a run is interrupted (Ctrl+C, closed terminal, killed process), every result so far is lost and the suite starts from scratch.

`tools/gate_resume.py` turns the suite into 142 individually recorded steps: each target's result is written to a state file the moment it finishes, and the next invocation resumes at the first target that has not passed.

## 2. Usage

```sh
# Run the whole suite; rerun the same command after an interruption
python tools/gate_resume.py

# Show recorded results: passed / failed / pending / stale, plus failures
python tools/gate_resume.py --status

# List all targets in Makefile `test:` order
python tools/gate_resume.py --list

# Run only the named targets (comma-separated)
python tools/gate_resume.py --only test-bytefold,test-cmphoist

# Start at a given target (in `test:` order)
python tools/gate_resume.py --from test-reg16

# Rerun targets that already passed
python tools/gate_resume.py --force

# Stop at the first failure
python tools/gate_resume.py --fail-fast

# Forget recorded results (all, or only those selected by --only / --from)
python tools/gate_resume.py --reset
```

Other options: `--timeout seconds` (per-target timeout, default 1800, 0 disables), `--cc` (CC passed to make), `--no-build` (skip the initial `make arkcc`).

The runner overrides `PYTHON` with the current interpreter and clears `PYTHONHOME`/`PYTHONPATH`, so the host's Python environment does not leak into make's children. On Windows it also supplies `OS=Windows_NT` so the Makefile selects `arkcc.exe` rather than `arkcc` (MSYS bash keeps `OS` as a shell variable that a native Python child does not inherit).

## 3. State and logs

- State file: `build/gate_resume/state.json` (`build/` is ignored by `.gitignore` and never committed).
- Full output per target: `build/gate_resume/logs/<target>.log`; the initial build goes to `_build.log`.
- Every state write goes to a temporary file and is atomically replaced, so a hard kill cannot leave half-written JSON. A corrupt state file is renamed to `state.json.corrupt` and a fresh one is started.
- Mutual exclusion: `build/gate_resume/lock.json` stores the owner's PID. A concurrent start is refused; a lock left behind by a killed run is removed once its PID is confirmed gone.
- On Ctrl+C the runner kills the active make process tree, marks the current target `interrupted` and saves state.

## 4. When a recorded pass is reused

A recorded pass is reused only while its inputs are unchanged. The per-target fingerprint covers:

1. the SHA-256 of `arkcc.exe` (or `arkcc` on non-Windows);
2. the SHA-256 of `Makefile`;
3. the files named in the target's recipe (for example `tests/run_bytefold_tests.py`, `examples/*.c`);
4. every `tests/**/*.py` not named by any recipe, i.e. the shared oracles and helpers.

So editing one `run_*_tests.py` invalidates only the targets that call it, while rebuilding the compiler or editing a shared oracle invalidates everything. A stale pass is shown as `stale-pass` in `--status` and is rerun on the next invocation.

## 5. Interruption, tested

- After `test-arm` and `test-c` passed, a second invocation reports them as `cached` and does not rerun them.
- `test-x86` was started and the runner was killed mid-target: `--status` showed the target as `running`; rerunning the same command printed `removing stale lock`, reran `test-x86`, and it passed.
- `test-bytefold` completed through the runner (3 min 15 s).

## 6. Limits

- Serial execution only. Several targets write the same intermediate names in the repository root and under `tests/`, so parallel runs would overwrite each other; no parallel switch is provided.
- The runner only schedules the `make test` targets and does not change any gate's criteria.
- Failed targets are retried by default on resume. If a failure is in a test fixture, fix the fixture and rerun the same command; targets that passed are not rerun unless a shared oracle changed.
- The slow `arkcc` startup on this machine comes from the size of `.ark_buf` and is not addressed here. If that section is shrunk later, the suite gets much faster and every fingerprint invalidates automatically because the compiler binary changes.

## 7. Full run (142/142)

`tools/gate_resume.py` ran all 142 targets to completion on this host: 142
passed, 0 failed, 0 stale (details in `docs/S209GATEFIX.en.md` section 6).
Two operational findings:

- An external scanner on this host locks freshly written files under
  `C:\Windows\Temp` (`DeleteFileW failed (win32=5)` in the logs, and some
  tests then hit `PermissionError` in cleanup).  Passing `TMP/TEMP/TMPDIR` with
  the `env VAR=...` form pointing at `D:\AItools\tmp\gate_tmp` avoids it;
  do not export `PATH` and these vars in the same shell command, or the vars do
  not reach native Python children.
- After an interruption, rerunning the same command resumes; this round used it
  to finish the six targets whose pins had been fixed (~20 minutes).
