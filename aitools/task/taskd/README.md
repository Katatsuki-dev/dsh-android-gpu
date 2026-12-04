# 托管 / taskd — 长任务不因 kill -9 归零

> 作者：**Little Code Sauce（小代码酱）** · MIT · 2026
> 任务交给它，进程没了也还在；重启自己接着跑，不靠内存。

写给后来接手的人：这套东西的脾气是「宁可多写一行账本，也不相信进程还活着」。
如果你要改它，先跑 `tests/acceptance.sh`，那个 1GiB 的 kill -9 是我留给你的门槛。
—— 小代码酱

下载 1GB 模型、跑几十步推理、编译到一半被系统杀掉——普通脚本一死就全丢。taskd 把每个任务写成一条账本记录（SQLite），进度和检查点持续落盘；守护进程被 `kill -9` 之后重启，会认出未完成任务并从断点续跑。

```sh
taskd submit --kind download --url https://example.com/model.bin --output /root/models/model.bin
taskd list
taskd status t1205...
taskd wait t1205...        # 完成返回 0，失败返回 1
```

## 它怎么做到

| 层 | 做法 |
|---|---|
| 账本 | `state/tasks.db`（SQLite WAL）：任务 id、spec、状态、进度、检查点、已用时间、最后错误、pid 全部落盘 |
| 守护 | `taskd daemon` 每 0.4s 扫一次账本，拉起 `queued` 任务、回收退出的 worker、检查内存 |
| 续跑 | 启动时把所有 `running` 任务判为“上次没跑完”，先杀掉残留 worker，再按检查点重新入队 |
| 下载 | HTTP `Range`，`.part` 文件大小就是断点；服务端不支持 Range 时重下并记事件 |
| 推理 | 每完成一步写检查点 + 结果 jsonl；重启按已落盘步数继续，不重复 |
| 编译 | `steps` 任务按步检查点，崩在第 N 步就从第 N 步重跑（该步本身至少执行一次） |
| 留痕 | 完成/失败/取消都写终态 + 事件流水 + 每轮日志，进程内存丢了也不影响 |

worker 是被守护进程拉起的独立进程，守护进程死了它也随进程组一起死；重启后一律从账本恢复，不猜。

## 命令

```
taskd submit --kind download --url URL --output PATH [--sha256 HEX] [--size N] [--critical]
taskd submit --kind infer    --steps N [--step-seconds S]
taskd submit --kind steps    --step "cmd1" --step "cmd2" [--cwd DIR]
taskd submit --kind shell    --cmd "cmd"
taskd list [--state running,done] [--json]
taskd status ID [--json]        # 状态 / 已用时间 / 进度 / 检查点 / 最后错误
taskd events ID [--json]        # 事件流水
taskd log ID [--lines 80]       # worker 日志尾部
taskd wait ID [--timeout S]     # 阻塞等终态
taskd pause ID | resume ID | cancel ID | rm ID
taskd daemon start|stop|status|foreground
taskd pressure on|off|status    # 模拟内存压力
taskd serve [--port 17350]      # 只读 HTTP 查询
taskd doctor
```

`submit --wait` 提交后直接等结果。`--critical` 表示内存降级时也不暂停。

## 查询接口

- CLI：`taskd status ID --json` 返回完整字段（state、progress、elapsed、checkpoint、last_error、run_no、output）。
- HTTP（仅手动 `taskd serve` 时启动，只绑 `127.0.0.1:17350`）：
  - `GET /tasks` 全部任务
  - `GET /tasks/<id>` 单任务
  - `GET /events/<id>` 事件
  - `GET /health`

## 内存降级

守护进程读 `/proc/meminfo` 的 `MemAvailable`：

- 低于 `mem_low_mb`（默认 512）：把**非 critical** 的运行中任务 `SIGSTOP`，状态改 `paused`，事件记 `degraded`；不再拉起新任务（critical 除外）。
- 回到 `mem_high_mb`（默认 900）以上：`SIGCONT` 被降级的任务，状态回 `running`。
- `taskd pressure on` 用标记文件模拟紧张，方便测试，不真的吃内存。

任务是被暂停而不是被杀，内存回来后继续跑。

## 状态文件

```
state/
├── tasks.db        账本（任务+事件+meta）
├── daemon.json     守护进程 pid/pgid
├── daemon.log      守护进程日志
├── config.json     可选：max_workers / mem_low_mb / mem_high_mb / max_attempts
├── pressure.on     内存压力模拟标记
├── parts/          下载中的 .part
├── artifacts/      infer 结果、导出物
└── logs/<id>.log   每轮 worker 日志（含 resume at byte 记录）
```

`TASKD_HOME` 可覆盖默认目录（测试用）。

## 验收（真机执行记录）

`bash tests/acceptance.sh`：本地 1GiB Range 服务器（24MiB/s），下载到 20.8% 时 `kill -9` 整个守护进程组：

```
server size=1073741824 sha256=144a968c...92bfe
task=t1205021914bc6f
progress 20.8%  213.0 MiB / 1.0 GiB
kill -9 进程组 31105（.part=230686720 字节）
-- 重启守护进程
state=running  run=2  checkpoint {"offset": 270532608, ...}
done 100.0%
size=1073741824  sha256=144a968c...92bfe   ← 与源一致
recovered → start run 2 → done
PASS: 1GiB 下载中途被 kill -9，重启后从 230686720 字节续传完成，sha256 一致，run=2
```

功能自检 `bash tests/selftest.sh` 覆盖：infer 中途 kill 后按步续跑无重复、steps 暂停/恢复、内存降级只暂停非关键任务、失败任务终态与 last_error 落盘、HTTP/CLI 查询，全部通过。

## 已知边界

- `steps` 的检查点粒度是“步”：崩在某步中间，该步会重跑一次（至少一次语义）。
- `shell` 单命令不可检查点，重启后从头跑；需要续跑请拆成 `steps`。
- 下载续传要求服务端支持 `Range`；不支持时会从头下载并在事件里写明。
- 服务端不给 `Content-Length` 时进度无法按字节显示，但任务仍能完成。
- 守护进程按 `pid + /proc/<pid>/stat starttime` 识别残留 worker，避免 pid 复用误杀。
- 手机 proot 里 `MemAvailable` 是主机视角的读数，阈值按实际机器调整 `config.json`。

## 端口

17350（只读查询 API，需手动 `taskd serve`；默认不监听）。
