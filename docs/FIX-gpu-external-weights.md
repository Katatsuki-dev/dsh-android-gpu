# 真凶不是内存不够：MNN 模型打包格式导致的 GPU OOM

> 设备：Redmi K50 Ultra（12 GB，无 root，Ubuntu 24.04 proot）
> 模型：SD1.5 架构的动漫风微调模型（860 M 参数）
> 后端：MNN + OpenCL（Adreno 730）
> 日期：2026-12-04

## 一句话

`sdiffusion_demo` 在第一次 UNet 迭代就被 `SIGKILL`，看起来像内存不足，实际上是
**模型打包成了一个 864 MB 的单文件 flatbuffer** —— MNN 除了显卡缓冲区，还要在
宿主内存里额外摊开这 864 MB。把权重改成外置（`.mnn` + `.mnn.weight`）之后，
同一个模型、同一台手机、同一个后端，一次跑通：

```
Progress: 100%
run, 320, cost time: 108096.132812 ms      # 108 秒
unet, 271, cost time: 7163.706055 ms       # 7.1 秒/步，12 步
```

## 症状

```
load, 43, cost time: 22055.341797 ms
text_encoder, 187, cost time: 488.230988 ms
Progress: 6%
Killed
```

- 稳定死在 UNet 的**第一次** eval（4%–6%），不是随机崩
- 死的那一刻 `/proc/meminfo` 里 `MemAvailable` 还有 **6.9 GB**
- 同样的二进制、同样的参数，跑官方的通用 SD1.5 demo 模型只要 97 秒

## 两个错误假设（都验证过，都不成立）

### 假设一：MIUI 的单进程内存门限（1.5 GB）

`MiSight proc_threshold 1572864kB` 这个值确实存在，但它**不是凶手**。
`adb logcat` 抓到的现场：

```
I/lowmemorykiller: Kill 'com.sohu.inputmethod.sogou.xiaomi' (13474), uid 10186, oom_score_adj 200
I/lowmemorykiller: Kill 'com.xiaomi.aicr:cognitionService' (11566), uid 10127, oom_score_adj 200
I/lowmemorykiller: Kill 'io.github.ccch1mneyyy.dsh_app' (13564), uid 10308, oom_score_adj 200
D/MiSightJni: MiSight: ... {"ProcessName":"...","OomAdj":200,"PssOrRss":78088,
             "MemAvail":714460,"Reason":"lmkdWillThrottled","MemTotal":12}
```

- 动手的是 **lmkd（lowmemorykiller）**，不是 MiSight
- **MiSight 只是事后上报**（`nativeSendEvent`，`Reason: lmkdWillThrottled`）
- 被杀的都是 `oom_score_adj 200` 的缓存进程：输入法、语音助手、还有 **DSH 自己**
- `killinfo` 里 `MemFree` 只剩 **19 MB**

也就是说：模型一申请内存，全局压力瞬间踩到水位线，lmkd 开始批量清场，
**顺手把用户正在用的 App 和输入法一起杀了**。这才是「引擎老是重启」的真因。

抓现场的命令：

```bash
adb logcat -b events -b main -b system -v time > kill.log &
grep -i "killinfo\|lowmemorykiller\|MiSight" kill.log
```

### 假设二：权重没量化，要压到 int8

不成立。SD1.5 的 UNet 约 860 M 参数，`unet.mnn` 是 **864,432,492 字节**
≈ 860 M × 1 字节 —— **它本来就是 8 bit 的**，没有量化空间。
再往下压只能 int4，画质代价大，方向错了。

## 真正的原因：单文件 flatbuffer vs 外置权重

对比两个模型目录：

**能跑的（官方 demo）**
```
unet.mnn              1,248,536      ← 只有图结构
unet.mnn.weight     863,262,988      ← 权重单独放
text_encoder.mnn        249,944
text_encoder.mnn.weight 238,120,368
vae_decoder.mnn         128,248
vae_decoder.mnn.weight  49,639,112
```

**跑不动的（自己转的那份）**
```
unet.mnn            864,432,492      ← 图和权重塞在一个 flatbuffer 里
text_encoder.mnn    246,664,136
vae_decoder.mnn      99,108,468
```

单文件模式（MNNConvert 的默认输出）下，加载时要把整个 864 MB flatbuffer
读进宿主内存解析，然后**再**向 OpenCL 申请一份设备缓冲区。外置权重模式
只需要把 791 KB 的图结构读进来，权重按需从 `.mnn.weight` 流式读。

省下来的那 864 MB 就是生死线。

## 解决步骤（全程在手机上，不需要 PC）

`MNNConvert` 是可以编成 aarch64 Linux 二进制直接在 proot 里跑的（本仓库
`scripts/android-clang.sh` 那套同理）：

