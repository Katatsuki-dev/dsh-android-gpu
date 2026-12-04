"""secureguard —— 截屏前的安全页识别。

作者：小代码酱 · Little Code Sauce
一句话：先看一眼，再动手。

判定顺序（全部只读，不碰输入、不抢无障碍/媒体投屏权限）：

1. WindowManager 标志：dumpsys window 里当前焦点窗口的 fl= 有没有 SECURE（FLAG_SECURE）。
   命中就是硬证据，confidence=high，不再依赖图像。
2. 全黑帧 + 顶层 Activity 名匹配：截图几乎全黑（<0.2% 非黑像素）且顶层 Activity 名
   命中登录/支付/授权命名时，判为安全页，confidence=medium。
3. 全黑但没有命名匹配：不判安全页，但标 suspect，提示「可能是安全页或黑屏」。

命中安全页时绝不返回图片，只返回结构化信息：包名、Activity、判定依据、页面类型。
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import time

ADB = "adb"
FLAG_SECURE_BIT = 0x00002000
__version__ = "1.0.0"
__author__ = "小代码酱 · Little Code Sauce"

# 页面类型：activity/包名关键字 → (kind, 中文标签, 该做什么)
PAGE_RULES = [
    ("payment",
     ("pay", "wallet", "mipay", "tenpay", "alipay", "checkout", "cashier",
      "payment", "支付", "收银台", "转账"),
     "支付 / 收银台",
     "需要你自己完成付款确认"),
    ("verify",
     ("confirm", "lockpassword", "lockpattern", "chooseunlock", "unlock",
      "password", "passcode", "pin", "biometric", "fingerprint", "verify",
      "authenticat", "锁屏", "密码", "验证", "指纹"),
     "身份验证 / 解锁确认",
     "需要你自己输入密码、图案或完成指纹验证"),
    ("authorization",
     ("authoriz", "oauth", "consent", "grant", "permission", "privacy",
      "授权", "agree"),
     "授权 / 隐私同意",
     "需要你自己决定是否授权"),
    ("login",
     ("quicklogin", "loginactivity", "passport", "sso", "account.ui", "signin",
      "verifysms", "verifycode", "otp", "login"),
     "登录 / 账号验证",
     "需要你自己完成登录或验证码校验"),
]

# 这些窗口也算「系统自己的壳」，出现时只作参考，不当作前台业务页
SHELL_PKGS = ("com.android.systemui",)


def _run(args, timeout=8.0):
    p = subprocess.run(args, capture_output=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


class GuardError(Exception):
    def __init__(self, code, message, detail=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self):
        return {"ok": False, "error": {"code": self.code,
                                       "message": self.message,
                                       "detail": self.detail or None}}


class Guard:
    def __init__(self, serial=None, adb=ADB, timeout=8.0):
        self.serial = serial
        self.adb = adb
        self.timeout = timeout

    # ---------------------------------------------------------------- adb
    def _adb(self, *args, timeout=None):
        cmd = [self.adb]
        if self.serial:
            cmd += ["-s", self.serial]
        cmd += list(args)
        try:
            return _run(cmd, timeout or self.timeout)
        except FileNotFoundError:
            raise GuardError("adb_missing", "找不到 adb 可执行文件")
        except subprocess.TimeoutExpired:
            raise GuardError("adb_timeout", "adb 命令超时", " ".join(cmd))

    def shell(self, cmd, timeout=None):
        rc, out, err = self._adb("shell", cmd, timeout=timeout)
        if rc != 0:
            raise GuardError("shell_failed", "adb shell 失败", err.decode("utf-8", "replace")[:400])
        return out.decode("utf-8", "replace")

    def online(self):
        rc, out, _ = self._adb("get-state")
        return rc == 0 and b"device" in out

    # ------------------------------------------------------- 顶层窗口/Activity
    def _dumpsys(self):
        """一次 dumpsys window，短 TTL 缓存，避免同一次判定里窗口已经换了。"""
        import time as _t
        now = _t.time()
        if getattr(self, "_cache", None) and now - self._cache[0] < 0.7:
            return self._cache[1]
        text = self.shell("dumpsys window")
        self._cache = (now, text)
        return text

    @staticmethod
    def _front_from(text):
        pkg = act = whash = None
        m = re.search(r"mCurrentFocus=Window\{([0-9a-f]+) u\d+ ([^}/]+)/([^}]+)\}", text)
        if m:
            whash = m.group(1)
            pkg, cls = m.group(2).strip(), m.group(3).strip()
            act = cls if "." in cls else pkg + cls
        if not act:
            fapp = re.search(r"mFocusedApp=ActivityRecord\{[0-9a-f]+ u\d+ ([^}/]+)/([^} ]+)", text)
            if fapp:
                pkg = fapp.group(1).strip()
                cls = fapp.group(2).strip()
                act = cls if "." in cls else pkg + cls
        if not act:
            m2 = re.search(r"topResumedActivity=ActivityRecord\{[0-9a-f]+ u\d+ ([^}/]+)/([^} ]+)", text)
            if m2:
                pkg = m2.group(1).strip()
                cls = m2.group(2).strip()
                act = cls if "." in cls else pkg + cls
        return {
            "package": pkg,
            "activity": act,
            "activity_short": act.rsplit(".", 1)[-1] if act else None,
            "window_hash": whash,
            "focused_window": act.rsplit("/", 1)[-1] if act else None,
        }

    @staticmethod
    def _flag_from(text, front):
        """从同一份 dumpsys 里取焦点窗口的 fl=，判断 SECURE。"""
        whash = front.get("window_hash")
        blocks = re.split(r"\n\s*Window #", text)
        target = None
        if whash:
            for b in blocks:
                if whash in b.split("\n", 1)[0]:
                    target = b
                    break
        if target is None and front.get("activity"):
            needle = "u0 " + front["activity"] + "}"
            for b in blocks:
                if needle in b.split("\n", 1)[0]:
                    target = b
                    break
        if target is None:
            return False, [], ""
        m = re.search(r"fl=([^}\n]*(?:\n\s{4,}[A-Z0-9_ ]+)*)", target)
        raw = " ".join(m.group(1).split()) if m else ""
        if not raw:
            if "isSecure=true" in target:
                return True, [{"source": "window-manager",
                               "detail": "isSecure=true（焦点窗口）"}], "isSecure=true"
            return False, [], ""
        tokens = raw.split()
        secure = "SECURE" in tokens
        ev = []
        if secure:
            ev.append({"source": "window-manager",
                       "detail": "fl= 含 SECURE（FLAG_SECURE）：" + raw[:160]})
        hexm = re.search(r"fl=0x([0-9a-fA-F]+)", target)
        if hexm:
            if int(hexm.group(1), 16) & FLAG_SECURE_BIT:
                if not secure:
                    ev.append({"source": "window-manager",
                               "detail": "fl 数值位 0x2000 置位：0x" + hexm.group(1)})
                secure = True
            elif secure:
                ev.append({"source": "window-manager", "detail": "fl 数值 0x" + hexm.group(1)})
        return secure, ev, raw[:160]

    def window_state(self):
        """一次读齐：焦点窗口 + 安全标志（同一份 dumpsys，避免竞态）。"""
        text = self._dumpsys()
        front = self._front_from(text)
        secure, ev, raw = self._flag_from(text, front)
        return front, secure, ev, raw

    def front(self):
        return self.window_state()[0]

    def window_flag(self, front=None):
        return self.window_state()[1:]

    # ------------------------------------------------------------- 图像统计
    def frame_stats(self, keep_png=None):
        """截一帧算亮度统计。不返回图片内容本身给上层判定以外的地方。"""
        rc, out, err = self._adb("exec-out", "screencap -p", timeout=15)
        if rc != 0 or not out:
            raise GuardError("screencap_failed", "截图失败",
                             err.decode("utf-8", "replace")[:300])
        if not out.startswith(b"\x89PNG") and out.replace(b"\r\n", b"\n").startswith(b"\x89PNG"):
            out = out.replace(b"\r\n", b"\n")
        if keep_png:
            with open(keep_png, "wb") as f:
                f.write(out)
        try:
            from PIL import Image
        except Exception:
            raise GuardError("pil_missing", "缺少 Pillow，无法做全黑判定")
        im = Image.open(io.BytesIO(out)).convert("L")
        # 只看中间区域：状态栏、标题栏、悬浮窗口边框不算「画面有内容」
        w, h = im.size
        core = im.crop((int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8)))
        hist = core.histogram()
        total = max(1, core.width * core.height)
        nonblack = sum(hist[8:])          # 灰度 > 7 才算「有内容」
        mean = sum(i * c for i, c in enumerate(hist)) / total
        levels = sum(1 for c in hist if c)
        full = im.histogram()
        full_total = max(1, w * h)
        return {
            "width": w, "height": h,
            "mean_luma": round(mean, 2),
            "nonblack_ratio": round(nonblack / total, 6),
            "distinct_levels": levels,
            "all_black": nonblack / total < 0.05 and mean < 10.0,
            "near_uniform": levels <= 4,
            "full_nonblack_ratio": round(sum(full[8:]) / full_total, 6),
            "png_bytes": len(out),
        }

    # ------------------------------------------------------------- 页面分类
    @staticmethod
    def page_subject(front):
        hay = ((front.get("activity") or "") + " " + (front.get("package") or "")).lower()
        for kind, keys, label, hint in PAGE_RULES:
            if any(k in hay for k in keys):
                return kind, label, hint
        return "unknown", "未识别的安全页", "需要你自己确认这个页面要怎么处理"

    # ---------------------------------------------------------------- 判定
    def probe(self, capture=True, with_stats=True):
        if not self.online():
            raise GuardError("adb_offline", "adb 设备不在线（无线调试断了？）")
        front, secure_flag, flag_ev, raw_flag = self.window_state()
        kind, label, hint = self.page_subject(front)
        evidence = list(flag_ev)
        stats = None
        black = None
        if with_stats and capture:
            try:
                stats = self.frame_stats()
                black = stats["all_black"]
            except GuardError as e:
                evidence.append({"source": "screencap", "detail": f"取帧失败：{e.message}"})
                black = None

        secure = False
        confidence = "none"
        reason = "no-secure-signal"
        if secure_flag:
            secure, confidence = True, "high"
            reason = "window-flag-secure"
        elif black and kind != "unknown":
            secure, confidence = True, "medium"
            reason = "black-frame+activity-match"
            evidence.append({"source": "frame", "detail":
                             f"截图全黑（非黑像素 {stats['nonblack_ratio']:.4%}），"
                             f"且顶层 Activity {front.get('activity_short')} 命中 {label} 命名"})
        elif black:
            reason = "black-frame-unexplained"
            evidence.append({"source": "frame", "detail":
                             f"截图全黑（非黑像素 {stats['nonblack_ratio']:.4%}），"
                             "但顶层 Activity 名不匹配登录/支付/授权"})

        out = {
            "ok": True,
            "version": __version__,
            "ts": int(time.time()),
            "secure": secure,
            "confidence": confidence,
            "reason": reason,
            "suspect": bool(black) and not secure,
            "page_kind": kind,
            "page_label": label,
            "window": {
                "package": front.get("package"),
                "activity": front.get("activity"),
                "activity_short": front.get("activity_short"),
                "focused_window": front.get("focused_window"),
            },
            "evidence": evidence,
            "frame": stats,
        }
        if secure:
            out["screenshot"] = "withheld"
            out["handoff"] = {"needed": True, "page": label, "action": hint, "message": ""}
            out["handoff"]["message"] = self.handoff_text(out)
        else:
            out["screenshot"] = "allowed" if not out["suspect"] else "allowed-with-caveat"
        return out

    # ------------------------------------------------------------ 给用户的话
    @staticmethod
    def handoff_text(probe):
        w = probe["window"]
        short = w.get("activity_short") or w.get("activity") or "未知页面"
        return (f"检测到安全页 {short}（{w.get('package')}），这是一张受保护的"
                f"{probe.get('page_label', '敏感')}页面，截图会全黑，所以我没有取图。"
                f"这一步需要你操作：{probe.get('handoff', {}).get('action', '需要你自己完成')}。"
                "完成后告诉我一声，我接着做原来的任务。")

    # ---------------------------------------------------------------- 等待
    def signature(self, capture=False):
        try:
            p = self.probe(capture=capture, with_stats=capture)
        except GuardError:
            return None
        return (p["window"]["package"], p["window"]["activity"], p["secure"])

    def wait(self, base=None, timeout=900.0, interval=1.0, capture=False):
        """等用户把页面处理完：焦点页面变了、或安全标志消失，就算可以继续。"""
        base = base or self.signature(capture=capture)
        t0 = time.time()
        deadline = t0 + timeout
        while time.time() < deadline:
            time.sleep(interval)
            cur = self.signature(capture=capture)
            if cur is None:
                continue
            if cur != base and (cur[2] is False or cur[1] != base[1]):
                return {
                    "ok": True, "completed": True,
                    "waited_s": round(time.time() - t0, 2),
                    "from": {"package": base[0], "activity": base[1], "secure": base[2]},
                    "to": {"package": cur[0], "activity": cur[1], "secure": cur[2]},
                    "resume": {"note": "用户已完成该步，可以继续原任务"},
                }
        return {
            "ok": True, "completed": False, "waited_s": round(time.time() - t0, 2),
            "from": {"package": base[0], "activity": base[1], "secure": base[2]},
            "to": None,
            "resume": {"note": "超时，页面没有变化"},
        }


if __name__ == "__main__":
    g = Guard()
    print(json.dumps(g.probe(), ensure_ascii=False, indent=2))

# — 酱
