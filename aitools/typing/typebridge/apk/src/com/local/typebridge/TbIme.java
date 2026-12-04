package com.local.typebridge;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.inputmethodservice.InputMethodService;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.Base64;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.security.SecureRandom;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * TypeBridge —— 给 AI 用的输入法。
 * 键盘位只占一行状态条；真正的输入来自 127.0.0.1:17300 上的行协议。
 * 密码框自动上锁，AI 的写入一律丢弃。
 */
public class TbIme extends InputMethodService {

    public static final int PORT_BASE = 17300;
    private static final String CH_ID = "tb_ime";
    private static final int NOTI_ID = 7301;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final AtomicBoolean serving = new AtomicBoolean(false);
    private final AtomicBoolean aiOn = new AtomicBoolean(true);
    private final AtomicBoolean pwLocked = new AtomicBoolean(false);
    private final AtomicInteger conns = new AtomicInteger(0);

    private ServerSocket server;
    private int port = 0;
    private String token = "";
    private int editorAction = 0;
    private boolean pwOverrideOnce = false;
    private String lastNote = "待命";

    private TextView statusView;
    private Button modeBtn;
    private Button backBtn;

    // ---------- 生命周期 ----------

    @Override
    public void onCreate() {
        super.onCreate();
        token = sp().getString("token", "");
        if (token.isEmpty()) {
            token = genToken();
            sp().edit().putString("token", token).apply();
        }
        aiOn.set(sp().getBoolean("ai", true));
        startNotice();
        startServer();
    }

    @Override
    public void onDestroy() {
        serving.set(false);
        try { if (server != null) server.close(); } catch (Exception ignored) { }
        super.onDestroy();
    }

    @Override
    public void onStartInput(EditorInfo info, boolean restarting) {
        super.onStartInput(info, restarting);
        boolean locked = isPasswordField(info);
        if (locked != pwLocked.get()) {
            pwLocked.set(locked);
            pwOverrideOnce = false;
        }
        editorAction = info == null ? 0 : (info.imeOptions & EditorInfo.IME_MASK_ACTION);
        refresh();
    }

    @Override
    public void onFinishInput() {
        pwLocked.set(false);
        pwOverrideOnce = false;
        super.onFinishInput();
        refresh();
    }

    // ---------- 状态条 UI ----------

    @Override
    public View onCreateInputView() {
        float d = getResources().getDisplayMetrics().density;
        int pad = (int) (9 * d);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.HORIZONTAL);
        root.setGravity(Gravity.CENTER_VERTICAL);
        root.setPadding(pad, pad, pad, pad);
        root.setBackgroundColor(Color.parseColor("#10141b"));

