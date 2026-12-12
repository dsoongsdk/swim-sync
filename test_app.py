import pytest
from fastapi.testclient import TestClient

import app as web
import core
from test_core import add, env, names, sync  # noqa: F401  (env is a fixture)

PAGE = {"X-Swim": "1"}


@pytest.fixture
def client(env):
    with TestClient(web.app, base_url="http://127.0.0.1") as c:
        yield c


def state(client):
    return client.get("/api/state").json()


def test_status_follows_the_player(client):
    add("playlist-a", "P", ["a", "b"])
    (core.DEVICE / "mine.mp3").write_bytes(b"x")
    assert state(client)["playlists"][0]["status"] == "add"
    sync()
    now = state(client)
    assert now["pending"] == 0 and now["playlists"][0]["status"] == "synced"
    folder = now["device"]["folders"][0]
    assert [t["song"]["name"] for t in folder["tracks"]] == ["Song a?", "Song b?"]
    assert [f["file"] for f in now["device"]["other"]] == ["mine.mp3"]
    client.post("/api/playlists/playlist-a/enabled", json={"value": False}, headers=PAGE)
    assert state(client)["playlists"][0]["status"] == "remove"


def test_other_sites_cannot_change_anything(client):
    add("playlist-a", "P", ["a"])
    assert client.delete("/api/playlists/playlist-a").status_code == 403
    assert client.get("/api/state", headers={"Host": "evil.example"}).status_code == 400
    assert client.delete("/api/playlists/nope", headers=PAGE).status_code == 404
    assert client.post("/api/playlists", json={"url": "--help"}, headers=PAGE).status_code == 400
    assert "playlist-a" in core.index()


def test_remove_one_playlist_from_the_player(client):
    add("playlist-a", "P", ["a"])
    add("playlist-b", "Q", ["b"])
    sync()
    (core.DEVICE / "mine.mp3").write_bytes(b"x")
    assert client.delete("/api/device/playlist-a").status_code == 403
    core.remove_from_device("playlist-a", lambda m: None)
    assert not (core.DEVICE / "P").exists() and (core.DEVICE / "Q").exists()
    assert (core.DEVICE / "mine.mp3").exists()
    assert core.index()["playlist-a"]["enabled"] is False
    assert core.audio_path("playlist-a", {"song_id": "a"}).exists()
    sync()
    assert not (core.DEVICE / "P").exists()
    with pytest.raises(core.SwimError):
        core.remove_from_device("..", lambda m: None)


def test_auto_sync_waits_for_changes_to_settle(env, monkeypatch):
    import asyncio
    add("playlist-a", "P", ["a"])
    monkeypatch.setattr(web, "SETTLE_SECONDS", 0)
    web.auto.update(signature=None, since=0.0, failed=None)

    async def run():
        await web.auto_tick()          # first sight of the change: only notes it
        assert not (core.DEVICE / "P").exists()
        await web.auto_tick()          # unchanged since: syncs
        await web.job["task"]
        assert names("P") == ["001 A - Song a-.mp3"]
        await web.auto_tick()          # nothing left to do
        assert not web.busy()

    asyncio.run(run())


def test_auto_sync_can_be_switched_off_and_does_not_retry_failures(env, monkeypatch):
    import asyncio
    add("playlist-a", "P", ["a"])
    monkeypatch.setattr(web, "SETTLE_SECONDS", 0)
    web.auto.update(signature=None, since=0.0, failed=None)
    core.set_setting("auto_sync", False)

    async def run():
        await web.auto_tick(); await web.auto_tick()
        assert not web.busy() and not (core.DEVICE / "P").exists()
        core.set_setting("auto_sync", True)
        monkeypatch.setattr(core, "SPARE_BYTES", 10**18)   # make the sync fail
        await web.auto_tick(); await web.auto_tick()
        await web.job["task"]
        assert "Not enough space" in web.job["error"]
        started = web.job["id"]
        await web.auto_tick(); await web.auto_tick()
        assert web.job["id"] == started                    # same failure is not retried

    asyncio.run(run())


def test_the_page_is_told_which_playlist_a_sync_is_working_on(client, monkeypatch):
    import threading, time
    add("playlist-a", "P", ["a"])
    started, release = threading.Event(), threading.Event()

    def slow_sync(log, on_key):
        on_key("playlist-a")
        started.set()
        release.wait(5)

    monkeypatch.setattr(core, "sync", slow_sync)
    assert client.post("/api/sync", headers=PAGE).status_code == 200
    assert started.wait(5)
    during = state(client)["job"]
    release.set()
    for _ in range(50):
        if not state(client)["job"]["busy"]:
            break
        time.sleep(0.05)
    assert during["busy"] and during["working"] == ["playlist-a"]
    assert state(client)["job"]["working"] == []


def test_quits_only_after_the_page_is_gone(monkeypatch):
    import app
    monkeypatch.setitem(app.idle_exit, "enabled", True)
    monkeypatch.setitem(app.idle_exit, "seen", 1000.0)
    assert not app.should_quit(1000.0 + app.IDLE_SECONDS)
    assert app.should_quit(1001.0 + app.IDLE_SECONDS)

    monkeypatch.setattr(app, "busy", lambda: True)
    assert not app.should_quit(5000.0)  # never mid-task
    monkeypatch.setattr(app, "busy", lambda: False)
    assert not app.should_quit(5001.0)  # and the wait starts over afterwards
