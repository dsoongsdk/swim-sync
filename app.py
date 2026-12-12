"""Local web app. Start with "Swim Sync.app" or ./run.command"""

import asyncio
import os
import shutil
import signal
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

import core

STATIC = Path(__file__).parent / "static"
PORT = int(os.environ.get("SWIM_PORT", "8765"))

SETTLE_SECONDS = 5  # wait this long after the last change, so several clicks become one sync
auto = {"signature": None, "since": 0.0, "failed": None}

# Quit when no page has asked for anything this long. Browsers slow hidden tabs to
# about one request a minute, so keep this well above that.
IDLE_SECONDS = 180
idle_exit = {"enabled": False, "seen": 0.0}  # enabled only when run as a program


def should_quit(now):
    if busy():
        idle_exit["seen"] = now  # the full wait starts again after a task finishes
    return idle_exit["enabled"] and now - idle_exit["seen"] > IDLE_SECONDS


async def auto_tick():
    """Start a sync if the player has had the same unsynced changes for a few seconds."""
    if busy() or not core.settings().get("auto_sync", True) or not core.connected():
        auto.update(signature=None, failed=None if not core.connected() else auto["failed"])
        return
    signature = await asyncio.to_thread(core.pending)
    now = time.monotonic()
    if not signature:
        auto.update(signature=None, failed=None)
    elif signature != auto["signature"]:
        auto.update(signature=signature, since=now)
    elif now - auto["since"] >= SETTLE_SECONDS and signature != auto["failed"]:
        async def work():
            try:
                await asyncio.to_thread(core.sync, log, lambda key: job.update(working=[key]))
            except Exception:
                auto["failed"] = signature  # do not retry the same thing in a loop
                raise
        log("Changes detected. Syncing automatically.")
        start("Syncing to OpenSwim", work)


@asynccontextmanager
async def lifespan(_):
    async def loop():
        while True:
            await asyncio.sleep(1)
            try:
                await auto_tick()
            except Exception as error:  # a hiccup (such as unplugging) must not stop the loop
                log(f"Auto-sync check failed: {error!r}")
            if should_quit(time.monotonic()):
                signal.raise_signal(signal.SIGTERM)  # uvicorn shuts down cleanly
    task = asyncio.create_task(loop())
    yield
    task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
# Only answer to local names, so another website cannot reach the app by DNS tricks.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def note_activity(request, call_next):
    idle_exit["seen"] = time.monotonic()
    return await call_next(request)

lines: list[str] = []
job = {"task": None, "label": "", "error": "", "id": 0, "working": []}


def log(message):
    lines.append(message)
    del lines[:-300]


def busy():
    return job["task"] is not None and not job["task"].done()


def from_page(x_swim: str = Header(default="")):
    # Other websites cannot add this header to a request without permission we never give.
    if x_swim != "1":
        raise HTTPException(403, "Requests must come from the Swim Sync page.")


def known(key: str):
    if key not in core.index():
        raise HTTPException(404, "No such playlist.")
    return key


def idle():
    if busy():
        raise HTTPException(409, "Still working on the previous task.")


def start(label, work, keys=()):
    """Run one long task at a time in the background. `keys` are the playlists it works on."""
    idle()

    async def run():
        try:
            await work()
        except core.SwimError as error:
            job["error"] = str(error)
        except Exception as error:
            job["error"] = f"Unexpected error: {error!r}"
        job["working"] = []
        if job["error"]:
            log(f"ERROR: {job['error']}")

    job.update(label=label, error="", id=job["id"] + 1, working=list(keys))
    job["task"] = asyncio.create_task(run())
    return {"ok": True}


@app.get("/")
def page():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/state")
async def state():
    connected = core.connected()
    folders, device = {}, {"connected": False}
    if connected:
        try:
            folders = core.managed_folders()
            usage = shutil.disk_usage(core.DEVICE)
            device = {"connected": True, "total": usage.total, "free": usage.free, **core.device_contents()}
        except OSError:
            folders, connected = {}, False  # unplugged or being rewritten while we looked

    playlists = []
    for key, item in core.index().items():
        songs = core.tracks(key)
        try:
            status = core.playlist_status(key, item.get("enabled"), folders) if connected else "unknown"
        except OSError:
            status = "unknown"
        playlists.append({
            "key": key, "name": item["name"], "kind": key.split("-")[0],
            "enabled": bool(item.get("enabled")), "status": status,
            "cover": songs[0].get("cover_url") if songs else None,
            **core.stats(key),
        })

    orphans = len(set(folders) - set(core.index()))
    pending = orphans + sum(p["status"] in ("add", "remove", "update") for p in playlists)
    return {"playlists": playlists, "device": device, "pending": pending,
            "auto_sync": core.settings().get("auto_sync", True),
            "job": {"busy": busy(), "label": job["label"], "error": job["error"], "id": job["id"],
                    "working": job["working"] if busy() else []},
            "log": lines}


@app.get("/api/playlists/{key}")
def playlist(key: str = Depends(known)):
    """Songs in Spotify order, including any not downloaded."""
    fields = ("name", "artist", "album_name", "duration", "cover_url")
    return [{**{f: s.get(f) for f in fields}, "downloaded": core.audio_path(key, s).exists()}
            for s in core.tracks(key)]


class Link(BaseModel):
    url: str


class Toggle(BaseModel):
    value: bool


@app.post("/api/playlists", dependencies=[Depends(from_page)])
async def add(link: Link):
    try:
        url, key = core.clean_url(link.url)
    except core.SwimError as error:
        raise HTTPException(400, str(error))
    return start("Adding from Spotify", lambda: core.refresh(url, log), [key])


@app.post("/api/playlists/{key}/refresh", dependencies=[Depends(from_page)])
async def refresh(key: str = Depends(known)):
    item = core.index()[key]
    return start(f"Updating {item['name']}", lambda: core.refresh(item["url"], log), [key])


@app.post("/api/playlists/{key}/enabled", dependencies=[Depends(from_page)])
async def enabled(toggle: Toggle, key: str = Depends(known)):
    core.set_enabled(key, toggle.value)
    return {"ok": True}


@app.delete("/api/playlists/{key}", dependencies=[Depends(from_page)])
async def delete(key: str = Depends(known)):
    idle()
    core.remove_playlist(key)
    return {"ok": True}


@app.delete("/api/device/{key}", dependencies=[Depends(from_page)])
async def remove_from_device(key: str):
    # The key is only looked up among folders on the player, never used as a path.
    return start("Removing from OpenSwim", lambda: asyncio.to_thread(core.remove_from_device, key, log), [key])


@app.post("/api/settings/auto-sync", dependencies=[Depends(from_page)])
async def auto_sync(toggle: Toggle):
    core.set_setting("auto_sync", toggle.value)
    return {"ok": True}


def sync_job():
    """Sync, marking each playlist as busy while it is being copied or removed."""
    def on_key(key):
        job["working"] = [key]
    return start("Syncing to OpenSwim", lambda: asyncio.to_thread(core.sync, log, on_key))


@app.post("/api/sync", dependencies=[Depends(from_page)])
async def sync():
    return sync_job()


@app.post("/api/eject", dependencies=[Depends(from_page)])
async def eject():
    async def work():
        await asyncio.to_thread(core.eject, log)
        log("Ejected. Safe to unplug.")
    return start("Ejecting", work)


if __name__ == "__main__":
    if not os.environ.get("SWIM_NO_BROWSER"):
        threading.Timer(1.0, webbrowser.open, [f"http://127.0.0.1:{PORT}"]).start()
    idle_exit.update(enabled=True, seen=time.monotonic())
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
