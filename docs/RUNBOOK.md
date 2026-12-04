# 在 Android 手机上跑扩散模型：实测路径记录

> 追加记录（2026-12-04 11:26–12:10）：MNN `diffusion_demo` 的 14% 崩溃定位与出图，见 [`RUNBOOK-mnn.md`](./RUNBOOK-mnn.md)。


> 设备：Redmi K50 Ultra（diting / `22081212C`），SM8475（骁龙 8+ Gen 1），12GB RAM
> 系统：Android 15 / HyperOS 3.0.4，无 root
> 运行环境：proot Ubuntu 24.04 aarch64（DSH App 内），外加 adb 无线调试
> 记录时间：2026-12-04

## 0. 结论速览

| 路径 | 状态 | 关键约束 |
|---|---|---|
| CPU（proot, torch/diffusers） | 可用，慢 | 6 核，缺 X2；512×704 / 8 步 ≈ 10 分钟 |
| CPU（交叉编译 sd.cpp，Android 层） | 可用，更慢 | adb shell 被限在 cpuset/background = 3 个小核 |
| Vulkan（ggml, Adreno 730） | **失败** | `vkCreateComputePipeline: ErrorUnknown` / `DeviceLost` |
| OpenCL（ggml, Adreno 730） | 能跑，反而更慢 | 512×512 / 4 步 > 16 分钟 |
| MNN + OpenCL | 进行中 | 用 MNN 官方 `diffusion_demo` + 预转好的 mnn 模型 |
| NPU（Hexagon V69 / SNPE） | 未打通 | 缺 QNN 完整运行时；SNPE 需 x86 SDK 转 .dlc |

## 1. 一个关键发现：Android 的 cpuset 分层

```
/dev/cpuset/background/cpus  = 0-2        # adb shell 里的进程 → 只有 3 个小核
/dev/cpuset/foreground/cpus  = 0-2,4-7
/dev/cpuset/top-app/cpus     = 0-7        # 前台应用 → 全部 8 核（含 X2）
```

- adb shell 直接跑二进制：`Cpus_allowed_list: 0-2`，实测 CPU 占用只有 7%
- proot：`0-2,4-6`（6 核）
- **自己写一个 APK 壳，让二进制在应用进程里跑：`0-7`**

写 `/dev/cpuset/top-app/tasks` 会被拒绝（`Permission denied`），没有 root 改不了，只能借应用进程。

## 2. APK 壳（无 SDK 环境下的可行做法）

目的：把要跑的原生程序塞进一个前台应用进程里，拿到 top-app 的 cgroup 与更宽松的 GPU 配额。

```
hasCode=false + android.app.NativeActivity
lib/arm64-v8a/libmain.so   → ANativeActivity_onCreate 里 fork/exec 目标程序
lib/arm64-v8a/libsdcpp.so  → 实际要跑的程序（改个名当 so 放进去，系统会解压并给可执行权限）
```

工具链（`dl.google.com` 被墙，但阿里云镜像了 Google Maven）：

```bash
pip/apt 之外的两件事：
1) aapt2 只有 x86_64 → 用 qemu-user-static + amd64 libc 跑
   dpkg --add-architecture amd64
   echo "deb [arch=amd64] https://mirrors.aliyun.com/ubuntu noble main universe" > /etc/apt/sources.list.d/amd64.list
   apt-get update && apt-get install -y libc6:amd64 libstdc++6:amd64 zlib1g:amd64 qemu-user-static
   curl -O https://maven.aliyun.com/repository/google/com/android/tools/build/aapt2/8.1.1-10154469/aapt2-8.1.1-10154469-linux.jar
   unzip aapt2.jar   # 得到 aapt2 可执行文件
2) android.jar（框架属性表）→ GitHub Sable/android-platforms
   curl -L -o android.jar https://raw.githubusercontent.com/Sable/android-platforms/master/android-34/android.jar
3) 打包与签名（不需要 d8：hasCode=false 就没有 dex）
   qemu-x86_64-static ./aapt2 link -o unsigned.apk --manifest AndroidManifest.xml -I android.jar
   zip -r base.apk AndroidManifest.xml resources.arsc lib
   jarsigner -keystore ks.jks -storepass android -keypass android base.apk k
```

