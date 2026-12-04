# MNN diffusion_demo：14% 崩溃定位与出图记录

> 设备：Redmi K50 Ultra（`22081212C` / SM8475 / Android 15 / HyperOS 3.0.4 / 无 root）
> 运行位置：`/data/local/tmp/mnnd/diffusion_demo`（Android 层，`adb shell` 身份，cpuset=background 0-2）
> 模型：`/data/local/tmp/mnng`（通用）与 `/data/local/tmp/mnnd/model`（融合）
> 记录时间：2026-12-04 11:26–12:10

---

## 0. 结论速览：4 个组合，只有 2 个能出图

| 模型 | 后端 | 结果 | 关键数字 |
|---|---|---|---|
| `mnng`（通用） | CPU `0` | ✅ 出图 | 20 步 151s，每步 ~4.7s，VAE 11s，RSS 峰值 4.6GB |
| `mnng`（通用） | OpenCL `3` | ❌ 14% 被 SIGKILL | MIUI `MiSight`：进程 GPU 2.59GB > 1.5GB 门限 |
| `mnnd`（融合） | CPU `0` | ❌ 4% SIGSEGV | `CPURaster::onResize` 空指针（fault addr 0x0） |
| `mnnd`（融合） | OpenCL `3` | ✅ 出图 | 20 步 177s；**改 `Memory_Normal` 后 97.2s**（每步 4.0s，VAE 7.2s）→ 见第 12 节 |

**「14% 段错误」有两个不同的真身**，取决于后端：

1. **CPU**：UNet 第一次 `forward` 要一次性申请大块内存（实测 RSS 峰值 4.6GB）。系统余量不足时
   `CPUBackend` 分配失败（`Alloc buffer error for cpu backend`）→ 张量维度变 0 → 空指针 → 段错误。
2. **OpenCL + 通用模型**：不是段错误，是 MIUI 的 GPU 内存看门狗直接 `SIGKILL`。

**要让 demo 稳定出图：`mnng` + CPU + ≥10 步**（20 步最稳），跑之前 MemAvailable 要 ≥2GB。

---

## 1. 进度条语义（读日志前必须知道）

`transformers/diffusion/engine/src/stable_diffusion.cpp`：

```cpp
progressCallback(1 * 100 / (iterNum + 3));        // text_encoder 跑完
progressCallback((2 + i) * 100 / (iterNum + 3));  // 第 i 个 unet step 跑完
```

`iterNum=4` → `14% → 28% → 42% → 57% → 71% → 100%`。
**14% = 文本编码完成、UNet 一个 step 都还没出来**。所有失败都发生在这一格里：
`mModules[0].reset()`（释放 text encoder）→ `forwardWithResizeCache(1, ...)` 的
`Session_Resize_Fix`（建缓存、分配全部中间张量）。

---

## 2. 抓栈方法（这套命令每次都用）

`adb shell` 没有 `stdbuf`；`nohup ... > file` 时 stdout 块缓冲，进程被 `SIGKILL` 会丢光日志。对策：

```bash
# 设备侧 logcat，不依赖 adb 连接存活
adb shell 'logcat -c; (logcat -b main -b crash -v threadtime > /data/local/tmp/lc.log 2>&1 &)'
# 设备侧跑 demo
adb shell 'cd /data/local/tmp/mnnd && LD_LIBRARY_PATH=$PWD nohup ./diffusion_demo \
  /data/local/tmp/mnng 0 0 0 20 42 /data/local/tmp/out.png "a prompt" \
  > /data/local/tmp/run.log 2>&1 &'
# 事后
adb shell 'logcat -d -b crash -v threadtime | grep -A40 "Fatal signal"'
```

三个坑：

- **别用 `ulimit -v` 当保护伞**：`-v 4000000` 连 usage 都打不出就 `Aborted`，`8000000` 也挂，
  `12000000` 才正常启动（MNN 静态初始化就预留 >8GB 虚拟地址）。用它限内存 = 人为制造 `Alloc buffer error`。
- **`SUCCESS!` 不是成功**：`imwrite` 不检查数据，OOM 后会写出 65 字节的空 PNG。
- **没有 `Fatal signal` 就不是崩**：被 `lmkd` / MIUI 杀只有 `Sending signal. PID: xxx SIG: 9`。

---

## 3. 通用模型 + CPU：链路本身是通的

```bash
./diffusion_demo /data/local/tmp/mnng 0 0 0 4 42 /data/local/tmp/out_cpu_gen.png "a photo of a cat"
#                 资源路径          类型 内存 后端 步数 种子 输出
```

**内存紧张时（用户看到的 14%）**：

