# Swim Sync

Put Spotify playlists on a **Shokz OpenSwim (4GB)** and swap them in and out, from a simple dark web page that runs on your own Mac.

> **Mac only.** Swim Sync uses macOS tools (Finder-style volumes, `diskutil`, `.app` launcher). It does not work on Windows or Linux.

It uses [spotDL](https://github.com/spotdl/spotify-downloader) to download songs (spotDL finds each song on YouTube), keeps them in a library on your Mac, and copies the playlists you choose onto the player.

## What you need
- A Mac
- A Shokz OpenSwim 4GB and its USB charging cable
- Public Spotify playlists (private playlists do not work)

## Install (one time, about 10 minutes)

Open the **Terminal** app (press `Cmd + Space`, type `Terminal`, press Enter). Then copy and paste each step below, pressing Enter after each one.

**Step 1. Install Homebrew** (skip if you already have it; check with `brew --version`).
Go to https://brew.sh, copy the install command shown there, paste it into Terminal and follow the prompts. When it finishes, run the two "Next steps" commands it prints.

**Step 2. Install the tools Swim Sync needs.**
```
brew install git ffmpeg deno uv
```

**Step 3. Download Swim Sync.**
```
git clone https://github.com/dsoongsdk/swim-sync.git
cd swim-sync
```

**Step 4. Set it up.** Copy all four lines at once:
```
uv venv -p 3.12 .venv
uv pip install -p .venv fastapi uvicorn pytest httpx
uv venv -p 3.12 .venv-spotdl
uv pip install -p .venv-spotdl spotdl==4.6.0
```
You only do steps 1 to 4 once.

## Start the app
In Finder, open the `swim-sync` folder and double-click **Swim Sync** (`Swim Sync.app`). Your browser opens the page at http://127.0.0.1:8765.

- The first time, macOS may ask you to confirm opening it. Choose **Open**. If it is blocked, right-click the app, choose **Open**, then **Open** again.
- Tip: drag **Swim Sync** to your Dock for quick access.
- Prefer a Terminal window? Run `./run.command` from the `swim-sync` folder instead. Closing that window stops the app right away.

## Use it
1. **Plug in the OpenSwim.** It should appear in Finder as `OpenSwim`. Swim Sync shows it in the bottom of the left sidebar.
2. **Add a playlist.** In Spotify, choose Share, then Copy link to playlist. Paste the link in the box on the left and press **Add**. Wait for the songs to download (the first time can take a few minutes).
3. **Put it on the player.** Open the playlist and press **Add to OpenSwim**. With **Sync automatically** on, files copy over about 5 seconds after your last change. With it off, press **Sync**.
4. **Eject.** When the status says it is done, press **Eject**, then unplug the player.

Other things you can do:
- **On OpenSwim** (left sidebar) shows what is on the player. Click a playlist name to minimize it, or press **Remove** to take it off the player (it stays in your library).
- **Update from Spotify** on a playlist page picks up songs added to the Spotify playlist.
- **?** next to the title opens a guide to the OpenSwim buttons.
- Shuffle and folder switching are done with the player's own buttons.

## Stop the app
Close the Swim Sync page. The app quits by itself about 3 minutes later, after any download or sync has finished. To open it again, double-click **Swim Sync**.

To stop it right away, run this in Terminal:
```
pkill -f "swim-sync/.venv/bin/python app.py"
```
(or quit `python` in Activity Monitor).

## Good to know
- Everything lives in the `swim-sync` folder. Downloaded music is in `music/` (MP3, 128k).
- Sync only changes folders it created (they contain a hidden `.swimsync.json`). Your other files on the player are never touched.
- Only **public** Spotify playlists, albums and tracks work. No Spotify login is needed.
- spotDL gets audio from YouTube, so some songs may match imperfectly or fail. Failed songs show dimmed in the playlist. Use this for music you are allowed to download, and follow the rules in your country and Spotify's terms.
- The app only listens on your own computer (127.0.0.1); nothing is exposed to the network.

## Troubleshooting
- **Downloads stop working:** spotDL sometimes needs an update. Run `uv pip install -p .venv-spotdl -U spotdl` in the `swim-sync` folder.
- **The page does not open:** check `swim-sync.log` in the folder, or run `./run.command` to see the errors.
- **"Playlist not available":** the playlist is private. Make it public in Spotify and try again.
- **OpenSwim not detected:** it must be mounted as `/Volumes/OpenSwim`. Unplug it, plug it back in, and make sure it shows in Finder.

## For developers
Run the tests with `.venv/bin/python -m pytest`.
