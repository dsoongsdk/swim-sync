"""Library and device logic. No UI code here.

The library on the Mac is the source of truth. Each playlist has its own folder
holding `playlist.spotdl` (track list) and one `<track-id>.mp3` per song. On the
player, a playlist is a folder of numbered files plus a marker file; only folders
with that marker are ever changed or deleted.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from pathlib import Path

LIBRARY = Path(os.environ.get("SWIM_LIBRARY", Path(__file__).parent / "music"))
DEVICE = Path(os.environ.get("SWIM_DEVICE", "/Volumes/OpenSwim"))
SPOTDL = Path(__file__).parent / ".venv-spotdl" / "bin" / "spotdl"
MARKER = ".swimsync.json"
BITRATE = "128k"
SPARE_BYTES = 20 * 1024 * 1024  # never fill the player completely

URL_RE = re.compile(
    r"^https://open\.spotify\.com/(?:intl-[a-z-]+/)?(playlist|album|track)/([A-Za-z0-9]{22})(?:[/?#].*)?$"
)


class SwimError(Exception):
    pass


def clean_url(url):
    match = URL_RE.match(url.strip())
    if not match:
        raise SwimError("Paste a Spotify playlist, album or track link (https://open.spotify.com/...)")
    return f"https://open.spotify.com/{match[1]}/{match[2]}", f"{match[1]}-{match[2]}"


def safe_name(text, limit=80):
    """A name that FAT32 accepts."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", text)
    text = text[:limit].strip(" .")
    return text or "Untitled"


def write_json(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------- library

def index():
    """{key: {url, name, enabled}}"""
    return read_json(LIBRARY / "library.json", {})


def save_index(data):
    LIBRARY.mkdir(parents=True, exist_ok=True)
    write_json(LIBRARY / "library.json", data)


def tracks(key):
    songs = read_json(LIBRARY / key / "playlist.spotdl", [])
    return sorted(songs, key=lambda s: s.get("list_position") or 0)


def audio_path(key, song):
    return LIBRARY / key / f"{song['song_id']}.mp3"


def stats(key):
    songs = tracks(key)
    files = [audio_path(key, s) for s in songs]
    have = [f for f in files if f.exists()]
    return {"total": len(songs), "downloaded": len(have), "bytes": sum(f.stat().st_size for f in have)}


def settings():
    return read_json(LIBRARY / "settings.json", {})


def set_setting(name, value):
    LIBRARY.mkdir(parents=True, exist_ok=True)
    write_json(LIBRARY / "settings.json", {**settings(), name: value})


def set_enabled(key, enabled):
    data = index()
    data[key]["enabled"] = enabled
    save_index(data)


def remove_playlist(key):
    data = index()
    if data.pop(key, None) is not None:
        save_index(data)
        shutil.rmtree(LIBRARY / key, ignore_errors=True)


async def run_spotdl(args, log):
    if not SPOTDL.exists():
        raise SwimError(f"spotDL not found at {SPOTDL}")
    proc = await asyncio.create_subprocess_exec(
        str(SPOTDL), *args, "--simple-tui",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, "COLUMNS": "200", "PATH": os.environ.get("PATH", "") + ":/opt/homebrew/bin"},
    )
    private = False
    try:
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            private = private or "make sure it is public" in line
            if line and "fetch secrets" not in line:
                log(line)
        status = await proc.wait()
        if private:
            raise SwimError(
                "Spotify won't share this playlist because it is private. In Spotify, make it public, "
                "add it here, then switch it back to private if you like. Updating it later needs it public again.")
        if status != 0:
            raise SwimError("spotDL failed. See the log for details.")
    finally:
        if proc.returncode is None:
            proc.kill()