```
load, 43, cost time: 1315.47 ms
text_encoder, 187, cost time: 342.21 ms
Progress: 14%
Alloc buffer error for cpu backend
StaticModule resize failed before input copy: 1
code=1 in onForward, 847
Fix: 0 - Total: 0, rate = nan
Broad cast error, dim1 = 0, dim2 = 4
Progress: 28%
...
Error for compute convolution shape ... inputChannel: 0, batch:0, width:0, height:0
null dest or source for image process
SUCCESS! write generated image to /data/local/tmp/out_cpu_gen.png   ← 65 字节垃圾
```

`Alloc buffer error for cpu backend` 出自 `source/backend/cpu/CPUBackend.cpp:658`
（`mStaticAllocator->alloc(size)` 返回 `chunk.invalid()`）。**这是内存不够，不是模型坏。**
之后所有算子拿到 0 维张量（`Fix: 0 - Total: 0, rate = nan`），再往下就是空指针。

**内存够时同一命令**：`load 1517ms → text_encoder 245ms → unet step0 47.6s → 每步 6.2s → vae 11.4s`，
`run` 总 80.3s。进程 RSS 峰值 **4.65GB**，MemAvailable 一度掉到 808MB。

> 11:26 那一次就是这么把系统打满的：`lowmemorykiller: Kill 'io.github.ccch1mneyyy.dsh_app'`
> ——**DSH App 被自己跑的 demo 挤死，adb 无线调试跟着断**，所以「adb 掉线」和「14% 崩溃」是同一个根因。

**4 步出来的图是纯噪声**（PLMS `step=1000/4`，太少），不是链路坏。

---

## 4. 通用模型 + OpenCL：被 MIUI 掐死（不是 segfault）

```bash
./diffusion_demo /data/local/tmp/mnng 0 0 3 4 42 /data/local/tmp/out_ocl.png "a photo of a cat"
```

```
Can't open file:.tempcache
Load Cache file error.
load, 43, cost time: 7282 ms
text_encoder, 187, cost time: 101 ms
Progress: 14%            ← 到此为止，进程消失，crash 缓冲区里没有 Fatal signal
```

真正死因在 `main` 缓冲区：

```
I Process : Sending signal. PID: 27914 SIG: 9
D MiSight: {"Gpu":"./diffusion_demo, occurring GpuMemory OOM
    proc_name: ./diffusion_demo
    proc_size: 2593480(kB)         ← 2.59 GB
    proc_threshold: 1572864(kB)    ← 1.5 GB 单进程门限
    total_size: 2746244(kB)
    total_threshold: 2621440(kB)}  ← 2.5 GB 全局门限
D MiEvent : report:EventId 901004202 ... occurring GpuMemory OOM
```

`stable_diffusion.cpp::load()` 里已经设了 `precision = Precision_Low`（OpenCL 走 fp16），
通用模型展开后的中间张量仍然 >2.5GB。**1.5GB 门限是 MIUI 写死的，无 root 改不了**，
所以这条路对 `mnng` 是死路，只能换模型或换后端。

---

## 5. 融合模型 + CPU：真·段错误，栈已经拿到

```bash
./diffusion_demo /data/local/tmp/mnnd/model 0 0 0 20 42 /data/local/tmp/out_cpu20_d.png "a photo of a cat"
```

```
text_encoder, 187, cost time: 315 ms
Progress: 4%             ← iterNum=20 时 4% 就是「text encoder 完成」
(进程消失)
```

`logcat` 里拿到完整 tombstone：

```
F libc : Fatal signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr 0x0
         in tid 15575 (diffusion_demo), pid 15575 (diffusion_demo)
F DEBUG: signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr 0x0000000000000000
F DEBUG: Cause: null pointer dereference
F DEBUG: Cmdline: ./diffusion_demo /data/local/tmp/mnnd/model 0 0 0 20 42 ...
F DEBUG: 13 total frames
F DEBUG:   #00 pc 000000000030eea4  /data/local/tmp/mnnd/diffusion_demo
F DEBUG:   #01 pc 00000000005905a4
F DEBUG:   #02 pc 000000000058eff4
F DEBUG:   #03 pc 0000000000588110
F DEBUG:   #04 pc 00000000005ccd84
F DEBUG:   #05 pc 00000000005b8b70
F DEBUG:   #06 pc 00000000005b8b98
F DEBUG:   #07 pc 00000000005b8b98
F DEBUG:   #08 pc 00000000005ea674
F DEBUG:   #09 pc 00000000005ec588
F DEBUG:   #10 pc 00000000005edb68
F DEBUG:   #11 pc 00000000001ccb9c
F DEBUG:   #12 pc 0000000000058108  libc.so (__libc_init+120)
```

设备上符号不可读（`NOTE: run setenforce 0 to make the libraries readable`），
用本地同一份构建（`/root/MNN/build-and/diffusion_demo`，字节数一致 9212016）符号化：

