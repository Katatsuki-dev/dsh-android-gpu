package com.local.typeinject;

import android.accessibilityservice.AccessibilityService;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * TypeInject —— 文本注入无障碍服务。
 *
 * 通道：127.0.0.1:17310，行协议，AUTH 令牌。
 * 注入：优先 ACTION_SET_TEXT；失败/回读不一致时降级为剪贴板 + ACTION_PASTE。
 * 每种路径都回读比对，不一致就报错，绝不假装成功。
 */
public class InjectService extends AccessibilityService {

    public static final int PORT_BASE = 17310;
    private static final String CH_ID = "ti";
    private static final int NOTI_ID = 7311;
    /** 单片字符数（按 UTF-16 code unit），长文按此分片累积写入 */
    private static final int CHUNK = 2000;
    private static final int MAX_CHUNKS = 400;
    /** AccessibilityNodeInfo.ACTION_IME_ENTER（API 30 才有公开常量，这里写死值） */
    private static final int ACTION_IME_ENTER = 0x01020000;
    private static final int ACTION_SELECT_ALL = 0x00020000;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final AtomicBoolean serving = new AtomicBoolean(false);
    private final AtomicInteger jobs = new AtomicInteger(0);

    private ServerSocket server;
    private int port = 0;
    private String token = "";
    private volatile boolean ready = false;
    private String note = "待命";
    private volatile String lastErr = "-";

