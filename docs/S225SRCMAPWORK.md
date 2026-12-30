# S225：`test-srcmap` 构建目录改到 ASCII 临时路径

[English](S225SRCMAPWORK.en.md) | 中文

**状态**：本批是**门禁环境修复批**（2026-12-30，HEAD `25cff90` + 当前工作区
未提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接本轮全量
`make test` 结果 144/145 PASS，唯一 FAIL 为 `test-srcmap`。§3 的冻结判据在
**改动任何测试或源码之前**写死并先单独提交、推送；§5 / §6 / §7 已在实现与
局部验证后回填。不跑新的全量 `make test`（须另行请示），不删除任何文件，
不改断言逻辑。

---

## 0. 口径（测量前写死）

1. **对象测试**：`test-srcmap`（脚本 `tests/run_srcmap_tests.py`，由
   `run_chainfold_tests.py` 的 `build_arkcc(where, defines, name)` 构建
   `-DARKCC_FEATURE_LINE_MAP=0` 的裁剪版编译器）。
2. **工具链与环境**：同源 32 位 mingw gcc（工具链版本 16.2.0），`CC` 取
   环境变量；`TMP` / `TEMP` / `TMPDIR` 指向 ASCII 临时目录；`OS=Windows_NT`。
   本地验证复用 `tools/gate_resume.py` 的同名环境。
3. **失败基线**（本轮全量门禁实测）：全量 145 项中 144 PASS、1 FAIL；
   `test-srcmap` 退出码 2，耗时约 1 分 04 秒。`build/gate_resume/logs/`
   中该目标日志只有两行：`FAIL the -DARKCC_FEATURE_LINE_MAP=0 build did not
   link: collect2.exe: error: ld returned 1 exit status`；其中真实 linker
   诊断是 `ld.exe: cannot open output file <含中文的工作区路径>\.tmp_scan\
   srcmap_gate\arkcc_off.exe: No such file or directory`。
4. **对照探针**（写判据前只读复现）：用与 `build_arkcc` 完全相同的编译
   命令与源文件列表，只把 `-o` 目标改到 ASCII 临时目录，链接成功（返回码 0）。
   故失败发生在 32 位 `ld.exe` 打开含非 ASCII 字符的输出路径时，与
   `-DARKCC_FEATURE_LINE_MAP=0` 裁剪、tidy 段代码或 S223/S224 改动无关。
5. **结论边界**：结论只对当前 32 位 mingw 工具链与含非 ASCII 字符的工作区
   路径成立；换用能处理非 ASCII 路径的 linker 时，本改动只是把临时文件放到
   系统临时目录（`TMP` / `TEMP` 优先），测试语义等价。

---

## 1. 目标（用户指令）

> 「把 test-srcmap 的构建目录改到 ASCII 临时路径，先冻判据文档推 gitee 再改」

**硬目标**：`tests/run_srcmap_tests.py` 的裁剪构建与全部夹具不再落在仓库相对
目录 `.tmp_scan/srcmap_gate`，改为落在临时目录（`tempfile.mkdtemp`，遵循
`TMP` / `TEMP` / `TMPDIR`）；`test-srcmap` 全部既有断言通过、退出码 0；
不改断言逻辑、期望值、编译器源码或其他测试。

---

## 2. 只读调查（写判据前已确认的事实）

### 2.1 失败点定位

`tests/run_srcmap_tests.py` 当前把工作目录固定为
`os.path.abspath(os.path.join('.tmp_scan', 'srcmap_gate'))`，并先
`shutil.rmtree` 再 `os.makedirs`；`build_arkcc` 用该目录拼接
`arkcc_off.exe` 作为 `-o` 目标。工作区路径含中文字符，32 位 `ld.exe` 无法
创建该输出文件，链接失败，脚本打印 `FAIL ... did not link` 后返回 1，
`collect2.exe` 之外的错误行未被脚本捕获，只保留了最后一行。

### 2.2 与其他测试的差异

