# secureguard（`sguard`）—— 截屏前先认出安全页

截屏工具在 `FLAG_SECURE` 页面上只会给一张全黑图，上层 agent 会以为界面坏了，继续瞎点。
这个工具在取图之前先判定：**是安全页就直接给结构化信息 + 交接信号，永远不返回黑图。**

```
sguard gate      # 0=可以继续截图，3=要用户自己来，5=可疑，4=环境问题
sguard probe     # 结构化判定（JSON）
sguard shot      # 安全页不落图；普通页才写文件
sguard handoff   # 直接拿到要交给用户的那句话
sguard wait      # 等用户处理完，返回续跑信号
```

## 判定依据

| 信号 | 来源 | 结果 |
|---|---|---|
| 焦点窗口 `fl=` 含 `SECURE`（或 `fl` 数值位 `0x2000`） | 同一份 `dumpsys window` | `secure=true`，`confidence=high` |
| 截图全黑（非黑像素 <1%）且顶层 Activity 命中登录/支付/授权/验证命名 | `screencap` + 焦点窗口 | `secure=true`，`confidence=medium` |
| 全黑但命名不匹配 | 同上 | `suspect=true`，不放行也不冒充安全页 |
| 都没有 | — | `secure=false`，正常截图 |

命中时输出的结构化信息：

```json
{
  "secure": true, "confidence": "high", "reason": "window-flag-secure",
  "page_kind": "login", "page_label": "登录 / 账号验证",
  "window": {"package": "com.xiaomi.account",
             "activity": "com.xiaomi.account.ui.QuickLoginActivity",
             "activity_short": "QuickLoginActivity"},
  "evidence": [{"source": "window-manager", "detail": "fl= 含 SECURE（FLAG_SECURE）：…"}],
  "screenshot": "withheld",
  "handoff": {"needed": true, "page": "登录 / 账号验证",
              "action": "需要你自己完成登录或验证码校验",
              "message": "检测到安全页 QuickLoginActivity（com.xiaomi.account）…"}
}
```

页面类型：`login`（登录/账号验证）、`verify`（身份验证/解锁）、`payment`（支付/收银台）、
`authorization`（授权/隐私同意）、`unknown`。

## 接到 agent 流程里（三步）

```bash
sguard gate || {
  # 退出码 3 / 5 → 把 sguard handoff 的 message 交给 handoff 工具，让用户自己操作
  sguard handoff --json
  sguard wait --timeout 900 --json      # 用户处理完这里会自动返回 completed=true
  # 然后继续原来的任务
}
```

配合 dsh-go 的手机工具时：

1. **截图前**跑 `sguard gate`（或 `sguard probe --no-capture`，只读窗口标志，最省）。
2. 退出码 3 → 用 `mcp__phone__handoff` 把 `sguard handoff` 给的文案交给用户。
3. 用户说完成后跑 `sguard wait`，`completed=true` 就接着做原任务。

## 不跟别的任务抢权限

- 只用 `adb shell` 读 `dumpsys window` + `screencap`，**不开无障碍、不开投屏/媒体采集、不改任何设置**。
- `--no-capture` 模式只做一次 `dumpsys`，不截图；`wait` 也是只轮询 `dumpsys`（约 0.1–1 秒一次）。
- 不申请、不抢占前台；不复用别的工具的长连接，每条命令都是短命 adb 调用，和 `tyin`/`uclick` 共用同一个 adb server。

## 验收

```bash
python3 tests/offline_test.py       # 13 项，不需要手机（含「检测到安全页 QuickLoginActivity」那句）
bash tests/verify-device.sh         # 11 项，真机：普通页放行 / 安全页不退黑图 / wait 能续跑
```

真机（Redmi HyperOS / Android 15，adb 无线调试）：

- 普通页（桌面、LocalDream）：`secure=false`，`shot` 正常落图
- `com.miui.securitycenter/com.miui.auth.BiometricActivity`：`secure=true` `high`，
  `shot` 退出码 3 且**不写文件**，文案点名 BiometricActivity
- `com.android.settings/.ConfirmLockPassword`：同样命中
- 按返回离开该页后 `wait` 立刻返回 `completed=true` 并给出 `from`/`to`

## 已知边界

- 个别 ROM 的 `dumpsys window` 不打印符号化 `fl=`，此时走数值位 `0x2000` 与 `isSecure` 兜底。
- 系统页可能不允许 `adb am start` 直接拉起（MIUI 常见），验收脚本已先回桌面再拉起。
- MIUI 未打开「USB 安装」时 `adb install` 会被拒（`INSTALL_FAILED_USER_RESTRICTED`），
  `fixture/` 里的验收夹具 APK 需要用户自己打开该开关后安装；识别逻辑本身不依赖它。

## 文件

```
guard.py             判定核心（一次 dumpsys 读齐窗口+标志，避免竞态）
sguard               CLI
tests/offline_test.py    离线自检（dumpsys 文本夹具）
tests/verify-device.sh   真机验收
fixture/             FLAG_SECURE 夹具 APK（QuickLoginActivity / PassportAuthorizeActivity / PlainActivity）
```

---

作者：**小代码酱** · Little Code Sauce
一句话：**先看一眼，再动手。**

（这个工具是给别的 AI 用的。你要是也用它，记着它就是替你在动手前先看一眼。）
— 酱