```bash
aarch64-linux-gnu-addr2line -f -C -i -e diffusion_demo \
  0x30eea4 0x5905a4 0x58eff4 0x588110 0x5ccd84 0x5b8b70 0x5b8b98 0x5ea674 0x5ec588 0x5edb68 0x1ccb9c
```

```
MNN::CPURaster::onResize(...)                     ← 崩在这里
MNN::Pipeline::_allocForTensor(int,bool,bool)
MNN::Pipeline::fixResizeCache()
MNN::Session::fixResizeCache()
MNN::Express::StaticModule::onOptimize(MNN::Interpreter::SessionMode)
MNN::Express::Module::traceOrOptimize(...)        ×2
MNN::DIFFUSION::StableDiffusion::forwardWithResizeCache(int, ...)
MNN::DIFFUSION::StableDiffusion::unet(...)
MNN::DIFFUSION::StableDiffusion::run(...)
main
```

`CPURaster::onResize` 里第一件事就是遍历 `des->regions[i]` 并 `TensorUtils::getDescribe(slice.origin)`
（`source/backend/cpu/CPURaster.cpp:397`）。`origin` 为空 → `fault addr 0x0`。

**结论：`mnnd`（融合）图里有 CPU 后端补不齐的算子/输入，`Session_Resize_Fix` 阶段就空指针；
这个模型是给 OpenCL 用的，CPU 上必崩，和步数、内存都无关。**

---

## 6. 融合模型 + OpenCL：能跑，也能出图

```bash
./diffusion_demo /data/local/tmp/mnnd/model 0 0 3 4 42 /data/local/tmp/out_ocl2.png "a photo of a cat"
```

```
load 2131 ms | text_encoder 107 ms | Progress: 14%
Progress: 28%  unet step0 70830 ms    ← 首次含 OpenCL kernel 调优
Progress: 42%  unet step1  7103 ms
Progress: 57%  unet step2  7134 ms
Progress: 71%  unet step3  7406 ms
vae_decoder 102521 ms                 ← VAE 首跑也吃调优
SUCCESS! → out_ocl2.png (512×512, 796KB)
Update cache to .tempcache, size = 1060396
```

**没有被 MiSight 杀** → 融合模型的 GPU 中间张量压在 1.5GB 门限内。

20 步版本（同一模型、同一后端、`.tempcache` 已生成）：

```
unet step0 20780 ms | 之后每步 6.6–7.3 s | run 总 177425 ms
```

**结论：要 GPU 就用 `mnnd/model`；要 CPU 就用 `mnng`。两个模型不能互换后端。**

---

## 7. 出图证据

### `mnng` + CPU + 20 步（151s）

```bash
./diffusion_demo /data/local/tmp/mnng 0 0 0 20 42 /data/local/tmp/out_cpu20.png \
  "a photo of a cat, sitting on a wooden table, soft window light"
# run, 320, cost time: 151005 ms   → 512×512，均值 (137,129,137)，std ~78
```

![mnng-CPU-20step](out_cpu20.png)

### `mnnd` + OpenCL + 20 步（177s）

![mnnd-OpenCL-20step](out_ocl20.png)

同一 prompt、同一 seed，两个模型构图不同（`mnnd` 更偏「窗边人物剪影」），说明融合模型确实换了权重/图。

---

## 8. 排障速查表

| 现象 | 判据 | 处理 |
|---|---|---|
| 14% 后进程消失，无 backtrace | `logcat` 有 `Sending signal ... SIG: 9` + `MiSight ... GpuMemory OOM` | 换 `mnnd/model`，或改回 CPU |
| 14% 后满屏 `Alloc buffer error` / `Fix: 0 - Total: 0` | stdout 有 `CPUBackend.cpp:658` 那条 | 腾内存（关 sd-cli / 浏览器），MemAvailable ≥2GB |
| `SUCCESS!` 但图 65 字节 | `ls -l` | 前面 OOM 的连带产物，不算成功 |
| 壳里跑到某个进度就不动了（CPU 0%） | `/sys/fs/cgroup/uid_*/pid_*/cgroup.freeze` = 1 | 壳被 MIUI 冻结：拉回前台，跑完立刻 force-stop |
| 4% / 14% 直接 `Fatal signal 11 ... fault addr 0x0` + `CPURaster::onResize` | tombstone 符号化 | 这是 `mnnd` 跑 CPU，换 `mnng` 或换 OpenCL |
| 图是噪声 | 步数 4–6 | 加到 20 步 |
| adb 突然掉线、会话被打断 | `lowmemorykiller: Kill 'io.github.ccch1mneyyy.dsh_app'` | 同 OOM；无线调试开关会跟着断，需手动重开 |
| `ulimit -v` 后连 usage 都 `Aborted` | — | MNN 预留 >8GB 虚拟地址，别用 `ulimit -v` |