仓库内其余使用 `build_arkcc` 的测试均以 `tempfile.mkdtemp(prefix=...)`
建立工作目录（随后 `try/finally` 中 `shutil.rmtree`）；在全量门禁下
`TMP` 指向 ASCII 临时目录，因此这些测试的裁剪构建均通过。只有
`run_srcmap_tests.py` 固定在仓库内相对路径，且注释写明「刻意不用
`tempfile.mkdtemp()`，避免临时文件落 C 盘」。该理由与「用临时目录」并不
冲突：临时目录由 `TMP` / `TEMP` 决定，门禁环境已将其指向非 C 盘路径；
未设置时系统默认路径同样为 ASCII 字符。

### 2.3 受影响面

改动只涉及 `tests/run_srcmap_tests.py` 的工作目录建立与清理；夹具文件名、
调用参数、14 个 `check()` 断言及其期望文本均不变。`tools/gate_resume.py`
的指纹覆盖 `tests/` 下的脚本，修改该文件只会使 `test-srcmap` 失效并在
下次运行时重跑，不影响其他目标的缓存。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **改动范围**：只改 `tests/run_srcmap_tests.py`（工作目录建立/清理与
   相应注释、`import tempfile`）与 `docs/S225SRCMAPWORK*.md`；不改
   `src/`、`include/`、`Makefile`、其他 `tests/` 脚本；不删除文件；既有
   未提交 WIP 不动（不提交、不回滚、不删除）。
2. **工作目录形态**：删除固定仓库相对目录 `.tmp_scan/srcmap_gate` 的写法，
   改为 `tempfile.mkdtemp(prefix='arkcc_srcmap_')`；脚本退出（正常结束与
   裁剪构建失败两个返回路径）时清理该目录；`work` 下夹具文件名、`run()`
   的工作目录与参数保持不变。
3. **断言不变**：原有 14 个 `check()` 调用（主文件行号、头文件行号与回显、
   `#if 0` 行号、`#line` 重映射、OFF 还原旧行号、`-S` 与 `-c` 逐字节一致、
   `.loc` 存在）逐字保留，不改断言逻辑、期望值或夹具源码。
4. **测试判据**：在与全量门禁相同的环境下运行
   `tests/run_srcmap_tests.py ./arkcc.exe`，退出码 0，全部检查通过、
   输出 `0 failed`；`gate_resume.py --only test-srcmap` 重跑 PASS；
   工作目录落在 `TMP` 指定的 ASCII 临时目录下，不再出现仓库内
   `.tmp_scan/srcmap_gate`。
5. **无回归**：默认编译器产物与行为不变；不重建 `arkcc.exe`；其他测试
   脚本内容不变；`test-srcmap` 的裁剪构建仍需成功（链接返回 0）。
6. **局部验证边界**：本批只跑 `test-srcmap`（直接运行与经
   `gate_resume.py --only test-srcmap` 各一次），不跑新的全量
   `make test`（须另行请示）；同目标连续 3 次失败停止并请示。
7. **工作区与交付**：既有未提交 WIP 保持原样；逐文件 `git add`，禁用
   `git add -A`；只推 `origin master`；文档用 LF，不暴露本机路径，不用
   ASCII 图，中英文成对；讲方法不说绝对话（写明前提与失效条件）。

---

## 4. 实现计划

1. 在 `tests/run_srcmap_tests.py` 中用 `tempfile.mkdtemp(prefix=
   'arkcc_srcmap_')` 替代仓库相对目录，并在退出路径清理。
2. 直接运行 `tests/run_srcmap_tests.py ./arkcc.exe`，核对 14 项检查与
   退出码，确认临时目录位置。
3. 用 `gate_resume.py --no-build --only test-srcmap` 重跑该门禁目标，
   记录 PASS 与耗时。
4. 回填 §5 / §6 / §7，逐文件提交并推送 `origin master`；汇报改动、
   读数与剩余风险。

---

## 5. 实现记录与实测读数

### 5.1 改动清单

只改 `tests/run_srcmap_tests.py`（+7 / -4 行）并回填本双语文档；未改
`src/`、`include/`、`Makefile` 或其他 `tests/` 脚本；未删除文件；既有
未提交 WIP 未动。

