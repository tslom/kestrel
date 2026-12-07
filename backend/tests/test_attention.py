from app import attention, notify


def test_the_badge_count_goes_to_the_window(router_client, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "ask_window", lambda msg: sent.append(msg) or True)
    client = router_client(attention.router)
    assert client.post("/api/attention/badge", json={"count": 2}).json() == {"ok": True}
    assert sent == [{"op": "badge", "count": 2}]
    assert client.post("/api/attention/badge", json={"count": -1}).status_code == 422


def test_a_meeting_hides_banner_text_and_by_hand_wins(router_client, monkeypatch):
    lines = []
    monkeypatch.setattr(notify, "WINDOW_FD", None)
    monkeypatch.setattr(notify, "_osascript_post", lambda title, body: lines.append((title, body)))
    monkeypatch.setattr(attention, "_detected", lambda: "a Zoom meeting")
    client = router_client(attention.router)
    assert client.get("/api/attention/meeting").json() == {"on": True, "why": "a Zoom meeting", "mode": "auto"}
    notify._post("Mom", "are you coming to dinner?")
    assert "dinner" not in str(lines) and "Mom" not in str(lines)
    assert client.post("/api/attention/meeting", json={"on": False}).json()["on"] is False
    notify._post("Mom", "are you coming to dinner?")
    assert lines[-1] == ("Mom", "are you coming to dinner?")
    assert client.post("/api/attention/meeting", json={"on": None}).json()["mode"] == "auto"


def test_no_window_says_so(router_client, monkeypatch):
    monkeypatch.setattr(notify, "ask_window", lambda msg: False)
    assert router_client(attention.router).post("/api/attention/badge", json={"count": 0}).json() == {"ok": False}