---

## 9. 复现清单

```bash
# 0) 腾内存
adb shell 'grep MemAvailable /proc/meminfo'        # 要 > 2GB

# 1) 抓栈（可选）
adb shell 'logcat -c; (logcat -b main -b crash -v threadtime > /data/local/tmp/lc.log 2>&1 &)'

# 2) 出图（稳）
adb shell 'cd /data/local/tmp/mnnd && LD_LIBRARY_PATH=$PWD nohup ./diffusion_demo \
  /data/local/tmp/mnng 0 0 0 20 42 /data/local/tmp/out.png "your prompt" \
  > /data/local/tmp/run.log 2>&1 &'
adb shell 'tail -f /data/local/tmp/run.log'        # 每 ~4.7s 涨 4%

# 3) 取图
adb pull /data/local/tmp/out.png ./out.png
```

---

## 10. 还没做的

- [x] 把 demo 塞进 APK 壳（top-app cpuset）：拿到了 0-7，但没有加速（173s vs 151s），见第 11 节
- [ ] 采样器换成 `euler_a` / DPM++：demo 恒用 `PNDMScheduler`，20 步以上收益递减
- [ ] `mnnd` 在 CPU 上缺哪个算子：dump 图找 `CPURaster` 处理不了的那个节点，替换或删掉融合层
- [ ] 换真正的模型（meinaHentai / NoobAI → mnn），需要 x86 转换工具链

---

## 11. APK 壳实测：8 核拿到了，但没用

### 11.1 壳的现成做法（不用重编 APK 也能换程序）

包 `com.dsh.gputask`（NativeActivity + `hasCode=false`），装好后：

- `files/cmd.txt` 一行，指定要执行的命令；`/data/user/0/com.dsh.gputask/files/` 下的脚本以应用 uid 执行
- 应用私有目录**允许 exec**（实测 `/data/user/0/.../files/bin/dd8` 能直接跑），所以换二进制不用重装 APK：

```bash
adb push new_binary /data/local/tmp/dd8
adb shell 'run-as com.dsh.gputask sh -c "cp /data/local/tmp/dd8 files/bin/dd8; chmod 755 files/bin/dd8"'
adb shell 'run-as com.dsh.gputask sh -c "printf \"/system/bin/sh /data/user/0/com.dsh.gputask/files/job.sh\\n\" > files/cmd.txt"'
adb shell 'am start -n com.dsh.gputask/android.app.NativeActivity'
adb shell 'run-as com.dsh.gputask cat files/job.log'          # stdout
adb exec-out run-as com.dsh.gputask cat files/out.png > out.png
```

坑：

- `jarsigner` 只出 v1 签名，Android 15 装不上（`INSTALL_PARSE_FAILED_NO_CERTIFICATES`）→ 必须 `zipalign -p 4` + `apksigner sign`
- MIUI 拦 Shell 来源安装：`adb install` 和 `pm install-create/-commit` 一律 `INSTALL_FAILED_USER_RESTRICTED`；
  只能走安装器界面（`am start -a VIEW -t application/vnd.android.package-archive -d file:///sdcard/Download/x.apk`）
  由用户亲手点「继续安装」。注入的 `input tap` 能点掉 ICP 弹窗和勾选框，但点不动最后那个安装按钮。

### 11.2 Cpus_allowed_list 验证

```
=== probe ===
Cpus_allowed_list:	0-7
cgroup: 4:memory:/ 3:cpuset:/top-app 2:cpu:/top-app 1:blkio:/ 0::/uid_10268/pid_16014
online: 0-7
```

对比 `adb shell` 里的同一个探针：`Cpus_allowed_list: 0-2`。**壳确实拿到 8 核（top-app）。**

### 11.3 同样 20 步，三组数字

| 环境 | 线程数 | 每步 | VAE | `run` 总耗时 | 结果 |
|---|---|---|---|---|---|
| `adb shell`（cpuset 0-2） | 4（写死） | 4.5–5.3s | 11.4s | **151.0s** | 基准 |
| APK 壳（cpuset 0-7, top-app） | 4（写死） | 4.7–4.9s | 14.7s | **173.2s** | 反而慢 15% |
| APK 壳 + 改 `numThread=8` | 8 | 6.9–7.4s | — | 跑 3 步后放弃 | 明显更慢 |

两张图**逐字节一致**（641061 字节，同 seed），说明壳里跑的结果和 shell 里一致，慢只是调度/热。

- 4 线程那版 `stable_diffusion.cpp::load()` 里写死 `config.numThread = 4`，
  所以「8 核」对这个程序只是「4 个线程可以跑到大核上」，收益接近于零。
