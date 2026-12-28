package com.misfitwearables.prometheus.activation;

import android.content.Context;

/** Runtime string lookup that falls back to English resources for unsupported locales. */
public final class I18n {
    private I18n() {}

    public static String t(Context ctx, String key) {
        try {
            int id = ctx.getResources().getIdentifier(key, "string", ctx.getPackageName());
            if (id != 0) return ctx.getString(id);
        } catch (Throwable ignored) {}
        return null;
    }

    public static String tOr(Context ctx, String key, String fallback) {
        String s = t(ctx, key);
        return s != null ? s : fallback;
    }

    public static String f(Context ctx, String key, Object... args) {
        try {
            int id = ctx.getResources().getIdentifier(key, "string", ctx.getPackageName());
            if (id != 0) return ctx.getString(id, args);
        } catch (Throwable ignored) {}
        return key;
    }
}
