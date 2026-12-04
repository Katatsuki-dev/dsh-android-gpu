package com.local.typeinject;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * 真机验收用的靶子页：一个普通可编辑输入框，不碰任何第三方 App。
 *   adb shell am start -n com.local.typeinject/.TestActivity
 */
public class TestActivity extends Activity {

    public static final String EXTRA_ID = "id";

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        float d = getResources().getDisplayMetrics().density;
        int pad = (int) (16 * d);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0d1117"));
        root.setPadding(pad, pad, pad, pad);

        String id = getIntent() == null ? "" : getIntent().getStringExtra(EXTRA_ID);
        TextView t = new TextView(this);
        t.setText("TypeInject 靶子页 " + (id == null ? "" : id));
        t.setTextSize(13f);
        t.setTextColor(Color.parseColor("#8b949e"));
        root.addView(t);

        EditText et = new EditText(this);
        et.setId(0x7f0f0001);
        et.setGravity(Gravity.TOP | Gravity.START);
        et.setMinLines(12);
        et.setInputType(InputType.TYPE_CLASS_TEXT
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        et.setTextSize(13f);
        et.setTextColor(Color.parseColor("#e6edf3"));
        et.setBackgroundColor(Color.parseColor("#161b22"));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        lp.topMargin = pad;
        root.addView(et, lp);

        setContentView(root);
        et.requestFocus();
    }
}
