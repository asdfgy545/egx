import io
import json
import urllib.parse

from egx import notify


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_send_posts_only_to_owner_chat_and_splits_long_text(monkeypatch):
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("EGX_ALERT_CHAT_ID", "42")

    def fake_urlopen(url, data=None, timeout=None):
        sent.append((url, urllib.parse.parse_qs(data.decode())))
        return _Resp(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    assert notify.send("x" * 9000) is True
    assert len(sent) == 3 and all(q["chat_id"] == ["42"] for _, q in sent)
    assert sum(len(q["text"][0]) for _, q in sent) == 9000


def test_send_never_raises(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("EGX_ALERT_CHAT_ID", "42")
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert notify.send("hi") is False
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    assert notify.send("hi") is False
