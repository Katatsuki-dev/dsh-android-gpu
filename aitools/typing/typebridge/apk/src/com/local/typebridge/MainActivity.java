package com.local.typebridge;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.inputmethod.InputMethodManager;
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
        title.setText("TypeBridge");
        title.setTextSize(22f);
        title.setTextColor(Color.parseColor("#e6edf3"));
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("给 AI 用的输入法：键盘位只有一行状态条，文本从本机 127.0.0.1 端口送进来。");
        sub.setTextSize(12f);
        sub.setTextColor(Color.parseColor("#8b949e"));
        sub.setPadding(0, (int) (6 * d), 0, (int) (16 * d));
        root.addView(sub);

        Button b1 = btn("1. 启用输入法（系统设置）");
        b1.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_INPUT_METHOD_SETTINGS)));
        root.addView(b1);

        Button b2 = btn("2. 选择 TypeBridge 为当前输入法");
        b2.setOnClickListener(v -> {
            InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
            imm.showInputMethodPicker();
        });
        root.addView(b2);

        info = new TextView(this);
        info.setTextSize(11f);
        info.setTextColor(Color.parseColor("#7ee787"));
        info.setTextIsSelectable(true);
        info.setPadding(0, (int) (16 * d), 0, 0);
        root.addView(info);

        TextView tip = new TextView(this);
        tip.setText("\n密码框会自动锁定，AI 写不进去；需要它代输时，点键盘上方状态条右侧的「放行」，只放行一次。\n\n"
                + "平时切回系统键盘：状态条上的「切回键盘」，或这里第 2 步重新选一次。");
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
        if (token.isEmpty()) token = getSharedPreferences("tb", MODE_PRIVATE).getString("token", "");
        info.setText("端口 " + port + "（仅 127.0.0.1）\n令牌 " + token + "\n\n"
                + "命令行示例：\n  ty \"你好，世界\"\n  ty --enter \"收到\"\n  ty --status");
    }

    private String readRuntime() {
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) return "";
            File f = new File(dir, "tb.runtime");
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
