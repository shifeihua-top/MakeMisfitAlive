#!/usr/bin/env python3
"""End-to-end API tests for backend/server.py (no third-party deps)."""
import json
import os
import tempfile
import secrets
import threading
import urllib.error
import urllib.request

import server


class Client:
    def __init__(self, base):
        self.base = base

    def req(self, method, path, body=None, token=None, admin=None, raw=False):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if admin:
            headers["X-Admin-Token"] = admin
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                b = resp.read()
                return resp.status, (b if raw else json.loads(b))
        except urllib.error.HTTPError as e:
            b = e.read()
            e.close()
            try:
                return e.code, json.loads(b)
            except Exception:
                return e.code, b.decode(errors="ignore")


def main():
    password = secrets.token_urlsafe(32)
    os.environ["MISFIT_ADMIN_USER"] = "admin"
    os.environ["MISFIT_ADMIN_PASSWORD"] = password
    workspace = tempfile.TemporaryDirectory()
    tmp = workspace.name
    db = os.path.join(tmp, "test.db")
    server.init_db(db)
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(server.Backend(db)))
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    c = Client(f"http://127.0.0.1:{port}")
    try:
        st, r = c.req("GET", "/health")
        assert st == 200 and r["ok"] is True
        st, login = c.req("POST", "/api/admin/login", {"username": "admin", "password": password})
        assert st == 200, login
        admin = login["token"]
        st, gen = c.req("POST", "/api/admin/codes/generate", {"count": 5, "batch_no": "T-B1", "sku": "MISFIT-BAND", "note": "test"}, admin=admin)
        assert st == 200 and gen["count"] == 5, gen
        codes = [x["code"] for x in gen["codes"]]
        st, gen2 = c.req("POST", "/api/admin/codes/generate", {"count": 1, "batch_no": "T-PRE", "band_serial": "SN-PRE-001"}, admin=admin)
        assert st == 200
        pre_code = gen2["codes"][0]["code"]

        st, act = c.req("POST", "/api/v1/activate", {"code": codes[0], "hardware_id": "hw-001", "device_model": "Pixel 8", "device_fingerprint": "fp", "app_version": "2.20.1-offline-activation"})
        assert st == 200 and act["ok"], act
        token = act["token"]
        assert act["activation"]["code"] == codes[0]

        st, act2 = c.req("POST", "/api/v1/activate", {"code": codes[0], "hardware_id": "hw-001"})
        assert st == 200 and act2["token"] != token
        token = act2["token"]
        st, err = c.req("POST", "/api/v1/activate", {"code": codes[0], "hardware_id": "hw-002"})
        assert st == 409 and err["error"] == "CODE_ALREADY_BOUND", (st, err)
        st, err = c.req("POST", "/api/v1/activate", {"code": codes[1], "hardware_id": "hw-001"})
        assert st == 409 and err["error"] == "HARDWARE_ALREADY_ACTIVATED", (st, err)
        st, me = c.req("GET", "/api/v1/me", token=token)
        assert st == 200 and me["activation"]["status"] == "active", me

        st, reg = c.req("POST", "/api/v1/devices/register", {"band_serial": "SN-SHINE-ABC123", "device_model": "Misfit Shine", "device_type": 1, "firmware": "v1.0", "battery": 88}, token=token)
        assert st == 200 and reg["device"]["band_serial"] == "SN-SHINE-ABC123", reg
        st, err = c.req("POST", "/api/v1/devices/register", {"band_serial": "SN-OTHER-999", "device_model": "Misfit Shine"}, token=token)
        assert st == 409 and err["error"] == "BAND_ALREADY_BOUND", (st, err)
        st, reg2 = c.req("POST", "/api/v1/devices/register", {"band_serial": "SN-SHINE-ABC123", "battery": 77, "alias": "我的 Shine"}, token=token)
        assert st == 200 and reg2["device"]["battery"] == 77 and reg2["device"]["alias"] == "我的 Shine", reg2

        st, s = c.req("PUT", "/api/v1/settings/SN-SHINE-ABC123", {"settings": {"activity_goal": 1000, "sleep_goal": 28800, "default_triple_tap": 1}}, token=token)
        assert st == 200 and s["settings"]["activity_goal"] == 1000, s
        st, s = c.req("GET", "/api/v1/settings/SN-SHINE-ABC123", token=token)
        assert st == 200 and s["settings"]["sleep_goal"] == 28800, s

        st, a = c.req("POST", "/api/v1/alarms", {"band_serial": "SN-SHINE-ABC123", "server_id": "local-alarm-1", "enabled": True, "time_offset_secs": 25200, "window_secs": 300, "repeat_type": 1}, token=token)
        assert st == 200 and a["alarm"]["id"] == 1, a
        st, a = c.req("POST", "/api/v1/alarms", {"band_serial": "SN-SHINE-ABC123", "server_id": "local-alarm-1", "enabled": False, "time_offset_secs": 21600, "window_secs": 600, "repeat_type": 0}, token=token)
        assert st == 200 and a["alarm"]["enabled"] == 0 and a["alarm"]["time_offset_secs"] == 21600, a
        st, a = c.req("POST", "/api/v1/alarms", {"band_serial": "SN-SHINE-ABC123", "server_id": "local-alarm-2", "enabled": True, "time_offset_secs": 28800, "window_secs": 0, "repeat_type": 1}, token=token)
        assert st == 200
        st, lst = c.req("GET", "/api/v1/alarms?band_serial=SN-SHINE-ABC123", token=token)
        assert st == 200 and len(lst["alarms"]) == 2, lst
        st, d = c.req("POST", "/api/v1/alarms/delete", {"server_id": "local-alarm-1"}, token=token)
        assert st == 200 and d["deleted"] == 1, d
        st, lst = c.req("GET", "/api/v1/alarms?band_serial=SN-SHINE-ABC123", token=token)
        assert st == 200 and len(lst["alarms"]) == 1, lst

        st, r = c.req("POST", "/api/v1/sync", {"band_serial": "SN-SHINE-ABC123", "record_type": "activity", "record_date": "2026-12-22", "steps": 8231, "points": 912, "calories": 310.5, "distance_m": 6100, "sleep_secs": 25200, "payload": {"note": "test"}}, token=token)
        assert st == 200 and r["accepted"] == 1, r
        st, dash = c.req("GET", "/api/v1/dashboard?days=7", token=token)
        assert st == 200 and dash["totals"]["steps"] == 8231 and dash["device_count"] == 1, dash
        st, b = c.req("GET", "/api/v1/bootstrap", token=token)
        assert st == 200 and len(b["devices"]) == 1 and len(b["alarms"]) == 1 and b["settings"]["activity_goal"] == 1000, b

        st, pa = c.req("POST", "/api/v1/activate", {"code": pre_code, "hardware_id": "hw-003"})
        assert st == 200 and pa["activation"]["band_serial"] == "SN-PRE-001", pa
        st, err = c.req("POST", "/api/v1/devices/register", {"band_serial": "SN-WRONG"}, token=pa["token"])
        assert st == 409 and err["error"] == "BAND_ALREADY_BOUND", (st, err)
        st, ok = c.req("POST", "/api/v1/devices/register", {"band_serial": "SN-PRE-001", "device_model": "Misfit Ray"}, token=pa["token"])
        assert st == 200 and ok["ok"], ok

        st, ov = c.req("GET", "/api/admin/overview", admin=admin)
        assert st == 200 and ov["codes"]["bound"] == 2 and ov["devices"] == 2 and ov["records"] == 1, ov
        st, cl = c.req("GET", "/api/admin/codes?status=bound", admin=admin)
        assert st == 200 and cl["total"] == 2, cl
        st, rv = c.req("POST", f"/api/admin/codes/{codes[0]}/revoke", admin=admin)
        assert st == 200, rv
        st, err = c.req("GET", "/api/v1/me", token=token)
        assert st == 403 and err["error"] == "ACTIVATION_REVOKED", (st, err)
        st, csvb = c.req("GET", "/api/admin/export/codes.csv", admin=admin, raw=True)
        assert st == 200 and b"code,status" in csvb and codes[0].encode() in csvb
        st, html = c.req("GET", "/admin", raw=True)
        assert st == 200 and b"Make Misfit Alive" in html

        # leaderboard + social feed
        st, lb = c.req("GET", "/api/v1/leaderboard?period=weekly&metric=steps", token=pa["token"])
        assert st == 200 and lb["leaderboard"], lb
        st, lb2 = c.req("GET", "/api/v1/leaderboard?period=all&metric=steps", token=token)
        # token was revoked above, expect 403
        assert st == 403
        st, feed = c.req("GET", "/api/v1/social/feed", token=pa["token"])
        assert st == 200 and feed["posts"] == [], feed
        st, post = c.req("POST", "/api/v1/social/posts", {"content": "今天完成 8 公里晨跑，继续加油！"}, token=pa["token"])
        assert st == 200 and post["post"]["id"] == 1, post
        st, post2 = c.req("POST", "/api/v1/social/posts", {"content": "第二条动态"}, token=pa["token"])
        assert st == 200
        st, feed = c.req("GET", "/api/v1/social/feed", token=pa["token"])
        assert st == 200 and len(feed["posts"]) == 2 and feed["posts"][0]["content"] == "第二条动态", feed
        st, like = c.req("POST", "/api/v1/social/posts/1/like", {}, token=pa["token"])
        assert st == 200 and like["liked"] is True and like["likes"] == 1, like
        st, like2 = c.req("POST", "/api/v1/social/posts/1/like", {}, token=pa["token"])
        assert st == 200 and like2["liked"] is False and like2["likes"] == 0, like2
        st, cm = c.req("POST", "/api/v1/social/posts/1/comments", {"content": "加油！"}, token=pa["token"])
        assert st == 200 and cm["comment"]["content"] == "加油！", cm
        st, cms = c.req("GET", "/api/v1/social/posts/1/comments", token=pa["token"])
        assert st == 200 and len(cms["comments"]) == 1, cms
        st, share = c.req("GET", "/share/1", raw=True)
        assert st == 200 and "今天完成 8 公里晨跑".encode() in share, st
        print("ALL BACKEND TESTS PASSED")
    finally:
        httpd.shutdown()
        httpd.server_close()
        workspace.cleanup()


if __name__ == "__main__":
    main()