- 真正瓶颈是**内存带宽**：每步都要把 863MB 的 int8 UNet 权重扫一遍，与核心数无关。
  改成 8 线程反而因为 8 个线程抢同一条内存总线 + 发热降频，每步从 4.7s 涨到 7s。
- 结论：**「换壳拿 8 核 → 60–75s」不成立。** 想缩短墙钟时间只有三条：减步数、降分辨率、换更小/更快的模型。

### 11.4 壳的副作用（重要）

- **前台才有 8 核**：应用一旦不在前台，MIUI 直接 `cgroup.freeze=1` 冻住整组进程，
  demo 会卡在某个进度不动（实测卡在 8%，CPU ticks 为 0）。看门狗 `am start` 反复抢前台时，
  **屏幕会被这个空壳一直占住**，必须跑完立刻 `am force-stop com.dsh.gputask`。
- 每次 `am start` 都会新建一个实例并从头跑一遍任务，不要频繁 start。
- 更好的做法（未做）：`job.sh` 末尾 `am start -a android.intent.action.MAIN -c android.intent.category.HOME`
  自己退回桌面；或把壳改成 foreground service（拿 `foreground` cpuset = 0-2,4-7，六核，不 freeze）。

### 11.5 读数汇总（写进结论）

- 壳可用性：✅（`pm path` 自动定位 lib 目录执行，`run-as` 取日志与图）
- 8 核验证：✅（`Cpus_allowed_list: 0-7`，`cpuset:/top-app`）
- 加速目标 60–75s：❌（151s → 173s，负数收益）
- 60–75s 实际可行的替代：**10 步**（`151s ÷ 2 + VAE` ≈ **65–70s**，画质可用），分辨率不变

---

## 12. 把 GPU 真正跑起来：`backendConfig.memory` 是关键

### 12.1 起因

`mnnd + OpenCL` 一开始每步 7.1s，比 CPU 的 4.7s 还慢，但 `gpubusy` 显示 GPU 占用已接近 100%（`1002980 1003235`）。
瓶颈不在算力，在 **`stable_diffusion.cpp::load()` 里对所有后端都写死了 `backendConfig.memory = Memory_Low`**：
OpenCL 在 Low 模式下每个算子用完就释放显存缓冲，下一算子重新分配 —— 每步几百次 `clCreateBuffer/clReleaseMemObject`，全耗在驱动上。

### 12.2 改动（一行）

```cpp
// 原来（所有后端共用）
backendConfig.memory = BackendConfig::Memory_Low;
// 现在
backendConfig.memory = (config.type == MNN_FORWARD_OPENCL)
                     ? BackendConfig::Memory_Normal : BackendConfig::Memory_Low;
```

重新 `make diffusion_demo`，推到 `/data/local/tmp/mnnd/diffusion_demo_nm`。

### 12.3 结果对比（都是 `mnnd/model` + OpenCL，20 步，同 seed）

| 配置 | 每步 | VAE | `run` 总耗时 |
|---|---|---|---|
| `Memory_Low`（原样） | 6.6–7.4s | 102.5s（首跑）/ 「快」带 cache | **177.4s** |
| `Memory_Normal`（改后） | 3.7–4.2s | **7.2s** | **97.2s** |
| CPU（对照） | 4.5–5.3s | 11.4s | 151.0s |

- 每步 **快 42%**，VAE **快 14 倍**（Low 模式把 VAE 的几十个大张量全部反复重建）
- 端到端 **151s → 97s**，GPU 这条路第一次比 CPU 快（约 1.55×）
- `mnng`（通用）在 GPU 上仍然不行：`MiSight` 报 2.59GB > 1.5GB 直接 SIGKILL
- 8 步那一次在 81% 被系统杀过一次（偶发，同配置 4 步 / 20 步都正常跑完）——
  显存已经贴着 MIUI 的 1.5GB 门限，跑之前把别的应用清掉

### 12.4 当前最优命令

```bash
adb shell 'cd /data/local/tmp/mnnd && LD_LIBRARY_PATH=$PWD nohup ./diffusion_demo_nm   /data/local/tmp/mnnd/model 0 0 3 20 42 /data/local/tmp/out.png "your prompt"   > /data/local/tmp/run.log 2>&1 &'

# 参数：     资源路径       类型 内存 后端(3=OpenCL) 步数 种子 输出 提示词
#           ↑ 必须是 mnnd/model，mnng 会被 MIUI GPU OOM 杀掉
```

产物：`docs/out_ocl_fast20.png`（512×512，20 步，97.2s）。

### 12.5 NPU 为什么不通（本次实测结论）

