# <工具名>

一句话：它解决什么问题。

## 命令

```bash
<命令> ...
```

退出码：0 成功 / 2 通道不通 / 3 目标不可用 / 4 失败 / 5 校验不一致

## 通道

- 端口：`173XX`（见 /root/aitools/README.md 分配表）
- 协议：`AUTH <token>` 后按行执行
- 运行时信息：`/sdcard/Android/data/<pkg>/files/*.runtime`

## APK（如有）

```bash
cd apk && ./build.sh        # aapt → javac → D8 → zipalign → apksigner
```

keystore 固定在 `<工具根>/ks.jks`，不要放进 build 目录。

## 已知坑

-
