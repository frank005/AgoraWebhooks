import hashlib
import hmac
import itertools
import json
import time
import uuid

import pytest

_seq = itertools.count()


def new_app_id():
    return "test" + uuid.uuid4().hex[:12]


def event(event_type, channel="room1", ts=None, uid=None, seq=None, duration=None, product=1, platform=7):
    payload = {"channelName": channel, "ts": ts or int(time.time()), "uid": uid, "clientSeq": seq,
               "platform": platform, "duration": duration}
    return {"noticeId": f"n{next(_seq)}-{uuid.uuid4().hex[:6]}", "productId": product, "eventType": event_type,
            "notifyMs": int(time.time() * 1000), "sid": "S1",
            "payload": {k: v for k, v in payload.items() if v is not None}}


def post(client, app_id, body, headers=None):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return client.post(f"/{app_id}/webhooks", content=raw, headers={"Content-Type": "application/json", **(headers or {})})


def sessions(client, app_id, channel="room1"):
    channels = client.get(f"/api/channels/{app_id}").json()["channels"]
    sid = next(c["channel_session_id"] for c in channels if c["channel_name"] == channel)
    data = client.get(f"/api/channel/{app_id}/{channel}", params={"session_id": sid}).json()
    return sorted((s["uid"], s["duration_seconds"]) for s in data["sessions"])


# --- webhook processing -------------------------------------------------------

def test_rejoin_does_not_crash_and_session_closes(client):
    app, t = new_app_id(), int(time.time()) - 600
    for body in [event(101, ts=t), event(103, ts=t + 1, uid=5, seq=1), event(103, ts=t + 5, uid=5, seq=2),
                 event(103, ts=t + 2, uid=5, seq=1), event(104, ts=t + 65, uid=5, seq=3, duration=64)]:
        assert post(client, app, body).status_code == 200
    assert sessions(client, app) == [(5, 60)]


def test_duplicate_notice_is_ignored(client):
    app, t = new_app_id(), int(time.time()) - 600
    body = event(103, ts=t, uid=7, seq=1)
    assert post(client, app, event(101, ts=t - 1)).status_code == 200
    assert post(client, app, body).status_code == 200
    assert post(client, app, body).status_code == 200
    assert post(client, app, event(104, ts=t + 30, uid=7, seq=2, duration=30)).status_code == 200
    assert sessions(client, app) == [(7, 30)]


def test_repeated_leave_with_new_notice_id_does_not_duplicate(client):
    app, t = new_app_id(), int(time.time()) - 600
    post(client, app, event(101, ts=t))
    post(client, app, event(105, ts=t + 1, uid=8, seq=1))
    post(client, app, event(106, ts=t + 61, uid=8, seq=2, duration=60))
    post(client, app, event(106, ts=t + 61, uid=8, seq=2, duration=60))
    assert sessions(client, app) == [(8, 60)]


def test_late_join_after_leave_does_not_leave_phantom_active_session(client):
    app, t = new_app_id(), int(time.time()) - 600
    post(client, app, event(101, ts=t))
    post(client, app, event(104, ts=t + 40, uid=9, seq=2, duration=39))   # leave arrives first
    post(client, app, event(103, ts=t + 1, uid=9, seq=1))                 # join arrives late
    channels = client.get(f"/api/channels/{app}").json()["channels"]
    sid = channels[0]["channel_session_id"]
    data = client.get(f"/api/channel/{app}/room1", params={"session_id": sid}).json()
    assert [(s["uid"], s["leave_time"] is not None) for s in data["sessions"]] == [(9, True)]


def test_other_products_are_acknowledged(client):
    body = {"noticeId": "cai-1", "productId": 20, "eventType": 201, "payload": {"agent_id": "x"}}
    r = post(client, new_app_id(), body)
    assert r.status_code == 200 and r.json()["status"] == "ignored"


def test_invalid_rtc_body_is_rejected(client):
    assert post(client, new_app_id(), b'{"productId":1,"eventType":103}').status_code == 400


def test_concurrent_webhooks_and_reads(client):
    from concurrent.futures import ThreadPoolExecutor
    app, t = new_app_id(), int(time.time()) - 600
    post(client, app, event(101, channel="load", ts=t))

    def work(i):
        if i % 3 == 0:
            return client.get(f"/api/channels/{app}").status_code
        return post(client, app, event(105, channel="load", ts=t + i, uid=1000 + i, seq=1)).status_code
    with ThreadPoolExecutor(16) as ex:
        assert set(ex.map(work, range(90))) == {200}


