import json

import pytest

import core


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "LIBRARY", tmp_path / "library")
    monkeypatch.setattr(core, "DEVICE", tmp_path / "device")
    monkeypatch.setenv("SWIM_DEVICE", str(core.DEVICE))
    core.DEVICE.mkdir()
    return tmp_path


def add(key, name, ids, enabled=True):
    folder = core.LIBRARY / key
    folder.mkdir(parents=True, exist_ok=True)
    songs = [{"song_id": i, "artist": "A", "name": f"Song {i}?", "list_position": n}
             for n, i in enumerate(ids, 1)]
    (folder / "playlist.spotdl").write_text(json.dumps(songs))
    for i in ids:
        (folder / f"{i}.mp3").write_bytes(i.encode() * 100)
    data = core.index()
    data[key] = {"url": "u", "name": name, "enabled": enabled}
    core.save_index(data)


def names(folder):
    return sorted(p.name for p in core.DEVICE.joinpath(folder).glob("*.mp3"))


def sync():
    core.sync(lambda m: None)


def test_urls():
    url, key = core.clean_url(" https://open.spotify.com/intl-de/playlist/37i9dQZF1DXcBWIGoYBM5M?si=x ")
    assert url == "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
    assert key == "playlist-37i9dQZF1DXcBWIGoYBM5M"
    for bad in ["--help", "https://example.com/playlist/37i9dQZF1DXcBWIGoYBM5M", "saved"]:
        with pytest.raises(core.SwimError):
            core.clean_url(bad)


def test_sync_swaps_playlists_and_keeps_other_files(env):
    (core.DEVICE / "mine.mp3").write_bytes(b"x")
    (core.DEVICE / "Warmup").mkdir()  # the user's own folder with the same name
    (core.DEVICE / "Warmup" / "keep.mp3").write_bytes(b"x")
    add("a", "Warmup", ["b", "a"])
    add("c", "Sprints", ["c"], enabled=False)
    sync()
    assert names("Warmup 2") == ["001 A - Song b-.mp3", "002 A - Song a-.mp3"]
    core.set_enabled("a", False)
    core.set_enabled("c", True)
    sync()
    assert not (core.DEVICE / "Warmup 2").exists()
    assert names("Sprints") == ["001 A - Song c-.mp3"]
    assert (core.DEVICE / "mine.mp3").exists() and names("Warmup") == ["keep.mp3"]


def test_changed_playlist_is_rewritten_unchanged_is_not(env):
    add("a", "P", ["a", "b"])
    sync()
    stamp = (core.DEVICE / "P" / "001 A - Song a-.mp3").stat().st_mtime_ns
    sync()
    assert (core.DEVICE / "P" / "001 A - Song a-.mp3").stat().st_mtime_ns == stamp
    add("a", "P", ["b", "a"])
    sync()
    assert names("P") == ["001 A - Song b-.mp3", "002 A - Song a-.mp3"]


def test_too_big_changes_nothing(env, monkeypatch):
    add("a", "P", ["a"])
    sync()
    core.set_enabled("a", False)
    add("b", "Q", ["b"])
    monkeypatch.setattr(core, "SPARE_BYTES", 10**18)
    with pytest.raises(core.SwimError, match="Not enough space"):
        sync()
    assert names("P") and not (core.DEVICE / "Q").exists()


def test_accented_titles_are_matched_however_the_disk_stores_them(env):
    add("a", "P", ["a"])
    path = core.LIBRARY / "a" / "playlist.spotdl"
    path.write_text(json.dumps([{"song_id": "a", "artist": "Jhen\u00e9", "name": "S"}]))
    sync()
    stored = core.DEVICE / "P" / "001 Jhen\u00e9 - S.mp3"
    stored.rename(stored.with_name("001 Jhene\u0301 - S.mp3"))  # decomposed form
    assert core.device_contents()["folders"][0]["tracks"][0]["song"]["song_id"] == "a"


def test_sync_reports_each_playlist_it_works_on(env):
    add("a", "A", ["a"])
    add("b", "B", ["b"])
    seen = []
    core.sync(lambda m: None, seen.append)
    assert sorted(seen) == ["a", "b"]
    core.set_enabled("a", False)
    seen.clear()
    core.sync(lambda m: None, seen.append)
    assert seen == ["a"]
