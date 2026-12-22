"""Spotify Web API and loopback OAuth with PKCE."""
from __future__ import annotations

from base64 import urlsafe_b64encode
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import secrets
from threading import Event, Lock, Thread
from time import monotonic, sleep, time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import requests
from PySide6.QtCore import QObject, Qt, Signal, Slot

from lumen import config
from lumen.events import bus
from lumen.models import Album, Track
from lumen.services import _emit, _submit, _write_json


_ACCOUNTS = "https://accounts.spotify.com"
_API = "https://api.spotify.com/v1"
# Direct connection: environment proxy variables (HTTP_PROXY/HTTPS_PROXY) can block api.spotify.com.
_http = requests.Session()
_http.trust_env = False
_SCOPES = (
    "user-read-playback-state user-modify-playback-state user-read-currently-playing "
    "playlist-read-private playlist-read-collaborative user-library-read user-library-modify user-top-read"
)
_TIMEOUT = 5
_URI = re.compile(r"spotify:track:[A-Za-z0-9]{1,64}\Z")
_CONTEXT = re.compile(r"spotify:(playlist|album|artist):[A-Za-z0-9]{1,64}\Z")


class _OAuthError(Exception):
    pass


class _LoopbackServer(HTTPServer):
    def get_request(self):
        request, address = super().get_request()
        request.settimeout(1)
        return request, address

    def handle_error(self, request, client_address):
        pass


def _await_code(client_id: str, port: int, verifier: str, cancel: Event) -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    redirect = f"http://127.0.0.1:{port}/callback"
    outcome: tuple[str, str] | None = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            nonlocal outcome
            try:
                url = urlsplit(self.path)
                params = parse_qs(url.query, max_num_fields=12)
                received = params.get("state", [])
                valid = (url.path == "/callback" and len(received) == 1
                         and received[0].isascii() and secrets.compare_digest(received[0], state))
            except ValueError:
                valid = False
            if not valid:
                status, message = 400, "Invalid Spotify callback."
            elif params.get("error"):
                outcome = ("error", "")
                status, message = 200, "Spotify sign-in was cancelled. You can close this tab."
            elif len(params.get("code", [])) == 1 and params["code"][0]:
                outcome = ("code", params["code"][0])
                status, message = 200, "Received Spotify authorization. Return to Lumen to finish."
            else:
                status, message = 400, "Missing Spotify authorization code."
            payload = message.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

    try:
        server = _LoopbackServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        raise _OAuthError(f"Could not open the Spotify callback on port {port}.") from exc

    with server:
        server.timeout = 0.25
        params = urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": redirect,
            "scope": _SCOPES, "state": state, "code_challenge_method": "S256", "code_challenge": challenge,
        })
        if cancel.is_set():
            raise _OAuthError("Spotify sign-in was cancelled.")
        if not webbrowser.open(f"{_ACCOUNTS}/authorize?{params}"):
            raise _OAuthError("Could not open the default browser for Spotify sign-in.")
        deadline = monotonic() + 180
        while outcome is None and not cancel.is_set() and monotonic() < deadline:
            server.handle_request()
    if cancel.is_set() or (outcome and outcome[0] == "error"):
        raise _OAuthError("Spotify sign-in was cancelled.")
    if outcome is None:
        raise _OAuthError("Spotify sign-in timed out.")
    return outcome[1], redirect


def _token_request(payload: dict):
    # trust_env=False: ambient HTTP(S)_PROXY env vars must not hijack Spotify traffic.
    return _http.post(f"{_ACCOUNTS}/api/token", data=payload, timeout=_TIMEOUT, allow_redirects=False)


def _token_data(response, client_id: str, previous_refresh: str = "", previous_scope: str = "") -> dict:
    response.raise_for_status()
    data = response.json()
    access = data.get("access_token")
    refresh = data.get("refresh_token") or previous_refresh
    if not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh:
        raise ValueError("Spotify returned invalid tokens")
    return {
        "client_id": client_id, "access_token": access, "refresh_token": refresh,
        "expires_at": time() + max(0, int(data.get("expires_in") or 0)),
        "scope": str(data.get("scope") or previous_scope),
    }