# --- security options (off by default) -----------------------------------------

def test_signature_check(client, monkeypatch):
    from config import Config
    app = new_app_id()
    monkeypatch.setattr(Config, "NCS_SECRETS", {app: "sekret"})
    body = json.dumps(event(101)).encode()
    v2 = hmac.new(b"sekret", body, hashlib.sha256).hexdigest()
    v1 = hmac.new(b"sekret", body, hashlib.sha1).hexdigest()
    assert post(client, app, body).status_code == 401
    assert post(client, app, body, {"Agora-Signature-V2": "0" * 64}).status_code == 401
    assert post(client, app, body, {"Agora-Signature-V2": v2}).status_code == 200
    body2 = json.dumps(event(101)).encode()
    v1 = hmac.new(b"sekret", body2, hashlib.sha1).hexdigest()
    assert post(client, app, body2, {"Agora-Signature": v1}).status_code == 200
    assert post(client, new_app_id(), json.dumps(event(101)).encode()).status_code == 200  # no secret: open


def test_dashboard_open_by_default(client):
    assert client.get("/").status_code == 200
    assert client.get("/health").status_code == 200
    r = client.get("/api/mappings/platforms", headers={"Origin": "https://example.org"})
    assert r.headers.get("access-control-allow-origin") == "*"


def test_optional_basic_auth(client, monkeypatch):
    import main
    from config import Config
    monkeypatch.setattr(main, "_AUTH_ENABLED", True)
    monkeypatch.setattr(Config, "DASHBOARD_USERNAME", "admin")
    monkeypatch.setattr(Config, "DASHBOARD_PASSWORD", "pw")
    assert client.get("/").status_code == 401
    assert client.get("/", auth=("admin", "pw")).status_code == 200
    assert client.get("/health").status_code == 200
    assert post(client, new_app_id(), event(101)).status_code == 200


# --- dashboard / API -----------------------------------------------------------

def test_dashboard_page_has_mappings_and_assets(client):
    html = client.get("/").text
    assert "window.AGORA_MAPPINGS" in html and "/static/js/dashboard.js?v=" in html
    assert client.get("/static/js/dashboard.js").status_code == 200
    assert client.get("/static/css/dashboard.css").status_code == 200


def test_api_endpoints(client):
    app, t = new_app_id(), int(time.time()) - 600
    for body in [event(101, ts=t), event(103, ts=t + 1, uid=5, seq=1), event(104, ts=t + 61, uid=5, seq=2, duration=60)]:
        post(client, app, body)
    sid = client.get(f"/api/channels/{app}").json()["channels"][0]["channel_session_id"]
    for path in [f"/api/user/{app}/5", f"/api/user/{app}/5/detailed",
                 f"/api/channel/{app}/room1/role-analytics?session_id={sid}",
                 f"/api/channel/{app}/room1/quality-metrics?session_id={sid}",
                 f"/api/channel/{app}/room1/multi-user?session_id={sid}",
                 f"/api/analytics/platforms/{app}", f"/api/analytics/client-types/{app}",
                 f"/api/export/{app}/channels", f"/api/export/{app}/date-range", "/api/mappings/platforms",
                 "/debug/cache"]:
        assert client.get(path).status_code == 200, path
    r = client.post(f"/api/analytics/minutes/{app}", json={"app_id": app, "period": "day"})
    assert r.status_code == 200 and r.json()["total_minutes"] == pytest.approx(1.0)
    assert client.post(f"/api/analytics/minutes/{app}", content=b"not json").status_code == 400
    assert client.post(f"/api/export/{app}", json={"format": "json"}).status_code == 200
    assert client.post(f"/api/export/{app}/share", json={"format": "json"}).status_code == 501


def test_channel_name_with_special_characters(client):
    app, t = new_app_id(), int(time.time()) - 600
    name = "<img src=x onerror=alert(1)> & co"
    post(client, app, event(101, channel=name, ts=t))
    post(client, app, event(103, channel=name, ts=t + 1, uid=3, seq=1))
    post(client, app, event(104, channel=name, ts=t + 11, uid=3, seq=2, duration=10))
    channels = client.get(f"/api/channels/{app}").json()["channels"]
    assert channels[0]["channel_name"] == name   # stored as-is; the dashboard escapes it when rendering