async def refresh(url, log):
    """Add a playlist, or bring an existing one up to date. Returns its key."""
    url, key = clean_url(url)
    folder = LIBRARY / key
    folder.mkdir(parents=True, exist_ok=True)
    fresh = folder / "new.spotdl"
    fresh.unlink(missing_ok=True)

    log("Reading track list from Spotify...")
    await run_spotdl(["save", url, "--save-file", str(fresh)], log)
    songs = read_json(fresh, [])
    if not songs:
        # Keep the old list: an empty answer is far more likely a failure than an emptied playlist.
        raise SwimError("Spotify returned no songs. Is the playlist public?")
    os.replace(fresh, folder / "playlist.spotdl")

    data = index()
    name = songs[0].get("list_name") or songs[0].get("album_name") or songs[0]["name"]
    old_item = data.get(key, {})
    data[key] = {"url": url, "name": name, "enabled": old_item.get("enabled", False)}
    save_index(data)

    wanted = {s["song_id"] for s in songs}
    for old in folder.glob("*.mp3"):
        if old.stem not in wanted:
            old.unlink()

    missing = [s for s in songs if not audio_path(key, s).exists()]
    if missing:
        log(f"Downloading {len(missing)} of {len(songs)} songs...")
        todo = folder / "missing.spotdl"
        write_json(todo, missing)
        try:
            await run_spotdl(
                ["download", str(todo), "--format", "mp3", "--bitrate", BITRATE,
                 "--output", str(folder / "{track-id}.{output-ext}")], log)
        finally:
            todo.unlink(missing_ok=True)

    failed = [s for s in songs if not audio_path(key, s).exists()]
    for song in failed:
        log(f"NOT DOWNLOADED: {song['artist']} - {song['name']}")
    log(f"'{name}': {len(songs) - len(failed)} of {len(songs)} songs ready.")
    return key


# ---------------------------------------------------------------- device

def connected():
    if "SWIM_DEVICE" in os.environ:
        return DEVICE.is_dir()
    return os.path.ismount(DEVICE)


def managed_folders():
    """{key: folder} for the playlist folders this app put on the player."""
    found = {}
    for marker in DEVICE.glob(f"*/{MARKER}"):
        key = read_json(marker, {}).get("key")
        if key:
            found[key] = marker.parent
    return found


def folder_size(folder):
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())


def device_files(key):
    """The files a playlist should have on the player, in play order."""
    result = []
    for song in tracks(key):
        source = audio_path(key, song)
        if source.exists():
            title = safe_name(f"{song['artist']} - {song['name']}")
            result.append((f"{len(result) + 1:03d} {title}.mp3", source))
    return result


def is_current(folder, files):
    listed = read_json(folder / MARKER, {}).get("files")
    wanted = [[name, source.stat().st_size] for name, source in files]
    return listed == wanted and all(
        (folder / name).is_file() and (folder / name).stat().st_size == size for name, size in wanted)


def remove_junk(folder):
    """Delete the `._*` files macOS creates on FAT drives, which players try to play."""
    for junk in list(folder.glob("._*")):
        junk.unlink(missing_ok=True)
    (folder.parent / f"._{folder.name}").unlink(missing_ok=True)


def folder_for(name, taken):
    """A folder name that does not collide with anything already on the player."""
    existing = {p.name.casefold() for p in DEVICE.iterdir()} | taken
    base = candidate = safe_name(name, 50)
    number = 2
    while candidate.casefold() in existing:
        candidate = f"{base} {number}"
        number += 1
    return DEVICE / candidate