```bash
# 1. 把模型拉回 proot（loopback adb，310 MB/s）
adb pull /data/local/tmp/mnnmodel/unet.mnn          ./unet.mnn
adb pull /data/local/tmp/mnnmodel/text_encoder.mnn  ./text_encoder.mnn
adb pull /data/local/tmp/mnnmodel/vae_decoder.mnn   ./vae_decoder.mnn
adb pull /data/local/tmp/mnnmodel/tokenizer.mtok    ./tokenizer.mtok

# 2. 重新打包为外置权重，-f MNN 表示输入也是 mnn
MNNConvert -f MNN --modelFile unet.mnn         --MNNModel unet_ext.mnn  --saveExternalData
MNNConvert -f MNN --modelFile text_encoder.mnn --MNNModel te_ext.mnn    --saveExternalData
MNNConvert -f MNN --modelFile vae_decoder.mnn  --MNNModel vae_ext.mnn   --saveExternalData
```

三个转换合计不到 8 秒（`real 2.7s` / 文件只读一遍）：

```
Save Weight to unet_ext.mnn.weight
inputTensors : [ sample, timestep, encoder_hidden_states, ]
outputTensors: [ out_sample, ]
Converted Success!
```

产物：

```
unet_ext.mnn            791,224
unet_ext.mnn.weight 863,650,252
te_ext.mnn              303,528
te_ext.mnn.weight   246,363,648
vae_ext.mnn             146,056
vae_ext.mnn.weight   98,963,772
```

```bash
# 3. 改回 MNN 认的固定文件名，凑一个模型目录
mkdir -p model && cd model
cp ../unet_ext.mnn unet.mnn && cp ../unet_ext.mnn.weight unet.mnn.weight
cp ../te_ext.mnn   text_encoder.mnn && cp ../te_ext.mnn.weight text_encoder.mnn.weight
cp ../vae_ext.mnn  vae_decoder.mnn  && cp ../vae_ext.mnn.weight vae_decoder.mnn.weight
cp ../tokenizer.mtok .

# 4. 推回手机
adb shell 'mkdir -p /data/local/tmp/mnnx'
adb push model/. /data/local/tmp/mnnx/          # 397 MB/s，2.9 秒
```

## 跑起来

```bash
# 参数：<模型目录> <模型类型> <memory_mode> <backend> <步数> <种子> <输出> <提示词...>
#   模型类型 0 = STABLE_DIFFUSION_1_5
#   memory_mode 0 = 每个模块用完即释放（省内存，慢一点）
#   memory_mode 1 = 全部常驻（快，内存占用高）
#   backend 3 = MNN_FORWARD_OPENCL
adb shell "cd /data/local/tmp/mnnd && LD_LIBRARY_PATH=. \
  ./diffusion_demo /data/local/tmp/mnnx 0 0 3 12 7777 /data/local/tmp/mnnd/out.png \
  'masterpiece, best quality, 1girl, solo, petite, small frame, white hair'"
```

```
load, 43, cost time: ...
text_encoder, ...
unet, 271, cost time: 7163 ms      ×12
SUCCESS! write generated image to /data/local/tmp/mnnd/out.png
run, 320, cost time: 108096 ms
```

`memory_mode 0` 的顺序实现在 `stable_diffusion.cpp` 里，值得单独记住：

```cpp
VARP StableDiffusion::unet(...) {
    if (mMemoryMode != 1) mModules[0].reset();   // 先卸掉 text_encoder
VARP StableDiffusion::vae_decoder(...) {
    if (mMemoryMode != 1) mModules[1].reset();   // 再卸掉 unet
```

## 顺带记下的两件事

1. `stable_diffusion.cpp` 里 `Memory_Normal` 那行改动只对**省时间**有意义
   （151s → 97s）；`precision = Precision_Low` 和 `MNN_GPU_TUNING_FAST`
   **本来就是开着的**，不要以为是漏了开关。
2. `adb shell` 能把自己的子进程 `oom_score_adj` 写到 `-1000`（不会被 lmkd 挑走），
   但**写不了别的 uid 的进程**（`Permission denied`），所以没法直接给 App 上保险。
   真正的办法是别把系统逼到水位线 —— 也就是本文档这条路。

## 这份实现的限制（别自欺）

- **分辨率写死在 512×512**：`mLatentVar = _Input({1, 4, 64, 64})`，
  噪声缓冲固定 16384 个 float，`shapeMutable = false`。想要竖幅得改 latent 形状
  并重新导出模型，不是改个参数的事。
- **不支持负面提示词、不支持 CFG**：整个 demo 只收一个 prompt 字符串，
  没有 negative、没有 guidance scale。要控画风只能靠正向权重。
- 12 步时人脸会糊（五官变形），这是步数不够，不是显卡的问题；
  25 步以上明显好转，代价是单张 3 分钟左右。
- OpenCL 这条路只有 fp16 精度，跟 CPU 侧 gguf q4 是两种不同的观感，
  同一个提示词出来不是一张脸。

## 附：这套东西不是为某个具体用途写的

仓库里只有方法、命令、失败记录和数字。没有模型权重、没有生成结果、
没有订阅和密钥 —— 换任何 SD1.5 架构的模型，本文档的每一步都一样成立。
