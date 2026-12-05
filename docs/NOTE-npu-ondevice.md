# 端侧推理：NPU 这条路是现成 App 走通的

> 2026-12-05。设备 Redmi K50 Ultra（SM8475 / Adreno 730 / Hexagon）。
> **这不是我们的实现**，是别人的 App。写它是因为它解决了我们折腾一晚上的两件事。

## 结论

在同一个 Sob 上，我们手写的 MNN + OpenCL 路径：
分辨率被锁死 512×512、人脸糊、进程不定时被杀。
换成第三方 App 走 **高通 NPU（QNN）**：

- 512×768 竖幅能出，人脸清晰
- 1024×1024 也能出（但见下面「已知不稳」）
- 进程常驻内存只有约 400 MB

## 现场取证

```bash
adb shell 'ps -A -o PID,NAME | grep -i stable_diff'
```

```
/data/app/~~…/io.github.xororz.localdream-…/lib/arm64/libstable_diffusion_core.so
  --type sd15npu
  --model_dir /data/user/0/io.github.xororz.localdream/files/models/<MODEL>
  --port 8081
  --lib_dir …/files/runtime_libs
```

`VmRSS ≈ 399 MB`。`--type sd15npu` 就是 NPU 后端开关。

## 它的 HTTP 接口（只能控，不能生成）

从 dex 里把路由抽出来：

```bash
adb pull "$(adb shell pm path <包名> | sed 's/package://')" app.apk
unzip -o app.apk 'classes*.dex'
strings -n 4 classes.dex | grep -E '^/[a-zA-Z0-9_/-]{3,30}$' | sort -u
```

```
/health  /info  /models  /select  /status  /stop  /upscale
```

**没有生成接口。** 出图必须走它的界面。
端口只在本机可达，proot 与它共享 loopback，所以 `curl 127.0.0.1:8081/health` 直接通。

## 已知不稳

- **1024×1024 偶发整张废片**：出来是颜料打翻一样的噪声，人物完全没有。
  同参数重跑有时正常。512×768 没遇到过。
- 尺寸、步数、CFG 都能在界面里调；**不建议为了构图把方形拉满**，
  竖幅更容易同时保住脸和脚。

## 为什么写这条

我们花了五个小时：判 GPU 死刑 → 改 MNN 源码 → 换权重打包 → 抓谁在杀进程。
最后是一个应用商店里的 App，7 秒一张。

**下次先花十分钟搜现成方案，再决定要不要自己编译。**
这句话也是 `LESSONS-2026-12-04.md` 里最贵的一条。

> 注意：本文只记录接口、参数与实测现象，不涉及任何模型权重与生成内容。
