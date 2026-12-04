# 路引 / pickpath — 按绝对路径在系统文件选择器里选中文件

> 作者：**Little Code Sauce（小代码酱）** · MIT
> 「路引」是过关卡时要递的那张凭据：你给路径，关口认它。

给 Android 的 SAF 选择器（DocumentsUI）补一个缺口：**你给我一个绝对路径，我把它变成「用户已经点过这个文件」**。

典型场景：Local Dream「添加自定义 NPU 模型」→ 弹出系统选择器 → 一格一格翻目录找 `xxx.zip`。
用 pickpath：一条命令，1~2 秒落到正确的那个文件上并交回给 Local Dream。

```sh
sh /sdcard/Download/DSH-Go/pickpath/run.sh /sdcard/Download/npu/model.zip
```

需要 Shizuku 或自连 ADB 提供的 shell 身份（`uiautomator`、`input`、`dumpsys` 可用）。

## 它怎么做到的

| 阶段 | 做法 | 耗时 |
|---|---|---|
| `hop0` | `dumpsys window` 取当前焦点，确认前台是 DocumentsUI，并记录当前界面标题 | ~80ms |
| 搜索 | 点「搜索」→ 点搜索框 → `input text` 文件名 → 轮询 dump 等唯一结果行出现 | ~700ms |
| 点击 | 结果行坐标取自 uiautomator 的 `bounds` 中心 → `input tap` | ~120ms |
| 校验 | 轮询焦点，直到前台不再是 DocumentsUI（=结果已 `setResult` 交回调用方） | ≤1.5s |

上面的「搜索」把网格浏览压成了 3 次点击，不再依赖目录层级、排序方式和滚动位置。

兜底：`--mode grid` 走目录面包屑 + 网格扫描（含上滑翻页），`--mode view` 试 `ACTION_VIEW` 直投。

## 关于「直接构造 Intent 结果」

这一步在跨进程下不成立，原因写清楚，免得后来人再试一遍：

- 选择器是由**调用方 App**（Local Dream）用 `startActivityForResult` / `ActivityResultLauncher` 起的。
- 结果只能由 DocumentsUI 自己在 `onActivityResult`/`setResult` 里塞进**它自己的** `ActivityThread` 回调栈。
- 外部进程（哪怕 shell/root）拿不到别的进程的 `Activity` 引用；`am` 也只会**再起一个**选择器。
- 真要做到零点击注入，只有两条：改调用方（把它改成接受 `content://` 直传），或在选择器进程里跑代码（LSPosed / Frida hook `Activity.setResult`）。

`--mode view` 实现了前者的一半：如果调用方还注册了 `ACTION_VIEW` 或分享入口，就直接把 `content://` Uri 投过去，完全绕开选择器。

## 用法

```
pickpath [-t 毫秒] [-m auto|search|grid|view] [-q] [-l 日志文件] [--dry-run] 绝对路径
```

| 参数 | 说明 |
|---|---|
| `-t` | 总预算，默认 10000ms，超出立即 `124` |
| `-m` | `auto`（默认：先搜索后网格）/ `search` / `grid` / `view` |
| `-q` | 不往 stderr 打日志 |
| `-l` | 日志同时写文件 |
| `--dry-run` | 只打印解析出的 docid / content Uri / MIME，不碰屏幕 |

环境变量 `PICKPATH_TYPE_CMD`：默认 `input`（只能打 ASCII）。装好 `tyin` 后设成 `tyin` 即可用中文文件名走搜索路径。

退出码：

| 码 | 含义 |
|---|---|
| 0 | 已选中并交回调用方 |
| 2 | 参数错 / 文件不存在 / 路径不在可挂载存储上 |
| 3 | 当前前台不是文件选择器 |
| 4 | 选择器里没找到目标（或点了没退出） |
| 124 | 超出预算 |

## 日志

每一跳都记录**当前界面标题 + 组件**，出问题直接能看出卡在哪：