def _load_tokens(client_id: str) -> dict:
    if not client_id:
        return {}
    try:
        if config.TOKEN_FILE.stat().st_size > 65536:
            return {}
        tokens = json.loads(config.TOKEN_FILE.read_text(encoding="utf-8"))
        if (tokens["client_id"] == client_id and isinstance(tokens["refresh_token"], str)
                and tokens["refresh_token"] and isinstance(tokens["access_token"], str)):
            float(tokens["expires_at"])
            return tokens
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        pass
    return {}


def _term(text: str) -> str:
    """Text safe to put inside a quoted search filter."""
    return " ".join(str(text or "").replace('"', " ").split())


def _same_song(item: dict, track: Track) -> bool:
    """Whether a Web API item is the song Windows told us about (which has no Spotify id)."""
    names = [str(a.get("name", "")).casefold() for a in item.get("artists") or []]
    wanted = track.artist.casefold()
    return (str(item.get("name", "")).casefold() == track.title.casefold()
            and any(name and name in wanted for name in names))


def _picture(images) -> str:
    return next((i["url"] for i in images or [] if str(i.get("url")).startswith("https://")), "")


def _card(artist_id, name, picture: str) -> Album | None:
    if not (isinstance(artist_id, str) and artist_id.isascii() and artist_id.isalnum() and name):
        return None
    return Album(id=f"artist-{artist_id}", title=str(name), artist=str(name), artwork_url=picture, source="artist")


