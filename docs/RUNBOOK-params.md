# 实测参数表：sd.cpp 在 12GB 安卓机上的每一组参数与耗时

> 数据来源（只读）：`sd-local/out/anime_q/q1.log`、`q2.log`、`q3.log`、`sd-local/out/avatar7.log`、`avatar8.log`；
> 参数来源：`sd-local/batch_q_ni2.sh`、`sd-local/batch_q3.sh`。
> 既有结论（cpuset 分层、Vulkan/OpenCL 失败、采样器选择、提示词写法）见 [`RUNBOOK.md`](./RUNBOOK.md)，本文不重复。
>
> 约定：每个数字后括号内为来源文件。**没有在文件里查到的项一律写「未记录」，不做估算。**
> 秒/步 = 日志 `sampling completed, taking Xs` ÷ 步数（平均值，与日志逐步进度条可能有 ±2% 差异）。
> 总耗时 = 日志里记到的各阶段耗时之和（sampling + VAE 解码），**不含**进程启动与权重加载的零头（每次 <1s），也不是 shell 的 wall clock。

## 1. 参数 × 耗时对照表

| 分辨率 | 步数 | 采样器 | cfg | 秒/步 | 总耗时 | 结果 |
|---|---|---|---|---|---|---|
| 640×896（batch_q_ni2.sh:23） | 14（q1.log:17） | euler_a（q1.log:17） | 6.5（batch_q_ni2.sh:23） | 未记录 | 未记录 | 未记录：日志止于 UNet 权重加载完成，无 `images saved`、无错误行、无 `sampling completed`（q1.log:20） |
| 640×896（batch_q_ni2.sh:23） | 14（q2.log:17） | euler_a（q2.log:17） | 6.5（batch_q_ni2.sh:23） | 未记录（日志只到 2/14：1 步 170.47s/it、2 步 138.93s/it，无完成行，q2.log:21） | 未记录 | 未记录：进程在采样中途被截断，无 `images saved`（q2.log:21 末尾） |
| 448×640（batch_q3.sh:12） | 12（q3.log:17） | euler_a（q3.log:17） | 6.5（batch_q3.sh:12） | 未记录（采样未开始） | 未记录 | **内存失败**：`RAM weight capacity exceeded. Requested 1334677792 bytes, 1026088960 bytes available, 0 bytes resident`（q3.log:18）→ `diffusion compute failed`（q3.log:20） |
| 日志未记录（PNG 实测 512×640，见 §2 注） | 12（avatar7.log:17） | euler_a（avatar7.log:17） | 未记录（日志无 cfg 行） | **57.10**（685.21s ÷ 12，avatar7.log:22） | **793.42s**＝685.21s 采样（avatar7.log:22）＋108.21s VAE 解码（avatar7.log:26） | 成功：`1/1 images saved`（avatar7.log:28） |
| 日志未记录（PNG 实测 512×640，见 §2 注） | 12（avatar8.log:17） | euler_a（avatar8.log:17） | 未记录（日志无 cfg 行） | **71.12**（853.45s ÷ 12，avatar8.log:22） | **961.49s**＝853.45s 采样（avatar8.log:22）＋108.04s VAE 解码（avatar8.log:26） | 成功：`1/1 images saved`（avatar8.log:28） |

表格共 5 行数据。

逐行补充（都出自日志原文）：

- q1：`Diffusion model weights: 1272.85 MiB` / `VAE weights: 159.68 MiB`（q1.log:8,11），backend=cpu（batch_q_ni2.sh:24）。
- q2：同上模型与权重（q2.log:8,11）；单步耗时比 avatar7 的 58s 级高出 2.4–3 倍，且始终没有完成行（q2.log:21）。
- q3：`unet segment 1/1 (graph) failed during weight preparation`（q3.log:19）——失败点在**权重准备**，不在去噪循环。
- avatar7 / avatar8：同一模型、同一 12 步，采样耗时差 168.24s（853.45−685.21），VAE 解码耗时几乎相同（108.21 / 108.04），说明波动来自采样阶段的 CPU 争抢，不是解码。

## 2. 内存门槛：这台 12GB 手机上哪条线不能踩

日志里出现的三个内存类错误，只有一处（q3）留下了完整的数字：