        statusView = new TextView(this);
        statusView.setTextSize(12f);
        root.addView(statusView, new LinearLayout.LayoutParams(0,
                LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        modeBtn = new Button(this);
        modeBtn.setAllCaps(false);
        modeBtn.setTextSize(11f);
        modeBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (pwLocked.get()) {
                    pwOverrideOnce = true;
                    lastNote = "本行放行";
                } else {
                    aiOn.set(!aiOn.get());
                    sp().edit().putBoolean("ai", aiOn.get()).apply();
                    lastNote = aiOn.get() ? "AI 通道开" : "AI 通道关";
                }
                refresh();
            }
        });
        root.addView(modeBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        backBtn = new Button(this);
        backBtn.setAllCaps(false);
        backBtn.setTextSize(11f);
        backBtn.setText("切回键盘");
        backBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { switchBack(); }
        });
        root.addView(backBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        refresh();
        return root;
    }

    private void switchBack() {
        try {
            InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
            boolean ok = false;
            String[] names = Build.VERSION.SDK_INT >= 28
                    ? new String[]{"switchToPreviousInputMethod", "switchToLastInputMethod"}
                    : new String[]{"switchToLastInputMethod", "switchToPreviousInputMethod"};
            for (String n : names) {
                try {
                    java.lang.reflect.Method m = InputMethodManager.class.getMethod(n);
                    Object r = m.invoke(imm);
                    ok = !(r instanceof Boolean) || (Boolean) r;
                    if (ok) break;
                } catch (Exception ignored) { }
            }
            if (!ok) imm.showInputMethodPicker();
        } catch (Exception e) {
            try {
                ((InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE))
                        .showInputMethodPicker();
            } catch (Exception ignored) { }
        }
    }

    private void refresh() {
        ui.post(new Runnable() {
            public void run() {
                if (statusView == null) return;
                boolean locked = pwLocked.get() && !pwOverrideOnce;
                String head;
                if (locked) {
                    head = "锁定 · 密码框";
                    statusView.setTextColor(Color.parseColor("#ff7b72"));
                } else if (pwOverrideOnce) {
                    head = "放行一行";
                    statusView.setTextColor(Color.parseColor("#f0b429"));
                } else if (!aiOn.get()) {
                    head = "AI 关";
                    statusView.setTextColor(Color.parseColor("#8b949e"));
                } else {
                    head = "就绪";
                    statusView.setTextColor(Color.parseColor("#7ee787"));
                }
                statusView.setText("TypeBridge " + head + " · " + lastNote);
                if (modeBtn != null) {
                    modeBtn.setText(pwLocked.get() ? (pwOverrideOnce ? "已放行" : "放行")
                            : (aiOn.get() ? "AI:开" : "AI:关"));
                }
            }
        });
    }

    private void note(String s) {
        lastNote = s;
        refresh();
    }

    // ---------- 前台通知 ----------

    private void startNotice() {
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
                NotificationChannel ch = new NotificationChannel(CH_ID, "TypeBridge",
                        NotificationManager.IMPORTANCE_LOW);
                ch.setShowBadge(false);
                ch.setSound(null, null);
                nm.createNotificationChannel(ch);
            }
            Intent i = new Intent(this, MainActivity.class);
            int flags = Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0;
            PendingIntent pi = PendingIntent.getActivity(this, 0, i, flags);

            Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(this, CH_ID)
                    : new Notification.Builder(this);
            b.setContentTitle("TypeBridge 输入法在跑")
                    .setContentText("AI 打字通道就绪")
                    .setSmallIcon(android.R.drawable.ic_menu_edit)
                    .setOngoing(true)
                    .setContentIntent(pi);
            startForeground(NOTI_ID, b.build());
        } catch (Exception ignored) { }
    }

    // ---------- 服务端 ----------

    private void startServer() {
        if (serving.getAndSet(true)) return;
        Thread t = new Thread(new Runnable() {
            public void run() {
                int p = PORT_BASE;
                while (p < PORT_BASE + 20) {
                    try {
                        server = new ServerSocket(p, 32, InetAddress.getByName("127.0.0.1"));
                        port = p;
                        break;
                    } catch (Exception e) {
                        p++;
                    }
                }
                if (server == null) {
                    serving.set(false);
                    note("端口被占");
                    return;
                }
                writeRuntime();
                note("端口 " + port);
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
            File f = new File(dir, "tb.runtime");
            FileOutputStream fo = new FileOutputStream(f);
            fo.write(("port=" + port + "\ntoken=" + token + "\n").getBytes("UTF-8"));
            fo.flush();
            fo.close();
        } catch (Exception ignored) { }
    }

    private void handle(Socket s) {
        try {
            s.setSoTimeout(120000);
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
            conns.incrementAndGet();
            note("连接 " + conns.get());
            send(out, "OK " + port);

            String line;
            while ((line = in.readLine()) != null) {
                String r = exec(line.trim());
                send(out, r);
                if (r.startsWith("BYE")) break;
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

    /** 所有 InputConnection 操作都回主线程执行 */
    private String exec(final String line) {
        if (line.equals("PING")) return "OK";
        if (line.equals("BYE")) return "BYE";
        if (!aiOn.get()) return "ERR ai off";

        final String[] res = new String[]{"ERR timeout"};
        final CountDownLatch latch = new CountDownLatch(1);
        ui.post(new Runnable() {
            public void run() {
                try {
                    res[0] = execMain(line);
                } catch (Exception e) {
                    res[0] = "ERR " + e.getClass().getSimpleName();
                } finally {
                    latch.countDown();
                }
            }
        });
        try { latch.await(12, TimeUnit.SECONDS); } catch (Exception ignored) { }
        return res[0];
    }

    private String execMain(String line) throws Exception {
        if (line.equals("STATUS")) {
            return "OK " + (pwLocked.get() ? "locked" : "open")
                    + " port=" + port + " conns=" + conns.get();
        }
        boolean needWrite = line.startsWith("TYPE") || line.startsWith("ENTER")
                || line.startsWith("SEND") || line.startsWith("DEL");
        if (needWrite && pwLocked.get() && !pwOverrideOnce) return "LOCKED";

        if (line.startsWith("TYPE")) {
            boolean soft = line.startsWith("TYPE_SOFT");
            int sp = line.indexOf(' ');
            if (sp < 0) return "ERR empty";
            String text = new String(Base64.decode(line.substring(sp + 1), Base64.DEFAULT), "UTF-8");
            InputConnection ic = getCurrentInputConnection();
            if (ic == null) return "ERR no-input";
            if (soft) {
                ic.setComposingText(text, 1);
                ic.finishComposingText();
            } else {
                ic.commitText(text, 1);
            }
            lastNote = "打入 " + text.length() + " 字";
            return done("OK");
        }

        if (line.equals("ENTER") || line.equals("SEND")) {
            InputConnection ic = getCurrentInputConnection();
            if (ic == null) return "ERR no-input";
            if (line.equals("SEND")) {
                int a = editorAction == 0 ? EditorInfo.IME_ACTION_SEND : editorAction;
                ic.performEditorAction(a);
                lastNote = "已发送";
            } else {
                long t = System.currentTimeMillis();
                ic.sendKeyEvent(new KeyEvent(t, t, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ENTER, 0));
                ic.sendKeyEvent(new KeyEvent(t, t, KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ENTER, 0));
                lastNote = "回车";
            }
            return done("OK");
        }

        if (line.startsWith("DEL")) {
            int n = 1;
            String[] a = line.split("\\s+");
            if (a.length > 1) {
                try { n = Integer.parseInt(a[1]); } catch (Exception ignored) { }
            }
            if (n < 1) n = 1;
            if (n > 500) n = 500;
            InputConnection ic = getCurrentInputConnection();
            if (ic == null) return "ERR no-input";
            ic.deleteSurroundingText(n, 0);
            lastNote = "删 " + n + " 字";
            return done("OK");
        }

        return "ERR unknown-op";
    }

    private String done(String ok) {
        if (pwOverrideOnce) {
            pwOverrideOnce = false;
            lastNote = lastNote + "（放行已收回）";
        }
        refresh();
        return ok;
    }

    // ---------- 工具 ----------

    private SharedPreferences sp() {
        return getSharedPreferences("tb", MODE_PRIVATE);
    }

    private static String genToken() {
        byte[] b = new byte[12];
        new SecureRandom().nextBytes(b);
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    /** 密码类输入框：AI 一律不许写 */
    private static boolean isPasswordField(EditorInfo info) {
        if (info == null) return false;
        int cls = info.inputType & InputType.TYPE_MASK_CLASS;
        int var = info.inputType & InputType.TYPE_MASK_VARIATION;
        if (cls == InputType.TYPE_CLASS_TEXT) {
            if (var == InputType.TYPE_TEXT_VARIATION_PASSWORD
                    || var == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    || var == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD) return true;
        }
        if (cls == InputType.TYPE_CLASS_NUMBER) {
            if (var == InputType.TYPE_NUMBER_VARIATION_PASSWORD) return true;
        }
        return false;
    }
}