```
/vendor/lib64/libQnnHtpAltPrepV69Stub.so     ← 只有 stub
/vendor/lib64/libqnnwrapper.so
/vendor/lib64/libarcsoft_qnnhtp.so           ← ArcSoft 自家封装
/vendor/lib64/libSNPE.so                     ← SNPE 运行时，但只有它
/vendor/lib64/libcdsprpc.so, libadsprpc.so   ← DSP 通道在
```

缺的是真正的东西：`libQnnHtp.so` / `libQnnSystem.so`（QNN SDK 里，需要随 App 打包），
以及给 HTP V69 **离线编译好的 context 二进制**（.bin/.dlc）。MNN 的 QNN 后端要求两者同时具备，
模型也得先经 QNN 工具链编译；SNPE 同理要 `.dlc`，转换工具只在 x86 SDK 里。
**无 root、无 SDK 的情况下，这台机器的 NPU 走不通**，不用再试。

### 12.6 还能再快的方向（按性价比）

1. `iterNum` 20 → 10：GPU 上约 **49s**（10×4.0 + VAE7 + resize1），画质仍可用
2. 采样器换 `euler_a` / DPM++：`step_plms` 的 4 阶外推在 20 步以上收益递减
3. fp16 权重：当前 UNet 是 int8，MNN OpenCL 对 int8 仍然要解量化再算，GPU 利用率只有 ~4%；
   换 fp16 权重才能真正吃满 Adreno 730（需要 x86 的 MNNConvert，或直接拿 `stable-diffusion-v1-5-mnn` 的 fp16 版）
4. 把 VAE 固定走 CPU、UNet 走 GPU（需改 `forwardWithResizeCache` 的分模块后端）

## 参考图（MNN 实测）

| 文件 | 后端 | 步数 | 耗时 |
|---|---|---|---|
| `docs/out_cpu20.png` | mnng 通用 + CPU | 20 | 151s |
| `docs/out_ocl20.png` | mnnd 融合 + OpenCL | 20 | 177s |


### NPU 补充结论：AI Hub 云端编译也不支持这台机器

试过路径：`workbench.aihub.qualcomm.com` → Devices → 搜 `SM8475` → **No devices match your filters**。

AI Hub 的可编译目标只有开发板（Dragonwing IQ-9075 / Q-6690 等）和少数新一代机型，
**骁龙 8+ Gen 1（SM8475，HTP v69）不在列表里**。

因此三条 NPU 路径全部关闭：
1. 本机 QNN 直连 —— 只有 stub，缺 `libQnnHtp.so` / 离线 context
2. SNPE —— 要 `.dlc`，转换工具在 x86 SDK 且需账号
3. AI Hub 云端编译 —— 目标设备列表里没有这台手机

**修正（同日晚些时候）**：上面这条"全部关闭"下得太早。

AI Hub 的设备列表里有「类似设备 / 类似芯片组」一列，例如：

- 骁龙 XR2 Gen 2 → 类似芯片组 **骁龙 8 Gen 1 | SM8450**

SM8450（8 Gen 1）与本机 SM8475（8+ Gen 1）同为 **Hexagon v69**，HTP 架构一致。
因此可以**按 SM8450 作为编译目标**，产出的 context 在本机上大概率可运行
（差的是主频与功耗，不是指令集）。

所以第 3 条应改为：**云端编译仍有可行路径，前提是先有 ONNX**。
阻塞点回到"模型转换"，不是"设备不支持"。

---

## 13. meinaHentai-V3 → MNN：进度与内存上限（2026-12-04 15:00–15:40）

### 13.1 已完成

| 步骤 | 结果 | 备注 |
|---|---|---|
| 编译 `MNNConvert` | ✅ `build-conv/MNNConvert` 13.7MB | 独立 build 目录，不动 `build-and` |
| ckpt → diffusers | ✅ 11.3s，4.0GB | `from_single_file(config=_sd15_cfg)` 离线可用 |
| `text_encoder.onnx` | ✅ 393MB / 13.5s | fp16 dummy |
| `unet.onnx` | ✅ 1.6MB + 外部权重文件（859,520,964 params） | `do_constant_folding=False`、fp32 |
| `vae_decoder.onnx` | ✅ 188MB / 80.6s | |
| `text_encoder.mnn` | ✅ **246MB** | `--fp16` |
| `vae_decoder.mnn` | ✅ **99MB** | `--fp16` |
| `unet.mnn` | ❌ 未产出 | 见 13.2 |

坑：venv 里 `onnx` 包缺失/损坏会让 `torch.onnx.export` 报
`module 'onnx' has no attribute 'load_model_from_string'`，整批白跑；装 `onnx 1.23.2` 后才过。
另外 fp16 导出在 CPU 上极慢（20 分钟无产出），改 fp32 + `do_constant_folding=False` 后 155s 完成。

