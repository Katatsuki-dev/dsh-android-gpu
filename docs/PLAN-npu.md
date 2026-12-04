# NPU 路线操作清单（SM8475 → 按 SM8450 编译）

> 目标：让骁龙 8+ Gen 1 的 Hexagon NPU 跑扩散模型。
> 原则：**每个阶段有明确的止损条件**，卡住就停，不硬凑。

---

## 阶段 0 · 出发前确认（5 分钟，不到就不要去）

| 检查项 | 要求 | 不合格怎么办 |
|---|---|---|
| 内存 | ≥ 32 GB | 放弃。转换 SD1.5 的 UNet 需要这个量级 |
| 空闲硬盘 | ≥ 100 GB | 放弃。SDK + 中间文件很大 |
| Python | 3.8+ | 可现场装 |
| 能否联网 | 能 | 必须，要下 onnx/torch |

完成后才进入阶段 1。

---

## 阶段 1 · 网吧机器：safetensors → ONNX

```bash
# 1. 环境
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install diffusers transformers safetensors onnx onnxruntime

# 2. 转换（UNet 部分，CLIP 和 VAE 先不管）
python - <<'PY'
import torch
from diffusers import StableDiffusionPipeline
p = "meinaHentai-V3.safetensors"
pipe = StableDiffusionPipeline.from_single_file(p, torch_dtype=torch.float32, safety_checker=None)
unet = pipe.unet.eval()
dummy = (torch.randn(2,4,64,64), torch.tensor([921]), torch.randn(2,77,768))
torch.onnx.export(unet, dummy, "unet.onnx",
                  input_names=["sample","timestep","encoder_hidden_states"],
                  output_names=["out"],
                  opset_version=17, dynamo=False)
print("done")
PY
```

**产出**：`unet.onnx`（约 3.4 GB，fp32）

**止损**：`torch.onnx.export` 报错超过两次 → 停，回报错误原文。
**注意**：转完把文件存 U 盘，网吧机器重启就没了。

---

## 阶段 2 · AI Hub 云端编译（华为手机，浏览器）

1. `workbench.aihub.qualcomm.com` → **Devices** → **Similar Devices**
2. 点 **Samsung Galaxy S22 (Family)** —— 对应 SM8450 / Hexagon v69
3. 确认它的 `Runtime Support` 里 **QNN 打勾**
4. 回工作台 → 上传 `unet.onnx`
5. 目标设备选 **Galaxy S22 (Family)**，运行时选 **QNN / HTP**
6. 编译，等（十几分钟到几小时）

**产出**：一个 `.bin`（context）+ 一个库压缩包（`libQnnHtp.so` 等）

**止损**：第 4 步上传后如果报“模型不支持 / 算子不支持”，把错误原文记下来，停。

---

## 阶段 3 · 推回手机

```bash
adb push unet.bin /data/local/tmp/qnn/
adb push libQnnHtp.so libQnnSystem.so /data/local/tmp/qnn/
adb shell 'ls -la /data/local/tmp/qnn/'
```

**注意**：`libQnnHtp.so` 可能要放进 App 的 `lib/arm64-v8a/` 才能被加载，
没有 root 时用 `LD_LIBRARY_PATH` 试。

---

## 阶段 4 · 验证

1. 先跑一个官方小模型（MobileNet 之类）确认 QNN 库能加载
2. 再跑 unet.bin
3. 记录：能否加载、单步耗时、显存/内存峰值

**预期**：如果成功，单步应显著低于 GPU 的 3.7s；如果和 CPU 一样，说明又 fallback 了 —— 判定为**假成功**。

---

## 随时可能整体失败的地方

- MNN/ONNX 对**微调模型**的算子支持有限，可能转不动
- SD 的 UNet 有动态 shape（batch 2、CFG），NPU 要求静态图
- 编译成功的 context 可能只支持固定分辨率

**这三条任何一条成立，都会让整条路线停在第 1 或第 2 阶段——那不是操作失误，是客观限制。**
