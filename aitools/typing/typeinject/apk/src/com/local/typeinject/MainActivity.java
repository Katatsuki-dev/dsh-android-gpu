package com.local.typeinject;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.provider.Settings;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.File;
import java.io.FileInputStream;

public class MainActivity extends Activity {

    private TextView info;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);

        float d = getResources().getDisplayMetrics().density;
        int pad = (int) (18 * d);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0d1117"));
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("TypeInject");
        title.setTextSize(22f);
        title.setTextColor(Color.parseColor("#e6edf3"));
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("把 AI 送来的文本写进当前焦点输入框：优先 ACTION_SET_TEXT，失败自动改用剪贴板粘贴，写完回读比对。");
        sub.setTextSize(12f);
        sub.setTextColor(Color.parseColor("#8b949e"));
        sub.setPadding(0, (int) (6 * d), 0, (int) (16 * d));
        root.addView(sub);

        Button b1 = btn("打开无障碍设置（启用 TypeInject）");
        b1.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        root.addView(b1);

        info = new TextView(this);
        info.setTextSize(11f);
        info.setTextColor(Color.parseColor("#7ee787"));
        info.setTextIsSelectable(true);
        info.setPadding(0, (int) (16 * d), 0, 0);
        root.addView(info);

        TextView tip = new TextView(this);
        tip.setText("\n命令行：\n  tyin \"文本\"\n  tyin --mode append \"追加\"\n  tyin --submit \"提交\"\n  tyin --read\n  tyin --status");
        tip.setTextSize(11f);
        tip.setTextColor(Color.parseColor("#8b949e"));
        root.addView(tip);

        ScrollView sv = new ScrollView(this);
        sv.addView(root);
        setContentView(sv);
    }

    @Override
    protected void onResume() {
        super.onResume();
        showState();
    }

    private Button btn(String text) {
        Button b = new Button(this);
        b.setAllCaps(false);
        b.setText(text);
        b.setTextSize(13f);
        return b;
    }

    private void showState() {
        String runtime = readRuntime();
        String token = "";
        String port = "未启动";
        for (String line : runtime.split("\n")) {
            if (line.startsWith("token=")) token = line.substring(6).trim();
            if (line.startsWith("port=")) port = line.substring(5).trim();
        }
        if (token.isEmpty()) token = getSharedPreferences("ti", MODE_PRIVATE).getString("token", "");
        String enabled = isEnabled() ? "已启用" : "未启用";
        info.setText("状态 " + enabled + "\n端口 " + port + "（仅 127.0.0.1）\n令牌 " + token);
    }

    private boolean isEnabled() {
        try {
            String s = Settings.Secure.getString(getContentResolver(),
                    Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            return s != null && s.contains(getPackageName());
        } catch (Exception e) {
            return false;
        }
    }

    private String readRuntime() {
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) return "";
            File f = new File(dir, "ti.runtime");
            if (!f.exists()) return "";
            FileInputStream fi = new FileInputStream(f);
            byte[] buf = new byte[(int) f.length()];
            int n = fi.read(buf);
            fi.close();
            return new String(buf, 0, Math.max(n, 0), "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }
}
