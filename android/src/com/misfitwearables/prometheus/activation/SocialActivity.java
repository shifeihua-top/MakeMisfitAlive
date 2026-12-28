package com.misfitwearables.prometheus.activation;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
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
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public class SocialActivity extends Activity {
    private SharedPreferences prefs;
    private String baseUrl;
    private String token;
    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout content;
    private TextView status;
    private LinearLayout composeRow;
    private EditText postEdit;
    private Button boardTab;
    private Button feedTab;
    private String currentTab = "board";
    private String period = "weekly";
    private String metric = "steps";
    private boolean registering = false;
    public static final String COMMUNITY_URL = "";

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(ActivationActivity.PREFS, MODE_PRIVATE);
        baseUrl = COMMUNITY_URL;
        if (!baseUrl.startsWith("https://")) {
            Toast.makeText(this, "Community server not configured", Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        token = baseUrl.equals(prefs.getString(ActivationActivity.KEY_BASE_URL, ""))
                ? prefs.getString(ActivationActivity.KEY_TOKEN, "") : "";
        buildUi();
        if (token == null || token.length() == 0) ensurePublicToken(); else showLeaderboard();
    }

    private GradientDrawable cardBg(int color) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(dp(14));
        g.setStroke(dp(1), Color.rgb(224, 230, 240));
        return g;
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);
        root.setPadding(dp(16), dp(14), dp(16), dp(10));

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);

        Button back = new Button(this);
        back.setText(I18n.t(SocialActivity.this, "mma_social_back"));
        back.setAllCaps(false);
        back.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { finish(); }
        });
        header.addView(back);

        TextView title = new TextView(this);
        title.setText(I18n.t(SocialActivity.this, "mma_social_title"));
        title.setTextColor(Color.rgb(18, 28, 52));
        title.setTextSize(22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setPadding(dp(12), 0, 0, 0);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        title.setLayoutParams(tlp);
        header.addView(title);

        Button refresh = new Button(this);
        refresh.setText(I18n.t(SocialActivity.this, "mma_social_refresh"));
        refresh.setAllCaps(false);
        refresh.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                if ("feed".equals(currentTab)) showFeed(); else showLeaderboard();
            }
        });
        header.addView(refresh);
        root.addView(header);

        LinearLayout tabs = new LinearLayout(this);
        tabs.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams tabsLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tabsLp.topMargin = dp(8);
        tabs.setLayoutParams(tabsLp);

        boardTab = new Button(this);
        boardTab.setText(I18n.t(SocialActivity.this, "mma_social_tab_leaderboard"));
        boardTab.setAllCaps(false);
        boardTab.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        boardTab.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { showLeaderboard(); }
        });
        tabs.addView(boardTab);

        feedTab = new Button(this);
        feedTab.setText(I18n.t(SocialActivity.this, "mma_social_tab_feed"));
        feedTab.setAllCaps(false);
        LinearLayout.LayoutParams flp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        flp.leftMargin = dp(8);
        feedTab.setLayoutParams(flp);
        feedTab.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { showFeed(); }
        });
        tabs.addView(feedTab);
        root.addView(tabs);

        status = new TextView(this);
        status.setTextColor(Color.rgb(90, 104, 130));
        status.setTextSize(13);
        status.setPadding(dp(4), dp(8), dp(4), dp(4));
        root.addView(status);

        composeRow = new LinearLayout(this);
        composeRow.setOrientation(LinearLayout.HORIZONTAL);
        composeRow.setGravity(Gravity.CENTER_VERTICAL);
        composeRow.setPadding(0, dp(4), 0, dp(8));
        postEdit = new EditText(this);
        postEdit.setHint(I18n.t(SocialActivity.this, "mma_social_comment_hint"));
        postEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        postEdit.setMaxLines(3);
        postEdit.setTextSize(15);
        postEdit.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        composeRow.addView(postEdit);
        Button publish = new Button(this);
        publish.setText(I18n.t(SocialActivity.this, "mma_social_publish"));
        publish.setAllCaps(false);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        plp.leftMargin = dp(8);
        publish.setLayoutParams(plp);
        publish.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { publishPost(); }
        });
        composeRow.addView(publish);
        composeRow.setVisibility(View.GONE);
        root.addView(composeRow);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(0, dp(4), 0, dp(24));
        scroll.addView(content);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        scroll.setLayoutParams(slp);
        root.addView(scroll);

        setContentView(root);
    }

    private void setStatus(String text) { status.setText(text); }

    private JSONObject api(String method, String path, JSONObject body) throws Exception {
        boolean publicCall = path.startsWith("/api/v1/public/");
        if (!publicCall && (token == null || token.length() == 0)) throw new IllegalStateException(I18n.t(SocialActivity.this, "mma_social_not_activated"));
        String base = baseUrl;
        while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
        HttpURLConnection conn = (HttpURLConnection) new URL(base + path).openConnection();
        conn.setInstanceFollowRedirects(false);
        conn.setRequestMethod(method);
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(12000);
        if (token != null && token.length() > 0) conn.setRequestProperty("Authorization", "Bearer " + token);
        conn.setRequestProperty("Accept", "application/json");
        conn.setRequestProperty("Accept-Language", Locale.getDefault().getLanguage());
        if (body != null) {
            byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setFixedLengthStreamingMode(payload.length);
            OutputStream os = conn.getOutputStream();
            os.write(payload);
            os.flush();
            os.close();
        }
        int code = conn.getResponseCode();
        InputStream is = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String text = readAll(is);
        conn.disconnect();
        JSONObject json = new JSONObject(text);
        if (code < 200 || code >= 300 || !json.optBoolean("ok", false)) {
            throw new IllegalStateException(json.optString("message", I18n.f(SocialActivity.this, "mma_social_http_error", code)));
        }
        return json;
    }

    private String getHardwareId() {
        String id = null;
        try { id = Settings.Secure.getString(getContentResolver(), Settings.Secure.ANDROID_ID); } catch (Throwable ignored) {}
        if (id == null || id.length() == 0) id = "public-" + Build.FINGERPRINT + "-" + Build.MODEL;
        return id;
    }

    private void ensurePublicToken() {
        if (registering) return;
        registering = true;
        setStatus(I18n.t(SocialActivity.this, "mma_social_registering"));
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    JSONObject body = new JSONObject();
                    body.put("hardware_id", getHardwareId());
                    body.put("device_model", Build.MANUFACTURER + " " + Build.MODEL);
                    body.put("device_fingerprint", Build.FINGERPRINT);
                    body.put("app_version", "2.20.1-public");
                    final JSONObject json = api("POST", "/api/v1/public/register", body);
                    token = json.optString("token", "");
                    if (token.length() == 0) throw new IllegalStateException("empty community token");
                    prefs.edit().putString(ActivationActivity.KEY_BASE_URL, baseUrl)
                            .putString(ActivationActivity.KEY_TOKEN, token)
                            .putString(ActivationActivity.KEY_CODE, json.optString("code", "PUBLIC"))
                            .putString(ActivationActivity.KEY_HARDWARE_ID, getHardwareId()).apply();
                    main.post(new Runnable() { @Override public void run() { registering = false; showLeaderboard(); } });
                } catch (final Throwable t) {
                    main.post(new Runnable() { @Override public void run() {
                        registering = false;
                        setStatus(I18n.f(SocialActivity.this, "mma_social_register_failed", String.valueOf(t.getMessage())));
                    }});
                }
            }
        }).start();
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

    private void showLeaderboard() {
        currentTab = "board";
        composeRow.setVisibility(View.GONE);
        boardTab.setEnabled(false);
        feedTab.setEnabled(true);
        setStatus(I18n.t(SocialActivity.this, "mma_social_loading_leaderboard"));
        final String p = period;
        final String m = metric;
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    final JSONObject json = api("GET", "/api/v1/leaderboard?period=" + p + "&metric=" + m + "&limit=50", null);
                    main.post(new Runnable() { @Override public void run() { renderLeaderboard(json, p, m); } });
                } catch (final Throwable t) {
                    main.post(new Runnable() { @Override public void run() { setStatus(I18n.f(SocialActivity.this, "mma_social_leaderboard_failed", String.valueOf(t.getMessage()))); } });
                }
            }
        }).start();
    }

    private String periodLabel(String p) {
        if ("today".equals(p)) return I18n.t(SocialActivity.this, "mma_social_period_today");
        if ("monthly".equals(p)) return I18n.t(SocialActivity.this, "mma_social_period_monthly");
        if ("all".equals(p)) return I18n.t(SocialActivity.this, "mma_social_period_all");
        return I18n.t(SocialActivity.this, "mma_social_period_weekly");
    }

    private String metricLabel(String m) {
        if ("points".equals(m)) return I18n.t(SocialActivity.this, "mma_social_metric_points");
        if ("distance_m".equals(m)) return I18n.t(SocialActivity.this, "mma_social_metric_distance");
        if ("calories".equals(m)) return I18n.t(SocialActivity.this, "mma_social_metric_calories");
        if ("sleep_secs".equals(m)) return I18n.t(SocialActivity.this, "mma_social_metric_sleep");
        return I18n.t(SocialActivity.this, "mma_social_metric_steps");
    }

    private String metricValue(JSONObject o, String m) {
        if ("points".equals(m)) return String.valueOf(o.optInt("points"));
        if ("distance_m".equals(m)) return String.format(Locale.US, "%.1f km", o.optDouble("distance_m", 0) / 1000.0);
        if ("calories".equals(m)) return String.format(Locale.US, "%.0f kcal", o.optDouble("calories", 0));
        if ("sleep_secs".equals(m)) return String.format(Locale.US, "%.1f h", o.optInt("sleep_secs") / 3600.0);
        return String.valueOf(o.optInt("steps"));
    }

    private void renderLeaderboard(JSONObject json, String p, String m) {
        content.removeAllViews();
        JSONArray arr = json.optJSONArray("leaderboard");
        int total = json.optInt("total_users", arr == null ? 0 : arr.length());
        setStatus(I18n.f(SocialActivity.this, "mma_social_summary", periodLabel(p), metricLabel(m), total));
        if (arr == null || arr.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText(I18n.t(SocialActivity.this, "mma_social_empty_leaderboard"));
            empty.setTextColor(Color.rgb(90, 104, 130));
            empty.setPadding(dp(8), dp(24), dp(8), dp(8));
            content.addView(empty);
            return;
        }
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            boolean me = o.optBoolean("is_me", false);
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setBackground(cardBg(me ? Color.rgb(232, 240, 255) : Color.rgb(247, 249, 253)));
            card.setPadding(dp(14), dp(12), dp(14), dp(12));
            LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            clp.bottomMargin = dp(10);
            card.setLayoutParams(clp);

            TextView top = new TextView(this);
            String rank = o.optInt("rank") + ". ";
            top.setText(rank + o.optString("name", I18n.t(SocialActivity.this, "mma_social_anonymous")) + (me ? I18n.t(SocialActivity.this, "mma_social_me_suffix") : ""));
            top.setTextSize(16);
            top.setTextColor(Color.rgb(18, 28, 52));
            top.setTypeface(Typeface.DEFAULT_BOLD);
            card.addView(top);

            TextView value = new TextView(this);
            value.setText(I18n.f(SocialActivity.this, "mma_social_leader_value", metricLabel(m), metricValue(o, m)));
            value.setTextSize(20);
            value.setTextColor(Color.rgb(30, 110, 230));
            value.setPadding(0, dp(4), 0, dp(2));
            card.addView(value);

            TextView sub = new TextView(this);
            sub.setText(I18n.f(SocialActivity.this, "mma_social_leader_sub", o.optInt("steps"), o.optInt("points"), o.optDouble("distance_m", 0) / 1000.0, o.optDouble("calories", 0), o.optInt("sleep_secs") / 3600.0));
            sub.setTextSize(12);
            sub.setTextColor(Color.rgb(90, 104, 130));
            card.addView(sub);
            content.addView(card);
        }
    }

    private void showFeed() {
        currentTab = "feed";
        composeRow.setVisibility(View.VISIBLE);
        feedTab.setEnabled(false);
        boardTab.setEnabled(true);
        setStatus(I18n.t(SocialActivity.this, "mma_social_loading_feed"));
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    final JSONObject json = api("GET", "/api/v1/social/feed?limit=50", null);
                    main.post(new Runnable() { @Override public void run() { renderFeed(json); } });
                } catch (final Throwable t) {
                    main.post(new Runnable() { @Override public void run() { setStatus(I18n.f(SocialActivity.this, "mma_social_feed_failed", String.valueOf(t.getMessage()))); } });
                }
            }
        }).start();
    }

    private String timeText(long ts) {
        try {
            return new SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(new Date(ts * 1000L));
        } catch (Throwable t) { return ""; }
    }

    private String statsText(JSONObject stats) {
        if (stats == null) return "";
        int steps = stats.optInt("steps");
        int points = stats.optInt("points");
        double km = stats.optDouble("distance_m", 0) / 1000.0;
        double kcal = stats.optDouble("calories", 0);
        double sleepH = stats.optInt("sleep_secs") / 3600.0;
        return I18n.f(SocialActivity.this, "mma_social_today_stats", steps, points, km, kcal, sleepH);
    }

    private void renderFeed(JSONObject json) {
        content.removeAllViews();
        JSONArray arr = json.optJSONArray("posts");
        if (arr == null || arr.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText(I18n.t(SocialActivity.this, "mma_social_empty_feed"));
            empty.setTextColor(Color.rgb(90, 104, 130));
            empty.setPadding(dp(8), dp(24), dp(8), dp(8));
            content.addView(empty);
            setStatus(I18n.t(SocialActivity.this, "mma_social_tab_feed"));
            return;
        }
        setStatus(I18n.f(SocialActivity.this, "mma_social_feed_summary", arr.length()));
        for (int i = 0; i < arr.length(); i++) {
            final JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            final int postId = o.optInt("id");
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setBackground(cardBg(Color.rgb(247, 249, 253)));
            card.setPadding(dp(14), dp(12), dp(14), dp(10));
            LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            clp.bottomMargin = dp(12);
            card.setLayoutParams(clp);

            TextView head = new TextView(this);
            head.setText(o.optString("author_name", I18n.t(SocialActivity.this, "mma_social_anonymous")) + "  ·  " + timeText(o.optLong("created_at")));
            head.setTextSize(13);
            head.setTextColor(Color.rgb(70, 90, 130));
            head.setTypeface(Typeface.DEFAULT_BOLD);
            card.addView(head);

            TextView body = new TextView(this);
            body.setText(o.optString("content", ""));
            body.setTextSize(17);
            body.setTextColor(Color.rgb(20, 30, 50));
            body.setPadding(0, dp(8), 0, dp(8));
            card.addView(body);

            String st = statsText(o.optJSONObject("stats"));
            if (st.length() > 0) {
                TextView statsView = new TextView(this);
                statsView.setText(st);
                statsView.setTextSize(13);
                statsView.setTextColor(Color.rgb(40, 120, 90));
                statsView.setPadding(0, 0, 0, dp(8));
                card.addView(statsView);
            }

            LinearLayout actions = new LinearLayout(this);
            actions.setOrientation(LinearLayout.HORIZONTAL);
            final Button likeBtn = new Button(this);
            final boolean liked = o.optBoolean("liked_by_me");
            likeBtn.setText(I18n.t(SocialActivity.this, liked ? "mma_social_liked" : "mma_social_like") + o.optInt("likes"));
            likeBtn.setAllCaps(false);
            likeBtn.setTextSize(13);
            likeBtn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { toggleLike(postId, likeBtn); }
            });
            actions.addView(likeBtn);

            Button commentBtn = new Button(this);
            commentBtn.setText(I18n.t(SocialActivity.this, "mma_social_comment") + o.optInt("comments"));
            commentBtn.setAllCaps(false);
            commentBtn.setTextSize(13);
            commentBtn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { showCommentDialog(postId); }
            });
            actions.addView(commentBtn);

            Button shareBtn = new Button(this);
            shareBtn.setText(I18n.t(SocialActivity.this, "mma_social_share"));
            shareBtn.setAllCaps(false);
            shareBtn.setTextSize(13);
            shareBtn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { sharePost(o); }
            });
            actions.addView(shareBtn);
            card.addView(actions);
            content.addView(card);
        }
    }

    private void publishPost() {
        final String text = postEdit.getText().toString().trim();
        if (text.length() == 0) { Toast.makeText(this, I18n.t(SocialActivity.this, "mma_social_post_empty"), Toast.LENGTH_SHORT).show(); return; }
        setStatus(I18n.t(SocialActivity.this, "mma_social_posting"));
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    JSONObject body = new JSONObject();
                    body.put("content", text);
                    api("POST", "/api/v1/social/posts", body);
                    main.post(new Runnable() { @Override public void run() {
                        postEdit.setText("");
                        Toast.makeText(SocialActivity.this, I18n.t(SocialActivity.this, "mma_social_post_success"), Toast.LENGTH_SHORT).show();
                        showFeed();
                    }});
                } catch (final Throwable t) {
                    main.post(new Runnable() { @Override public void run() { setStatus(I18n.f(SocialActivity.this, "mma_social_post_failed", String.valueOf(t.getMessage()))); } });
                }
            }
        }).start();
    }

    private void toggleLike(final int postId, final Button btn) {
        btn.setEnabled(false);
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    final JSONObject json = api("POST", "/api/v1/social/posts/" + postId + "/like", new JSONObject());
                    main.post(new Runnable() { @Override public void run() {
                        boolean liked = json.optBoolean("liked");
                        btn.setText(I18n.t(SocialActivity.this, liked ? "mma_social_liked" : "mma_social_like") + json.optInt("likes"));
                        btn.setEnabled(true);
                    }});
                } catch (final Throwable t) {
                    main.post(new Runnable() { @Override public void run() { btn.setEnabled(true); setStatus(I18n.f(SocialActivity.this, "mma_social_like_failed", String.valueOf(t.getMessage()))); } });
                }
            }
        }).start();
    }

    private void showCommentDialog(final int postId) {
        final EditText input = new EditText(this);
        input.setHint(I18n.t(SocialActivity.this, "mma_social_comment_hint"));
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        new AlertDialog.Builder(this).setTitle(I18n.t(SocialActivity.this, "mma_social_comment_title")).setView(input)
                .setPositiveButton(I18n.t(SocialActivity.this, "mma_social_comment_send"), new android.content.DialogInterface.OnClickListener() {
                    @Override public void onClick(android.content.DialogInterface dialog, int which) {
                        final String text = input.getText().toString().trim();
                        if (text.length() == 0) return;
                        new Thread(new Runnable() {
                            @Override public void run() {
                                try {
                                    JSONObject body = new JSONObject();
                                    body.put("content", text);
                                    api("POST", "/api/v1/social/posts/" + postId + "/comments", body);
                                    main.post(new Runnable() { @Override public void run() { Toast.makeText(SocialActivity.this, I18n.t(SocialActivity.this, "mma_social_comment_sent"), Toast.LENGTH_SHORT).show(); showFeed(); } });
                                } catch (final Throwable t) {
                                    main.post(new Runnable() { @Override public void run() { Toast.makeText(SocialActivity.this, I18n.f(SocialActivity.this, "mma_social_comment_failed", String.valueOf(t.getMessage())), Toast.LENGTH_SHORT).show(); } });
                                }
                            }
                        }).start();
                    }
                }).setNegativeButton(I18n.t(SocialActivity.this, "mma_social_comment_cancel"), null).show();
    }

    private void sharePost(JSONObject o) {
        try {
            String path = o.optString("share_path", "");
            String link = path.length() > 0 ? baseUrl + path : baseUrl;
            String text = o.optString("content", "") + "\n" + statsText(o.optJSONObject("stats")) + "\n" + link;
            Intent send = new Intent(Intent.ACTION_SEND);
            send.setType("text/plain");
            send.putExtra(Intent.EXTRA_SUBJECT, I18n.t(SocialActivity.this, "mma_social_share_subject"));
            send.putExtra(Intent.EXTRA_TEXT, text);
            startActivity(Intent.createChooser(send, I18n.t(SocialActivity.this, "mma_social_share_chooser")));
        } catch (Throwable t) {
            Toast.makeText(this, I18n.f(SocialActivity.this, "mma_social_share_failed", String.valueOf(t.getMessage())), Toast.LENGTH_SHORT).show();
        }
    }
}
