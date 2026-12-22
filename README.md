# Lumen

A Spotify front end for Windows with an album shelf, synced lyrics, a mini player and lights that move with the music.

[**Download Lumen.exe**](https://github.com/errorloading42-svg/lumen/releases/latest/download/Lumen.exe) (Windows 10 or 11, about 70 MB, no installer)

![Lumen playing a song, with the artist shelf under a large clock and sound bars along the bottom](docs/images/main.png)

The artists, songs and cover art in these pictures are made up for the screenshots.

Lumen sits on top of the Spotify desktop app. Spotify keeps doing the playing, and Lumen gives you something nicer to look at while it does.

## Getting it running

1. Download `Lumen.exe` and put it somewhere you can write to, such as a folder in Documents.
2. Double-click it. Windows will probably say it "protected your PC", because the file is not code-signed. Choose **More info**, then **Run anyway**. The first start of each version takes a few seconds while it unpacks into `%LOCALAPPDATA%\Lumen`; after that it opens straight away.
3. Play something in Spotify.

That is enough to follow what is playing and control it, with lyrics, the sound bars and the mini player. For your own artists, playlists, Liked Songs, search and the queue, connect your Spotify account as well.

## Connecting your Spotify account

Spotify asks each person to register their own developer app. It takes a few minutes, and Spotify requires the owner of that app to have Premium.

1. Open the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and create an app. Tick **Web API**.
2. Add this redirect URI exactly, then save: `http://127.0.0.1:8890/callback`
3. Copy the app's Client ID.
4. In Lumen, open Settings (the gear), paste it under **Spotify Web API** and press **Save & Connect**. Your browser opens so you can approve it.

Lumen uses the PKCE sign-in, so there is no client secret. The Client ID and your sign-in token stay on your computer in `%APPDATA%\Lumen`.

## What it does

**Shelf.** The artists you play most, or your playlists with Liked Songs first. Drag it, scroll it or use the arrow keys. Double-click a playlist to play it.

![The shelf switched to playlists, with the songs of the selected one listed on the left](docs/images/playlists.png)

**Songs.** The list on the left shows more from whoever is playing. Rest the pointer on the list button to see it without opening it. Right-click any song to play it, add it to the queue or save it.

![The list of songs by the current artist, popped up over the player](docs/images/hover-list.png)

**Mini player.** Press `M` for a small player that stays on top of other windows.

![The mini player](docs/images/mini-player.png)

**The rest**

- Lyrics that scroll in time with the song, from [LRCLIB](https://lrclib.net).
- Sound bars and a glow around the cover that follow whatever your PC is playing. Each has its own switch.
- The current album cover, blurred, as the app's background. Your desktop wallpaper is left alone.
- A glow around the edges of your screen in the colours of the album.
- A device button that moves playback to your phone, speaker or TV.
- Full screen or a rounded, borderless window.
- Search, a heart that saves to Liked Songs, a tray icon, and an option to start with Windows.

Closing Lumen also closes Spotify. Minimise it if you want both to carry on.

## Updates

Lumen checks this repository for a new release when it starts and every six hours after that. It downloads the new `Lumen.exe`, checks it against the SHA-256 that GitHub publishes, and swaps it in when you close the app. You can also restart straight away from the tray menu or Settings, or turn automatic updates off.

## Privacy

There is no account, server or telemetry of Lumen's own. It talks to:

| Service | What for |
| --- | --- |
| Spotify | Signing in, your library and playback |
| LRCLIB | Finding lyrics, using the song's title, artist, album and length |
| Apple iTunes Search | Artwork and previews for the built-in demo albums |
| GitHub | Looking for updates |

The sound bars read your PC's audio output as it plays. Nothing is recorded or sent anywhere.

## Keyboard

| Key | Action |
| --- | --- |
| `Space` | Play or pause |
| `←` `→` | Move along the shelf |
| `Enter` | Play the selected item |
| `/` or `Ctrl+F` | Search |
| `L` | Lyrics |
| `S` | Settings |
| `M` | Mini player and back |
| `F` or `F11` | Full screen or window |
| `Esc` | Close whatever is open |

## If something is off

- **Lumen shows demo albums.** Nothing is playing in Spotify, or the source is set to Demo. Settings, then **Auto**.
- **Queue or device switching does nothing.** Both need Spotify Premium.
- **A playlist lists no songs.** Spotify only lists songs for playlists you own or help edit. The others still play.
- **Saving songs fails after an update.** Press **Disconnect** in Settings and connect again so Spotify can grant the permission.
- **Anything else.** `%APPDATA%\Lumen\lumen.log` records errors. Please [open an issue](https://github.com/errorloading42-svg/lumen/issues) and include the relevant lines, after removing anything personal.

To remove Lumen, turn off **Run in background at login**, then delete the exe and the `Lumen` folders in `%APPDATA%` and `%LOCALAPPDATA%`.

## Running from source

You need Python 3.12.

```powershell
python -m pip install -r requirements.txt
python run.py
```

Tests, using a throwaway settings folder:

```powershell
$env:APPDATA = "$env:TEMP\lumen-tests"
python -m pytest -q tests
```

Building the exe:

```powershell
python -m pip install pyinstaller
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

The result is `dist\Lumen.exe`: a small launcher (`packaging/Launcher.cs`) with the app zipped inside it. The code is in `lumen/`: `services/` talks to Spotify, Windows and the web, `ui/` draws the app, and `overlays/` holds the edge light and tray icon.

Pushing a tag such as `v1.0.1` (matching `__version__` in `lumen/__init__.py`) makes GitHub build the exe and publish the release.

## Licence

[MIT](LICENSE). Lumen is an independent project and is not affiliated with or endorsed by Spotify. Spotify is a trademark of Spotify AB.
