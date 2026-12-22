"""Process-wide Qt signal bus. Every subsystem talks through here."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class EventBus(QObject):
    # playback / library
    trackChanged = Signal(object)            # Track | None
    playbackStateChanged = Signal(object)    # PlaybackState
    positionChanged = Signal(int)            # ms
    queueChanged = Signal(object, int)       # list[Track], active_index
    modeChanged = Signal(str)                # demo | spotify | smtc
    sourceLabelChanged = Signal(str)         # "Up next on Spotify" etc.

    # data
    catalogLoaded = Signal(object)           # list[Album]
    searchResultsReady = Signal(str, object) # query, list[Track] / albums
    artistSongsReady = Signal(str, object)   # artist, list[Track]
    myArtistsReady = Signal(object, str)     # list[Album] artist cards, "top" | "liked"
    playlistsReady = Signal(object)          # list[Album] playlist cards
    cardSongsReady = Signal(str, object, str)  # card id, list[Track], "" | "locked" | "error"
    savedChanged = Signal(str, bool)         # track id, whether it is in Spotify's Liked Songs
    devicesReady = Signal(object)            # list[dict] | None
    updateRequested = Signal(str)            # "check" | "restart"
    updateStatus = Signal(str, str)          # "checking"|"current"|"available"|"ready"|"failed", version
    lyricsChanged = Signal(object)           # LyricDoc | None
    artworkReady = Signal(str)               # url

    # visual
    colorsChanged = Signal(object)           # Palette
    energyChanged = Signal(float)            # 0..1 reactive energy
    beat = Signal(float)                     # 0..1 pulse on beat

    # ui intents
    requestSearch = Signal()
    requestLyrics = Signal()
    requestSettings = Signal()
    requestPlayQueue = Signal()
    showLyricsOverlay = Signal(bool)
    toast = Signal(str)

    # config / auth
    settingsChanged = Signal(dict)
    authChanged = Signal(bool)               # spotify web api connected
    likedChanged = Signal(object)            # list[str]


bus = EventBus()
