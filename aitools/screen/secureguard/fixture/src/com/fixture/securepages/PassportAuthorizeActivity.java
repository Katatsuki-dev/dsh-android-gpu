package com.fixture.securepages;

import android.os.Bundle;

/** 黑底但没设 FLAG_SECURE：验证「全黑 + 命名匹配」这条判定。 */
public class PassportAuthorizeActivity extends BaseActivity {
    @Override
    protected void onCreate(Bundle s) {
        super.onCreate(s);
        show("", "", true);
    }
}