    // ---------- 生命周期 ----------

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        ready = true;
        token = sp().getString("token", "");
        if (token.isEmpty()) {
            token = genToken();
            sp().edit().putString("token", token).apply();
        }
        notice("无障碍服务已连接");
        startServer();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) { }

    @Override
    public void onInterrupt() { }

    @Override
    public void onDestroy() {
        serving.set(false);
        ready = false;
        try { if (server != null) server.close(); } catch (Exception ignored) { }
        super.onDestroy();
    }

    // ---------- 服务端 ----------

    private void startServer() {
        if (serving.getAndSet(true)) return;
        Thread t = new Thread(new Runnable() {
            public void run() {
                int p = PORT_BASE;
                while (p < PORT_BASE + 20) {
                    try {
                        server = new ServerSocket(p, 24, InetAddress.getByName("127.0.0.1"));
                        port = p;
                        break;
                    } catch (Exception e) {
                        lastErr = e.getClass().getSimpleName();
                        p++;
                    }
                }
                if (server == null) {
                    serving.set(false);
                    notice("端口被占用");
                    return;
                }
                writeRuntime();
                notice("端口 " + port);
                while (serving.get()) {
                    try {
                        final Socket s = server.accept();
                        Thread h = new Thread(new Runnable() {
                            public void run() { handle(s); }
                        });
                        h.setDaemon(true);
                        h.start();
                    } catch (Exception e) {
                        break;
                    }
                }
            }
        });
        t.setDaemon(true);
        t.start();
    }

    private void writeRuntime() {
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) dir = getFilesDir();
            dir.mkdirs();
            FileOutputStream fo = new FileOutputStream(new File(dir, "ti.runtime"));
            fo.write(("port=" + port + "\ntoken=" + token + "\n").getBytes("UTF-8"));
            fo.flush();
            fo.close();
        } catch (Exception ignored) { }
    }

    private void handle(Socket s) {
        try {
            s.setSoTimeout(180000);
            BufferedReader in = new BufferedReader(
                    new InputStreamReader(s.getInputStream(), "UTF-8"));
            OutputStreamWriter out = new OutputStreamWriter(s.getOutputStream(), "UTF-8");

            String auth = in.readLine();
            if (auth == null || !auth.startsWith("AUTH ")) {
                send(out, "ERR need AUTH");
                s.close();
                return;
            }
            if (!auth.substring(5).trim().equals(token)) {
                send(out, "ERR bad token");
                s.close();
                return;
            }
            send(out, "OK " + port);

            String line;
            while ((line = in.readLine()) != null) {
                line = line.trim();
                if (line.equals("BYE")) { send(out, "BYE"); break; }
                if (line.equals("PING")) { send(out, "OK"); continue; }
                send(out, runOnUi(line));
            }
            s.close();
        } catch (Exception e) {
            try { s.close(); } catch (Exception ignored) { }
        }
    }

    private void send(OutputStreamWriter out, String s) {
        try {
            out.write(s);
            out.write("\n");
            out.flush();
        } catch (Exception ignored) { }
    }

    private String runOnUi(final String line) {
        if (!ready) return "ERR not-connected";
        final String[] res = new String[]{"ERR timeout"};
        final CountDownLatch latch = new CountDownLatch(1);
        ui.post(new Runnable() {
            public void run() {
                try {
                    res[0] = dispatch(line);
                } catch (Exception e) {
                    res[0] = "ERR " + e.getClass().getSimpleName();
                } finally {
                    latch.countDown();
                }
            }
        });
        try { latch.await(120, TimeUnit.SECONDS); } catch (Exception ignored) { }
        return res[0];
    }

    // ---------- 指令 ----------

    private String dispatch(String line) throws Exception {
        String[] p = line.split(" ", 4);
        String op = p[0];

        if (op.equals("STATUS")) {
            AccessibilityNodeInfo n = focusNode();
            String pkg = n == null ? "-" : String.valueOf(n.getPackageName());
            return "OK " + (n == null ? "no-focus" : "editable")
                    + " port=" + port + " jobs=" + jobs.get()
                    + " pkg=" + pkg
                    + " ime=" + (isImeHere() ? "on" : "off");
        }

        if (op.equals("READ")) {
            AccessibilityNodeInfo n = focusNode();
            if (n == null) return "NOFOCUS";
            String cur = readText(n);
            if (cur == null) return "ERR unreadable";
            return "OK len=" + cur.length() + " sha=" + sha(cur) + " text=" + b64(cur);
        }

        if (op.equals("INJECT")) {
            // INJECT <mode> <submit 0|1> <base64 text>
            if (p.length < 4) return "ERR usage";
            String mode = p[1];
            boolean submit = "1".equals(p[2]);
            String raw = p[3].trim();
            // "~" 哨兵表示空文本：空 base64 会被行尾 trim 吃成缺参数
            String text = raw.equals("~") ? ""
                    : new String(Base64.decode(raw, Base64.DEFAULT), "UTF-8");
            jobs.incrementAndGet();
            return inject(mode, text, submit);
        }

        return "ERR unknown-op";
    }

    // ---------- 注入主流程 ----------

    private String inject(String mode, String text, boolean submit) {
        AccessibilityNodeInfo node = focusNode();
        if (node == null) return "NOFOCUS";

        String target;
        if (mode.equals("replace")) {
            target = text;
        } else if (mode.equals("append")) {
            String cur = readText(node);
            if (cur == null) return "ERR unreadable-append";
            target = cur + text;
        } else if (mode.equals("clear")) {
            // 先清空并确认真的空了，再写
            boolean ok = setText(node, "");
            if (!ok) ok = pasteReplace("");
            sleep(120);
            String cur = readText(focusNode());
            if (cur == null) return "ERR unreadable-clear";
            if (cur.length() != 0) return "ERRLOCK clear-failed:" + cur.length();
            target = text;
        } else {
            return "ERR bad-mode";
        }

        if (target.length() > CHUNK * MAX_CHUNKS) return "ERR too-long";

        // 分片累积写入；每片都回读校验
        List<String> parts = split(target, CHUNK);
        StringBuilder acc = new StringBuilder();
        int written = -1;
        for (int i = 0; i < parts.size(); i++) {
            acc.append(parts.get(i));
            String want = acc.toString();
            String err = writeAndVerify(want);
            if (err != null) return err + " chunk=" + i + "/" + parts.size();
            written = i + 1;
        }

        // 最终整串回读校验
        String got = readText(focusNode());
        if (got == null) return "ERR unreadable-final";
        if (!got.equals(target)) {
            return "MISMATCH at=" + firstDiff(got, target)
                    + " want=" + target.length() + " got=" + got.length();
        }

        String submitRes = "skipped";
        if (submit) submitRes = doSubmit();

        note = "注入 " + target.length() + " 字 / " + parts.size() + " 片";
        return "OK len=" + target.length() + " sha=" + sha(target)
                + " chunks=" + parts.size() + " submit=" + submitRes;
    }

    /** 一次写入并回读校验；失败时用剪贴板兜底重试。返回 null 表示一致。 */
    private String writeAndVerify(String want) {
        AccessibilityNodeInfo n = focusNode();
        if (n == null) return "NOFOCUS";

        boolean ok = setText(n, want);
        sleep(70);
        String got = readText(focusNode());
        if (ok && want.equals(got)) return null;

        // 降级：清空后粘贴（替换语义，避免拼接重复）
        boolean pasted = pasteReplace(want);
        sleep(120);
        String got2 = readText(focusNode());
        if (pasted && want.equals(got2)) return null;

        if (got2 == null) return "ERR verify-unreadable";
        return "MISMATCH at=" + firstDiff(got2, want)
                + " want=" + want.length() + " got=" + got2.length();
    }

    private boolean setText(AccessibilityNodeInfo n, String text) {
        if (n == null) return false;
        Bundle b = new Bundle();
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        try {
            return n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * 剪贴板 + ACTION_PASTE，替换语义：
     * 先 SET_TEXT("") 清空；SET_TEXT 不可用时 ACTION_SELECT_ALL 选中全部再粘贴覆盖。
     * 绝不能直接粘在已有内容后面，否则截断重试会叠字。
     */
    private boolean pasteReplace(String text) {
        try {
            AccessibilityNodeInfo n = focusNode();
            if (n == null) return false;

            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            cm.setPrimaryClip(ClipData.newPlainText("typeinject", text));
            sleep(90);

            Bundle b = new Bundle();
            b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, "");
            boolean cleared = n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
            if (!cleared) {
                n.performAction(ACTION_SELECT_ALL);
            }
            n.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
            sleep(70);

            boolean ok = n.performAction(AccessibilityNodeInfo.ACTION_PASTE);
            if (!ok) {
                AccessibilityNodeInfo n2 = focusNode();
                if (n2 != null) ok = n2.performAction(AccessibilityNodeInfo.ACTION_PASTE);
            }
            return ok;
        } catch (Exception e) {
            return false;
        }
    }

    private String doSubmit() {
        AccessibilityNodeInfo n = focusNode();
        if (n == null) return "no-focus";
        try {
            if (Build.VERSION.SDK_INT >= 30 && n.performAction(ACTION_IME_ENTER)) {
                return "entered";
            }
        } catch (Exception ignored) { }
        // 退一步：找可点的「发送 / Send / 搜索」按钮
        AccessibilityNodeInfo btn = findActionButton(getRootInActiveWindow());
        if (btn != null && btn.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return "clicked";
        return "unsupported";
    }

    private AccessibilityNodeInfo findActionButton(AccessibilityNodeInfo root) {
        if (root == null) return null;
        Deque<AccessibilityNodeInfo> q = new ArrayDeque<AccessibilityNodeInfo>();
        q.add(root);
        int guard = 0;
        String[] keys = {"发送", "Send", "send", "搜索", "Search", "前往", "Enter"};
        while (!q.isEmpty() && guard++ < 500) {
            AccessibilityNodeInfo n = q.poll();
            if (n == null) continue;
            if (n.isClickable() && n.isEnabled()) {
                CharSequence cd = n.getContentDescription();
                CharSequence tx = n.getText();
                String label = (cd != null && cd.length() > 0) ? cd.toString()
                        : (tx == null ? "" : tx.toString());
                for (String k : keys) {
                    if (label != null && label.contains(k)) return n;
                }
            }
            for (int i = 0; i < n.getChildCount(); i++) {
                AccessibilityNodeInfo c = n.getChild(i);
                if (c != null) q.add(c);
            }
        }
        return null;
    }

    // ---------- 节点工具 ----------

    private AccessibilityNodeInfo focusNode() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return null;
        AccessibilityNodeInfo f = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (f != null && f.isEditable()) return f;

        Deque<AccessibilityNodeInfo> q = new ArrayDeque<AccessibilityNodeInfo>();
        q.add(root);
        AccessibilityNodeInfo firstEditable = null;
        int guard = 0;
        while (!q.isEmpty() && guard++ < 500) {
            AccessibilityNodeInfo n = q.poll();
            if (n == null) continue;
            if (n.isEditable()) {
                if (n.isFocused()) return n;
                if (firstEditable == null) firstEditable = n;
            }
            for (int i = 0; i < n.getChildCount(); i++) {
                AccessibilityNodeInfo c = n.getChild(i);
                if (c != null) q.add(c);
            }
        }
        return firstEditable;
    }

    private String readText(AccessibilityNodeInfo n) {
        if (n == null) return null;
        try {
            n.refresh();
            CharSequence cs = n.getText();
            if (cs != null) return cs.toString();
            CharSequence hint = n.getHintText();
            // 空框可能只有 hint，返回空串而不是 null
            return hint == null ? "" : "";
        } catch (Exception e) {
            return null;
        }
    }

    private boolean isImeHere() {
        return true; // 本服务只回读，不判断输入法
    }

    // ---------- 杂项 ----------

    private static List<String> split(String s, int size) {
        List<String> out = new ArrayList<String>();
        int i = 0;
        while (i < s.length()) {
            int end = Math.min(i + size, s.length());
            // 不在代理对中间切断
            if (end < s.length() && Character.isLowSurrogate(s.charAt(end))) end--;
            out.add(s.substring(i, end));
            i = end;
        }
        if (out.isEmpty()) out.add("");
        return out;
    }

    private static int firstDiff(String a, String b) {
        int n = Math.min(a.length(), b.length());
        for (int i = 0; i < n; i++) if (a.charAt(i) != b.charAt(i)) return i;
        return n;
    }

    private static String sha(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] d = md.digest(s.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder();
            for (byte x : d) sb.append(String.format("%02x", x));
            return sb.toString();
        } catch (Exception e) {
            return "-";
        }
    }

    private static String b64(String s) {
        try {
            return Base64.encodeToString(s.getBytes("UTF-8"), Base64.NO_WRAP);
        } catch (Exception e) {
            return "";
        }
    }

    private static void sleep(long ms) {
        try { Thread.sleep(ms); } catch (Exception ignored) { }
    }

    private SharedPreferences sp() {
        return getSharedPreferences("ti", MODE_PRIVATE);
    }

    private static String genToken() {
        byte[] b = new byte[12];
        new SecureRandom().nextBytes(b);
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    private void notice(String s) {
        note = s;
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
                NotificationChannel ch = new NotificationChannel(CH_ID, "TypeInject",
                        NotificationManager.IMPORTANCE_MIN);
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
            Intent i = new Intent(this, MainActivity.class);
            int flags = Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0;
            PendingIntent pi = PendingIntent.getActivity(this, 0, i, flags);
            Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(this, CH_ID)
                    : new Notification.Builder(this);
            b.setContentTitle("TypeInject 就绪")
                    .setContentText(s)
                    .setSmallIcon(android.R.drawable.ic_menu_edit)
                    .setOngoing(true)
                    .setContentIntent(pi);
            NotificationManager nm2 = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            nm2.notify(NOTI_ID, b.build());
        } catch (Exception ignored) { }
    }
}