def _track(item) -> Track | None:
    try:
        track_id, title = item["id"], item["name"]
        if not isinstance(track_id, str) or not track_id or not isinstance(title, str) or not title:
            return None
        album = item.get("album") or {}
        images = album.get("images") or []
        art = next((image["url"] for image in images if str(image.get("url")).startswith("https://")), "")
        artist = ", ".join(str(a["name"]) for a in item.get("artists", []) if a.get("name"))
        preview = item.get("preview_url") or ""
        return Track(
            id=track_id, title=title, artist=artist, album=album.get("name") or "",
            album_id=album.get("id") or "", duration_ms=max(0, int(item.get("duration_ms") or 0)),
            artwork_url=art, preview_url=preview if str(preview).startswith("https://") else "",
            year=str(album.get("release_date") or "")[:4], track_number=int(item.get("track_number") or 0),
            source="spotify",
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


class SpotifyAPI(QObject):
    authChanged = Signal(bool)
    _login_finished = Signal(int, object, str)
    _auth_lost = Signal(int)
    _search_finished = Signal(int, str, object, str)
    _play_finished = Signal(int, str)
    _artist_finished = Signal(int, str, object)
    _mine_finished = Signal(int, object, str)
    _reply = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = Lock()
        self._refresh_lock = Lock()
        self._generation = 0
        self._client_id = str(config.get("spotify_client_id") or "").strip()
        self._tokens = _load_tokens(self._client_id)
        self._cancel: Event | None = None
        self._uris: dict[tuple[str, str], str] = {}  # songs known by name only, once found
        queued = Qt.ConnectionType.QueuedConnection
        self._login_finished.connect(self._on_login, queued)
        self._auth_lost.connect(self._on_auth_lost, queued)
        self._search_finished.connect(self._on_search, queued)
        self._play_finished.connect(self._on_play, queued)
        self._artist_finished.connect(self._on_artist, queued)
        self._mine_finished.connect(self._on_mine, queued)
        self._reply.connect(self._on_reply, queued)

    def is_authenticated(self) -> bool:
        with self._lock:
            return bool(self._tokens.get("refresh_token"))

    def _announce(self, connected: bool) -> None:
        self.authChanged.emit(connected)
        bus.authChanged.emit(connected)

    def _cancel_login(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self._cancel = None

    def set_client_id(self, client_id: str) -> None:
        client_id = (client_id or "").strip()
        if client_id == self._client_id:
            return
        self._cancel_login()
        with self._lock:
            self._generation += 1
            self._client_id = client_id
            self._tokens = _load_tokens(client_id)
        self._announce(self.is_authenticated())

    def login(self) -> None:
        if self._cancel is not None:
            return
        client_id = self._client_id
        if not client_id:
            bus.toast.emit("Set your Spotify client ID in Settings to connect.")
            self._announce(False)
            return
        try:
            port = int(config.get("spotify_redirect_port"))
            if not 1 <= port <= 65535:
                raise ValueError
        except (ValueError, TypeError, OverflowError):
            bus.toast.emit("Spotify's callback port is invalid.")
            self._announce(self.is_authenticated())
            return
        generation = self._generation
        finished = self._login_finished
        cancel = self._cancel = Event()

        def work():
            try:
                verifier = secrets.token_urlsafe(64)
                code, redirect = _await_code(client_id, port, verifier, cancel)
                if cancel.is_set():
                    return
                response = _token_request({
                    "grant_type": "authorization_code", "client_id": client_id,
                    "code": code, "redirect_uri": redirect, "code_verifier": verifier,
                })
                tokens = _token_data(response, client_id)
                _emit(finished, generation, tokens, "")
            except _OAuthError as exc:
                _emit(finished, generation, {}, str(exc))
            except (requests.RequestException, AttributeError, OSError, ValueError, TypeError):
                _emit(finished, generation, {}, "Spotify sign-in failed. Check the client ID and redirect URI.")

        Thread(target=work, name="lumen-spotify-login", daemon=True).start()

    @Slot(int, object, str)
    def _on_login(self, generation: int, tokens: dict, message: str) -> None:
        if generation != self._generation:
            return
        self._cancel = None
        if tokens:
            with self._lock:
                self._generation += 1
                self._tokens = tokens
                try:
                    _write_json(config.TOKEN_FILE, tokens, sync=True)
                except OSError:
                    message = "Spotify connected, but the sign-in could not be saved."
        self._announce(self.is_authenticated())
        if message:
            bus.toast.emit(message)

    def logout(self) -> None:
        self._cancel_login()
        with self._lock:
            self._generation += 1
            self._tokens = {}
            try:
                config.TOKEN_FILE.unlink(missing_ok=True)
            except OSError:
                error = True
            else:
                error = False
        self._announce(False)
        if error:
            bus.toast.emit("Spotify disconnected, but the saved sign-in could not be removed.")

    def shutdown(self) -> None:
        self._cancel_login()
        with self._lock:
            self._generation += 1

    def _access_token(self, generation: int, rejected: str = "", *, force: bool = False) -> str:
        with self._refresh_lock:
            with self._lock:
                if generation != self._generation or not self._tokens:
                    return ""
                tokens = self._tokens.copy()
            access = tokens["access_token"]
            if not force and access and access != rejected and float(tokens["expires_at"]) > time() + 30:
                return access
            try:
                response = _token_request({
                    "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                    "client_id": tokens["client_id"],
                })
                if response.status_code == 400 and response.json().get("error") == "invalid_grant":
                    _emit(self._auth_lost, generation)
                    return ""
                updated = _token_data(response, tokens["client_id"], tokens["refresh_token"],
                                      tokens.get("scope", ""))
            except (requests.RequestException, AttributeError, ValueError, TypeError, OverflowError):
                return ""
            with self._lock:
                if generation != self._generation:
                    return ""
                self._tokens = updated
                try:
                    _write_json(config.TOKEN_FILE, updated, sync=True)
                except OSError:
                    pass
            return updated["access_token"]

    @Slot(int)
    def _on_auth_lost(self, generation: int) -> None:
        if generation == self._generation:
            self.logout()
            bus.toast.emit("Your Spotify sign-in expired. Connect again in Settings.")

    def refresh(self) -> bool:
        if not self.is_authenticated():
            return False
        generation = self._generation
        _submit(lambda: self._access_token(generation, force=True))
        return True

    def _request(self, generation: int, method: str, path: str, **kwargs):
        token = self._access_token(generation)
        for attempt in range(2):
            if not token or generation != self._generation:
                return None
            response = _http.request(
                method, f"{_API}/{path}", headers={"Authorization": f"Bearer {token}"},
                timeout=_TIMEOUT, allow_redirects=False, **kwargs,
            )
            if response.status_code != 401:
                return response
            if attempt == 0:
                token = self._access_token(generation, rejected=token)
        return None

    def search(self, query: str, limit: int = 20) -> None:
        text = query.strip()
        limit = max(0, min(50, int(limit)))
        if not text or not limit:
            bus.searchResultsReady.emit(query, [])
            return
        if not self.is_authenticated():
            bus.searchResultsReady.emit(query, [])
            bus.toast.emit("Connect Spotify in Settings to search Spotify.")
            return
        generation = self._generation
        finished = self._search_finished

        def work():
            tracks = []
            message = ""
            try:
                # Spotify development-mode apps can request at most 10 items per page.
                for offset in range(0, limit, 10):
                    response = self._request(generation, "GET", "search", params={
                        "q": text, "type": "track", "limit": min(10, limit - offset), "offset": offset,
                    })
                    if response is None:
                        message = "Could not refresh your Spotify sign-in."
                        break
                    if response.status_code == 429:
                        message = "Spotify search rate limit reached. Try again shortly."
                        break
                    response.raise_for_status()
                    page = response.json().get("tracks") or {}
                    tracks.extend(track for item in page.get("items", []) if (track := _track(item)) is not None)
                    if not page.get("next"):
                        break
            except (requests.RequestException, AttributeError, TypeError, ValueError):
                message = "Spotify search is unavailable right now."
            _emit(finished, generation, query, tracks[:limit], message)

        _submit(work)

    @Slot(int, str, object, str)
    def _on_search(self, generation: int, query: str, tracks: list[Track], message: str) -> None:
        if generation == self._generation:
            bus.searchResultsReady.emit(query, tracks)
            if message:
                bus.toast.emit(message)

    def my_artists(self) -> None:
        """The artists this person listens to; answers on ``bus.myArtistsReady``."""
        if not self.is_authenticated():
            return
        generation = self._generation
        finished = self._mine_finished

        def work():
            cards, source = [], "top"
            try:
                cards = self._top_artists(generation)
                if not cards:  # sign-ins made before Lumen asked for user-top-read
                    cards, source = self._liked_artists(generation), "liked"
            except (requests.RequestException, AttributeError, KeyError, TypeError, ValueError):
                pass
            _emit(finished, generation, cards, source)

        _submit(work)

    def _json(self, generation: int, path: str, **params) -> dict:
        response = self._request(generation, "GET", path, params=params or None)
        return response.json() if response is not None and response.status_code == 200 else {}

    def _top_artists(self, generation: int) -> list[Album]:
        items = self._json(generation, "me/top/artists", limit=20, time_range="medium_term").get("items") or []
        cards = (_card(item.get("id"), item.get("name"), _picture(item.get("images"))) for item in items)
        return [card for card in cards if card]

    def _liked_artists(self, generation: int) -> list[Album]:
        """Rank artists by how many liked songs they have; newer likes win ties."""
        count, names, covers = {}, {}, {}
        for offset in (0, 50, 100, 150):
            rows = self._json(generation, "me/tracks", limit=50, offset=offset).get("items") or []
            for row in rows:
                track = row.get("track") or {}
                lead = (track.get("artists") or [{}])[0]
                if lead.get("id"):
                    count[lead["id"]] = count.get(lead["id"], 0) + 1
                    names[lead["id"]] = lead.get("name")
                    covers.setdefault(lead["id"], _picture((track.get("album") or {}).get("images")))
            if len(rows) < 50:
                break
        cards = []
        for artist_id in sorted(count, key=count.get, reverse=True)[:15]:
            if card := _card(artist_id, names[artist_id], covers[artist_id]):
                detail = self._json(generation, f"artists/{artist_id}")
                card.artwork_url = _picture(detail.get("images")) or card.artwork_url
                cards.append(card)
        return cards

    @Slot(int, object, str)
    def _on_mine(self, generation: int, cards: list[Album], source: str) -> None:
        if generation == self._generation:
            bus.myArtistsReady.emit(cards, source)

    def artist_songs(self, artist: str) -> None:
        """Look up more songs by ``artist``; answers on ``bus.artistSongsReady``."""
        name = _term(artist)
        if not name or not self.is_authenticated():
            return
        generation = self._generation
        finished = self._artist_finished

        def work():
            tracks, seen = [], set()
            wanted = f", {name.casefold()}, "
            try:
                # A plain name search: the artist: filter returns only half a page to development apps.
                for offset in (0, 10, 20, 30):
                    response = self._request(generation, "GET", "search", params={
                        "q": name, "type": "track", "limit": 10, "offset": offset,
                    })
                    if response is None or response.status_code != 200:
                        break
                    items = (response.json().get("tracks") or {}).get("items") or []
                    for item in items:
                        track = _track(item)
                        if (track is not None and wanted in f", {track.artist.casefold()}, "
                                and track.title.casefold() not in seen):
                            seen.add(track.title.casefold())
                            tracks.append(track)
                    if not items:
                        break
            except (requests.RequestException, AttributeError, TypeError, ValueError):
                pass  # the list simply stays as it was
            # The artist's own songs first, then the ones they guest on.
            tracks.sort(key=lambda track: not track.artist.casefold().startswith(name.casefold()))
            _emit(finished, generation, artist, tracks)

        _submit(work)

    @Slot(int, str, object)
    def _on_artist(self, generation: int, artist: str, tracks: list[Track]) -> None:
        if generation == self._generation:
            bus.artistSongsReady.emit(artist, tracks)

    def play_uri(self, uri: str, then=()) -> bool:
        """Return whether a valid request was queued, not whether Spotify played it.

        ``then`` lists the track URIs that should follow.
        """
        if not isinstance(uri, str) or not _URI.fullmatch(uri) or not self.is_authenticated():
            return False
        uris = [uri, *(item for item in then if _URI.fullmatch(item))][:50]
        self._start(lambda generation: {"uris": uris})
        return True

    def play_match(self, title: str, artist: str, album: str = "") -> bool:
        """Find a song known only by name and play it, carrying on through its album."""
        name, by = _term(title), _term(artist)
        if not name or not self.is_authenticated():
            return False

        def find(generation: int):
            response = self._request(generation, "GET", "search", params={
                "q": f'track:"{name}" artist:"{by}"', "type": "track", "limit": 10,
            })
            if response is None or response.status_code != 200:
                return None
            try:
                items = (response.json().get("tracks") or {}).get("items") or []
            except (AttributeError, ValueError):
                return None
            hits = [item for item in items if _track(item) is not None]
            if not hits:
                return None

            def on_album(item) -> bool:
                return str((item.get("album") or {}).get("name", "")).casefold() == str(album).casefold()

            hit = next((item for item in hits if on_album(item)), hits[0])
            uri = f"spotify:track:{hit['id']}"
            context = (hit.get("album") or {}).get("uri")
            if context and on_album(hit):
                return {"context_uri": context, "offset": {"uri": uri}}
            return {"uris": [uri]}

        self._start(find)
        return True

    def _start(self, build) -> None:
        """Send ``build(generation)`` as the body of a play request on a usable device."""
        generation = self._generation
        finished = self._play_finished

        def pick_device() -> str:
            return self._pick_device(generation)

        def work():
            try:
                # An idle Spotify desktop has a Connect device but no active one;
                # PUT /me/player/play then 404s unless device_id is supplied.
                device = pick_device()
                if not device:
                    try:
                        from lumen.services.launcher import ensure_spotify_running

                        ensure_spotify_running(hidden=True)
                    except Exception:
                        pass
                    for _ in range(8):
                        if generation != self._generation:
                            return
                        sleep(0.6)
                        device = pick_device()
                        if device:
                            break
                if not device:
                    message = "No Spotify device available yet. Open the Spotify app once, then try again."
                elif (body := build(generation)) is None:
                    message = "Could not find that song on Spotify."
                else:
                    response = self._request(
                        generation, "PUT", "me/player/play", params={"device_id": device}, json=body,
                    )
                    if response is None:
                        message = "Could not refresh your Spotify sign-in."
                    elif response.status_code == 403:
                        message = "Spotify playback requires Premium and an authorized app."
                    elif response.status_code == 404:
                        message = "No active Spotify device. Open Spotify and try again."
                    elif not 200 <= response.status_code < 300:
                        message = "Spotify could not start playback."
                    else:
                        message = ""
            except requests.RequestException:
                message = "Could not reach Spotify for playback."
            if message:
                _emit(finished, generation, message)

        _submit(work)

    @Slot(int, str)
    def _on_play(self, generation: int, message: str) -> None:
        if generation == self._generation:
            bus.toast.emit(message)

    # ---- library, playlists, queue and devices -------------------------------------------

    def run(self, work) -> None:
        """Run ``work(generation)`` off the UI thread; anything callable it returns runs back on it."""
        generation = self._generation
        reply = self._reply

        def job():
            try:
                done = work(generation)
            except (requests.RequestException, AttributeError, IndexError, KeyError, TypeError,
                    ValueError, OSError):
                done = None
            if done:
                _emit(reply, generation, done)

        _submit(job)

    @Slot(int, object)
    def _on_reply(self, generation: int, done) -> None:
        if generation == self._generation:
            done()

    def has_scope(self, name: str) -> bool:
        with self._lock:
            return name in str(self._tokens.get("scope", "")).split()

    def call(self, generation: int, method: str, path: str, **kwargs) -> int:
        """One request from a worker thread; returns the status, 0 if it never got there."""
        try:
            response = self._request(generation, method, path, **kwargs)
        except requests.RequestException:
            return 0
        return response.status_code if response is not None else 0

    def read(self, generation: int, path: str, **params):
        """A GET from a worker thread: the JSON, or None if it failed (offline included)."""
        try:
            response = self._request(generation, "GET", path, params=params or None)
            if response is None or response.status_code not in (200, 204):
                return None
            return response.json() if response.status_code == 200 else {}
        except (requests.RequestException, ValueError):
            return None

    def _pick_device(self, generation: int) -> str:
        """The device to start playing on: the active one, else this computer."""
        data = self.read(generation, "me/player/devices") or {}
        usable = [d for d in data.get("devices") or [] if isinstance(d, dict) and d.get("id")
                  and d.get("is_restricted") is not True]
        for device in usable:
            if device.get("is_active"):
                return str(device["id"])
        for device in usable:
            if str(device.get("type", "")).lower() == "computer":
                return str(device["id"])
        return str(usable[0]["id"]) if usable else ""

    def _uri_for(self, generation: int, track: Track) -> str:
        if track.source == "spotify" and _URI.fullmatch(f"spotify:track:{track.id}"):
            return f"spotify:track:{track.id}"
        key = (track.title.casefold(), track.artist.casefold())
        if key in self._uris:
            return self._uris[key]
        # What is playing now is the exact answer; otherwise search for it by name.
        item = (self.read(generation, "me/player/currently-playing") or {}).get("item") or {}
        if not _same_song(item, track):
            data = self.read(generation, "search", q=f'track:"{_term(track.title)}" artist:"{_term(track.artist)}"',
                             type="track", limit=10) or {}
            items = (data.get("tracks") or {}).get("items") or []
            item = next((row for row in items if _same_song(row, track)), {})
        uri = str(item.get("uri") or "")
        if not _URI.fullmatch(uri):
            return ""
        self._uris[key] = uri
        return uri

    def check_saved(self, track: Track) -> None:
        """Is ``track`` in Liked Songs? Answers on ``bus.savedChanged``."""
        if track is None or not self.is_authenticated():
            return

        def work(generation):
            uri = self._uri_for(generation, track)
            found = uri and self.read(generation, "me/library/contains", uris=uri)
            if not found:
                return None
            saved = bool(found[0])
            return lambda: bus.savedChanged.emit(track.id, saved)

        self.run(work)

    def set_saved(self, track: Track, saved: bool) -> None:
        def work(generation):
            uri = self._uri_for(generation, track)
            status = uri and self.call(generation, "PUT" if saved else "DELETE", "me/library", params={"uris": uri})
            if status and 200 <= status < 300:
                return lambda: (bus.savedChanged.emit(track.id, saved),
                                bus.toast.emit("Added to Liked Songs" if saved else "Removed from Liked Songs"))
            return lambda: (bus.savedChanged.emit(track.id, not saved),
                            bus.toast.emit("Spotify could not update your Liked Songs."))

        self.run(work)

    def add_to_queue(self, track: Track) -> None:
        def work(generation):
            uri = self._uri_for(generation, track)
            if not uri:
                return lambda: bus.toast.emit("Could not find that song on Spotify.")
            status = self.call(generation, "POST", "me/player/queue", params={"uri": uri})
            if status == 404 and (device := self._pick_device(generation)):  # Spotify is sitting idle
                status = self.call(generation, "POST", "me/player/queue", params={"uri": uri, "device_id": device})
            message = (f"Added to queue: {track.title}" if 200 <= status < 300 else
                       "Adding to the queue needs Spotify Premium." if status == 403 else
                       "Start playing something first, then add to the queue." if status == 404 else
                       "Spotify could not add that to the queue.")
            return lambda: bus.toast.emit(message)

        self.run(work)

    def play_context(self, uri: str, offset: str = "") -> bool:
        """Play a playlist (or album), from ``offset`` if given, carrying on through it."""
        if not _CONTEXT.fullmatch(uri or "") or not self.is_authenticated():
            return False
        body = {"context_uri": uri}
        if _URI.fullmatch(offset or ""):
            body["offset"] = {"uri": offset}
        self._start(lambda generation: body)
        return True

    def my_playlists(self) -> None:
        """Liked Songs and this person's playlists; answers on ``bus.playlistsReady``."""
        if not self.is_authenticated():
            return

        def work(generation):
            me = (self.read(generation, "me") or {}).get("id")
            cards = [Album(id="liked-songs", title="Liked Songs", artist="Your library", source="liked")]
            complete = False
            for offset in (0, 50):
                page = self.read(generation, "me/playlists", limit=50, offset=offset)
                if page is None:
                    break
                complete = True
                for item in page.get("items") or []:
                    key = str((item or {}).get("id") or "")
                    if not (key.isascii() and key.isalnum() and item.get("name")):
                        continue
                    owner = item.get("owner") or {}
                    # Spotify only lists the songs of playlists you own or help edit.
                    mine = owner.get("id") == me or item.get("collaborative")
                    cards.append(Album(id=f"playlist-{key}", title=str(item["name"]),
                                       artist=str(owner.get("display_name") or "Spotify"),
                                       artwork_url=_picture(item.get("images")),
                                       source="playlist" if mine else "playlist-locked"))
                if not page.get("next"):
                    break
            if not complete:
                return lambda: (bus.playlistsReady.emit([]),
                                bus.toast.emit("Spotify did not send your playlists. Try again shortly."))
            return lambda: bus.playlistsReady.emit(cards)

        self.run(work)

    def card_songs(self, card: Album) -> None:
        """The songs of a playlist card; answers on ``bus.cardSongsReady``."""
        if card.source == "playlist-locked":
            bus.cardSongsReady.emit(card.id, [], "locked")
            return
        if card.source == "liked":
            path = "me/tracks"
        else:
            path = f"playlists/{card.id.removeprefix('playlist-')}/items"

        def work(generation):
            tracks, problem = [], ""
            for offset in (0, 50, 100, 150):
                try:
                    response = self._request(generation, "GET", path, params={"limit": 50, "offset": offset})
                    status = response.status_code if response is not None else 0
                    page = response.json() if status == 200 else None
                except (requests.RequestException, ValueError):
                    status, page = 0, None
                if page is None:
                    problem = "" if tracks else "locked" if status == 403 else "error"
                    break
                for row in page.get("items") or []:
                    item = (row or {}).get("item") or (row or {}).get("track") or {}
                    if item.get("type", "track") == "track" and (track := _track(item)) is not None:
                        tracks.append(track)
                if not page.get("next"):
                    break
            return lambda: bus.cardSongsReady.emit(card.id, tracks, problem)

        self.run(work)

    def devices(self) -> None:
        """Where Spotify can play; answers on ``bus.devicesReady``."""
        if not self.is_authenticated():
            return

        def work(generation):
            data = self.read(generation, "me/player/devices")
            found = None if data is None else [
                {"id": str(d["id"]), "name": str(d.get("name") or "Device"), "type": str(d.get("type") or ""),
                 "active": bool(d.get("is_active"))}
                for d in data.get("devices") or []
                if isinstance(d, dict) and d.get("id") and d.get("is_restricted") is not True]
            return lambda: bus.devicesReady.emit(found)

        self.run(work)
