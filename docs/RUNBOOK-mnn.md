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
| `mnnd`（融合） | OpenCL `3` | ✅ 出图 | 20 步 177s，每步 ~6.7s，首次调优 20.8s |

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

- [ ] 把 demo 塞进 APK 壳（top-app cpuset）：现在 `adb shell` 只有 0-2 三个小核，8 核应是 2–2.5 倍
- [ ] 采样器换成 `euler_a` / DPM++：demo 恒用 `PNDMScheduler`，20 步以上收益递减
- [ ] `mnnd` 在 CPU 上缺哪个算子：dump 图找 `CPURaster` 处理不了的那个节点，替换或删掉融合层
- [ ] 换真正的模型（meinaHentai / NoobAI → mnn），需要 x86 转换工具链

## 参考图（MNN 实测）

| 文件 | 后端 | 步数 | 耗时 |
|---|---|---|---|
| `docs/out_cpu20.png` | mnng 通用 + CPU | 20 | 151s |
| `docs/out_ocl20.png` | mnnd 融合 + OpenCL | 20 | 177s |
