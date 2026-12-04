package com.fixture.securepages;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.view.Gravity;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;

/** 夹具基类：一屏文字，方便肉眼确认现在是哪一页。 */
public class BaseActivity extends Activity {
    protected void show(String title, String body, boolean blackBg) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(blackBg ? Color.BLACK : Color.WHITE);
        root.setGravity(Gravity.CENTER);
        root.setPadding(48, 48, 48, 48);

        TextView h = new TextView(this);
        h.setText(title);
        h.setTextSize(28);
        h.setTextColor(blackBg ? Color.WHITE : Color.BLACK);
        h.setGravity(Gravity.CENTER);

        TextView b = new TextView(this);
        b.setText(body);
        b.setTextSize(16);
        b.setTextColor(blackBg ? Color.LTGRAY : Color.DKGRAY);
        b.setGravity(Gravity.CENTER);
        b.setPadding(0, 24, 0, 0);

        root.addView(h, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(b, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(root);
    }

    protected void addSecureFlag() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
    }
}
