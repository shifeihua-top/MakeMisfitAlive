import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.widget.Toast;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.net.HttpURLConnection;
import java.net.URL;

public final class OfflineHooks {
    private static final String TAG = "OfflineHooks";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private OfflineHooks() {}

    private static Field field(Class<?> c, String name) throws NoSuchFieldException {
        for (Class<?> k = c; k != null; k = k.getSuperclass()) {
            try {
                Field f = k.getDeclaredField(name);
                f.setAccessible(true);
                return f;
            } catch (NoSuchFieldException ignored) {}
        }
        throw new NoSuchFieldException(c.getName() + "." + name);
    }

    private static Object get(Object o, String name) {
        try { return field(o.getClass(), name).get(o); }
        catch (Throwable t) { throw new RuntimeException(t); }
    }

    private static void set(Object o, String name, Object value) {
        try { field(o.getClass(), name).set(o, value); }
        catch (Throwable t) { throw new RuntimeException(t); }
    }

    private static Object callStatic(String cls, String name, Class<?>[] sig, Object... args) {
        try {
            Class<?> c = Class.forName(cls);
            Method m = c.getMethod(name, sig);
            m.setAccessible(true);
            return m.invoke(null, args);
        } catch (Throwable t) { throw new RuntimeException(cls + "." + name, t); }
    }

    private static Object call(Object target, String name, Class<?>[] sig, Object... args) {
        try {
            Method m = target.getClass().getMethod(name, sig);
            m.setAccessible(true);
            return m.invoke(target, args);
        } catch (Throwable t) { throw new RuntimeException(target.getClass().getName() + "." + name, t); }
    }

    private static Object newObject(String cls, Class<?>[] sig, Object... args) {
        try {
            Class<?> c = Class.forName(cls);
            Constructor<?> k = c.getConstructor(sig);
            k.setAccessible(true);
            return k.newInstance(args);
        } catch (Throwable t) { throw new RuntimeException("new " + cls, t); }
    }

    private static JSONObject json(String s) {
        try { return s == null ? new JSONObject() : new JSONObject(s); }
        catch (Throwable t) { return new JSONObject(); }
    }

    private static String body(Object req) {
        Object b = get(req, "mRequestBody");
        return b instanceof String ? (String) b : null;
    }

    private static String url(Object req) {
        Object u = get(req, "mUrl");
        return u instanceof String ? (String) u : "";
    }

    private static void deliverSuccess(Object req) {
        try {
            // Volley responses in Misfit read metaMessage.getCode(); offline responses must carry code 1000.
            try {
                Object meta = newObject("com.misfitwearables.prometheus.model.MetaMessage", new Class<?>[]{});
                set(meta, "code", Integer.valueOf(1000));
                set(meta, "message", "success");
                set(meta, "debug", "");
                set(req, "metaMessage", meta);
            } catch (Throwable ignored) {}
            Method m = req.getClass().getMethod("deliverResponse", Object.class);
            m.setAccessible(true);
            m.invoke(req, req);
        } catch (Throwable t) { Log.e(TAG, "deliverSuccess failed for " + req.getClass().getName(), t); }
    }

    private static void deliverError(Object req) {
        try {
            Class<?> ve = Class.forName("com.android.volley.VolleyError");
            Object err = ve.getConstructor().newInstance();
            Method m = req.getClass().getMethod("deliverError", ve);
            m.setAccessible(true);
            m.invoke(req, err);
        } catch (Throwable t) { Log.e(TAG, "deliverError failed for " + req.getClass().getName(), t); }
    }

    private static void post(Runnable r) {
        // Always dispatch asynchronously so an offline response cannot complete a session
        // reentrantly while the BLE state machine is still inside enterState().
        MAIN.post(r);
    }

    public static void openSocial(Object fragment) {
        try {
            Object act = call(fragment, "getActivity", new Class<?>[]{});
            if (act instanceof Context) {
                Context ctx = (Context) act;
                Intent i = new Intent();
                i.setClassName(ctx.getPackageName(), "com.misfitwearables.prometheus.activation.SocialActivity");
                i.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
                ctx.startActivity(i);
            }
        } catch (Throwable t) {
            Log.e(TAG, "openSocial failed", t);
        }
    }

