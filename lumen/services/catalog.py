"""Curated demo albums with a durable seed and iTunes preview enrichment."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import re
from time import time
import unicodedata
from urllib.parse import urlsplit

import requests
from PySide6.QtCore import QObject, Qt, Signal, Slot

from lumen import config
from lumen.events import bus
from lumen.models import Album, Track, norm_key
from lumen.services import _emit, _submit, _write_json


_ITUNES = "https://itunes.apple.com"
_COVER = "https://is1-ssl.mzstatic.com/image/thumb/"
_CACHE_VERSION = 1
_DAY = 86400
_SEED = (
    ("The Weeknd", "After Hours", "2020", 1499385848,
     "Music125/v4/2b/b9/fe/2bb9fef5-d7f3-8345-25a9-db0e79fde4e4/20UMGIM11048.rgb.jpg",
     (("Alone Again", 250), ("Too Late", 240), ("Hardest To Love", 211),
      ("Scared To Live", 191), ("Snowchild", 247), ("Escape From LA", 356),
      ("Heartless", 198), ("Faith", 283), ("Blinding Lights", 200),
      ("In Your Eyes", 238), ("Save Your Tears", 216), ("Repeat After Me (Interlude)", 196),
      ("After Hours", 361), ("Until I Bleed Out", 190))),
    ("SZA", "SOS", "2022", 1658650093,
     "Music122/v4/62/93/13/6293132e-20ff-67ab-3d1f-96bb6797a6ba/196589564955.jpg",
     (("SOS", 118), ("Kill Bill", 154), ("Seek & Destroy", 204), ("Low", 181),
      ("Love Language", 184), ("Blind", 151), ("Used (feat. Don Toliver)", 147), ("Snooze", 202),
      ("Notice Me", 161), ("Gone Girl", 244), ("Smoking on my Ex Pack", 84),
      ("Ghost in the Machine (feat. Phoebe Bridgers)", 219), ("F2F", 185),
      ("Nobody Gets Me", 181), ("Conceited", 151), ("Special", 159), ("Too Late", 164),
      ("Far", 181), ("Shirt", 182), ("Open Arms (feat. Travis Scott)", 240),
      ("I Hate U", 174), ("Good Days", 278), ("Forgiveless (feat. Ol' Dirty Bastard)", 142))),
    ("Frank Ocean", "Blonde", "2016", 1146195596,
     "Music115/v4/bb/45/68/bb4568f3-68cd-619d-fbcb-4e179916545d/BlondCover-Final.jpg",
     (("Nikes", 314), ("Ivy", 249), ("Pink + White", 185), ("Be Yourself", 87),
      ("Solo", 257), ("Skyline To", 185), ("Self Control", 250), ("Good Guy", 67),
      ("Nights", 307), ("Solo (Reprise)", 79), ("Pretty Sweet", 158), ("Facebook Story", 69),
      ("Close to You", 86), ("White Ferrari", 249), ("Seigfried", 335),
      ("Godspeed", 178), ("Futura Free", 564))),
    ("Brent Faiyaz", "WASTELAND", "2022", 1631016123,
     "Music112/v4/30/1b/30/301b30ef-9bb5-8fbd-6bdc-30552aefd0c6/8DrDvnuaSqqztj1vOGwY_Wasteland-Final6.jpg",
     (("VILLAIN'S THEME", 141), ("LOOSE CHANGE", 226), ("GRAVITY (feat. Tyler, The Creator)", 215),
      ("HEAL YOUR HEART (INTERLUDE)", 75), ("SKIT: EGOMANIAC", 82), ("ALL MINE", 216),
      ("PRICE OF FAME", 379), ("GHETTO GATSBY (feat. Alicia Keys)", 198),
      ("WASTING TIME (feat. Drake & The Neptunes)", 301), ("ROLLING STONE", 162),
      ("FYTB (feat. Joony)", 198), ("SKIT: OBLIVION", 167), ("DEAD MAN WALKING", 247),
      ("ADDICTIONS", 192), ("ROLE MODEL", 194), ("JACKIE BROWN", 169), ("BAD LUCK", 162),
      ("SKIT: WAKE UP CALL", 305), ("ANGEL", 219))),
    ("Giveon", "Give Or Take", "2022", 1627365840,
     "Music221/v4/9a/15/77/9a157761-5d28-9737-1772-56dc04127f15/886449310944.jpg",
     (("Let Me Go", 177), ("Scarred", 178), ("dec 11th", 73), ("This Will Do", 175),
      ("Get To You", 206), ("Tryna Be", 171), ("Make You Mine", 200), ("july 16th", 111),
      ("For Tonight", 192), ("Lost Me", 181), ("Lie Again", 182), ("Another Heartbreak", 249),
      ("At Least We Tried", 213), ("Remind Me", 204), ("Unholy Matrimony", 200))),
    ("Daniel Caesar", "Freudian", "2017", 1799080774,
     "Music211/v4/b6/cd/1a/b6cd1a5b-83af-a1e2-0ad7-ea530fcf2522/859722261219.jpg",
     (("Get You (feat. Kali Uchis)", 278), ("Best Part (feat. H.E.R.)", 210),
      ("Hold Me Down", 231), ("Neu Roses (Transgressor's Song)", 182), ("Loose", 186),
      ("We Find Love", 255), ("Blessed", 241), ("Take Me Away (feat. Syd)", 226),
      ("Transform (feat. Charlotte Day Wilson)", 281), ("Freudian", 602))),
    ("Tyler, The Creator", "IGOR", "2019", 1463409338,
     "Music125/v4/0c/06/05/0c060581-6242-6a2a-a677-20170f2cf8da/886447710180.jpg",
     (("IGOR'S THEME", 201), ("EARFQUAKE", 190), ("I THINK", 212),
      ("EXACTLY WHAT YOU RUN FROM YOU END UP CHASING", 15), ("RUNNING OUT OF TIME", 177),
      ("NEW MAGIC WAND", 195), ("A BOY IS A GUN*", 210), ("PUPPET", 179), ("WHAT'S GOOD", 206),
      ("GONE, GONE / THANK YOU", 375), ("I DON'T LOVE YOU ANYMORE", 161), ("ARE WE STILL FRIENDS?", 265))),
    ("Lana Del Rey", "Born To Die", "2012", 1779781213,
     "Music211/v4/59/10/66/591066ea-3c85-3dfe-ef82-ffdbbcdfc8b9/12UMGIM00033.rgb.jpg",
     (("Born To Die", 286), ("Off To The Races", 300), ("Blue Jeans", 211), ("Video Games", 282),
      ("Diet Mountain Dew", 223), ("National Anthem", 231), ("Dark Paradise", 243), ("Radio", 214),
      ("Carmen", 249), ("Million Dollar Man", 232), ("Summertime Sadness", 265),
      ("This Is What Makes Us Girls", 240))),
    ("Arctic Monkeys", "AM", "2013", 663097964,
     "Music211/v4/69/9c/b5/699cb5d6-115c-ff73-9d26-e57ea4350d72/887828031795.png",
     (("Do I Wanna Know?", 272), ("R U Mine?", 202), ("One for the Road", 206),
      ("Arabella", 207), ("I Want It All", 184), ("No. 1 Party Anthem", 243),
      ("Mad Sounds", 215), ("Fireside", 181), ("Why'd You Only Call Me When You're High?", 161),
      ("Snap Out of It", 193), ("Knee Socks", 258), ("I Wanna Be Yours", 184))),
    ("The Neighbourhood", "I Love You.", "2013", 635016635,
     "Music126/v4/28/71/00/287100fb-5c31-0195-5343-e6b3625886d0/886443969834.jpg",
     (("How", 315), ("Afraid", 251), ("Everybody's Watching Me (Uh Oh)", 238), ("Sweater Weather", 240),
      ("Let It Go", 197), ("Alleyways", 268), ("W.D.Y.W.F.M?", 259), ("Flawless", 246),
      ("Female Robbery", 210), ("Staying Up", 268), ("Float", 261))),
    ("Summer Walker", "Over It", "2019", 1481897598,
     "Music211/v4/b2/44/8b/b2448b3b-e882-d5d3-6042-2477e354e72e/19UMGIM85342.rgb.jpg",
     (("Over It", 131), ("Body", 194), ("Playing Games (Extended Version)", 143),
      ("Drunk Dialing...LODT", 135), ("Come Thru", 181), ("Potential", 173), ("Fun Girl", 110),
      ("Tonight", 177), ("Me", 128), ("Like It", 172), ("Just Might", 206),
      ("Stretch You Out (feat. A Boogie wit da Hoodie)", 143), ("Off of You", 125),
      ("Anna Mae", 138), ("I'll Kill You (feat. Jhené Aiko)", 180), ("Nobody Else", 233),
      ("Playing Games", 144), ("Girls Need Love (Remix)", 222))),
    ("PARTYNEXTDOOR", "PARTYNEXTDOOR 4", "2024", 1742607377,
     "Music221/v4/2a/de/fa/2adefac5-0d69-ca47-da59-94f50f405d52/39740.jpg",
     (("Control", 262), ("Lose My Mind", 184), ("Stuck In My Ways", 180), ("Cheers", 234),
      ("Make It To The Morning", 168), ("No Chill", 265), ("Her Old Friends", 256),
      ("The Retreat", 47), ("For Certain", 220), ("Sorry, But I'm Outside", 239),
      ("Real Woman", 195), ("A Mother's Prayer", 44), ("Family", 233), ("Resentment", 224))),
)


def _words(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c))))


def _match(text: str) -> str:
    return _words(text).replace(" ", "")


def _url(value) -> str:
    if isinstance(value, str):
        try:
            parts = urlsplit(value)
            if parts.scheme == "https" and parts.hostname and parts.username is None:
                return value
        except ValueError:
            pass
    return ""


def _seed_albums() -> list[Album]:
    albums: list[Album] = []
    for artist, title, year, _, cover, songs in _SEED:
        album_id = f"demo-{norm_key(artist, title)}"
        art = f"{_COVER}{cover}/1000x1000bb.jpg"
        tracks = [
            Track(id=f"{album_id}-{number}", title=name, artist=artist, album=title,
                  album_id=album_id, duration_ms=duration * 1000, artwork_url=art,
                  year=year, track_number=number)
            for number, (name, duration) in enumerate(songs, 1)
        ]
        albums.append(Album(album_id, title, artist, year, art, tracks))
    return albums


def _records(endpoint: str, **params) -> list[dict]:
    try:
        response = requests.get(f"{_ITUNES}/{endpoint}", params={"country": "US", **params}, timeout=6)
        response.raise_for_status()
        rows = response.json().get("results")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    except (requests.RequestException, ValueError, AttributeError):
        return []


def _integer(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _enrich(album: Album, known_id: int) -> tuple[Album, bool]:
    def same_album(item):
        name = str(item.get("collectionName") or "")
        return (_match(str(item.get("artistName") or "")) == _match(album.artist)
                and (_match(name) == _match(album.title)
                     or (album.title == "PARTYNEXTDOOR 4" and _match(name) == "partynextdoor4p4")))

    matches = [
        row for row in _records("search", term=f"{album.artist} {album.title}", entity="album", limit=24)
        if same_album(row) and _integer(row.get("trackCount")) == len(album.tracks)
    ]
    preferred = next((row for row in matches if row.get("collectionExplicitness") == "explicit"), None)
    preferred = next((row for row in matches if row.get("collectionId") == known_id), preferred)
    collection_id = _integer(preferred.get("collectionId")) if preferred else known_id
    rows = _records("lookup", id=collection_id or known_id, entity="song")
    if not rows and collection_id != known_id:
        rows = _records("lookup", id=known_id, entity="song")
    metadata = next((row for row in rows if row.get("wrapperType") == "collection" and same_album(row)), None)
    cover = _url((metadata or preferred or {}).get("artworkUrl100"))
    art = cover.replace("100x100bb", "1000x1000bb") if cover else album.artwork_url
    songs = {row.get("trackNumber"): row for row in rows if row.get("kind") == "song"
             and isinstance(row.get("trackNumber"), int)} if metadata else {}

    tracks = []
    for track in album.tracks:
        item = songs.get(track.track_number, {})
        if _match(str(item.get("trackName") or "")) != _match(track.title):
            item = {}
        tracks.append(replace(track, artwork_url=art,
                              duration_ms=_integer(item.get("trackTimeMillis")) or track.duration_ms,
                              preview_url=_url(item.get("previewUrl")) or track.preview_url))
    return replace(album, artwork_url=art, tracks=tracks), len(songs) >= len(album.tracks)


def _cached(seed: list[Album]) -> tuple[list[Album], bool]:
    try:
        if config.CATALOG_CACHE.stat().st_size > 4 * 1024 * 1024:
            return seed, False
        record = json.loads(config.CATALOG_CACHE.read_text(encoding="utf-8"))
        if record["version"] != _CACHE_VERSION:
            return seed, False
        entries = [Album.from_dict(value) for value in record["albums"]]
        index = {album.id: album for album in entries}
        albums = []
        intact = True
        for original in seed:
            candidate = index.get(original.id)
            valid = candidate is not None and [t.id for t in candidate.tracks] == [t.id for t in original.tracks]
            albums.append(candidate if valid else original)
            intact = intact and valid
        ttl = _DAY if record["complete"] else 900
        return albums, intact and 0 <= time() - float(record["saved_at"]) < ttl
    except (OSError, TypeError, KeyError, ValueError, AttributeError, OverflowError):
        return seed, False


class CatalogService(QObject):
    catalogReady = Signal(list)
    _updated = Signal(list, bool, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._albums = _seed_albums()
        self._loading = False
        self._reindex()
        self._updated.connect(self._on_updated, Qt.ConnectionType.QueuedConnection)

    def _reindex(self):
        self._by_id = {album.id: album for album in self._albums}
        self._by_track = {track.id: album for album in self._albums for track in album.tracks}
        self._search = [
            (track, _words(track.title), _words(track.artist), _words(track.album))
            for album in self._albums for track in album.tracks
        ]

    def load(self) -> None:
        if self._loading:
            return
        self._loading = True
        updated = self._updated

        def work():
            albums, fresh = _cached(_seed_albums())
            _emit(updated, albums, fresh, True)
            if fresh:
                return
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="lumen-itunes") as pool:
                enriched = list(pool.map(_enrich, albums, [entry[3] for entry in _SEED]))
            refreshed = [album for album, _ in enriched]
            if any(success for _, success in enriched):
                try:
                    _write_json(config.CATALOG_CACHE, {
                        "version": _CACHE_VERSION, "saved_at": time(),
                        "complete": all(success for _, success in enriched),
                        "albums": [album.to_dict() for album in refreshed],
                    })
                except OSError:
                    pass
            _emit(updated, refreshed, True, False)

        _submit(work)

    @Slot(list, bool, bool)
    def _on_updated(self, albums: list[Album], done: bool, initial: bool) -> None:
        publish = initial or albums != self._albums
        self._albums = albums
        self._loading = not done
        self._reindex()
        if publish:
            self.catalogReady.emit(self.albums())
            bus.catalogLoaded.emit(self.albums())

    def albums(self) -> list[Album]:
        return list(self._albums)

    def search_local(self, query: str, limit: int = 24) -> list[Track]:
        query = _words(query)
        if not query or limit <= 0:
            return []
        tokens = query.split()
        ranked = []
        for track, title, artist, album in self._search:
            if not all(token in f"{title} {artist} {album}" for token in tokens):
                continue
            score = (title == query, title.startswith(query), query in title, artist == query, album == query)
            ranked.append((score, track))
        ranked.sort(key=lambda row: row[0], reverse=True)
        return [track for _, track in ranked[:limit]]

    def album_for_track(self, track: Track | None) -> Album | None:
        if track is None:
            return None
        album = self._by_id.get(track.album_id) or self._by_track.get(track.id)
        if album is not None:
            return album
        return next((album for album in self._albums
                     if _match(album.title) == _match(track.album) and _match(album.artist) == _match(track.artist)), None)
