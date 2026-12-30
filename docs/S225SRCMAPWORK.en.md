# S225: Move `test-srcmap` scratch directory to an ASCII temp path

English | [中文](S225SRCMAPWORK.md)

**Status**: This is a **gate environment fix batch** (2026-12-30, HEAD `25cff90`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows the full `make test` result of this round,
144/145 PASS with `test-srcmap` as the only FAIL. The frozen criteria in §3
are written before any test or source change and committed/pushed on their own
first; §5 / §6 / §7 have been filled in after implementation and local
verification. No new full `make test` (needs separate approval), no files are
deleted, and no assertion logic is changed.

---

## 0. Measurement conventions (fixed before measuring)

1. **Target test**: `test-srcmap` (script `tests/run_srcmap_tests.py`), which
   uses `build_arkcc(where, defines, name)` from `run_chainfold_tests.py` to
   build the cropped compiler with `-DARKCC_FEATURE_LINE_MAP=0`.
2. **Toolchain and environment**: same-source 32-bit mingw gcc (toolchain
   version 16.2.0), `CC` from the environment; `TMP` / `TEMP` / `TMPDIR`
   pointing at an ASCII temp directory; `OS=Windows_NT`. Local verification
   reuses the same environment as `tools/gate_resume.py`.
3. **Failure baseline** (measured by this round's full gate): 144 of 145
   targets PASS, 1 FAIL; `test-srcmap` exits 2 after about 1m04s. Its log
   under `build/gate_resume/logs/` has only two lines: `FAIL the
   -DARKCC_FEATURE_LINE_MAP=0 build did not link: collect2.exe: error: ld
   returned 1 exit status`; the real linker diagnostic is `ld.exe: cannot open
   output file <non-ASCII workspace path>\.tmp_scan\srcmap_gate\arkcc_off.exe:
   No such file or directory`.
4. **Control probe** (read-only reproduction before writing criteria): the
   exact command and source list of `build_arkcc` with only the `-o` target
   moved to an ASCII temp directory links successfully (exit code 0). The
   failure is therefore the 32-bit `ld.exe` failing to open a non-ASCII output
   path, unrelated to the `-DARKCC_FEATURE_LINE_MAP=0` crop, tidy code, or the
   S223/S224 changes.
5. **Scope of conclusions**: conclusions hold for the current 32-bit mingw
   toolchain and a workspace path containing non-ASCII characters. With a
   linker that handles non-ASCII paths, this change merely places scratch
   files in the system temp directory (`TMP` / `TEMP` first), semantically
   equivalent.

---

## 1. Goal (user instruction)

> "Move the build directory of test-srcmap to an ASCII temp path; freeze the
> criteria doc and push to gitee first, then implement"

**Hard goal**: the cropped build and fixtures of `tests/run_srcmap_tests.py`
no longer land in the repo-relative `.tmp_scan/srcmap_gate`, but in a temp
directory (`tempfile.mkdtemp`, honouring `TMP` / `TEMP` / `TMPDIR`); all
existing assertions of `test-srcmap` pass with exit code 0; assertion logic,
expected values, compiler sources and other tests stay unchanged.

---

## 2. Read-only survey (facts confirmed before writing criteria)

### 2.1 Failure point

`tests/run_srcmap_tests.py` fixes its work directory to
`os.path.abspath(os.path.join('.tmp_scan', 'srcmap_gate'))`, removes it with
`shutil.rmtree`, then creates it; `build_arkcc` uses that directory for
`arkcc_off.exe`, passed as the `-o` target. The workspace path contains
non-ASCII characters, so the 32-bit `ld.exe` cannot create the output file and
linking fails; the script prints `FAIL ... did not link` and returns 1, keeping
only the last line of the linker output.

### 2.2 Difference from other tests

Every other test using `build_arkcc` creates its work directory with
`tempfile.mkdtemp(prefix=...)` (and removes it in `try/finally` with
`shutil.rmtree`). Under the full gate `TMP` points to an ASCII temp directory,
so their cropped builds pass. Only `run_srcmap_tests.py` uses a fixed
repo-relative path, with a comment saying it deliberately avoids
`tempfile.mkdtemp()` so that scratch files do not land on the C: drive. That
reason does not conflict with using a temp directory: the temp directory
follows `TMP` / `TEMP`, which the gate already points off C:, and the system
default is ASCII as well.

### 2.3 Affected surface

The change only touches work-directory creation/cleanup in
`tests/run_srcmap_tests.py`; fixture file names, invocation arguments, and the
14 `check()` assertions with their expected text stay unchanged. The
fingerprint of `tools/gate_resume.py` covers scripts under `tests/`, so
editing this file invalidates only `test-srcmap`, which reruns on the next
invocation; other cached targets are unaffected.

---

## 3. Frozen criteria (fixed before implementation, not changed after readings)

1. **Change scope**: only `tests/run_srcmap_tests.py` (work-directory
   creation/cleanup, related comment, `import tempfile`) and
   `docs/S225SRCMAPWORK*.md`; no changes to `src/`, `include/`, `Makefile`,
   or other `tests/` scripts; no files deleted; pre-existing uncommitted WIP
   untouched (not committed, not reverted, not deleted).
2. **Work-directory shape**: remove the fixed repo-relative
   `.tmp_scan/srcmap_gate` path and use
   `tempfile.mkdtemp(prefix='arkcc_srcmap_')`; clean it up on script exit
   (both the normal-finish and the cropped-build-failure return paths);
   fixture file names under `work`, the `run()` working directory and
   arguments stay unchanged.
3. **Assertions unchanged**: the existing 14 `check()` calls (main-file line
   number, header line number and echo, `#if 0` line number, `#line`
   remapping, OFF restoring the old numbers, `-S` and `-c` byte-identity,
   `.loc` presence) are kept verbatim; no assertion logic, expected value or
   fixture source is changed.
4. **Test criterion**: running `tests/run_srcmap_tests.py ./arkcc.exe` in the
   same environment as the full gate exits 0 with every check passing and
   output `0 failed`; `gate_resume.py --only test-srcmap` reruns and PASSES;
   the work directory lands under the ASCII temp directory given by `TMP`,
   and the repo-relative `.tmp_scan/srcmap_gate` no longer appears.
5. **No regression**: default compiler output and behaviour unchanged;
   `arkcc.exe` is not rebuilt; other test scripts unchanged; the cropped
   build of `test-srcmap` still links (exit 0).
6. **Local verification boundary**: this batch runs only `test-srcmap`
   (directly and via `gate_resume.py --only test-srcmap`, once each); no new
   full `make test` (needs separate approval); three consecutive failures on
   the same target stop and ask.
7. **Worktree and delivery**: pre-existing uncommitted WIP stays untouched;
   file-by-file `git add`, never `git add -A`; push only to `origin master`;
   docs use LF, expose no local paths, use no ASCII diagrams, and stay
   bilingual; state methods with preconditions and failure conditions, no
   absolute claims.

---

## 4. Implementation plan

1. Replace the repo-relative directory in `tests/run_srcmap_tests.py` with
   `tempfile.mkdtemp(prefix='arkcc_srcmap_')` and clean it up on exit paths.
2. Run `tests/run_srcmap_tests.py ./arkcc.exe` directly; verify the 14 checks,
   exit code and temp directory location.
3. Rerun the gate target with
   `gate_resume.py --no-build --only test-srcmap`; record PASS and duration.
4. Fill in §5 / §6 / §7, commit file by file and push to `origin master`;
   report changes, readings and remaining risks.

---

## 5. Implementation record and measured readings

### 5.1 Change list

Only `tests/run_srcmap_tests.py` was modified (+7 / -4 lines) plus the
backfill of this bilingual doc; no changes to `src/`, `include/`, `Makefile`
or other `tests/` scripts; no files deleted; pre-existing uncommitted WIP
untouched.

| Location | Change |
| --- | --- |
| Imports | Added `import tempfile` |
| Work-directory creation | Removed the fixed repo-relative `.tmp_scan/srcmap_gate` path (including `rmtree` then `makedirs`), replaced with `work = tempfile.mkdtemp(prefix='arkcc_srcmap_')`, and updated the comment on the ASCII temp path |
| Before returning on cropped-build failure | Remove `work` before printing `FAIL` and returning 1 |
| Before the normal return | Remove `work` before returning 0 / 1 |

Fixture file names, `run()` arguments and working directory, and the 14
`check()` calls with their expected text are kept verbatim.

### 5.2 Measured readings

Environment as in §0.2 (same-source 32-bit mingw gcc 16.2.0, `TMP` / `TEMP` /
`TMPDIR` pointing at an ASCII temp directory, `OS=Windows_NT`).

| Verification | Command | Result |
| --- | --- | --- |
| Direct run | `tests/run_srcmap_tests.py ./arkcc.exe` | Exit 0; 14 `[ok  ]` lines, 0 failures, ending with `0 failed` |
| Temp directory location | Same | Work directory lands under the ASCII temp directory given by `TMP` (`arkcc_srcmap_` prefix); removed after the run; `.tmp_scan/srcmap_gate` is no longer created in the repo |
| Gate target rerun | `gate_resume.py --no-build --only test-srcmap` | `PASS`, 1m03s |
| Full status summary | `gate_resume.py --status` | `total 145 | passed 145 | failed 0 | pending 0 | stale 0` |

The 14 checks are identical to before: main-file line number, header line
number and echo, `#if 0` line number, `#line` remapping, OFF restoring the old
numbers, `-S` and `-c` byte-identity, and `.loc` presence.

### 5.3 Criteria check

- §3.1 Scope: only `tests/run_srcmap_tests.py` + this bilingual doc; met.
- §3.2 Work directory: `mkdtemp` + cleanup on both exit paths; met.
- §3.3 Assertions: the 14 `check()` calls unchanged; met.
- §3.4 Test criterion: both the direct run and the `gate_resume` rerun pass;
  met.
- §3.5 No regression: `arkcc.exe` not rebuilt, other scripts unchanged; met.
- §3.6 Local boundary: only the two `test-srcmap` verifications were run, no
  new full command; met.
- §3.7 Worktree and delivery: file-by-file commit, pushed only to
  `origin master`; met.

---

## 6. Criteria revisions and deviations

1. **No criteria revision**: §3 is unchanged after implementation, and every
   §5 reading satisfies it.
2. **Cleanup timing**: the old script cleaned the fixed directory before
   creating it; since each run now gets a unique directory, cleanup happens on
   the cropped-build-failure and normal-finish return paths instead,
   semantically equivalent (no temp directory left behind).
3. **Leftover old directory**: earlier failing runs left `.tmp_scan/srcmap_gate`
   in the repo (already ignored by `.gitignore`); this batch neither modifies
   nor deletes it, leaving cleanup for when explicit permission is given.
4. **Script error output unchanged**: on link failure the script still prints
   only the last line; the error capture in `build_arkcc` was not widened, to
   keep the diff minimal.

---

## 7. Not done and limitations

- **No new full `make test`**: per §3.6 this needs separate approval; the gate
  status is back to 145/145 PASS (only `test-srcmap` was rerun).
- **Depends on a writable ASCII temp directory**: the 32-bit `ld.exe` cannot
  open output paths with non-ASCII characters; if the runtime points `TMP` /
  `TEMP` at a directory with non-ASCII characters, the same failure recurs.
  The gate environment already points `TMP` at an ASCII path, and other tests
  share this precondition.
- **No `--keep` switch**: the script still always cleans its work directory;
  debugging requires copying fixtures or temporarily keeping the directory.
- **Toolchain/environment issues untouched**: this batch only moves the build
  directory; it does not change the toolchain, `Makefile` or other tests.
- **Scope of conclusions**: results hold only for the current same-source
  32-bit mingw toolchain, a workspace path with non-ASCII characters, and the
  §0.2 environment.