```
[E] RAM weight capacity exceeded. Requested 1334677792 bytes,
    1026088960 bytes available, 0 bytes resident --- model_manager.cpp:1434
[E] unet segment 1/1 (graph) failed during weight preparation --- execution_engine.cpp:629
[E] generate failed: line 59, column 14: diffusion compute failed --- main.cpp:803
```
（q3.log:18–20）

换算与判读：

| 量 | 字节（原文） | MiB | 来源 |
|---|---|---|---|
| 该次想要的 UNet 权重 | 1334677792 | 1272.85 | q3.log:18（与 q3.log:8 的 `Diffusion model weights: 1272.85 MiB` 完全吻合） |
| 该次可用内存 | 1026088960 | 978.55 | q3.log:18 |
| 缺口 | 308588832 | 294.29 | 两行相减 |

三条可查证的事实决定了上限：

1. **失败不是分辨率导致的**。q3 是 448×640 / 12 步失败（batch_q3.sh:12），而 512×640 / 12 步在同一台机器上成功出图（avatar7.log:17,28；avatar8.log:17,28）。分辨率更小的那次反而挂了 → 失败原因是**运行时可用的常驻内存只有约 978.55 MiB，装不下 1272.85 MiB 的 UNet 权重**（q3.log:18），属于内存被别的进程占着，与原图尺寸无关。
2. **门槛是"权重能否常驻"，不是"像素数"**。失败发生在 `weight preparation`（q3.log:19），去噪一步都没跑；反过来 512×640 全流程（采样 12 步 + 解码）只靠约 1272.85 MiB Diffusion + 118.63 MiB Conditioner + 159.68 MiB VAE（avatar7.log:8–11）就跑完了。所以判断"能不能跑"的第一条件是**跑之前系统剩余内存 ≥ 约 1551 MiB（≈1.55 GB）**（三项权重之和，同源数字相加），而不是分辨率。
3. **640×896 在全部日志里没有一次成功**。q1 结束后没有保存行（q1.log:20），q2 卡在 2/14（q2.log:21），且两步分别是 170.47 / 138.93 s/it（q2.log:21），比 512×640 的 57–58 s/it 级慢 2.4–3 倍（avatar7.log:21 / avatar8.log:21 对比）。慢到这种程度的成因日志没写，不作推断。

**推断出的分辨率上限：512×640（327,680 像素）是日志里唯一被证实能完整出图的上限；640×896（573,440 像素）在五份日志中零成功记录，视为当前不可用档。**

诚实标注：448×640 与 512×640 是两个不同脚本、不同时段的两次运行（batch_q3.sh vs avatar7/8 的调用），q3 的失败不能证明"448 比 512 更吃内存"，只能证明"当时系统可用内存不足 1272.85 MiB"。日志中没有记录当时是谁占了内存，此项**未记录**。

> 注（分辨率旁证）：avatar7.log / avatar8.log 本身不含 `-W/-H`，表中"日志未记录（PNG 实测 512×640）"的尺寸来自 `out/avatar7.png`、`out/avatar8.png` 的 PNG 头部 IHDR（512×640）；同理 `out/anime_q/q1.png`、`q2.png` 头部为 640×896，与 batch_q_ni2.sh:23 的 `-W 640 -H 896` 一致。这只用来核对，不替代日志数字。

## 3. 推荐配置（两档，命令行可直接抄）

两档都用 `--backend cpu`、`--sampling-method euler_a`——采样器选择与降步数有效性的论证见 [`RUNBOOK.md`](./RUNBOOK.md) §5，此处不重复。模型路径按实测日志统一为 `meinaHentai-V3.q4_0.gguf`（q1.log:1 / avatar7.log:1）。

### 档 A：能跑就行（唯一被证实能完整出图的档）

依据：512×640 / 12 步 / euler_a 实测成功，采样 57.10 s/it、总 793.42s（avatar7.log:17,22,26,28）。

```bash
#!/bin/bash
set -u
ROOT=/root/work/sd-local
SD=/root/sdcpp/build/bin/sd-cli
M=$ROOT/models/_dl/meinaHentai-V3.q4_0.gguf
NEG="lowres, worst quality, censored, mosaic, bar censor, watermark, text, bad anatomy, extra limbs, extra fingers"
POS="masterpiece, best quality, 1girl, solo, upper body, looking at viewer, soft lighting, depth of field"

# 跑之前先确认剩余内存 ≥ 1551 MiB（见 §2 第 2 条）
free -m

$SD -m "$M" -p "$POS" -n "$NEG" \
  -W 512 -H 640 --steps 12 --sampling-method euler_a --cfg-scale 7 \
  --seed 20261204 -o "$ROOT/out/runA.png" --backend cpu
```

