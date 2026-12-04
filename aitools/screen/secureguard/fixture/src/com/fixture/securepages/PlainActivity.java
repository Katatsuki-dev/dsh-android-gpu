package com.fixture.securepages;

import android.os.Bundle;

/** 普通页：无 FLAG_SECURE，截图应正常返回。 */
public class PlainActivity extends BaseActivity {
    @Override
    protected void onCreate(Bundle s) {
        super.onCreate(s);
        show("普通页 PlainActivity", "这一页没有 FLAG_SECURE\n截图应当正常返回图片", false);
    }
}
