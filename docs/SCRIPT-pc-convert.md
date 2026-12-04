# PC 侧：把 meinaHentai 的 UNet 转成 MNN（int8）

> 前置：x86 Linux（或 WSL2），**内存 ≥16GB**，空闲磁盘 ≥40GB。
> 手机上已经验证：te / vae 能转，**只有 UNet 需要 4.5GB 峰值，手机撑不住**。

```bash
# 0. 环境
python3 -m venv venv && . venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install diffusers transformers safetensors onnx==1.23.2 protobuf
git clone https://github.com/alibaba/MNN && cd MNN && mkdir build && cd build
cmake .. -DMNN_BUILD_CONVERTER=ON && make -j8 MNNConvert && cd ../..

# 1. 单文件 ckpt → diffusers
python - <<'PY'
import torch
from diffusers import StableDiffusionPipeline
pipe = StableDiffusionPipeline.from_single_file("meinaHentai-V3.safetensors",
        torch_dtype=torch.float32, safety_checker=None)
pipe.unet.save_pretrained("unet_diffusers")
PY

# 2. UNet → ONNX（batch=2，CFG 需要）
python - <<'PY'
import torch
from diffusers import UNet2DConditionModel
u = UNet2DConditionModel.from_pretrained("unet_diffusers", torch_dtype=torch.float32).eval()
dummy = (torch.randn(2,4,64,64), torch.tensor([921]), torch.randn(2,77,768))
torch.onnx.export(u, dummy, "unet.onnx",
    input_names=["sample","timestep","encoder_hidden_states"],
    output_names=["out"], opset_version=17, dynamo=False)
PY

# 3. ONNX → MNN（int8）
./MNN/build/MNNConvert -f ONNX --modelFile unet.onnx \
    --MNNModel unet.mnn --weightQuantBits 8 --fp16
```

**产出**：`unet.mnn`（int8，预期 ~860MB）
**验收**：文件存在且 < 1GB；与已转出的 `text_encoder.mnn`(246MB)、`vae_decoder.mnn`(99MB) 放同一目录

## 回推手机

```bash
adb push unet.mnn text_encoder.mnn vae_decoder.mnn /data/local/tmp/mnnmeina/
adb shell 'cd /data/local/tmp/mnnmeina && ls -la'
```

**注意**：推理侧已验过（mnnd 20 步 97s 在门限内），但**新模型没跑过**，
第一次要盯 `MiSight: GpuMemory OOM` 和 `Alloc buffer error`。