| 位置 | 改动 |
| --- | --- |
| 导入区 | 新增 `import tempfile` |
| 工作目录建立 | 删除 `.tmp_scan/srcmap_gate` 的固定相对目录写法（含先 `rmtree` 再 `makedirs`），改为 `work = tempfile.mkdtemp(prefix='arkcc_srcmap_')`，并更新注释说明 ASCII 临时路径的原因 |
| 裁剪构建失败返回前 | 清理 `work` 后再打印 `FAIL` 并返回 1 |
| 正常结束返回前 | 清理 `work` 后再返回 0 / 1 |

夹具文件名、`run()` 的参数与工作目录、14 个 `check()` 调用及其期望文本
逐字未改。

### 5.2 实测读数

环境同 §0.2（同源 32 位 mingw gcc 16.2.0，`TMP` / `TEMP` / `TMPDIR` 指向
ASCII 临时目录，`OS=Windows_NT`）。

| 验证项 | 命令入口 | 结果 |
| --- | --- | --- |
| 直接运行 | `tests/run_srcmap_tests.py ./arkcc.exe` | 退出码 0；14 项 `[ok  ]`、0 项失败，结尾 `0 failed` |
| 临时目录位置 | 同上 | 工作目录落在 `TMP` 指定的 ASCII 临时目录（`arkcc_srcmap_` 前缀）；运行结束后已移除；仓库内不再生成 `.tmp_scan/srcmap_gate` |
| 门禁目标重跑 | `gate_resume.py --no-build --only test-srcmap` | `PASS`，耗时 1m03s |
| 全量状态汇总 | `gate_resume.py --status` | `total 145 | passed 145 | failed 0 | pending 0 | stale 0` |

14 项检查内容与此前脚本完全一致：主文件行号、头文件行号与回显、`#if 0`
行号、`#line` 重映射、OFF 还原旧行号、`-S` 与 `-c` 逐字节一致、`.loc` 存在。

### 5.3 冻结判据对照

- §3.1 范围：仅 `tests/run_srcmap_tests.py` + 本双语文档，满足。
- §3.2 工作目录：`mkdtemp` + 两条退出路径清理，满足。
- §3.3 断言：14 个 `check()` 未改，满足。
- §3.4 测试判据：直接运行与经 `gate_resume` 均通过，满足。
- §3.5 无回归：未重建 `arkcc.exe`，其他脚本未改，满足。
- §3.6 局部边界：只跑了 `test-srcmap` 的两次验证，未跑新的全量命令，满足。
- §3.7 工作区与交付：逐文件提交，只推 `origin master`，满足。

---

## 6. 判据修订与偏差说明

1. **无判据修订**：§3 冻结判据在实现后未改动，§5 读数逐条满足。
2. **清理时机**：原脚本在建立前清理固定目录；改后目录每次唯一，改为在
   裁剪构建失败与正常结束两条返回路径清理，语义等价（不残留临时目录）。
3. **旧目录残留**：此前失败的运行已在仓库内留下 `.tmp_scan/srcmap_gate`
   目录（`.gitignore` 已忽略）；本批不改动、不删除，留待有明确许可时清理。
4. **未改脚本错误输出**：链接失败时仍只打印最后一行错误，未扩展
   `build_arkcc` 的错误捕获范围，保持本批改动最小。

---

## 7. 未做与限制

- **未跑新的全量 `make test`**：按 §3.6 须另行请示；门禁状态已恢复到
  145/145 PASS（仅重跑了 `test-srcmap` 一项）。
- **依赖临时目录可写且为 ASCII**：32 位 `ld.exe` 无法打开含非 ASCII 字符
  的输出路径；若运行环境把 `TMP` / `TEMP` 指向含非 ASCII 字符的目录，
  本问题会以同样方式复现。门禁环境已把 `TMP` 指向 ASCII 路径，其他测试
  同样依赖这一前提。
- **未增加 `--keep` 开关**：脚本仍总是清理工作目录，调试时需自行复制
  夹具或临时改为保留。
- **未清理既有工具链/环境问题**：本批只改构建目录位置，不改工具链、
  `Makefile` 或其他测试。
- **结论边界**：结果只对当前同源 32 位 mingw 工具链、含非 ASCII 字符的
  工作区路径与 §0.2 环境成立。