安装坑：MIUI 直接 `adb install` 会 `INSTALL_FAILED_USER_RESTRICTED`，弹出的小米账号验证无法代填；
把 apk 放到 `/sdcard/Download/` 用 `am start -a android.intent.action.VIEW -t application/vnd.android.package-archive -d file:///...` 唤起安装器，由用户手动输密码并允许「Shell 安装应用」后即可装上。

运行：

```bash
adb shell "am start -n com.dsh.gputask/android.app.NativeActivity"
adb shell "run-as com.dsh.gputask cat files/job.log"     # 程序 stdout
```

## 3. 交叉编译到 Android（不用 NDK 的 clang）

系统 clang 18 + NDK r27 的 sysroot + lld 就能编，不需要 NDK 自带的 x86 clang：

```bash
S=/path/android-ndk-r27/toolchains/llvm/prebuilt/linux-x86_64/sysroot
R=/path/android-ndk-r27/toolchains/llvm/prebuilt/linux-x86_64/lib/clang/18
# 包装器
clang --target=aarch64-linux-android30 --sysroot=$S --rtlib=compiler-rt -resource-dir=$R \
      -fuse-ld=lld -idirafter /root/andinc "$@"        # /root/andinc 放 vulkan/spirv/CL 头
clang++ ... -stdlib=libc++ "$@"
```
cmake 侧用 `-DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64` + 上面两个编译器，避免走 NDK toolchain。

## 4. Vulkan 为什么失败（实测日志）

```
ggml_vulkan: 0 = Adreno (TM) 730 | fp16: 1 | warp size: 64 | shared memory: 32768 | int dot: 0
Compute pipeline creation failed for matmul_q4_0_f32_f16acc_aligned_l
vk::Device::createComputePipeline: ErrorUnknown
→ 换 f16 权重：CLIP 能跑，UNet 处 vk::Queue::submit: ErrorDeviceLost
```

推测原因（未逐一证实）：
1. Adreno 的 subgroup 是 64 宽，ggml 的 shader 按 32 写；
2. matmul 分块正好顶到 32KB shared memory 上限，管线创建被拒；
3. ggml-vulkan 主要在桌面显卡上验证，移动端驱动兼容性差。

环境变量开关都试过无效：`GGML_VK_DISABLE_F16`、`GGML_VK_PREFER_HOST_MEMORY`、
`GGML_VK_DISABLE_COOPMAT`、`GGML_VK_FORCE_MAX_ALLOCATION_SIZE`。

## 5. 模型与参数经验（SD1.5 / CPU）

- 采样器必须是 `euler_a`；PNDM / DEIS 在 10–15 步会崩（色块、脸融化、品红过饱和）
- 分辨率对耗时影响很小（512→448 只快 11%），**减步数才是唯一有效手段**，瓶颈是每步搬 1.6GB 权重
- 动漫 NSFW 提示词把细节标签放最前：`pussy, spread pussy, (detailed pussy:1.4), clitoris, labia, (uncensored:1.2)`，
  负面词压 `censored, mosaic censoring, bar censor`
- 眼睛画崩（一只眼糊掉）多半是 `half-closed eyes` + 低分辨率：换 `(symmetrical eyes:1.2), both eyes open`，
  负面词加 `closed eye, one eye closed, asymmetric eyes`
- 巨乳要 `(gigantic breasts:1.5), (huge breasts:1.4), (oppai:1.3), breast focus`，负面 `small breasts, flat chest`

## 6. 待办

- [x] MNN `diffusion_demo` 交叉编译通过（`-DMNN_OPENCL=ON -DMNN_BUILD_DIFFUSION=ON -DMNN_BUILD_OPENCV=ON -DMNN_IMGCODECS=ON`）
- [x] 拿 `taobao-mnn/stable-diffusion-v1-5-mnn-opencl` 的 3 个 .mnn + tokenizer.mtok
- [x] 用 adb shell 跑 demo：CPU 20 步 151s 出图；OpenCL 通用模型被 MIUI GPU OOM 杀，融合模型 20 步 177s（详见 RUNBOOK-mnn.md）
- [ ] 若通：把 meinaHentai-V3 / NoobAI 转成 mnn 格式（需要 x86 工具链或找现成转换）

## 头像文件校验

```
6bf9cf87a0b50b79318bb978b8b8f25d58541181235c2aa4af9094c560f72f8a  docs/avatar.png
```
