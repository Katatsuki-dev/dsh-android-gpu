# 为什么 adb 启动的 GPU 进程总在跑到一半被 Killed

> 设备：Redmi K50 Ultra（12 GB，无 root，Ubuntu 24.04 proot）
> 后端：MNN + OpenCL（Adreno 730）
> 症状：`diffusion_demo` 跑到 6% / 11% / 20% / 21% 随机位置被 `SIGKILL`，日志末尾只有一行 `Killed`

## 结论先放前面

**跟内存、温度、lmkd、oom_score_adj、模型格式全都无关。**
真因是：`adb shell` 的会话是由**持有 stdio 的那个进程**续命的。用
`setsid nohup ./demo > log 2>&1 < /dev/null &` 这种写法，重定向只挂在
`setsid` 那条命令上，`&` 起的子 shell **仍然握着会话的 pty**，
于是 adb 客户端一断，adbd 就收会话并对整个进程组发 `SIGKILL`。

## 决定性对照（同一份二进制、同一份模型）

| 启动写法 | `adb shell` 返回耗时 | 会话结束后 |
|---|---|---|
| `setsid nohup ./demo … > log 2>&1 < /dev/null &` | **41.4 s**（= demo 全程） | 随客户端 SIGKILL |
| `setsid sh -c "./demo … > log 2>&1" </dev/null >/dev/null 2>&1 &` | **< 100 ms** | **存活，PPID=1** |

第二种写法启动后，在 t=3s **杀掉本地 adb 客户端**，远端进程照样
14% → 42% → 71% → `run cost 37.99s`，图正常落盘。

第一行那个 `41.4s` 不是启动耗时，是 `adb shell` 一直在等 demo 跑完 ——
这就是"没脱干净"的判据。

## 可用写法（无 root、无 APK，已实测）

```bash
adb shell 'setsid sh -c "cd /data/local/tmp/mnnd && \
  LD_LIBRARY_PATH=. ./diffusion_demo_nm /data/local/tmp/mnnx 0 0 3 20 42 \
  /data/local/tmp/out.png \"prompt\" > /data/local/tmp/run.log 2>&1" \
  </dev/null >/dev/null 2>&1 &'
```

三条缺一不可：

1. 整个任务塞进 `setsid sh -c "..."`（新会话、无控制终端）
2. **最外层**那条后台命令也要 `</dev/null >/dev/null 2>&1`，不能只给内层
3. 结尾 `&`，**判据是 `adb shell` 返回 < 100ms**；返回慢就是没脱干净

更稳的做法是把任务写成一个脚本推到手机上，外层只负责脱壳：

```sh
# /data/local/tmp/run.sh
#!/system/bin/sh
cd /data/local/tmp/mnnd || exit 1
LD_LIBRARY_PATH=. ./diffusion_demo_nm /data/local/tmp/mnnx 0 0 3 12 120 \
  /data/local/tmp/mnnd/out.png "prompt here" > /data/local/tmp/mnnd/run.log 2>&1
```

```bash
adb push run.sh /data/local/tmp/run.sh
adb shell 'chmod 755 /data/local/tmp/run.sh'
time adb shell 'setsid sh /data/local/tmp/run.sh </dev/null >/dev/null 2>&1 &'
# → 54 ms，之后随便开新的 adb shell 去 tail run.log，不用挂任何会话
```

查进程时记得 `grep -v grep` —— grep 自己会被算进存活数。

## 排查过程中被排除的东西

| 假设 | 怎么排除的 |
|---|---|
| 内存不足 | 被杀时 `MemAvailable` 2.3 GB～7.6 GB；有一次 `MemFree` 还有 2.3 GB 照样被杀 |
| 温度 | 电池 30℃，`thermal_zone` 全在 27℃ |
| lmkd | logcat 里搜不到该 pid 的任何 Kill 记录；同时段 lmkd 只杀了 `oom_score_adj 905` 的缓存进程 |
| MIUI MiSight 单进程门限 | MiSight 只是**事后上报**（`Reason: lmkdWillThrottled`），不是执行者 |
| `oom_score_adj` | 已设 `-1000`，仍被杀 |
| 步数 / 提示词 | 同样 12 步、同一段词，会话保活时跑完，会话断掉时被杀 |
| GPU 驱动泄漏 | 干净重启后第一次跑也照样被杀 |

被杀时刻在 6%–21% 之间乱跳，正是因为它跟推理阶段无关，
只跟**客户端何时消失**有关。

## 修正：之前那条「外置权重才是真因」的结论不成立

本文档早期版本写过「SIGKILL 的真因是模型用单文件 flatbuffer（权重内嵌），
改成外置权重（`.mnn` + `.mnn.weight`）就好了」。**这条要推翻。**

- 同一份外置权重模型：会话保活时 108 s / 87 s 都跑完；会话一断，任意进度被杀
- 变量只有一个：会话生命周期。权重打包方式没有任何机制能导致 `SIGKILL`

正确的表述是：

> `SIGKILL` 的真因是 adb 会话 teardown 时对进程组发 `SIGKILL`，
> 与权重打包方式无关。外置权重只影响**加载路径与峰值内存**
> （外置时把 864 MB 的图结构换成 791 KB 图 + 按需读的 `.mnn.weight`），
> 是好优化，但不是这个 bug 的解。

## 顺带记下的两件事

1. `stable_diffusion.cpp` 里 `Memory_Normal` 那行改动只对**省时间**有意义
   （151 s → 97 s）；`precision = Precision_Low` 和 `MNN_GPU_TUNING_FAST`
   **本来就是开着的**，不要以为是漏了开关。
2. `adb shell` 能把自己子进程的 `oom_score_adj` 写到 `-1000`，
   但写不了别的 uid 的进程（`Permission denied`），没法给普通 App 上保险。

## 这份实现的限制（别自欺）

- **分辨率写死在 512×512**：`mLatentVar = _Input({1, 4, 64, 64})`，
  噪声缓冲固定 16384 个 float，`shapeMutable = false`。想要竖幅得改 latent 形状
  并重新导出模型，不是改个参数的事。
- **不支持负面提示词、不支持 CFG**：整个 demo 只收一个 prompt 字符串。
- 12 步时人脸容易糊，25 步以上明显好转，代价是单张 3 分钟左右。
- OpenCL 这条路只有 fp16 精度，跟 CPU 侧 gguf 量化是两种不同的观感。

## 附：这套东西不是为某个具体用途写的

仓库里只有方法、命令、失败记录和数字。没有模型权重、没有生成结果、
没有订阅和密钥 —— 换任何 SD1.5 架构的模型，本文档的每一步都一样成立。
