# 在 Adreno 730 上跑 OpenCL：8 个必踩的坑（全部实测）

> 设备：Redmi K50 Ultra / SM8475 / Adreno 730 / 未 root
> 用途：26 万样本双摆扫描、4096 系统三体、12MP 图像算子
> 一句话结论：**容器里调不了 GPU，必须编 Android 原生 ELF 推到 `/data/local/tmp` 跑。**

## 为什么容器里不行

| 环境 | 结果 |
|---|---|
| 容器内 `clinfo` | 报 `Portable Computing Language`（POCL，**CPU 实现**） |
| 容器内 dlopen 厂商库 | `libcutils.so: cannot open shared object file` |
| 设备上原生 ELF | **真 Adreno 730，实测 1105 GFLOPs fp32** |

交叉编译：`$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android29-clang -O2 x.c -lOpenCL -o x`
（也可用仓库 `scripts/android-clang.sh` 包装器。）

## 8 个坑（每个都曾直接 SIGSEGV）

1. **`CL_DEVICE_TYPE` 必须传 32 位 `0xFFFFFFFF`**
   用枚举宏在部分驱动上拿到 0 个设备；传 `0xFFFFFFFF` 取"任意类型"稳定。
2. **`clEnqueueNDRangeKernel` 必须显式给 local size**
   传 NULL 让它自选，会在某些 shape 上崩。
3. **单次 NDRange 超过约 1000 万 work-item 要分块**
   实测 `1<<20 × 12` 可过，再大就崩。
4. **同一 kernel 连续第二次 enqueue 会崩**
   绕法：换 buffer 或每轮重建 kernel；不要复用同一个参数集连续调用。
5. **进程退出时厂商运行时崩溃 → 用 `_exit(0)`**
   正常 `return` 会走 atexit，触发驱动析构段错误。
6. **一个进程只能 build 一次 program**
   第二次 `clBuildProgram` 返回 0 但状态永久卡 `IN_PROGRESS`，`clCreateKernel` 永远 `-45`。
   → 多 kernel 用 `clCompileProgram + clLinkProgram` 一次链出多个 entry。
7. **`clGetProgramBuildInfo(BUILD_STATUS)` 返回值是假的**
   编译成功也报 `-2`，日志里却是 `Pass`。
   → **判据只能用 `clCreateKernel` 是否成功**；用 STATUS 判会把好程序退掉，拿坏程序建 kernel 必崩。
8. **单内核 GPU 执行 ≈10–18 ms 到顶、单进程累计 ≈25–40 ms 到顶**
   超了整个进程 SIGSEGV：262144 work-item 下 6 步(18.5 ms)能过、8 步必崩；
   **8 个 work-item 跑 5000 步照样崩** —— 限制是**时间**不是元素数。
   → 彻底绕法：**每进程一小段 + 状态留显存 + 写检查点 + 主动退出 + 外层续跑**；
   检查点必须 `tmp + rename`，否则崩溃时写坏成截断文件，下次死锁。

## 另外两个非 OpenCL 但同源的坑

- **kernel 名不能叫 `step`**：`step` 是 OpenCL 内建函数，命名成它 build 失败(-11)，
  随后 `clCreateKernel` 处随机 SIGSEGV。改名即可。
- **Adreno 的 `clBuildProgram` 是异步的**：日志永远显示 `Error: Program not built!`，
  `clCreateKernel` 只在 60–110 ms 窗口内成功、过了窗口段错误。
  → 改用 **`clCompileProgram` + `clLinkProgram`（同步）** 后彻底稳定，不需要任何 usleep。
  `clCompileProgram` 是 **9 个参数**，少传最后一个 `user_data` 会返回 `-30` 且不同二进制表现不一致。

## 实测性能（可作为"该不该上 GPU"的判断依据）

| 任务 | 结果 |
|---|---|
| OpenCL fp32 峰值 | **1105 GFLOPs**（1M×float4×2000 FMA×5 轮 0.076 s） |
| 12MP 双线性缩放 | **0.63–0.75 ms/张（1330–1600 张/s）**；CPU 1 核 12.10 ms → 快 12–19× |
| 12MP 3×3 锐化 | **3.96 ms/张（250 张/s）**；CPU 1 核 39.3 ms → 快 5–10× |
| 26 万样本 × 1000 步 RK4（双摆） | **内核 6.06 s**，≈43M 轨迹步/s；端到端 6 分钟（含 841 次 SIGSEGV 重启） |
| 4096 个三体系统 × 10 万步 | **0.297 s**；CPU 单核等价 207.7 s → **≈700×** |

**但注意搬运成本**：一张 12MP 图传进 GPU 就要 **5–11 ms**（48 MB memcpy = 5.77 ms，17.45 GB/s），
比缩放内核本身贵 10 倍。**图片批处理因此没有优势，别做**（除非数据常驻显存）。

## 什么时候值得上 GPU（判据）

- ✅ 数据一次传入、之后反复算（模拟、迭代求解）→ 700× 这种量级
- ✅ 同一件事重复几十万遍（系综扫描）
- ❌ 单张/少量图片处理（传输 + JPEG 编解码吃掉全部收益）
- ❌ 视频抽帧（CPU 软解 56× 实时，比 GPU 解码 16.5× 还快）
- ❌ 实时神经网络超分 30fps（差 500–700 倍）

## 没有 fp64

`CL_DEVICE_DOUBLE_FP_CONFIG = 0x0`。发散曲线那类要看 1e-6 量级差异的实验，
fp32 噪声底在 T=10 s 处约 1e-3，会把 8 条曲线糊成一条 → **这类必须用 CPU float64**。
