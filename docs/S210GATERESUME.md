# S210：可断点续跑的 `make test` 运行器

## 1. 背景

全量 `make test` 聚合了 142 个目标，逐个调用编译器、逐个比对文本 pin。在这台开发机上，每次启动 `arkcc` 都要把可执行文件里体积很大的 `.ark_buf` 段载入内存，单次调用约 9 秒，整套门禁要跑数小时。中途一旦被打断（Ctrl+C、关闭终端、进程被杀），已经跑过的目标全部作废，只能从头再来。

`tools/gate_resume.py` 把“跑全量门禁”拆成 142 个可单独记账的步骤：每个目标一结束就把它成功与否写入状态文件，下次从第一个没有通过的目标继续。

## 2. 用法

```sh
# 跑全量；被打断后重复同一条命令即可续跑
python tools/gate_resume.py

# 只看记录：通过/失败/待跑/过期 各多少，以及失败项
python tools/gate_resume.py --status

# 按 Makefile 的 test: 顺序列出全部目标
python tools/gate_resume.py --list

# 只跑若干目标（逗号分隔）
python tools/gate_resume.py --only test-bytefold,test-cmphoist

# 从某个目标开始（按 test: 顺序）
python tools/gate_resume.py --from test-reg16

# 已通过的目标也重跑
python tools/gate_resume.py --force

# 第一个失败就停
python tools/gate_resume.py --fail-fast

# 清空记录（全部，或配合 --only / --from 只清选中的）
python tools/gate_resume.py --reset
```

其它选项：`--timeout 秒`（单目标超时，默认 1800，0 表示不限时）、`--cc`（传给 make 的 CC）、`--no-build`（不先执行 `make arkcc`）。

运行器会用当前解释器的路径覆盖 `PYTHON`，并清掉 `PYTHONHOME`/`PYTHONPATH`，避免宿主机的 Python 环境变量泄漏进 make 的子进程；在 Windows 上还会补上 `OS=Windows_NT`，让 Makefile 选择 `arkcc.exe` 而不是 `arkcc`（MSYS bash 里的 `OS` 只是 shell 变量，原生 Python 子进程继承不到）。

## 3. 状态与日志

- 状态文件：`build/gate_resume/state.json`（`build/` 已被 `.gitignore` 忽略，不入库）。
- 每个目标的完整输出：`build/gate_resume/logs/<目标名>.log`；首次构建的输出在 `_build.log`。
- 状态文件每次写入都先写临时文件再原子替换，进程被强杀也不会留下半截 JSON；若文件损坏，会被改名为 `state.json.corrupt` 后重新开始。
- 互斥锁：`build/gate_resume/lock.json` 记录持有者的 PID。并发启动会被拒绝；上次运行被强杀留下的锁在确认 PID 已不存在后自动清除。
- 收到 Ctrl+C 时，运行器会先杀掉正在执行的 make 子进程树，再把当前目标标为 `interrupted` 并保存状态。

## 4. 已通过记录的失效规则

只有“输入没变”的通过记录才会被复用。每个目标的指纹覆盖：

1. `arkcc.exe`（或非 Windows 上的 `arkcc`）的 SHA-256；
2. `Makefile` 的 SHA-256；
3. 该目标配方里点名的文件（如 `tests/run_bytefold_tests.py`、`examples/*.c`）；
4. `tests/` 下没有被任何配方点名的 `*.py`，即共享的预言机与辅助模块。

因此：只改某一个 `run_*_tests.py` 只会让调用它的目标失效；重新编译编译器或修改共享预言机则会让全部目标失效。过期的通过记录在 `--status` 里显示为 `stale-pass`，下次运行会重跑。

## 5. 中断后续跑的实测

- `test-arm`、`test-c` 通过后再次调用，显示 `cached`，不重复执行。
- 启动 `test-x86` 后在运行中强杀运行器：`--status` 显示该目标为 `running`；再次执行同一条命令，运行器打印 `removing stale lock`，重跑 `test-x86` 并通过。
- `test-bytefold` 用该运行器完整跑通（3 分 15 秒）。

## 6. 限制

- 串行执行。多个目标会写仓库根目录和 `tests/` 下的同名中间文件，并行跑会互相覆盖，因此没有提供并行开关。
- 运行器只调度 `make test` 的目标，不改变任何门禁脚本的判据。
- 失败目标在续跑时默认重试；若失败是测试夹具本身的问题，修好夹具后直接重跑同一条命令即可，已通过的目标不会重跑（除非修改的是共享预言机）。
- 本机 `arkcc` 启动慢是 `.ark_buf` 段体积导致的，运行器不处理这一点；若之后减小该段，整套门禁会显著变快，届时状态指纹会因编译器二进制变化而自动全部失效。

## 7. 全量实跑（142/142）

`tools/gate_resume.py` 已在本机串行跑完全部 142 个目标：142 通过 / 0 失败 /
0 过期（细节见 `docs/S209GATEFIX.md` §6）。实跑中确认的两点运行经验：

- 外部扫描器会锁住 `C:\Windows\Temp` 下刚写出的文件（日志里大量
  `DeleteFileW failed (win32=5)`，个别测试的清理步骤随之抛 `PermissionError`）。
  用 `env VAR=...` 形式传入 `TMP/TEMP/TMPDIR=D:\AItools\tmp\gate_tmp`
  （不要与 `export PATH=...` 写在同一条 shell 命令里，否则这些变量进不了
  原生 Python 子进程）后不再出现。
- 运行器中断后直接重跑同一条命令即可续跑；本轮用它补完了 6 个修过 pin 的
  目标，耗时约 20 分钟。