    public static void showSearchFailure(Context ctx) {
        try {
            Toast.makeText(ctx, com.misfitwearables.prometheus.activation.I18n.tOr(ctx, "mma_search_failure", "Band not found. Wake the band, move it closer and try again."), Toast.LENGTH_SHORT).show();
        } catch (Throwable t) {
            Log.w(TAG, "showSearchFailure failed: " + t);
        }
    }

    public static boolean requireActivation(Activity activity) {
        SharedPreferences sp = activity.getSharedPreferences("misfit_activation", Context.MODE_PRIVATE);
        String token = sp.getString("token", "");
        if (token != null && token.length() > 0) return true;
        try {
            Intent i = new Intent();
            i.setClassName(activity.getPackageName(), "com.misfitwearables.prometheus.activation.ActivationActivity");
            activity.startActivity(i);
            activity.finish();
        } catch (Throwable t) {
            Log.e(TAG, "start ActivationActivity failed", t);
        }
        return false;
    }

    private static SharedPreferences activationPrefs() {
        Context ctx = (Context) callStatic("com.misfitwearables.prometheus.app.PrometheusApplication", "h", new Class<?>[]{});
        return ctx.getSharedPreferences("misfit_activation", Context.MODE_PRIVATE);
    }

    private static void put(JSONObject o, String k, Object v) {
        try { o.put(k, v == null ? JSONObject.NULL : v); } catch (Throwable ignored) {}
    }

    private static String encodePath(String s) {
        try { return java.net.URLEncoder.encode(s, "UTF-8").replace("+", "%20"); }
        catch (Throwable t) { return s; }
    }

