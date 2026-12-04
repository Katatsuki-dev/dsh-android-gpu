package com.fixture.securepages;

import android.os.Bundle;

/** 安全页：FLAG_SECURE + 账号验证界面，模拟小米账号 QuickLoginActivity。 */
public class QuickLoginActivity extends BaseActivity {
    @Override
    protected void onCreate(Bundle s) {
        super.onCreate(s);
        addSecureFlag();
        show("小米账号验证", "QuickLoginActivity 夹具\nFLAG_SECURE 已开启\n截图应为全黑", false);
    }
}