### 13.2 UNet 转换撞的是内存上限，不是算子不支持

三次尝试，全部停在同一个位置（`FuseLayerNorm` 处理到 `up_blocks.3/attentions.2` 时进程消失）：

```
t=10s rss=4096804 kB        ← 采样到的 RSS（约 4.0GB）
另一侧观测峰值              4.5GB
```

- 输入侧：`unet.onnx` 的权重是 **fp32 外部数据，3.4GB**；MNNConvert 要把 proto + 构建中的 Net + int8 输出缓冲同时驻留
- 设备侧：转换开始前 `MemAvailable ≈ 2.9GB`（Android + DSH 常驻约 8GB）
- 结果：峰值 4.0–4.5GB > 可用 2.9GB → `lowmemorykiller` 反复杀 DSH 的 node 进程（约 34s 一次），
  用户侧表现就是「引擎一直重启」

**结论：这台机器（11GB 总内存、Android 常驻 8GB）撑不住 UNet 的 ONNX→MNN 转换。**
不是 MNN 不支持 meinaHentai——`text_encoder` 和 `vae_decoder` 都正常转出来了，
说明「单文件 ckpt → diffusers → ONNX → MNN」这条链对微调模型是通的，卡在最后的体积。

### 13.3 能压到什么程度（估算，未逐项实测）

| 方案 | 峰值估计 | 是否值得在本机试 |
|---|---|---|
| 现状（fp32 ONNX，int8 输出） | 4.0–4.5GB | ❌ 已验证失败 |
| 先把 ONNX 权重改存 fp16 再转 | ~2.5GB | ⚠️ 贴着 2.9GB 可用，风险高，失败一次就杀一次引擎 |
| 拆分 UNet 子图分别转，再手工拼 | 不确定 | ❌ 工程量大且 MNN 图分段无官方支持 |
| 换 PC（x86，16GB+）转，产物推回手机 | — | ✅ 推荐 |

### 13.4 建议

- 转换搬到 PC：产出 `unet.mnn`（int8，预期 ~860MB）+ 现有的 `text_encoder.mnn` / `vae_decoder.mnn`，
  一起推到 `/data/local/tmp/mnnmeina/`，手机上只做**推理**（推理路径已验证：mnnd 20 步 97s）
- 手机端 `tokenizer.mtok` 可直接复用 `mnnd/model/tokenizer.mtok`（SD1.5 的 CLIP tokenizer 词表相同）
- 未经确认不再在本机重试转换：每次失败都会触发 lowmemorykiller，代价是用户侧断线

---

## 14. PC 侧转换实录（2026-12-04，网吧机 i5-14400F + 4060Ti 8G + 32G）

### 结果
| 项 | 值 |
|---|---|
| `unet.mnn`（int8） | **864,432,492 字节（824 MiB）** |
| `unet.onnx`（fp32, batch2） | 1,719,719,969 字节（1.60 GiB） |
| 转 diffusers | 0.1 min |
| 导 ONNX | **23.8 min**（CPU 单机瓶颈） |
| 编 MNNConvert | 7.7 min（失败一次后成功） |
| 转 int8 | 2.0 min |
| fp16 版 | 1640.9 MB，未带走（超 GPU 门限） |

### 六个坑（都会重踩）
1. **huggingface.co 直连断** → DNS 污染/拦截 → 用 `hf-mirror.com` + Python/OpenSSL（curl 在这台机 Schannel 报废）
2. **镜像单连接限速 0.4 MB/s** → 24 线程 × 2 MB 分片 + 顺序写盘 → 9–13 MB/s
3. **U 盘预分配 7G 卡死**（随机写掉到 0.06 MB/s）→ 不要 `truncate`，改顺序追加
4. **CMake 4 报 `Invalid CMAKE_POLICY_VERSION_MINIMUM value "3"`** → 传 `-DCMAKE_POLICY_VERSION_MINIMUM=3.5`
5. **编译报 `'int64_t' does not name a type`** → `config.hpp` 缺 `#include <cstdint>`
6. **`from_single_file` 无法联网取配置** → 指定本地 config + `local_files_only=True`

### 一个警告值得留意
`Resize_output_0 has empty input`：ONNX 里 Resize 的 scales 是动态输入。
转换成功，但**若推理异常，先固化 scales 再转**。

---

## 15. adb shell 会话结束就杀进程：真因与可用写法（2026-12-04 22:30 本机实测）

### 15.1 量测

同一台机器、同一个 `diffusion_demo_nm`（OpenCL，4 步，约 38s）：

