"""离线自检：不需要手机，用 dumpsys 文本夹具验证判定逻辑。

跑法：python3 tests/offline_test.py
验收里那句「检测到安全页 QuickLoginActivity」就在 case_quicklogin 里。
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from guard import Guard  # noqa: E402


def dumpsys(focus_pkg, focus_cls, flag_tokens, extra_windows=""):
    """拼一份够真的 dumpsys window 文本。"""
    return f"""WINDOW MANAGER WINDOWS (dumpsys window windows)
  Window #0 Window{{0000001 u0 com.android.systemui/StatusBar}}:
    mAttrs={{(0,0)(1220x120) pkg = com.android.systemui ty=STATUS_BAR}}
      fl=NOT_FOCUSABLE LAYOUT_IN_SCREEN
  Window #1 Window{{aa11bb2 u0 {focus_pkg}/{focus_cls}}}:
    mAttrs={{(0,0)(fillxfill) pkg = {focus_pkg} ty=BASE_APPLICATION}}
      fl={flag_tokens}
      pfl=NO_MOVE_ANIMATION
{extra_windows}
  mCurrentFocus=Window{{aa11bb2 u0 {focus_pkg}/{focus_cls}}}
  mFocusedApp=ActivityRecord{{f7b44a1 u0 {focus_pkg}/{focus_cls} t20}}
"""


class FakeGuard(Guard):
    def __init__(self, text, black=False, seq=None):
        super().__init__(adb="adb")
        self._text = text
        self._black = black
        self._seq = seq            # wait() 用：每次调用依次返回的文本
        self._served = 0

    def shell(self, cmd, timeout=None):
        if self._seq:
            t = self._seq[min(self._served, len(self._seq) - 1)]
            self._served += 1
            return t
        return self._text

    def online(self):
        return True

    def frame_stats(self, keep_png=None):
        if self._black:
            return {"width": 1220, "height": 2712, "mean_luma": 0.2,
                    "nonblack_ratio": 0.003, "distinct_levels": 2,
                    "all_black": True, "near_uniform": True, "png_bytes": 1200}
        return {"width": 1220, "height": 2712, "mean_luma": 220.0,
                "nonblack_ratio": 1.0, "distinct_levels": 200,
                "all_black": False, "near_uniform": False, "png_bytes": 300000}


failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)) if not cond else ""))
    if not cond:
        failures.append(name)


# ---------------------------------------------------------------- case 1
def case_quicklogin_secure_flag():
    g = FakeGuard(dumpsys("com.xiaomi.account", "com.xiaomi.account.ui.QuickLoginActivity",
                          "LAYOUT_IN_SCREEN SECURE LAYOUT_INSET_DECOR"), black=True)
    p = g.probe(capture=True)
    check("1 小米账号 QuickLoginActivity：FLAG_SECURE 命中",
          p["secure"] and p["confidence"] == "high" and p["reason"] == "window-flag-secure", p)
    check("2 页面类型判成登录/账号验证", p["page_kind"] == "login", p["page_kind"])
    check("3 返回里不含图片，只标 withheld", p["screenshot"] == "withheld", p["screenshot"])
    check("4 交接文案点名 QuickLoginActivity",
          "检测到安全页 QuickLoginActivity" in p["handoff"]["message"], p["handoff"]["message"])
    check("5 交接文案说明是登录页并交回用户",
          "登录" in p["handoff"]["message"] and "需要你操作" in p["handoff"]["message"],
          p["handoff"]["message"])
    return p


# ---------------------------------------------------------------- case 2
def case_black_and_name_match_only():
    g = FakeGuard(dumpsys("com.xiaomi.account", "com.xiaomi.account.ui.QuickLoginActivity",
                          "LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR"), black=True)
    p = g.probe(capture=True)
    check("6 没有 FLAG_SECURE 但全黑+命名匹配 → 判安全页",
          p["secure"] and p["confidence"] == "medium"
          and p["reason"] == "black-frame+activity-match", (p["secure"], p["reason"]))


# ---------------------------------------------------------------- case 3
def case_normal_page():
    g = FakeGuard(dumpsys("com.fixture.securepages", "com.fixture.securepages.PlainActivity",
                          "LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR"), black=False)
    p = g.probe(capture=True)
    check("7 普通页不误报", not p["secure"] and not p["suspect"], p)
    check("8 普通页允许截图", p["screenshot"] == "allowed", p["screenshot"])


# ---------------------------------------------------------------- case 4
def case_black_unexplained():
    g = FakeGuard(dumpsys("com.miui.video", "com.miui.video.PlayerActivity",
                          "LAYOUT_IN_SCREEN"), black=True)
    p = g.probe(capture=True)
    check("9 全黑但命名不匹配 → suspect 而不是安全页", (not p["secure"]) and p["suspect"], p)


# ---------------------------------------------------------------- case 5
def case_payment_page():
    g = FakeGuard(dumpsys("com.miui.tsmclient", "com.miui.tsmclient.ui.PayConfirmActivity",
                          "LAYOUT_IN_SCREEN SECURE"), black=True)
    p = g.probe(capture=True)
    check("10 支付页类型识别", p["page_kind"] == "payment" and "支付" in p["page_label"],
          (p["page_kind"], p["page_label"]))
    check("11 支付页文案提示付款确认", "付款" in p["handoff"]["message"],
          p["handoff"]["message"])


# ---------------------------------------------------------------- case 6
def case_unknown_secure_page():
    g = FakeGuard(dumpsys("com.android.settings", "com.android.settings.ConfirmLockPassword",
                          "LAYOUT_IN_SCREEN SECURE"), black=True)
    p = g.probe(capture=True)
    check("12 锁屏密码页 → 身份验证类型", p["page_kind"] == "verify", p["page_kind"])


# ---------------------------------------------------------------- case 7
def case_wait_resumes():
    secure = dumpsys("com.xiaomi.account", "com.xiaomi.account.ui.QuickLoginActivity",
                     "LAYOUT_IN_SCREEN SECURE")
    normal = dumpsys("com.miui.home", "com.miui.home.launcher.Launcher", "LAYOUT_IN_SCREEN")
    g = FakeGuard(secure, black=True, seq=[secure, secure, normal, normal])
    g._cache = None
    r = g.wait(base=( "com.xiaomi.account",
                      "com.xiaomi.account.ui.QuickLoginActivity", True),
               timeout=5, interval=0.01)
    check("13 用户离开安全页后 wait 返回续跑信号", r["completed"], r)


def main():
    case_quicklogin_secure_flag()
    case_black_and_name_match_only()
    case_normal_page()
    case_black_unexplained()
    case_payment_page()
    case_unknown_secure_page()
    case_wait_resumes()
    print()
    if failures:
        print("失败 %d 项：%s" % (len(failures), failures))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# — 酱
