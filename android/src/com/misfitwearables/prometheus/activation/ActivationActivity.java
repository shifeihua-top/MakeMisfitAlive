package com.misfitwearables.prometheus.activation;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStreamReader;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

public class ActivationActivity extends Activity {
    public static final String PREFS = "misfit_activation";
    public static final String KEY_BASE_URL = "base_url";
    public static final String KEY_TOKEN = "token";
    public static final String KEY_CODE = "code";
    public static final String KEY_HARDWARE_ID = "hardware_id";
    public static final String KEY_BAND_SERIAL = "band_serial";
    public static final String KEY_ACTIVATED_AT = "activated_at";
    public static final String DEFAULT_BASE_URL = "";
    private static final int REQ_EXPORT = 1001;
    private static final int REQ_IMPORT = 1002;
    private String pendingExportJson;

    private EditText serverEdit;
    private EditText codeEdit;
    private EditText bandEdit;
    private TextView statusView;
    private Button activateButton;

    public static boolean isActivated(Context context) {
        SharedPreferences sp = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String token = sp.getString(KEY_TOKEN, "");
        return token != null && token.length() > 0;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (isActivated(this)) {
            openMain();
            return;
        }
        buildUi();
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.WHITE);
        scroll.setFillViewport(true);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(28), dp(48), dp(28), dp(28));
        root.setLayoutParams(new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView title = new TextView(this);
        title.setText(I18n.t(ActivationActivity.this, "mma_activation_title"));
        title.setTextColor(Color.rgb(18, 28, 52));
        title.setTextSize(28);
        title.setGravity(Gravity.CENTER_HORIZONTAL);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText(I18n.t(ActivationActivity.this, "mma_activation_subtitle"));
        sub.setTextColor(Color.rgb(90, 104, 130));
        sub.setTextSize(14);
        sub.setPadding(0, dp(10), 0, dp(22));
        root.addView(sub);

        serverEdit = addField(root, I18n.t(ActivationActivity.this, "mma_activation_server_label"), DEFAULT_BASE_URL, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        serverEdit.setText(sp.getString(KEY_BASE_URL, DEFAULT_BASE_URL));

        codeEdit = addField(root, I18n.t(ActivationActivity.this, "mma_activation_code_label"), "MFT-XXXX-XXXX-XXXX-XXXX", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        bandEdit = addField(root, I18n.t(ActivationActivity.this, "mma_activation_band_label"), I18n.t(ActivationActivity.this, "mma_activation_band_hint"), InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);

        activateButton = new Button(this);
        activateButton.setText(I18n.t(ActivationActivity.this, "mma_activation_button"));
        activateButton.setTextSize(17);
        activateButton.setAllCaps(false);
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(52));
        bp.topMargin = dp(18);
        activateButton.setLayoutParams(bp);
        activateButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startActivation();
            }
        });
        root.addView(activateButton);

        LinearLayout tools = new LinearLayout(this);
        tools.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tp.topMargin = dp(12);
        tools.setLayoutParams(tp);

        Button exportBtn = new Button(this);
        exportBtn.setText(I18n.t(ActivationActivity.this, "mma_activation_export"));
        exportBtn.setTextSize(15);
        exportBtn.setAllCaps(false);
        exportBtn.setLayoutParams(new LinearLayout.LayoutParams(0, dp(46), 1f));
        exportBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) { exportConfig(); }
        });
        tools.addView(exportBtn);

        Button importBtn = new Button(this);
        importBtn.setText(I18n.t(ActivationActivity.this, "mma_activation_import"));
        importBtn.setTextSize(15);
        importBtn.setAllCaps(false);
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(0, dp(46), 1f);
        ip.leftMargin = dp(10);
        importBtn.setLayoutParams(ip);
        importBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) { importConfig(); }
        });
        tools.addView(importBtn);
        root.addView(tools);

        statusView = new TextView(this);
        statusView.setTextColor(Color.rgb(90, 104, 130));
        statusView.setTextSize(13);
        statusView.setPadding(0, dp(16), 0, 0);
        root.addView(statusView);

        TextView hint = new TextView(this);
        hint.setText(I18n.t(ActivationActivity.this, "mma_activation_hint"));
        hint.setTextColor(Color.rgb(130, 142, 165));
        hint.setTextSize(12);
        hint.setPadding(0, dp(24), 0, 0);
        root.addView(hint);

        scroll.addView(root);
        setContentView(scroll);
    }

    private EditText addField(LinearLayout root, String label, String hint, int inputType) {
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextColor(Color.rgb(40, 54, 84));
        tv.setTextSize(14);
        tv.setPadding(0, dp(10), 0, dp(4));
        root.addView(tv);
        EditText et = new EditText(this);
        et.setHint(hint);
        et.setInputType(inputType);
        et.setSingleLine(true);
        et.setTextSize(16);
        root.addView(et);
        return et;
    }

    private String getHardwareId() {
        String id = null;
        try {
            id = Settings.Secure.getString(getContentResolver(), Settings.Secure.ANDROID_ID);
        } catch (Throwable ignored) {}
        if (id == null || id.length() == 0) {
            id = "fallback-" + Build.FINGERPRINT + "-" + Build.MODEL;
        }
        return id;
    }

    private void startActivation() {
        final String base = normalizeBase(serverEdit.getText().toString());
        final String code = codeEdit.getText().toString().trim().toUpperCase();
        final String band = bandEdit.getText().toString().trim();
        if (code.length() == 0) {
            statusView.setText(I18n.t(ActivationActivity.this, "mma_activation_code_required"));
            return;
        }
        activateButton.setEnabled(false);
        statusView.setText(I18n.t(ActivationActivity.this, "mma_activation_activating"));
        new Thread(new Runnable() {
            @Override
            public void run() {
                doActivate(base, code, band);
            }
        }).start();
    }

    private String normalizeBase(String raw) {
        String s = raw == null ? "" : raw.trim();
        while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        if (s.length() == 0) s = DEFAULT_BASE_URL;
        if (!s.startsWith("https://")) return "";
        return s;
    }

    private void doActivate(String base, String code, String band) {
        HttpURLConnection conn = null;
        try {
            JSONObject body = new JSONObject();
            body.put("code", code);
            body.put("hardware_id", getHardwareId());
            body.put("device_fingerprint", Build.FINGERPRINT);
            body.put("device_model", Build.MANUFACTURER + " " + Build.MODEL);
            body.put("app_version", "2.20.1-offline-activation");
            if (band.length() > 0) body.put("band_serial", band);

            URL url = new URL(base + "/api/v1/activate");
            conn = (HttpURLConnection) url.openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(15000);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestProperty("Accept-Language", Locale.getDefault().getLanguage());
            byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(payload.length);
            OutputStream os = conn.getOutputStream();
            os.write(payload);
            os.flush();
            os.close();

            int status = conn.getResponseCode();
            InputStream is = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String text = readAll(is);
            JSONObject json = new JSONObject(text);
            if (status == 200 && json.optBoolean("ok")) {
                String token = json.optString("token", "");
                if (token.length() == 0) throw new IllegalStateException(I18n.t(ActivationActivity.this, "mma_activation_no_token"));
                JSONObject activation = json.optJSONObject("activation");
                String boundBand = activation == null ? "" : activation.optString("band_serial", "");
                SharedPreferences.Editor ed = getSharedPreferences(PREFS, MODE_PRIVATE).edit();
                ed.putString(KEY_BASE_URL, base);
                ed.putString(KEY_TOKEN, token);
                ed.putString(KEY_CODE, code);
                ed.putString(KEY_HARDWARE_ID, getHardwareId());
                ed.putString(KEY_ACTIVATED_AT, String.valueOf(System.currentTimeMillis() / 1000L));
                if (boundBand.length() > 0) ed.putString(KEY_BAND_SERIAL, boundBand);
                else if (band.length() > 0) ed.putString(KEY_BAND_SERIAL, band);
                ed.apply();
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        statusView.setText(I18n.t(ActivationActivity.this, "mma_activation_success"));
                        openMain();
                    }
                });
            } else {
                String errCode = json.optString("error", "");
                String localized = I18n.t(ActivationActivity.this, "mma_err_" + errCode);
                final String msg = localized != null ? localized : json.optString("message", I18n.f(ActivationActivity.this, "mma_activation_http_failed", status));
                showError(msg);
            }
        } catch (Throwable t) {
            showError(I18n.f(ActivationActivity.this, "mma_activation_network_failed", t.getClass().getSimpleName(), String.valueOf(t.getMessage())));
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private String readAll(InputStream is) throws Exception {
        if (is == null) return "";
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[2048];
        int n;
        while ((n = is.read(buf)) != -1) out.write(buf, 0, n);
        is.close();
        return new String(out.toByteArray(), StandardCharsets.UTF_8);
    }

    private void showError(final String msg) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                statusView.setTextColor(Color.rgb(190, 40, 60));
                statusView.setText(msg);
                activateButton.setEnabled(true);
            }
        });
    }

    private void exportConfig() {
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        String token = sp.getString(KEY_TOKEN, "");
        if (token == null || token.length() == 0) {
            statusView.setTextColor(Color.rgb(190, 40, 60));
            statusView.setText(I18n.t(ActivationActivity.this, "mma_activation_not_activated"));
            return;
        }
        try {
            JSONObject o = new JSONObject();
            o.put("type", "misfit_activation_config");
            o.put("version", 1);
            o.put("app", "com.misfitwearables.prometheus");
            o.put("offline_permanent", true);
            o.put("token", token);
            o.put("code", sp.getString(KEY_CODE, ""));
            o.put("hardware_id", sp.getString(KEY_HARDWARE_ID, getHardwareId()));
            o.put("base_url", sp.getString(KEY_BASE_URL, DEFAULT_BASE_URL));
            o.put("band_serial", sp.getString(KEY_BAND_SERIAL, ""));
            o.put("activated_at", sp.getString(KEY_ACTIVATED_AT, ""));
            o.put("exported_at", String.valueOf(System.currentTimeMillis() / 1000L));
            pendingExportJson = o.toString(2);
            Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("application/json");
            intent.putExtra(Intent.EXTRA_TITLE, "misfit_activation_backup.json");
            startActivityForResult(intent, REQ_EXPORT);
        } catch (Throwable t) {
            statusView.setTextColor(Color.rgb(190, 40, 60));
            statusView.setText(I18n.f(ActivationActivity.this, "mma_activation_export_failed", String.valueOf(t.getMessage())));
        }
    }

    private void importConfig() {
        try {
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("*/*");
            startActivityForResult(intent, REQ_IMPORT);
        } catch (Throwable t) {
            statusView.setTextColor(Color.rgb(190, 40, 60));
            statusView.setText(I18n.f(ActivationActivity.this, "mma_activation_picker_failed", String.valueOf(t.getMessage())));
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        if (requestCode == REQ_EXPORT) {
            try {
                OutputStream os = getContentResolver().openOutputStream(uri);
                if (os == null) throw new IllegalStateException(I18n.t(ActivationActivity.this, "mma_activation_write_failed"));
                os.write(pendingExportJson.getBytes(StandardCharsets.UTF_8));
                os.flush();
                os.close();
                statusView.setTextColor(Color.rgb(30, 120, 90));
                statusView.setText(I18n.t(ActivationActivity.this, "mma_activation_exported"));
            } catch (Throwable t) {
                statusView.setTextColor(Color.rgb(190, 40, 60));
                statusView.setText(I18n.f(ActivationActivity.this, "mma_activation_export_failed", String.valueOf(t.getMessage())));
            }
        } else if (requestCode == REQ_IMPORT) {
            try {
                InputStream is = getContentResolver().openInputStream(uri);
                String text = readAll(is);
                JSONObject o = new JSONObject(text);
                String token = o.optString("token", "");
                if (token.length() == 0) throw new IllegalStateException(I18n.t(ActivationActivity.this, "mma_activation_no_token"));
                SharedPreferences.Editor ed = getSharedPreferences(PREFS, MODE_PRIVATE).edit();
                ed.putString(KEY_BASE_URL, normalizeBase(o.optString("base_url", DEFAULT_BASE_URL)));
                ed.putString(KEY_TOKEN, token);
                ed.putString(KEY_CODE, o.optString("code", "IMPORTED"));
                ed.putString(KEY_HARDWARE_ID, o.optString("hardware_id", getHardwareId()));
                ed.putString(KEY_BAND_SERIAL, o.optString("band_serial", ""));
                ed.putString(KEY_ACTIVATED_AT, o.optString("activated_at", String.valueOf(System.currentTimeMillis() / 1000L)));
                ed.apply();
                statusView.setTextColor(Color.rgb(30, 120, 90));
                statusView.setText(I18n.t(ActivationActivity.this, "mma_activation_import_success"));
                openMain();
            } catch (Throwable t) {
                statusView.setTextColor(Color.rgb(190, 40, 60));
                statusView.setText(I18n.f(ActivationActivity.this, "mma_activation_import_failed", String.valueOf(t.getMessage())));
            }
        }
    }

    private void openMain() {
        Intent intent = new Intent();
        intent.setClassName(getPackageName(), "com.misfitwearables.prometheus.ui.LauncherActivity");
        intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_NEW_TASK);
        startActivity(intent);
        finish();
    }
}