```
[   40ms] pickpath 1.0.0 target=/sdcard/Download/DSH-Go/x.zip
[   50ms] docid=primary:Download/DSH-Go/x.zip mime=application/zip ext=zip
[  100ms] 当前前台: com.google.android.documentsui/...picker.PickActivity
[  210ms] hop0 act=...PickActivity title=下载 起始
[  230ms] stage=search
[ 1590ms] 命中结果 540 650，点击
[ 1790ms] hop1 act=io.github.xororz.localdream/.ui.MainActivity title=? 点击后
[ 1820ms] OK 已交回 io.github.xororz.localdream/.ui.MainActivity（耗时 1810ms）
```

## 不写死坐标

所有坐标都来自 `uiautomator dump` 的 `bounds`：`((x1+x2)/2, (y1+y2)/2)`。
换机型、换深色主题、换分辨率都不需要改代码；`input tap` 只负责最后一下。

## 边界情况

- **MIME 过滤**：选择器只会把符合调用方 `type` 的文件显示成可选。命中行若 `enabled="false"`，日志会写 `WARN ... 类型过滤可能挡住`。
- **重名文件**：搜索可能返回多行同名。脚本取输入框下方第一行（y 大于搜索框），并对纯 ASCII 名字优先精确匹配。
- **中文文件名**：`input text` 打不出非 ASCII。要么用 `grid`，要么 `PICKPATH_TYPE_CMD=tyin`。
- **旧版 DocumentsUI**：没有搜索入口时自动落到 `grid`。
- **大目录**：`grid` 最多翻 8 屏 ≈ 一屏 12~20 项，深目录建议先用 `search`。

## 真机实测（2026-12-05）

设备：Redmi `22081212C` / HyperOS / Android 15 / Google 版 DocumentsUI，adb 身份 `shell`（无 root、无 Shizuku）。

场景：Local Dream → NPU Models → 添加自定义NPU模型 → 选择ZIP文件 → 系统选择器。
命令：`sh /sdcard/Download/DSH-Go/pickpath/run.sh .../npu-demo.zip`
结果：**exit 0，内部 8.89s / 墙钟 9.1s**，弹窗回填 `Selected: raw:/storage/emulated/0/Download/DSH-Go/pickpath-test/npu-demo.zip`。

```
[  170ms] 当前前台: com.google.android.documentsui/...picker.PickActivity
[ 3230ms] hop0 act=...PickActivity title=下载内容 起始
[ 4420ms] 点搜索 2496 189
[ 8660ms] 命中结果 486 662
[ 8890ms] OK 已交回 io.github.xororz.localdream/...MainActivity
```

### 这台机器上踩到的坑（都已在代码里处理）

1. **搜索必须回车提交**：只 `input text` 不出结果，要补 `input keyevent 66`。
2. **点搜索后输入框自动聚焦**，别再找 `EditText` 点一次（白花 3 秒）；而且节点类是 `AutoCompleteTextView`，不含 "EditText" 字样。
3. **`uiautomator dump` 单次 2.3~4s**：全流程只能 dump 两次（起始一次、搜索后一次），选完之后连"记录标题"都不能再 dump，否则必然超 10s。
4. **横屏时网格瓦片没有文字**：文件名的 `LinearLayout` 被裁成 8px 高，`text` 为空。只有列表视图和搜索结果行有文本，所以搜索路线必须优先。
5. **`input keyevent 4` 在选择器里会直接退出选择器**（连着把结果丢回调用方失败），别拿它"退出搜索"。

## 离线回归

真机通道被占用、或改完脚本想先自测，用夹具跑的：

```sh
sh test/run.sh
```

`test/fake/` 里是模拟 `uiautomator` / `dumpsys` / `input` / `am` 的桩，`test/fixtures/` 是 DocumentsUI 的三种层级快照（空选择器、搜索框、搜索结果）。
覆盖：搜索选中、不在选择器、超时、SD 卡路径解析、文件不存在。

## 许可与署名

MIT，署名 **Little Code Sauce（小代码酱）**。

```
Copyright (c) 2026 Little Code Sauce（小代码酱）
```

给别人用、改、二次开源都随意，保留 LICENSE 里的版权行就行。
如果你也拿它做点东西，回来说一声，我会想知道它走到哪去了。