def write_folder(folder, key, files, log):
    """Create a playlist folder on the player and copy its songs in play order."""
    folder.mkdir()
    # Marker goes first, so an interrupted copy is still recognised and redone.
    write_json(folder / MARKER, {"key": key, "files": []})
    for number, (name, source) in enumerate(files, 1):
        log(f"{folder.name}: {number}/{len(files)} {name}")
        # One at a time, in order: many players play in the order files were written.
        with open(source, "rb") as src, open(folder / name, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
    write_json(folder / MARKER, {"key": key, "files": [[n, s.stat().st_size] for n, s in files]})
    remove_junk(folder)


def remove_from_device(key, log):
    """Take one playlist off the player now. It stays in the library."""
    if not connected():
        raise SwimError("OpenSwim is not connected.")
    folder = managed_folders().get(key)
    if folder is None:
        raise SwimError("That playlist is not on the player.")
    log(f"Removing {folder.name}")
    remove_junk(folder)
    shutil.rmtree(folder)
    if key in index():
        set_enabled(key, False)  # or the next sync would copy it back
    log(f"Removed {folder.name} from OpenSwim.")


def sync(log, on_key=lambda key: None):
    """Make the player's managed folders match the enabled playlists."""
    if not connected():
        raise SwimError("OpenSwim is not connected.")
    data = index()
    wanted = {k: device_files(k) for k, v in data.items() if v.get("enabled")}
    for key, files in wanted.items():
        if not files:
            raise SwimError(f"'{data[key]['name']}' has no downloaded songs. Refresh it first.")

    on_device = managed_folders()
    keep = {k for k in wanted if k in on_device and is_current(on_device[k], wanted[k])}
    drop = {k: f for k, f in on_device.items() if k not in keep}
    needed = sum(s.stat().st_size for k, files in wanted.items() if k not in keep for _, s in files)
    available = shutil.disk_usage(DEVICE).free + sum(folder_size(f) for f in drop.values())
    if needed + SPARE_BYTES > available:
        # Checked before deleting, so a playlist that does not fit changes nothing.
        raise SwimError(f"Not enough space: need {needed / 1e6:.0f} MB, have {available / 1e6:.0f} MB.")

    for key, folder in drop.items():
        on_key(key)
        log(f"Removing {folder.name}")
        remove_junk(folder)
        shutil.rmtree(folder)

    taken = set()
    for key, files in wanted.items():
        if key in keep:
            log(f"{data[key]['name']}: already up to date")
            continue
        on_key(key)
        folder = folder_for(data[key]["name"], taken)
        taken.add(folder.name.casefold())
        write_folder(folder, key, files, log)
    log("Sync finished.")


def eject(log=lambda message: None, wait=30):
    """Eject the player. Returns only once macOS no longer lists it, so it is really safe to unplug."""
    if not connected():
        raise SwimError("OpenSwim is not connected.")
    log("Finishing writes…")
    os.sync()
    log("Ejecting…")
    result = subprocess.run(["diskutil", "eject", str(DEVICE)], capture_output=True, text=True)
    if result.returncode != 0:
        raise SwimError(result.stderr.strip() or result.stdout.strip() or "Eject failed")
    if "SWIM_DEVICE" in os.environ:  # test folders never disappear
        return
    deadline = time.monotonic() + wait
    while connected():
        if time.monotonic() > deadline:
            raise SwimError("The OpenSwim is still in use. Close anything using it and try again.")
        time.sleep(0.25)


# ---------------------------------------------------------------- what is on the player

AUDIO = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".wma", ".ape"}


def playlist_status(key, enabled, folders):
    """What the next sync will do with a playlist."""
    if key not in folders:
        return "add" if enabled else "off"
    if not enabled:
        return "remove"
    return "synced" if is_current(folders[key], device_files(key)) else "update"


def pending():
    """What the next sync would change, as a sorted tuple. Empty if the player is up to date."""
    folders = managed_folders()
    data = index()
    changes = [(key, status) for key, item in data.items()
               if (status := playlist_status(key, item.get("enabled"), folders)) in ("add", "remove", "update")]
    changes += [(key, "orphan") for key in folders if key not in data]
    return tuple(sorted(changes))


def song_title(song):
    return safe_name(f"{song['artist']} - {song['name']}")


def device_contents():
    """Folders this app manages, with their songs in play order, and every other audio file."""
    managed = managed_folders()
    folders = []
    for key, folder in sorted(managed.items(), key=lambda item: item[1].name.casefold()):
        songs = {song_title(s): s for s in tracks(key)}
        files = sorted(f for f in folder.glob("*.mp3") if not f.name.startswith("."))
        folders.append({
            "key": key,
            "name": folder.name,
            "tracks": [{"file": f.name, "size": f.stat().st_size, "song": songs.get(unicodedata.normalize("NFC", f.stem[4:]))} for f in files],
        })

    other = []
    skip = {folder.name for folder in managed.values()}
    for root, dirs, files in os.walk(DEVICE):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(root) == DEVICE and d in skip)]
        for name in files:
            if not name.startswith(".") and Path(name).suffix.lower() in AUDIO:
                path = Path(root) / name
                other.append({"file": str(path.relative_to(DEVICE)), "size": path.stat().st_size})
    return {"folders": folders, "other": other}