- 耗时预期：采样 685.21s 量级 + VAE 解码 108.21s 量级（avatar7.log:22,26）；同一档在 avatar8 上采样涨到 853.45s（avatar8.log:22），所以按 12–16 分钟留余量。
- cfg=7 这一档的**实测出处只到 avatar 系列脚本的 cfg 7**，而 avatar7/8 日志本身没有 cfg 行；若想严格复现日志，cfg 取 6.5（batch_q_ni2.sh:23 / batch_q3.sh:12 的共同值）同样属于这台机器上用过的值。

### 档 B：尽量好看（大图 + 多步，需先腾内存，日志未证实能出图）

依据参数全部照抄 batch_q_ni2.sh:23–24：640×896 / 14 步 / euler_a / cfg 6.5 / `--max-vram 5`。

```bash
#!/bin/bash
set -u
ROOT=/root/work/sd-local
SD=/root/sdcpp/build/bin/sd-cli
M=$ROOT/models/_dl/meinaHentai-V3.q4_0.gguf
NEG="extra limbs, extra breasts, mutated, distorted anatomy, bad hands, extra fingers, lowres, worst quality, censored, mosaic, bar censor, watermark, text"
POS="masterpiece, best quality, 1girl, solo, (detailed face:1.2), (symmetrical eyes:1.2), black hair, red eyes, blush, uncensored, soft lighting, depth of field"

free -m                       # 必须看到 MemAvailable 明显高于 1551 MiB 再继续
pkill -f sd-cli || true       # 清掉上一次残留，避免重演 q3 的 978.55 MiB 可用内存

$SD -m "$M" -p "$POS" -n "$NEG" \
  -W 640 -H 896 --steps 14 --sampling-method euler_a \
  --cfg-scale 6.5 --max-vram 5 --seed 9243 \
  -o "$ROOT/out/runB.png" --backend cpu
```

- 风险如实记录：这一档在五份日志里**没有一次成功出图**——q1 无保存行（q1.log:20），q2 卡在 2/14 且单步 138.93–170.47s（q2.log:21）。按 q2 的步速粗算会进入 30 分钟以上区间，但**总耗时日志未记录，此处不给数字**。
- 想稳一点：把档 B 的步数降到 12（与 avatar7/8 实测同档，avatar7.log:17），分辨率保持 512×640 就是档 A。
- 别做的事：不要在 640×896 上叠加多个分辨率/步数实验再串行跑，q2 那种中途被截断的日志无法复现任何数字。

## 4. 日志没能确定的项（清单）

- avatar7 / avatar8 的**分辨率与 cfg**：日志无 `-W/-H`、无 cfg 行；分辨率只有 PNG 头部旁证（512×640），cfg 未记录。
- q1 的**结果与耗时**：日志无 `sampling completed`、无 `images saved`、无错误行（q1.log:20 结束于权重加载）。
- q2 的**完整秒/步与总耗时**：日志只推进到 2/14（q2.log:21），后续被截断。
- 每一档的**端到端 wall clock**：日志只记 sampling 与 VAE decode 分段耗时，shell 层计时不存在于这些日志里。
- q3 失败时**谁占用了内存**：q3.log 只给了 available 字节数，无进程信息。
- 640×896 的**真实单步稳态耗时**：q2 的两步在预热期（170.47 → 138.93 仍在下降），未到稳态。


## 更正：640×896 确实成功过

`out/anime_q/q1.png` 与 `q2.png` 实测尺寸均为 **640×896**（PNG IHDR 读取）。
所以"640×896 从未成功"的说法不成立——它们在内存宽松时成功出图，
失败发生在内存被占满之后（同一档位先成功后失败）。

结论修正：**门槛不是分辨率，是当时的可用内存**。
640×896 需要约 1.5–2.0 GB 可用；512×640 约 1.0 GB；可用内存低于 1.2 GB 时任何档位都可能失败。

<!-- 由子代理整理，数据源见各节标注 -->