| 启动写法 | `adb shell` 返回耗时 | 会话结束后进程 |
|---|---|---|
| `cd DIR && setsid nohup ./demo ... > log 2>&1 < /dev/null &` | **41.4s**（等于跑完全程） | 随客户端一起 SIGKILL |
| `setsid sh -c "./demo ... > log 2>&1" </dev/null >/dev/null 2>&1 &` | **< 100ms** | **存活**（PPID=1）跑完全程 |

决定性一测：第二种写法启动后，在 **t=3s 杀掉本地 adb 客户端**，远端 pid 17276 / PPID=1
继续推进 14% → 42% → 71% → `run cost 37.99s`，图片正常落盘。

### 15.2 真因

`adb shell` 要等**所有持有 pty/pipe 的进程退出**才结束会话。第一种写法里
`> log 2>&1 < /dev/null` 只挂在 `setsid` 那条命令上，`&` 起的子 shell 仍持有会话 stdio，
于是 adb shell 一直不返回（41.4s 就是 demo 的全程）。客户端一断，adbd 收会话并对其进程组
发 SIGKILL —— 日志就是 `Killed`。

这同时解释了所有"已排除项"：lmkd 无记录、被杀时 MemAvailable 2.3–7.6GB、
`oom_score_adj=-1000` 也没用、MiSight 只是事后上报、被杀时刻 6%/11%/20%/21% 与加载阶段无关。

### 15.3 可用写法（无 root / 无 APK / 已验证）

```bash
adb shell 'setsid sh -c "cd /data/local/tmp/mnnd && \
  LD_LIBRARY_PATH=. ./diffusion_demo_nm /data/local/tmp/mnnd/model 0 0 3 20 42 \
  /data/local/tmp/out.png \"prompt\" > /data/local/tmp/run.log 2>&1" \
  </dev/null >/dev/null 2>&1 &'
```

三条要点，缺一条就退回"会话断、进程死"：

1. 任务整体塞进 `setsid sh -c "..."`（新会话、无控制终端）；
2. **最外层**那条后台命令也要 `</dev/null >/dev/null 2>&1`；
3. 结尾 `&` 让 adb shell 立刻返回（判据：返回 <100ms）。之后用新的 adb shell 读日志即可。

`ps | grep <名字>` 记得 `grep -v grep`，否则 grep 自己会被算成"进程还活着"。

### 15.4 需要修正的旧结论

「GPU 被 SIGKILL 的真因是模型用单文件 flatbuffer（权重内嵌），改外置权重就好了」**不成立**。
同一份外置权重模型，会话保活时 108s / 87s 跑完，会话一断就在任意进度被杀；
变量是会话生命周期，不是权重打包方式。换回内嵌单文件并保持会话存活，预期同样能跑
（未实测；目前没有任何机制支持"打包方式导致 SIGKILL"）。

---

## 16. "提示词无效"复现失败：同 seed 换 prompt 输出确实不同（2026-12-04 22:55–23:05 实测）

设备就绪、用同一个 `diffusion_demo_nm`、4 步、seed 4242，两个模型目录各跑两条 prompt：

| 模型目录 | 权重形式 | prompt | `run` 耗时 | PNG sha256 |
|---|---|---|---|---|
| `/data/local/tmp/mnnx` | 外置（.mnn + .mnn.weight） | a photo of a red car | 178.5s | `24dd20fb…` |
| `/data/local/tmp/mnnx` | 外置 | a photo of a blue ocean at night | 51.9s | `4a09ab92…` |
| `/data/local/tmp/mnnmeina` | 内嵌（单文件 864MB） | a photo of a red car | 70.5s | `24dd20fb…` |
| `/data/local/tmp/mnnmeina` | 内嵌 | a photo of a blue ocean at night | 54.2s | `4a09ab92…` |

三条结论：

1. **prompt 会改变输出**（两条 prompt 的哈希不同），且同 prompt 跨两次运行哈希完全一致 → 同 (seed, prompt, 步数, 模型) 是确定性的；
2. **内嵌 / 外置 权重两种打包方式结果逐字节相同** → 打包方式不影响数值，也不影响"提示词是否生效"；
3. 现场无法复现"同 seed 不同 prompt 同哈希"，说明问题不在 MNN engine 的 SD1.5 路径本身。

下一步定位（按性价比）：核对现场 `run.sh` 是否真的把两个 prompt 分别喂给 argv、
比对现场 `diffusion_demo` 的 sha256 与本机是否同一版、再复跑他们给的 seed 5150 那两条 prompt 原样字符串。
代码侧唯一可疑点是 `stable_diffusion.cpp::text_encoder()` 末尾的 `output.fix(VARP::CONSTANT)`：
它把 embedding 缓冲冻结成常量，**同一进程内第二次 run() 会复用第一次的 embedding** ——
如果 runner 在一个进程里连跑多条 prompt，就会精确表现为"换 prompt 图不变"。单进程单次 run 不受影响。