    private static JSONObject backendCall(String method, String path, JSONObject body) {
        HttpURLConnection conn = null;
        try {
            SharedPreferences sp = activationPrefs();
            String base = sp.getString("base_url", "");
            if (base == null || !base.startsWith("https://") || !base.equals(
                    com.misfitwearables.prometheus.activation.SocialActivity.COMMUNITY_URL)) return null;
            String token = sp.getString("token", "");
            if (token == null || token.length() == 0) return null;
            while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            URL url = new URL(base + path);
            conn = (HttpURLConnection) url.openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setRequestMethod(method);
            conn.setConnectTimeout(6000);
            conn.setReadTimeout(10000);
            conn.setRequestProperty("Authorization", "Bearer " + token);
            conn.setRequestProperty("Accept", "application/json");
            if (body != null) {
                byte[] payload = body.toString().getBytes("UTF-8");
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                conn.setFixedLengthStreamingMode(payload.length);
                OutputStream os = conn.getOutputStream();
                os.write(payload);
                os.flush();
                os.close();
            }
            int status = conn.getResponseCode();
            InputStream is = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String text = readStream(is);
            if (status < 200 || status >= 300) {
                Log.w(TAG, "Backend request failed");
                return null;
            }
            return json(text);
        } catch (Throwable t) {
            Log.w(TAG, "Backend request failed");
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static String readStream(InputStream is) throws Exception {
        if (is == null) return "";
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[2048];
        int n;
        while ((n = is.read(buf)) != -1) out.write(buf, 0, n);
        is.close();
        return new String(out.toByteArray(), "UTF-8");
    }

    private static void asyncBackend(final String method, final String path, final JSONObject body) {
        new Thread(new Runnable() {
            public void run() { backendCall(method, path, body); }
        }, "OfflineBackendSync").start();
    }

    private static String currentBandSerial() {
        try {
            Object kd2 = callStatic("kd2", "f", new Class<?>[]{});
            Object p = call(kd2, "d", new Class<?>[]{});
            Object s = get(p, "serialNumberString");
            return s == null ? "" : s.toString();
        } catch (Throwable t) { return ""; }
    }

    private static JSONObject devicePayload(Object p) {
        JSONObject o = new JSONObject();
        put(o, "band_serial", get(p, "serialNumberString"));
        put(o, "device_model", get(p, "deviceModel"));
        put(o, "device_type", get(p, "deviceType"));
        put(o, "firmware", get(p, "firmwareRevisionString"));
        put(o, "alias", get(p, "deviceAlias"));
        put(o, "battery", get(p, "batteryLevel"));
        return o;
    }

    private static JSONObject settingsPayload(Object s) {
        JSONObject o = new JSONObject();
        put(o, "activity_goal", get(s, "activityGoal"));
        put(o, "autosleep_state", get(s, "autoSleepState"));
        put(o, "default_triple_tap", get(s, "defaultTripleTap"));
        put(o, "is_losing_weight", get(s, "isLosingWeight"));
        put(o, "lap_counting_state", get(s, "lapCountingState"));
        put(o, "pool_length", get(s, "poolLength"));
        put(o, "pool_length_unit", get(s, "poolLengthUnit"));
        put(o, "sleep_goal", get(s, "sleepGoal"));
        put(o, "timestamp", get(s, "timestamp"));
        put(o, "timezone_offset", get(s, "timezoneOffset"));
        put(o, "weight_goal", get(s, "weightGoal"));
        JSONObject wrap = new JSONObject();
        put(wrap, "settings", o);
        return wrap;
    }

    private static JSONObject profilePayload(Object p) {
        JSONObject o = new JSONObject();
        put(o, "name", get(p, "name"));
        put(o, "gender", get(p, "gender"));
        put(o, "birth_date", String.valueOf(get(p, "dateOfBirth")));
        put(o, "height_cm", get(p, "height"));
        put(o, "weight_kg", get(p, "weight"));
        try {
            Object settings = callStatic("com.misfitwearables.prometheus.model.Settings", "currentSettings", new Class<?>[]{});
            put(o, "goal_steps", get(settings, "activityGoal"));
            put(o, "goal_sleep_secs", get(settings, "sleepGoal"));
        } catch (Throwable ignored) {}
        return o;
    }

    private static JSONObject alarmPayload(Object alarm) {
        JSONObject o = new JSONObject();
        put(o, "band_serial", currentBandSerial());
        put(o, "server_id", get(alarm, "serverId"));
        put(o, "enabled", get(alarm, "enabled"));
        put(o, "time_offset_secs", get(alarm, "timeOffsetSecs"));
        put(o, "window_secs", get(alarm, "windowSecs"));
        put(o, "repeat_type", get(alarm, "repeatType"));
        return o;
    }

    private static void reportSync(Object req) {
        try {
            String b = body(req);
            if (b == null) return;
            JSONObject payload = json(b);
            JSONObject o = new JSONObject();
            put(o, "band_serial", currentBandSerial());
            put(o, "record_type", req.getClass().getName());
            put(o, "url", url(req));
            put(o, "payload", payload);
            asyncBackend("POST", "/api/v1/sync", o);
        } catch (Throwable t) { Log.w(TAG, "reportSync failed: " + t); }
    }

    public static boolean failRequest(final Object req) {
        post(new Runnable() { public void run() { deliverError(req); } });
        return true;
    }

    public static boolean handleRequest(final Object req) {
        if (req == null) return true;
        post(new Runnable() { public void run() { process(req); } });
        return true;
    }

    private static void process(Object req) {
        String cn = req.getClass().getName();
        try {
            if ("vz1".equals(cn)) { handleVz1(req); return; }
            if ("c12".equals(cn)) { handleC12(req); return; }
            if ("d12".equals(cn)) { handleD12(req); return; }
            if ("sz1".equals(cn)) { handleSz1(req); return; }
            if ("n02".equals(cn)) { handleN02(req); return; }
            if ("hz1".equals(cn)) { handleHz1(req); return; }
            if ("jz1".equals(cn)) { handleJz1(req); return; }
            if ("iz1".equals(cn)) { handleIz1(req); return; }
            if ("xz1".equals(cn) || "wz1".equals(cn) || "v02".equals(cn)) { deliverSuccess(req); return; }
            if (Class.forName("cz1").isInstance(req)) { reportSync(req); deliverSuccess(req); return; }
            deliverError(req);
        } catch (Throwable t) {
            Log.e(TAG, "offline handler failed for " + cn, t);
            deliverError(req);
        }
    }

    public static void ensure(Context ctx) {
        try {
            callStatic("u82", "b", new Class<?>[]{});
            Class<?> userClass = Class.forName("com.misfitwearables.prometheus.model.User");
            Object user = callStatic(userClass.getName(), "getCurrentUser", new Class<?>[]{});
            if (user == null) {
                user = newObject(userClass.getName(), new Class<?>[]{});
                set(user, "userId", "offline-user-0001");
                set(user, "email", "local@offline");
                set(user, "authToken", "");
                set(user, "authorization", "");
                callStatic(userClass.getName(), "saveOrUpdate", new Class<?>[]{userClass}, user);
            } else {
                boolean dirty = false;
                if (isEmpty(get(user, "userId"))) { set(user, "userId", "offline-user-0001"); dirty = true; }
                if (isEmpty(get(user, "email"))) { set(user, "email", "local@offline"); dirty = true; }
                if (dirty) callStatic(userClass.getName(), "saveOrUpdate", new Class<?>[]{userClass}, user);
            }

            Class<?> profileClass = Class.forName("com.misfitwearables.prometheus.model.Profile");
            Object h62 = callStatic("h62", "g", new Class<?>[]{});
            Object profile = call(h62, "a", new Class<?>[]{});
            Object md2 = callStatic("md2", "c", new Class<?>[]{});
            long now = System.currentTimeMillis() / 1000L;
            if (profile == null) {
                profile = newObject(profileClass.getName(), new Class<?>[]{});
                call(profile, "setDefaultInfo", new Class<?>[]{});
                set(profile, "serverId", "offline-profile-0001");
                set(profile, "localId", "offline-profile-local");
                set(profile, "name", "Offline User");
                set(profile, "handle", "offline_user");
                set(profile, "handleLower", "offline_user");
                set(profile, "deviceStatus", Integer.valueOf(0));
                set(profile, "gender", Integer.valueOf(0));
                set(profile, "createdAt", Long.valueOf(now - 86400L * 90L));
                set(profile, "updatedAt", Long.valueOf(now));
                call(md2, "a", new Class<?>[]{profileClass}, profile);
            } else {
                boolean dirty = false;
                if (isEmpty(get(profile, "serverId"))) { set(profile, "serverId", "offline-profile-0001"); dirty = true; }
                if (isEmpty(get(profile, "name"))) { set(profile, "name", "Offline User"); dirty = true; }
                if (isEmpty(get(profile, "handle"))) { set(profile, "handle", "offline_user"); dirty = true; }
                if (isEmpty(get(profile, "handleLower"))) { set(profile, "handleLower", "offline_user"); dirty = true; }
                long created = ((Number) get(profile, "createdAt")).longValue();
                if (created <= 0) { set(profile, "createdAt", Long.valueOf(now - 86400L * 90L)); dirty = true; }
                if (dirty) call(md2, "a", new Class<?>[]{profileClass}, profile);
            }

            callStatic("f62", "d", new Class<?>[]{});
            callStatic("com.misfitwearables.prometheus.model.Settings", "currentSettings", new Class<?>[]{});
        } catch (Throwable t) {
            Log.e(TAG, "ensure failed", t);
        }
    }

    private static boolean isEmpty(Object s) {
        return s == null || s.toString().length() == 0;
    }

    private static void applyPedometerJson(Object p, JSONObject o) {
        if (p == null || o == null) return;
        Iterator<String> it = o.keys();
        while (it.hasNext()) {
            String k = it.next();
            try {
                if (o.isNull(k)) continue;
                if ("updatedAt".equals(k) || "lastSyncedTime".equals(k) || "lastSuccessfulSyncedTime".equals(k) || "linkedTime".equals(k) || "activatedTime".equals(k) || "unlinkedTime".equals(k) || "lastSyncTimeFromServerCalc".equals(k)) {
                    set(p, k, Long.valueOf(o.optLong(k)));
                } else if ("inactiveAlert".equals(k) || "callAlert".equals(k) || "hitGoalAlert".equals(k) || "enableCountDown".equals(k) || "isCurrent".equals(k)) {
                    set(p, k, Boolean.valueOf(o.optBoolean(k)));
                } else if ("gapSecs".equals(k) || "startOffsetSecs".equals(k) || "endOffsetSecs".equals(k) || "clockState".equals(k) || "bookmarkState".equals(k) || "batteryLevel".equals(k) || "deviceType".equals(k) || "countDownSecs".equals(k)) {
                    set(p, k, Integer.valueOf(o.optInt(k)));
                } else if ("deviceAlias".equals(k) || "deviceModel".equals(k) || "firmwareRevisionString".equals(k)) {
                    set(p, k, o.optString(k));
                }
            } catch (Throwable ignored) {}
        }
    }

    private static void handleVz1(Object req) {
        Object p = get(req, "c");
        if (p == null) p = get(req, "b");
        Class<?> pedClass;
        try { pedClass = Class.forName("com.misfitwearables.prometheus.model.Pedometer"); }
        catch (Throwable t) { throw new RuntimeException(t); }
        Object kd2 = callStatic("kd2", "f", new Class<?>[]{});
        if (p == null) {
            String body = body(req);
            if (body != null) {
                JSONObject root = json(body);
                JSONObject pj = root.optJSONObject("pedometer");
                p = call(kd2, "d", new Class<?>[]{});
                if (p != null) applyPedometerJson(p, pj == null ? root : pj);
            }
        }
        if (p == null) { deliverError(req); return; }
        Object sid = get(p, "serverId");
        boolean isCreate = isEmpty(sid);
        if (isCreate) {
            set(p, "serverId", "local-ped-" + UUID.randomUUID().toString());
            if (!isEmpty(get(p, "serialNumberString"))) asyncBackend("POST", "/api/v1/devices/register", devicePayload(p));
        }
        Object upd = get(p, "updatedAt");
        if (upd == null || ((Number) upd).longValue() <= 0) set(p, "updatedAt", Long.valueOf(System.currentTimeMillis() / 1000L));
        if (!isCreate) call(kd2, "c", new Class<?>[]{pedClass}, p);
        set(req, "b", p);
        deliverSuccess(req);
    }

    private static void applyProfileJson(Object profile, JSONObject p) {
        if (p == null) return;
        Iterator<String> it = p.keys();
        while (it.hasNext()) {
            String k = it.next();
            try {
                if (p.isNull(k)) continue;
                if ("displayedUnits".equals(k)) {
                    JSONObject u = p.optJSONObject(k);
                    if (u != null) {
                        LinkedHashMap<String, Integer> m = new LinkedHashMap<String, Integer>();
                        Iterator<String> ui = u.keys();
                        while (ui.hasNext()) { String uk = ui.next(); m.put(uk, Integer.valueOf(u.optInt(uk))); }
                        set(profile, k, m);
                    }
                } else if ("dateOfBirth".equals(k) || "createdAt".equals(k) || "updatedAt".equals(k)) {
                    set(profile, k, Long.valueOf(p.optLong(k)));
                } else if ("standaloneLastSyncTime".equals(k) || "deviceStatus".equals(k) || "gender".equals(k) || "goalLevel".equals(k) || "occupation".equals(k) || "privacy".equals(k)) {
                    set(profile, k, Integer.valueOf(p.optInt(k)));
                } else if ("dateOfBirthUTC".equals(k)) {
                    set(profile, k, Long.valueOf(p.optLong(k)));
                } else if ("height".equals(k) || "weight".equals(k)) {
                    set(profile, k, Double.valueOf(p.optDouble(k)));
                } else if ("isEarlyUser".equals(k) || "disableEdit".equals(k) || "exportToGoogleFit".equals(k)) {
                    set(profile, k, Boolean.valueOf(p.optBoolean(k)));
                } else if ("name".equals(k) || "handle".equals(k) || "handleLower".equals(k) || "latestVersion".equals(k) || "wearingPosition".equals(k) || "avatar".equals(k) || "cover".equals(k) || "promotionCode".equals(k) || "companyName".equals(k)) {
                    set(profile, k, p.optString(k));
                }
            } catch (Throwable ignored) {}
        }
    }

    private static void handleC12(Object req) {
        Object md2 = callStatic("md2", "c", new Class<?>[]{});
        Object profile = call(md2, "b", new Class<?>[]{});
        String url = url(req);
        String body = body(req);
        boolean updated = false;
        if (body != null && (url.contains("/update") || url.contains("/create"))) {
            updated = true;
            JSONObject root = json(body);
            JSONObject p = root.optJSONObject("profile");
            applyProfileJson(profile, p == null ? root : p);
            Object sid = get(profile, "serverId");
            if (isEmpty(sid)) set(profile, "serverId", "offline-profile-0001");
            set(profile, "updatedAt", Long.valueOf(System.currentTimeMillis() / 1000L));
        }
        Class<?> pc;
        try { pc = Class.forName("com.misfitwearables.prometheus.model.Profile"); }
        catch (Throwable t) { throw new RuntimeException(t); }
        call(md2, "a", new Class<?>[]{pc}, profile);
        if (updated) asyncBackend("PUT", "/api/v1/profile", profilePayload(profile));
        set(req, "b", profile);
        set(req, "e", profile);
        deliverSuccess(req);
    }

    private static void handleD12(Object req) {
        Object user = callStatic("com.misfitwearables.prometheus.model.User", "getCurrentUser", new Class<?>[]{});
        if (user == null) { deliverError(req); return; }
        set(req, "b", get(user, "userId"));
        set(req, "c", get(user, "email"));
        set(req, "d", new ArrayList<Object>());
        deliverSuccess(req);
    }

    private static void handleSz1(Object req) {
        Object kd2 = callStatic("kd2", "f", new Class<?>[]{});
        Object list = call(kd2, "b", new Class<?>[]{});
        try {
            Object r82 = callStatic("r82", "a", new Class<?>[]{});
            if (list instanceof List) {
                for (Object p : (List<?>) list) {
                    Object sid = get(p, "serverId");
                    if (sid != null) set(p, "alarms", call(r82, "b", new Class<?>[]{String.class}, sid.toString()));
                }
            }
        } catch (Throwable ignored) {}
        String url = url(req);
        if (list instanceof List && url.contains("set_current_device")) {
            try {
                String body = body(req);
                if (body != null) {
                    JSONObject o = json(body);
                    String sid = o.optString("serverId", o.optString("server_id", ""));
                    for (Object p : (List<?>) list) {
                        boolean cur = sid.equals(String.valueOf(get(p, "serverId")));
                        set(p, "isCurrent", Boolean.valueOf(cur));
                        Class<?> pc = Class.forName("com.misfitwearables.prometheus.model.Pedometer");
                        call(kd2, "c", new Class<?>[]{pc}, p);
                    }
                }
            } catch (Throwable ignored) {}
        }
        set(req, "b", list);
        deliverSuccess(req);
    }

    private static void applySettingsJson(Object s, JSONObject o) {
        if (o == null) return;
        if (o.has("activity_goal")) set(s, "activityGoal", Integer.valueOf(o.optInt("activity_goal")));
        if (o.has("autosleep_state")) set(s, "autoSleepState", Boolean.valueOf(o.optBoolean("autosleep_state")));
        if (o.has("default_triple_tap")) set(s, "defaultTripleTap", Integer.valueOf(o.optInt("default_triple_tap")));
        if (o.has("is_losing_weight")) set(s, "isLosingWeight", Boolean.valueOf(o.optBoolean("is_losing_weight")));
        if (o.has("lap_counting_state")) set(s, "lapCountingState", Boolean.valueOf(o.optBoolean("lap_counting_state")));
        if (o.has("pool_length")) set(s, "poolLength", Integer.valueOf(o.optInt("pool_length")));
        if (o.has("pool_length_unit")) set(s, "poolLengthUnit", Integer.valueOf(o.optInt("pool_length_unit")));
        if (o.has("sleep_goal")) set(s, "sleepGoal", Integer.valueOf(o.optInt("sleep_goal")));
        if (o.has("timestamp")) set(s, "timestamp", Long.valueOf(o.optLong("timestamp")));
        if (o.has("timezone_offset")) set(s, "timezoneOffset", Integer.valueOf(o.optInt("timezone_offset")));
        if (o.has("weight_goal")) set(s, "weightGoal", Double.valueOf(o.optDouble("weight_goal")));
    }

    private static void handleN02(Object req) {
        Class<?> sc;
        try { sc = Class.forName("com.misfitwearables.prometheus.model.Settings"); }
        catch (Throwable t) { throw new RuntimeException(t); }
        Object current = callStatic(sc.getName(), "currentSettings", new Class<?>[]{});
        String url = url(req);
        Object result = current;
        if (!url.contains("range_get")) {
            Object copy = newObject(sc.getName(), new Class<?>[]{sc}, current);
            String body = body(req);
            if (body != null) {
                JSONObject o = json(body);
                applySettingsJson(copy, o);
                if (!o.has("timestamp")) set(copy, "timestamp", Long.valueOf(System.currentTimeMillis() / 1000L));
            }
            Object nd2 = callStatic("nd2", "b", new Class<?>[]{});
            call(nd2, "a", new Class<?>[]{sc}, copy);
            result = copy;
            asyncBackend("PUT", "/api/v1/settings/" + encodePath(currentBandSerial()), settingsPayload(copy));
        }
        set(req, "b", result);
        List<Object> list = new ArrayList<Object>();
        list.add(result);
        set(req, "c", list);
        deliverSuccess(req);
    }

    private static String pedometerIdFromAlarmUrl(String url) {
        String marker = "/device/pedometers/";
        int i = url.indexOf(marker);
        if (i < 0) return "";
        String rest = url.substring(i + marker.length());
        int slash = rest.indexOf('/');
        return slash >= 0 ? rest.substring(0, slash) : rest;
    }

    private static void handleHz1(Object req) {
        String body = body(req);
        JSONObject o = json(body);
        Class<?> ac;
        try { ac = Class.forName("com.misfitwearables.prometheus.model.Alarm"); }
        catch (Throwable t) { throw new RuntimeException(t); }
        Object alarm = newObject(ac.getName(), new Class<?>[]{});
        set(alarm, "enabled", Boolean.valueOf(o.optBoolean("enabled", true)));
        set(alarm, "timeOffsetSecs", Integer.valueOf(o.optInt("time_offset_secs")));
        set(alarm, "windowSecs", Integer.valueOf(o.optInt("window_secs")));
        set(alarm, "repeatType", Integer.valueOf(o.optInt("repeat_type")));
        set(alarm, "pedometerServerId", pedometerIdFromAlarmUrl(url(req)));
        set(alarm, "serverId", "local-alarm-" + UUID.randomUUID().toString());
        set(alarm, "localId", UUID.randomUUID().toString());
        Object r82 = callStatic("r82", "a", new Class<?>[]{});
        call(r82, "a", new Class<?>[]{ac}, alarm);
        asyncBackend("POST", "/api/v1/alarms", alarmPayload(alarm));
        set(req, "b", alarm);
        deliverSuccess(req);
    }

    private static void handleJz1(Object req) {
        Object listener = get(req, "mListener");
        Object alarm = null;
        if (listener != null) {
            alarm = get(listener, "d");
            if (alarm != null) {
                String body = body(req);
                if (body != null) {
                    JSONObject o = json(body);
                    if (o.has("enabled")) set(alarm, "enabled", Boolean.valueOf(o.optBoolean("enabled")));
                    if (o.has("time_offset_secs")) set(alarm, "timeOffsetSecs", Integer.valueOf(o.optInt("time_offset_secs")));
                    if (o.has("window_secs")) set(alarm, "windowSecs", Integer.valueOf(o.optInt("window_secs")));
                    if (o.has("repeat_type")) set(alarm, "repeatType", Integer.valueOf(o.optInt("repeat_type")));
                }
                if (isEmpty(get(alarm, "serverId"))) {
                    set(alarm, "serverId", "local-alarm-" + UUID.randomUUID().toString());
                }
            }
        }
        if (alarm != null) asyncBackend("POST", "/api/v1/alarms", alarmPayload(alarm));
        deliverSuccess(req);
    }

    private static void handleIz1(Object req) {
        try {
            Object listener = get(req, "mListener");
            if (listener != null) {
                Object alarm = get(listener, "d");
                if (alarm != null) {
                    JSONObject o = new JSONObject();
                    put(o, "server_id", get(alarm, "serverId"));
                    asyncBackend("POST", "/api/v1/alarms/delete", o);
                }
            }
        } catch (Throwable t) { Log.w(TAG, "alarm delete report failed: " + t); }
        deliverSuccess(req);
    }
}
