"""Frameless listening room; services publish state and widgets publish intent."""
from __future__ import annotations

from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (QColor, QGuiApplication, QKeySequence, QLinearGradient,
                           QPainter, QPen, QPixmap, QRadialGradient, QShortcut)
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMenu, QWidget

from lumen import config
from lumen.events import bus
from lumen.models import DEFAULT_PALETTE
from lumen.services import my_artists, recent
from lumen.services.catalog import CatalogService
from lumen.services.lyrics import LyricsService
from lumen.theme import INK, INK_DIM, ui_font
from . import ensure_canvas_fonts
from .clock import ClockWidget
from .coverflow import Coverflow
from .glass import (IconButton, backdrop_art, blurred_art, draw_art, eyebrow, label, paint_glass_panel, round_window,
                    tint)
from .lyrics_view import LyricsOverlay
from .intro import Intro
from .mini_player import MiniPlayer
from .native import native_corners, round_native
from .player_bar import PlayerBar
from .queue_panel import QueuePanel
from .search_overlay import SearchOverlay
from .settings_panel import SettingsPanel
from .visualizer import Bounce


_RADIUS = 22  # corners of the window when it is not full screen
_MENU_STYLE = """
QMenu{background:#211f23;color:#f4ece2;border:1px solid #4a4349;border-radius:10px;padding:6px;}
QMenu::item{padding:7px 26px 7px 26px;border-radius:6px;}
QMenu::item:selected{background:#3a3338;}
QMenu::item:disabled{color:#8b8389;}
QMenu::separator{height:1px;background:#453f45;margin:5px 8px;}
"""


class _Chrome(QWidget):
    """The window buttons. Tucked behind three dots full screen; always there in a window."""

    def __init__(self, window):
        super().__init__(window)
        self._windowed = False
        self.settings, self.small, self.minimise, self.maximise, self.close_button = self._buttons = [
            IconButton(icon, title, self) for icon, title in (
                ("gear", "Settings"), ("mini", "Mini player"), ("minimize", "Minimize"), ("maximize", "Maximize"),
                ("close", "Close Lumen and Spotify"))]
        self.settings.clicked.connect(window.open_settings)
        self.small.clicked.connect(window.show_mini)
        self.minimise.clicked.connect(window.showMinimized)
        self.maximise.clicked.connect(window.toggle_maximised)
        self.close_button.clicked.connect(window.close)
        self.set_windowed(False)

    def set_windowed(self, windowed):
        self._windowed = windowed
        shown = [b for b in self._buttons if windowed or b is not self.maximise]
        for i, button in enumerate(shown):
            button.setGeometry(4+i*34, 3, 32, 32)
        self.setFixedSize(8+len(shown)*34, 39)
        self._reveal(windowed or self.underMouse())

    def _reveal(self, value):
        for button in self._buttons:
            button.setVisible(value and (self._windowed or button is not self.maximise))
        self.update()

    def enterEvent(self, event):
        self._reveal(True)

    def leaveEvent(self, event):
        self._reveal(self._windowed)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.underMouse():
            paint_glass_panel(p, self.rect(), 15)
        elif not self._windowed:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint(INK, 122))
            for x in (self.width()-27, self.width()-21, self.width()-15):
                p.drawEllipse(QPointF(x, 17), 1.4, 1.4)
        p.end()


class _Grip(QWidget):
    """An invisible strip along an edge or corner that resizes the window."""

    def __init__(self, window, edges, cursor):
        super().__init__(window)
        self.edges = edges
        self.setCursor(cursor)
        self.hide()

    def mousePressEvent(self, event):
        handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and handle:
            handle.startSystemResize(self.edges)


class _Backing(QWidget):
    """Glass behind the queue when it floats over the canvas on narrow screens."""

    def paintEvent(self, event):
        p = QPainter(self)
        paint_glass_panel(p, self.rect(), 20)
        p.end()


class _Flyout(QWidget):
    """The artist's songs, floating above the list button while the pointer is there."""

    entered = Signal()
    left = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.songs = QueuePanel(self)
        self.songs.collapsible = False
        self.songs.title = "Songs by artist"
        self.hide()

    def resizeEvent(self, event):
        self.songs.setGeometry(10, 8, self.width()-20, self.height()-16)

    def enterEvent(self, event):
        self.entered.emit()

    def leaveEvent(self, event):
        self.left.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        paint_glass_panel(p, self.rect(), 20)
        p.end()


class _Scrim(QWidget):
    dismissed = Signal()

    def mousePressEvent(self, event):
        self.dismissed.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(4, 4, 7, 163))
        radius = self.window().corner_radius()
        if radius:
            round_window(p, self.rect(), radius)
        p.end()


class MainWindow(QWidget):
    quitRequested = Signal()
    hideRequested = Signal()

    def __init__(self, controller, parent=None):
        windowed = not config.get_settings().get("fullscreen", True)
        super().__init__(parent, self._flags(windowed))
        self.windowed = windowed
        self._set_see_through(windowed)  # Windows 10 only: its rounded corners need it
        self._press = None
        self._closing = False
        ensure_canvas_fonts()
        self.setWindowTitle("Lumen")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.controller = controller
        self.catalog = CatalogService(self)
        self.lyrics_service = LyricsService(self)
        self._api = None
        self._settings = config.get_settings()
        self._palette = DEFAULT_PALETTE
        self._state = controller.state()
        self._track = self._state.track
        self._lyrics_key = None
        self._albums, self._visible_queue = [], []
        self._recent = recent.load()
        self._artists = []  # cards for the artists this person listens to
        self._shelf = "artists"  # or "playlists"
        self._playlists, self._card_tracks, self._cards_asked = [], {}, set()
        self._list_card = self._pinned_card = self._wanted_card = None  # playlist behind the list
        self._devices_wanted = False
        self._menu = None
        self._artist_songs, self._asked = {}, set()
        self._browsing = None  # the shelf card whose songs are listed, if not the playing one
        self._pinned = None  # the list a song was picked from: (rows, subtitle)
        self._pin_row, self._pin_until = -1, 0.
        self._play_when_ready = self._wanted = ""
        self._liked_hint = False
        self._fetch_timer = QTimer(self, interval=350, singleShot=True)  # let the shelf stop moving
        self._fetch_timer.timeout.connect(lambda: self._fetch(self._wanted))
        self._card_timer = QTimer(self, interval=350, singleShot=True)
        self._card_timer.timeout.connect(lambda: self._fetch_card(self._wanted_card))
        self._idle = not self._state.is_playing
        self._list_key = None
        self._idle_timer = QTimer(self, interval=1500, singleShot=True)
        self._idle_timer.timeout.connect(self._go_idle)
        self._queue_enabled = True
        self._compact_queue = False
        self._back_item = self._back = self._old_back = None
        self._fade_amount = 1.
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(420)
        self._fade.setStartValue(0.)
        self._fade.setEndValue(1.)
        self._fade.valueChanged.connect(self._blend)
        self._fade.finished.connect(self._drop_old)
        self._source_label = "Spotify app" if controller.current_mode() == "smtc" else "Lumen library"
        self.clock = ClockWidget(self)
        self.mini = None
        self.coverflow = Coverflow(self)
        self.bounce = Bounce(self)
        self._backdrop = self._backdrop_key = None
        self._layers = {}  # covers already scaled to the window, see _layer
        self.queue_panel = QueuePanel(self)
        self._queue_back = _Backing(self)
        self._queue_back.stackUnder(self.queue_panel)
        self._queue_back.hide()
        self.player_bar = PlayerBar(self)
        self._flyout = _Flyout(self)
        self._flyout_name = ""
        self._flyout_open = QTimer(self, interval=220, singleShot=True)
        self._flyout_close = QTimer(self, interval=350, singleShot=True)
        self._flyout_open.timeout.connect(self._show_flyout)
        self._flyout_close.timeout.connect(self._hide_flyout)
        list_button = self.player_bar.button("queue")
        list_button.setToolTip("")  # the pop-up says more than a tooltip would
        list_button.installEventFilter(self)
        list_button.clicked.connect(self._drop_flyout)
        self._flyout.entered.connect(self._flyout_close.stop)
        self._flyout.left.connect(self._flyout_close.start)
        self._flyout.songs.trackActivated.connect(self._play_flyout_track)
        self._flyout.songs.menuRequested.connect(self._flyout_menu)
        self.search_overlay = SearchOverlay(self)
        self.lyrics_overlay = LyricsOverlay(self)
        self.settings_panel = SettingsPanel(self)
        self._chrome = _Chrome(self)
        self._chrome.set_windowed(self.windowed)
        self.intro = Intro(self)
        self._greet = True  # play the opening animation at the next show
        edge, cursor = Qt.Edge, Qt.CursorShape
        self._grips = [_Grip(self, edges, shape) for edges, shape in (
            (edge.LeftEdge, cursor.SizeHorCursor), (edge.RightEdge, cursor.SizeHorCursor),
            (edge.TopEdge, cursor.SizeVerCursor), (edge.BottomEdge, cursor.SizeVerCursor),
            (edge.TopEdge | edge.LeftEdge, cursor.SizeFDiagCursor),
            (edge.BottomEdge | edge.RightEdge, cursor.SizeFDiagCursor),
            (edge.TopEdge | edge.RightEdge, cursor.SizeBDiagCursor),
            (edge.BottomEdge | edge.LeftEdge, cursor.SizeBDiagCursor))]
        self._scrim = _Scrim(self)
        self._scrim.hide()
        self.lyrics_overlay.hide()
        self._toast = QLabel(self)
        self._toast.setAccessibleName("Notification")
        self._toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._toast.setWordWrap(True)
        self._toast.setFont(ui_font(13))
        self._toast.setStyleSheet("QLabel{color:#f9eee3;background:#302c2e;border:1px solid #756356;border-radius:12px;padding:6px 14px;}")
        self._toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._toast.hide()
        self._toast_timer = QTimer(self, interval=3600, singleShot=True)
        self._toast_timer.timeout.connect(self._toast.hide)
        self._shortcuts = []
        self._wire()
        self.refresh_accent()
        self._apply_settings(self._settings)
        self.player_bar.set_state(self._state)
        self.queue_panel.set_source_label(self._source_text())
        self._place(QGuiApplication.primaryScreen())
        self._layout()
        if self._track:
            self._track_changed(self._track)
        self._catalog_loaded(self.catalog.albums())

    def _wire(self):
        c, player = self.controller, self.player_bar
        for signal, slot in (
            (player.playPauseClicked, c.toggle_play), (player.nextClicked, c.next), (player.prevClicked, c.previous),
            (player.shuffleToggled, c.set_shuffle), (player.repeatClicked, c.cycle_repeat),
            (player.seekRequested, c.seek), (player.volumeChanged, c.set_volume),
            (player.searchClicked, self.open_search), (player.lyricsClicked, self._toggle_lyrics),
            (player.queueClicked, self._toggle_queue), (player.dotsClicked, self.open_settings),
            (self.queue_panel.trackActivated, self._play_queue_track),
            (self.coverflow.albumSelected, self._preview_album), (self.coverflow.albumActivated, self._activate),
            (self.search_overlay.opened, self._search_opened), (self.search_overlay.closed, self._overlay_closed),
            (self.search_overlay.extentChanged, self._layout), (self.search_overlay.queryChanged, self._query),
            (self.search_overlay.trackChosen, self._search_chosen),
            (self.settings_panel.closed, self._overlay_closed),
            (self.settings_panel.spotifyConnectRequested, self._connect_spotify),
            (self.settings_panel.spotifyLogoutRequested, self._disconnect_spotify),
            (self.settings_panel.sourceModeChanged, self._choose_source),
            (self.lyrics_overlay.closeRequested, self._dismiss_lyrics), (self._scrim.dismissed, self._escape),
            (bus.catalogLoaded, self._catalog_loaded), (bus.trackChanged, self._track_changed),
            (bus.queueChanged, self._queue_changed), (bus.playbackStateChanged, self._state_changed),
            (bus.positionChanged, self._position_changed), (bus.artistSongsReady, self._artist_ready),
            (bus.myArtistsReady, self._artists_ready),
            (bus.modeChanged, self._mode_changed), (bus.colorsChanged, self._palette_changed),
            (bus.artworkReady, self._art_ready), (bus.settingsChanged, self._apply_settings),
            (bus.authChanged, self.settings_panel.set_spotify_auth), (bus.authChanged, self._auth_changed),
            (bus.lyricsChanged, self.lyrics_overlay.set_doc),
            (bus.searchResultsReady, self.search_overlay.set_results), (bus.showLyricsOverlay, self.show_lyrics),
            (bus.requestSettings, self.open_settings), (bus.requestLyrics, self._toggle_lyrics),
            (bus.requestSearch, self.open_search), (bus.requestPlayQueue, self._toggle_queue), (bus.toast, self._notify),
            (player.heartWanted, self.set_liked), (player.devicesClicked, self._show_devices),
            (self.coverflow.shelfChosen, self.choose_shelf), (self.queue_panel.menuRequested, self._queue_menu),
            (self.search_overlay.menuRequested, self._search_menu), (bus.playlistsReady, self._playlists_ready),
            (bus.cardSongsReady, self._card_ready), (bus.savedChanged, self._saved_changed),
            (bus.devicesReady, self._devices_ready)):
            signal.connect(slot)
        for keys, action in (("Ctrl+F", self.open_search), ("Esc", self._escape),
                             ("Ctrl+,", self.open_settings), ("Ctrl+Q", self.quitRequested.emit),
                             ("F11", self._fullscreen)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(action)
            self._shortcuts.append(shortcut)

    def set_spotify_api(self, api):
        self._api = api
        connected = bool(api and api.is_authenticated())
        self.settings_panel.set_spotify_auth(connected)
        self._update_tabs()
        if connected:
            self._artists = my_artists.load()
            api.my_artists()
            if self._track:
                api.check_saved(self._track)
        self._fill_shelf()

    def _auth_changed(self, connected):
        self._asked.clear()
        self._playlists, self._card_tracks = [], {}
        self._cards_asked.clear()
        if connected and self._api:
            self._api.my_artists()
            if self._shelf == "playlists":
                self._api.my_playlists()
            if self._track:
                self._api.check_saved(self._track)
        elif not connected:
            my_artists.clear()
            self._artists = []
            self._shelf = "artists"
        self._update_tabs()
        self._fill_shelf()

    def _connected(self):
        return bool(self._api and self._api.is_authenticated())

    def _update_tabs(self):
        first = "ARTISTS" if self.controller.current_mode() == "smtc" else "ALBUMS"
        tabs = [("artists", first), ("playlists", "PLAYLISTS")] if self._connected() else []
        self.coverflow.set_tabs(tabs, self._shelf)
        self.coverflow.empty_text = ("Loading your playlists" if self._shelf == "playlists"
                                     else "Loading your library")

    def choose_shelf(self, shelf):
        """Show the artists (or albums) or the playlists under the clock."""
        if shelf == self._shelf or (shelf == "playlists" and not self._connected()):
            return
        self._shelf = shelf
        self._browsing = self._pinned = None
        self._update_tabs()
        if shelf == "playlists" and not self._playlists:
            self._api.my_playlists()
        self._fill_shelf()

    def _playlists_ready(self, cards):
        self._playlists = list(cards or [])
        if self._shelf == "playlists":
            if not self._playlists:
                self.coverflow.empty_text = "No playlists to show"
            self._fill_shelf()

    def _fetch_card(self, card):
        if card and card.id not in self._card_tracks and card.id not in self._cards_asked and self._connected():
            self._cards_asked.add(card.id)
            self._api.card_songs(card)

    def _card_ready(self, card_id, tracks, problem):
        self._cards_asked.discard(card_id)
        self._card_tracks[card_id] = (list(tracks), problem)
        card = self._wanted_card
        if card and card.id == card_id and self._play_when_ready == card_id:
            self._play_when_ready = ""
            if tracks:
                self._list_card = card
                self._play_from(tracks[0], tracks, card.title)
        if self._browsing is not None and self._browsing.id == card_id:
            self._show_browsed()

    def _shelf_items(self):
        if self._shelf == "playlists":
            return self._playlists
        return self._artists if self._artists and self.controller.current_mode() == "smtc" else self._albums

    def _fill_shelf(self):
        """Put the artists (or, without them, the albums) on the shelf."""
        items = self._shelf_items()
        if [item.id for item in items] != [item.id for item in self.coverflow.albums()]:
            self.coverflow.set_albums(items)
            playing = self._shelf_item(self.controller.state().track)
            if playing:
                self.coverflow.set_current_album(playing.id)
        self._refresh_list()

    def _artists_ready(self, cards, source):
        if not cards:
            return
        self._artists = list(cards)
        my_artists.save(self._artists)
        self._fill_shelf()
        if source == "liked" and not self._liked_hint:
            self._liked_hint = True
            self._notify("Artists from your liked songs. To rank by what you play, reconnect Spotify in Settings.")

    def _shelf_item(self, track):
        """The shelf card for ``track``, keeping the centred one if it already fits."""
        items = self._shelf_items()
        if not track or self._shelf == "playlists":
            return None
        if not items or items[0].source != "artist":
            return self._album_for(track)
        credited = f", {track.artist.casefold()}, "
        centred = self.coverflow.current_album()
        return next((card for card in [centred, *items] if card and card.source == "artist"
                     and f", {card.title.casefold()}, " in credited), None)

    def _connect_spotify(self, client):
        if self._api:
            self._api.set_client_id(client)
            self._api.login()
        else:
            self.settings_panel.set_spotify_auth(False, "Spotify integration is unavailable.")

    def _disconnect_spotify(self):
        if self._api:
            self._api.logout()

    def _choose_source(self, mode):
        if mode != self._settings.get("source_mode"):
            config.save_settings({"source_mode": mode})
        else:
            self.controller.set_source_mode(mode)

    def _catalog_loaded(self, albums):
        self._albums = list(albums or [])
        self.coverflow.set_albums(self._shelf_items())
        tracks, idx = self.controller.queue()
        state = self.controller.state()
        if self._albums and not tracks and not state.track and self.controller.current_mode() == "demo":
            album = self.coverflow.current_album()
            if album and album.tracks:
                self.controller.set_queue(album.tracks, 0, autoplay=False)
        elif tracks and state.track:
            album = self._album_for(state.track)
            if album and [t.id for t in album.tracks] == [t.id for t in tracks] and album.tracks != tracks:
                self.controller.set_queue(album.tracks, idx, autoplay=False)
        # Loading the shelf previews an album; put the real list back.
        self._refresh_list()
        self.update()

    def _album_for(self, track):
        if not track:
            return None
        return next((a for a in self._albums if (track.album_id and track.album_id == a.id) or
                     (track.album.casefold() == a.title.casefold() and track.artist.casefold() == a.artist.casefold())), None)

    def _source_text(self):
        return "Up next on Spotify" if self.controller.current_mode() == "smtc" else "Up next in Lumen"

    def _show_queue(self, tracks, index, heading=None, empty="Your queue is empty"):
        self._list_card = None
        self._visible_queue = list(tracks or [])
        self.queue_panel.empty_text = empty
        self.queue_panel.set_source_label(heading or self._source_text())
        self.queue_panel.set_tracks(self._visible_queue, index)

    def _fetch(self, artist):
        key = artist.casefold().strip()
        if (key and key not in self._artist_songs and key not in self._asked
                and self._api and self._api.is_authenticated()):
            self._asked.add(key)
            self._api.artist_songs(artist)

    def _songs_by(self, artist, *, settle=False):
        songs = self._artist_songs.get(artist.casefold().strip())
        if songs is None:
            if settle:
                self._wanted = artist
                self._fetch_timer.start()
            else:
                self._fetch(artist)
        return songs or []

    def _pinned_list(self, state):
        """Keep listing what the song was picked from, moving the highlight with playback."""
        if not self._pinned or self.controller.current_mode() != "smtc":
            return None
        rows, heading = self._pinned
        title = state.track.title.casefold() if state.track else ""
        index = next((i for i, row in enumerate(rows) if row.title.casefold() == title), -1)
        waiting = monotonic() < self._pin_until
        if index == self._pin_row and state.is_playing:
            self._pin_until, waiting = 0., False  # Spotify has caught up with the click
        if waiting:
            return rows, self._pin_row, heading
        if index < 0:
            self._pinned = None  # playback has moved on to something else
            return None
        if self._idle and self._recent:
            return None  # keep the pin: it returns when the music does
        return rows, index, heading

    def _default_list(self):
        """What the list shows unless a card is being browsed: (tracks, active row, subtitle)."""
        state = self.controller.state()
        pinned = self._pinned_list(state)
        if pinned:
            return pinned
        if self._idle and self._recent:
            return self._recent, -1, "Recently searched"
        if self.controller.current_mode() == "smtc" and state.track:
            songs = self._songs_by(state.track.artist)
            if songs:
                title = state.track.title.casefold()
                others = [song for song in songs if song.title.casefold() != title]
                return [state.track, *others], 0, f"More by {state.track.artist}"
        tracks, index = self.controller.queue()
        card = self.coverflow.current_album()
        if not tracks and card:
            if card.source == "artist":
                return self._songs_by(card.title), -1, f"Songs by {card.title}"
            return card.tracks, -1, f"From {card.title}"
        return tracks, index, self._source_text()

    def _refresh_list(self):
        self._browsing = None
        rows = self._default_list()
        self._show_queue(*rows)
        if self._pinned and rows[2] == self._pinned[1]:
            self._list_card = self._pinned_card

    def _show_browsed(self):
        card = self._browsing
        if card.source == "liked" or card.source.startswith("playlist"):
            entry = self._card_tracks.get(card.id)
            if entry is None:
                self._wanted_card = card
                self._card_timer.start()  # let the shelf stop moving
                self._show_queue([], -1, card.title, empty="Loading songs…")
            else:
                songs, problem = entry
                empty = {"locked": "Double-click the cover to play",
                         "error": "Could not load these songs"}.get(problem, "Nothing in here yet")
                self._show_queue(songs, -1, "Spotify hides these songs" if problem == "locked" else card.title,
                                 empty=empty)
            self._list_card = card
        elif card.source == "artist":
            songs = self._songs_by(card.title, settle=True)
            self._show_queue(songs, -1, f"Songs by {card.title}", empty="Loading songs…")
        else:
            self._show_queue(card.tracks, 0, f"From {card.title}")

    def _artist_ready(self, artist, tracks):
        key = artist.casefold().strip()
        if tracks:
            self._artist_songs[key] = list(tracks)
        if self._flyout.isVisible() and key == self._flyout_name:
            if not tracks:
                self._asked.discard(key)
            self._fill_flyout()
        browsed = self._browsing is not None and self._browsing.title.casefold().strip() == key
        if not tracks:
            self._asked.discard(key)  # try again next time
            if browsed:
                self._show_queue([], -1, f"Songs by {artist}", empty="No songs found")
            return
        self._artist_songs[key] = list(tracks)
        if self._play_when_ready == key:
            self._play_when_ready = ""
            self._play_from(tracks[0], tracks, f"Songs by {artist}")
        elif browsed:
            self._show_browsed()
        elif self._browsing is None:
            self._refresh_list()

    def _go_idle(self):
        self._idle = True
        self._refresh_list()

    def _queue_changed(self, tracks, index):
        self._refresh_list()
        if 0 <= index < len(tracks):
            card = self._shelf_item(tracks[index])
            if card and (not self.coverflow.current_album() or self.coverflow.current_album().id != card.id):
                self.coverflow.set_current_album(card.id)

    def _preview_album(self, card):
        if self._card_tracks.get(card.id, ([], ""))[1] == "error":
            del self._card_tracks[card.id]  # picking it again tries again
        track = self.controller.state().track
        playing = self._shelf_item(track)
        if playing and playing.id == card.id:
            self._refresh_list()
        else:
            self._browsing = card
            self._show_browsed()
        if not track:
            self._set_back(card)

    def _activate(self, card):
        """Double-click or Enter on a shelf card."""
        if card.source == "liked" or card.source.startswith("playlist"):
            self._play_card(card)
            return
        if card.source != "artist":
            self.controller.play_album(card)
            return
        songs = self._songs_by(card.title)
        if songs:
            self._play_from(songs[0], songs, f"Songs by {card.title}")
        else:
            self._play_when_ready = card.title.casefold().strip()

    def _play_card(self, card):
        songs = self._card_tracks.get(card.id, ([], ""))[0]
        if card.source == "liked":
            if songs:
                self._list_card = card
                self._play_from(songs[0], songs, card.title)
            else:
                self._wanted_card, self._play_when_ready = card, card.id
                self._fetch_card(card)
            return
        if self.controller.play_context(f"spotify:playlist:{card.id.removeprefix('playlist-')}") and songs:
            self._pin(songs[0], songs, card.title, card)
            self._show_queue(*self._default_list())
            self._list_card = card

    def _pin(self, track, rows, heading, card):
        rows = list(rows)
        self._pinned, self._pinned_card = (rows, heading), card
        self._pin_row = next((i for i, row in enumerate(rows) if row is track or row == track), -1)
        self._pin_until = monotonic() + 10
        self._browsing = None

    def _play_from(self, track, rows, heading):
        """Play ``track`` and keep ``rows`` on screen."""
        card, rows = self._list_card, list(rows)
        self._pin(track, rows, heading, card)
        playing = self.controller.state().track
        if track.source == "smtc" and playing and playing.title != track.title:
            track = replace(track, source="demo")  # it is no longer current: find it by name
        if card and card.source.startswith("playlist"):  # stay inside the playlist
            self.controller.play_context(f"spotify:playlist:{card.id.removeprefix('playlist-')}",
                                         f"spotify:track:{track.id}")
        else:
            self.controller.play_track(track, queue=rows)
        self._show_queue(*self._default_list())
        self._list_card = card

    def _play_queue_track(self, track):
        self._play_from(track, self._visible_queue, self.queue_panel.source_label())
        if self.width() < 1120 and self._compact_queue:
            self._toggle_queue()

    def _track_changed(self, track):
        self._track = track
        self.lyrics_overlay.set_track(track)
        if track and track.source != "demo" and self._connected():
            self._api.check_saved(track)
        self._set_back(track or self.coverflow.current_album())
        card = self._shelf_item(track)
        if card:
            self.coverflow.set_current_album(card.id)
        self.player_bar.refresh_art()
        # The same song can be announced again when its cover arrives late.
        key = (track.title, track.artist, track.album) if track else None
        if self._settings.get("lyrics") and (key is None or key != self._lyrics_key):
            self._lyrics_key = key
            self.lyrics_service.fetch(track)

    def _state_changed(self, state):
        self.bounce.set_playing(state.is_playing)
        self._state = state
        casting = getattr(self.controller, "connect", None)
        self.player_bar.set_device(casting.device_name if casting else "")
        self.player_bar.set_state(state)
        self._follow(state)
        self.update()

    def _follow(self, state):
        """Switch the list when the song changes or playback stops."""
        track = state.track
        key = (state.is_playing, track.title, track.artist) if track else (False, "", "")
        if key == self._list_key:
            return
        self._list_key = key
        if state.is_playing:
            self._idle_timer.stop()
            self._idle = False
            self._refresh_list()
        elif track:
            self._idle_timer.start()  # the gap between two songs is not "nothing playing"
        else:
            self._idle_timer.stop()
            self._go_idle()

    def _position_changed(self, ms):
        self.player_bar.set_position(ms)
        self.lyrics_overlay.set_position(ms)

    def _mode_changed(self, mode):
        self._source_label = "Spotify app" if mode == "smtc" else "Lumen library"
        self._update_tabs()
        self._fill_shelf()
        self.update()

    def _query(self, text):
        if self._api and self._api.is_authenticated():
            self._api.search(text)
        else:
            self.search_overlay.set_results(text, self.catalog.search_local(text))

    def _search_chosen(self, track):
        self._recent = recent.add(track)
        self._pinned = None
        if self._idle:
            self._refresh_list()
        if track.source == "spotify":
            self.controller.play_track(track)
        else:
            self.controller.play_track(track, queue=self.search_overlay.results())

    def eventFilter(self, watched, event):
        if watched is self.player_bar.button("queue"):
            if event.type() == QEvent.Type.Enter:
                self._flyout_close.stop()
                self._flyout_open.start()
            elif event.type() == QEvent.Type.Leave:
                self._flyout_open.stop()
                self._flyout_close.start()
        return super().eventFilter(watched, event)

    def _artist_in_view(self):
        """The playing artist, or failing that the one centred on the shelf."""
        track = self.controller.state().track
        card = self._shelf_item(track) if track else self.coverflow.current_album()
        if card and card.source == "artist":
            return card.title, track
        if track:
            return track.artist.split(", ")[0], track
        return (card.artist, None) if card and card.source == "demo" else ("", None)

    def _fill_flyout(self):
        name, track = self._artist_in_view()
        self._flyout_name = name.casefold().strip()
        panel = self._flyout.songs
        songs, empty = [], "Play something to see their songs"
        if name:
            if self._connected():
                songs = self._songs_by(name)
                empty = "Loading songs…" if self._flyout_name in self._asked else "No songs found"
            else:
                songs = [t for album in self._albums if album.artist.casefold() == self._flyout_name
                         for t in album.tracks]
                empty = "Connect Spotify to see their songs"
        title = track.title.casefold() if track else ""
        active = next((i for i, song in enumerate(songs) if song.title.casefold() == title), -1)
        panel.empty_text = empty
        panel.set_source_label(name or "Nothing playing")
        panel.set_tracks(songs, active)

    def _show_flyout(self):
        button = self.player_bar.button("queue")
        if not button.isVisible() or self.search_overlay.is_open() or self.settings_panel.is_open():
            return
        anchor = button.mapTo(self, QPoint(button.width() // 2, 0))
        width = min(350, self.width() - 20)
        bottom = self.player_bar.y() - 8
        height = max(160, min(430, bottom - 60))
        x = max(10, min(anchor.x() - width // 2, self.width() - width - 10))
        self._flyout.setGeometry(x, bottom - height, width, height)
        self._fill_flyout()
        self._flyout.show()
        self._flyout.raise_()
        self._raise_frame()

    def _hide_flyout(self):
        if self._menu is not None and self._menu.isVisible():
            self._flyout_close.start()  # a song menu is open: wait for it
            return
        if not (self._flyout.underMouse() or self.player_bar.button("queue").underMouse()):
            self._flyout.hide()

    def _drop_flyout(self):
        """Clicking the button toggles the side list; the pop-up gets out of the way."""
        self._flyout_open.stop()
        self._flyout.hide()

    def _play_flyout_track(self, track):
        rows = list(self._flyout.songs._tracks)
        self._list_card = None
        self._play_from(track, rows, f"Songs by {self._flyout.songs.source_label()}")

    def _flyout_menu(self, track, position):
        self._track_menu(track, position, lambda: self._play_flyout_track(track))

    def set_liked(self, track, liked):
        """The heart: Spotify's Liked Songs when connected, otherwise a note kept in Lumen."""
        if track.source == "demo" or not self._connected():
            self.player_bar.toggle_local(track.id)
        elif not self._api.has_scope("user-library-modify"):
            self._notify("Spotify needs your permission to save songs: approve it in the browser.")
            self._api.login()
        else:
            bus.savedChanged.emit(track.id, liked)  # show it at once; corrected if Spotify refuses
            self._api.set_saved(track, liked)

    def _saved_changed(self, track_id, saved):
        self._card_tracks.pop("liked-songs", None)  # that list just changed

    def _new_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet(_MENU_STYLE)
        self._menu = menu
        return menu

    def _track_menu(self, track, position, play):
        menu = self._new_menu()
        menu.addAction("Play", play)
        if self._connected():
            menu.addAction("Add to queue", lambda: self._api.add_to_queue(track))
            if track.source != "demo":
                liked = self.player_bar.is_liked(track)
                menu.addAction("Remove from Liked Songs" if liked else "Save to Liked Songs",
                               lambda: self.set_liked(track, not liked))
        menu.popup(position)

    def _queue_menu(self, track, position):
        rows, heading, card = self._visible_queue, self.queue_panel.source_label(), self._list_card

        def play():
            self._list_card = card
            self._play_from(track, rows, heading)

        self._track_menu(track, position, play)

    def _search_menu(self, track, position):
        def play():
            self._search_chosen(track)
            self.search_overlay.close()

        self._track_menu(track, position, play)

    def _show_devices(self):
        if not self._connected():
            self._notify("Connect Spotify in Settings to pick a device.")
            return
        self._devices_wanted = True
        self._api.devices()

    def _devices_ready(self, devices):
        if not self._devices_wanted:
            return
        self._devices_wanted = False
        if devices is None:
            self._notify("Spotify did not send your devices. Try again shortly.")
            return
        menu = self._new_menu()
        menu.addSection("Play on")
        for device in devices:
            kind = device["type"].lower()
            action = menu.addAction(f"{device['name']}   ·   {kind}" if kind else device["name"])
            action.setCheckable(True)
            action.setChecked(device["active"])
            action.triggered.connect(lambda checked=False, chosen=device: self.controller.play_on(chosen))
        if not devices:
            menu.addAction("Open Spotify on a device to see it here").setEnabled(False)
        button = self.player_bar.button("devices")
        above = button.mapToGlobal(QPoint(0, 0))
        menu.popup(QPoint(above.x(), above.y() - menu.sizeHint().height() - 6))

    def _set_back(self, item):
        self._back_item = item
        self._old_back = self._back
        if not item:
            self._back = None
        elif self._settings.get("wallpaper"):
            self._back = backdrop_art(item, int(self._settings.get("wallpaper_blur", 14)))
        else:
            self._back = blurred_art(item)
        self._fade.stop()
        if self.isVisible() and self._old_back and self._back:
            self._fade.start()
        else:
            self._drop_old()
        self.update()

    def _art_ready(self, url):
        if self._back_item and self._back_item.artwork_url == url:
            self._set_back(self._back_item)

    def _blend(self, value):
        self._fade_amount = float(value)
        self.update()

    def _drop_old(self):
        self._old_back = None
        self._fade_amount = 1.
        self.update()

    def _palette_changed(self, palette):
        self._palette = palette or DEFAULT_PALETTE
        self.refresh_accent()

    def refresh_accent(self):
        accent = QColor(*self._palette.primary)
        for widget in (self.clock, self.coverflow, self.queue_panel, self.player_bar, self.search_overlay):
            widget.set_accent(accent)
        self.lyrics_overlay.set_palette(self._palette)
        self.update()

    def _apply_settings(self, settings):
        prev = self._settings
        self._settings = dict(settings)
        self.bounce.set_parts(settings.get("bounce_bars", True), settings.get("bounce_glow", True))
        self.bounce.set_playing(self._state.is_playing)
        if prev.get("fullscreen", True) != settings.get("fullscreen", True):
            self._switch_window_mode()
        if any(prev.get(key) != settings.get(key) for key in ("wallpaper", "wallpaper_blur")):
            self._set_back(self._back_item)
        self.clock.setVisible(bool(settings.get("clock")))
        # A window has no title bar of its own, so its buttons cannot be switched off.
        self._chrome.setVisible(self.windowed or bool(settings.get("show_controls", True)))
        if prev.get("source_mode") != settings.get("source_mode"):
            self.controller.set_source_mode(settings.get("source_mode", "auto"))
        if not settings.get("lyrics"):
            self.show_lyrics(False)
        elif not prev.get("lyrics") and self._track:
            self.lyrics_service.fetch(self._track)
        if self.settings_panel.is_open():
            self.settings_panel.sync(settings)
        self.update()

    @staticmethod
    def _flags(windowed):
        flags = (Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowMinimizeButtonHint)
        return flags | Qt.WindowType.WindowMaximizeButtonHint if windowed else flags

    def _set_see_through(self, windowed):
        # Windows 11 rounds an ordinary window itself (see native.py). Older Windows needs a
        # see-through one; full screen never does.
        see_through = windowed and not native_corners()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, see_through)
        if not see_through:
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, False)

    def corner_radius(self):
        """The corners we cut ourselves; none when Windows does the rounding."""
        return _RADIUS if self.windowed and not self.isMaximized() and not native_corners() else 0

    def _place(self, screen):
        """Fill the screen, or sit where the window was last left."""
        if not screen:
            return
        if not self.windowed:
            self.setMinimumSize(0, 0)
            self.setGeometry(screen.geometry())
            return
        area = screen.availableGeometry()
        smallest = QSize(min(900, area.width()), min(620, area.height()))
        self.setMinimumSize(smallest)
        saved = self._settings.get("window_rect") or []
        rect = QRect(*saved) if len(saved) == 4 else QRect()
        if not any(s.availableGeometry().intersects(rect) for s in QGuiApplication.screens()):
            size = QSize(max(smallest.width(), int(area.width() * .72)),
                         max(smallest.height(), int(area.height() * .76)))
            rect = QRect(QPoint(0, 0), size)
            rect.moveCenter(area.center())
        self.setGeometry(rect)

    def _window_rect(self):
        if not self.windowed or self.isMinimized() or self.isMaximized():
            return None
        return list(self.geometry().getRect())

    def remember_geometry(self):
        rect = self._window_rect()
        if rect and rect != self._settings.get("window_rect"):
            config.save_settings({"window_rect": rect})

    def _switch_window_mode(self):
        visible, screen = self.isVisible(), self.screen()
        rect = self._window_rect()  # where the window was, if we are leaving it
        self.setWindowState(Qt.WindowState.WindowNoState)
        self.windowed = not self._settings.get("fullscreen", True)
        self.destroy()  # transparency can only be chosen when the native window is made
        self._set_see_through(self.windowed)
        self.setWindowFlags(self._flags(self.windowed))
        self._chrome.set_windowed(self.windowed)
        self._place(screen or QGuiApplication.primaryScreen())
        self._layout()
        if visible:
            self.show()
        if rect:
            config.save_settings({"window_rect": rect})

    def toggle_maximised(self):
        if self.windowed:
            self.showNormal() if self.isMaximized() else self.showMaximized()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_grips"):
            self._chrome.maximise.icon_name = "restore" if self.isMaximized() else "maximize"
            self._chrome.maximise.setToolTip("Restore" if self.isMaximized() else "Maximize")
            self._place_grips()
            self.update()
        super().changeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if native_corners():
            round_native(self, self.windowed)  # again for each new native window
        # Opening, or coming back from the tray; not restoring from the taskbar.
        if self._greet and not event.spontaneous():
            self._greet = False
            self.intro.play(QColor(*self._palette.accent))

    def mousePressEvent(self, event):
        # Empty space is the title bar.
        if self.windowed and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press is not None and self.windowHandle()
                and (event.position() - self._press).manhattanLength() >= QApplication.startDragDistance()):
            self._press = None
            self.windowHandle().startSystemMove()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 90:
            self._press = None
            self.toggle_maximised()
        super().mouseDoubleClickEvent(event)

    def _place_grips(self):
        w, h = self.width(), self.height()
        side, corner = 6, 20
        for grip, rect in zip(self._grips, (
                (0, corner, side, h-2*corner), (w-side, corner, side, h-2*corner),
                (corner, 0, w-2*corner, side), (corner, h-side, w-2*corner, side),
                (0, 0, corner, corner), (w-corner, h-corner, corner, corner),
                (w-corner, 0, corner, corner), (0, h-corner, corner, corner))):
            grip.setGeometry(*rect)
            grip.setVisible(self.windowed and not self.isMaximized())
        self._raise_frame()

    def _raise_frame(self):
        """Keep the window buttons and resize edges above any overlay."""
        if self.windowed:
            self._chrome.raise_()
            for grip in self._grips:
                grip.raise_()
        if self.intro.isVisible():
            self.intro.raise_()

    def show_mini(self):
        """Swap the window for the small always-on-top player."""
        if self.mini is None:
            self.mini = MiniPlayer(self)
        self.search_overlay.close()
        self.settings_panel.close()
        self._hide_flyout()
        self.remember_geometry()
        self.mini.show()
        self.hide()
        self.bounce.set_playing(self.controller.state().is_playing)

    def leave_mini(self):
        self._wake()

    def _wake(self):
        if self.mini is not None and self.mini.isVisible():
            self.mini.hide()
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self):
        self.remember_geometry()
        self.hide()
        self._greet = True
        self.hideRequested.emit()

    def show_window(self):
        self._wake()

    def toggle_visible(self):
        if self.mini is not None and self.mini.isVisible():
            self.mini.hide()  # to the tray
            self._greet = True
            return
        if self.isVisible() and not self.isMinimized():
            self.hide_to_tray()
        else:
            self._wake()

    def open_search(self):
        self._wake()
        self.search_overlay.open()

    def _search_opened(self):
        if self.settings_panel.is_open():
            self.settings_panel.close()
        self._compact_queue = False
        self.search_overlay.set_recent(self._recent)
        self._layout()
        self._scrim.show()
        self._scrim.raise_()
        self.search_overlay.raise_()
        self._raise_frame()

    def open_settings(self):
        self._wake()
        self.search_overlay.close()
        self._compact_queue = False
        self._layout()
        self._scrim.show()
        self._scrim.raise_()
        self.settings_panel.open()
        self._raise_frame()

    def _overlay_closed(self):
        if not self.settings_panel.is_open() and not self.search_overlay.is_open():
            self._scrim.hide()
            self.setFocus()
        if self.lyrics_overlay.isVisible():
            self.lyrics_overlay.raise_()
        self._layout()

    def _toggle_queue(self):
        if self.width() >= 1120:
            self._queue_enabled = not self._queue_enabled
        else:
            self._compact_queue = not self._compact_queue
            if self._compact_queue:
                self._scrim.show()
                self._scrim.raise_()
                self._queue_back.raise_()
                self.queue_panel.raise_()
            else:
                self._scrim.hide()
        self._layout()

    def _dismiss_lyrics(self):
        bus.showLyricsOverlay.emit(False)

    def _toggle_lyrics(self):
        bus.showLyricsOverlay.emit(self.lyrics_overlay.isHidden())

    def show_lyrics(self, show):
        if show:
            self._wake()
            self.search_overlay.close()
            self.settings_panel.close()
            if not self._settings.get("lyrics"):
                self._notify("Turn on Lyrics in Settings to open this view.")
                return
            self._compact_queue = False
            self._scrim.hide()
            self._layout()
            self.lyrics_overlay.show()
            self.lyrics_overlay.raise_()
            self.lyrics_overlay.setFocus()
            self._raise_frame()
        elif not self.lyrics_overlay.isHidden():
            # Settings broadcasts land here too; only move focus if the view was up.
            self.lyrics_overlay.hide()
            self.setFocus()

    def _escape(self):
        if self.settings_panel.is_open():
            self.settings_panel.close()
        elif self.search_overlay.is_open():
            self.search_overlay.close()
        elif self._compact_queue:
            self._toggle_queue()
        elif self.lyrics_overlay.isVisible():
            self._dismiss_lyrics()

    def _notify(self, message):
        if not message:
            return
        self._toast.setText(message)
        self._toast.setGeometry(max(12, (self.width()-min(self.width()-30, 510))//2), 20,
                                min(self.width()-30, 510), 49)
        self._toast.show()
        self._toast.raise_()
        self._toast_timer.start()

    def _fullscreen(self):
        full = self._settings.get("fullscreen", True)
        if full is False:
            self.remember_geometry()
        config.save_settings({"fullscreen": not full})

    def closeEvent(self, event):
        # Closing the window closes Lumen (and Spotify); minimise keeps it around.
        self.remember_geometry()
        if self.mini is not None:
            self.mini.hide()
        event.accept()
        if not self._closing:
            self._closing = True
            QTimer.singleShot(0, self.quitRequested.emit)

    def keyPressEvent(self, event):
        key = event.key()
        if isinstance(QApplication.focusWidget(), QLineEdit) or self.search_overlay.is_open():
            super().keyPressEvent(event)
            return
        if self.settings_panel.is_open():
            if key == Qt.Key.Key_S:
                self.settings_panel.close()
            else:
                super().keyPressEvent(event)
            return
        album = self.coverflow.current_album()
        if key == Qt.Key.Key_S:
            self.open_settings()
        elif key == Qt.Key.Key_F:
            self._fullscreen()
        elif key == Qt.Key.Key_M:
            self.show_mini()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and album and self.lyrics_overlay.isHidden():
            self._activate(album)
        elif key == Qt.Key.Key_Space:
            self.controller.toggle_play()
        elif key == Qt.Key.Key_Slash:
            self.open_search()
        elif key == Qt.Key.Key_L:
            self._toggle_lyrics()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.lyrics_overlay.isHidden():
            self.coverflow.step(-1 if key == Qt.Key.Key_Left else 1)
        else:
            super().keyPressEvent(event)

    def _layout(self):
        w, h = self.width(), self.height()
        pad = max(14, min(54, round(w*.032)))
        roomy = w >= 1120
        qwidth = min(310, max(240, int(w*.195)))
        qtop = int(h*.28) if roomy else min(115, int(h*.18))
        barh = 80 if h >= 650 else 72
        bary = max(0, h-barh-max(16, int(h*.028)))
        self.queue_panel.setGeometry(pad, qtop, qwidth, max(95, h-qtop-138 if roomy else bary-qtop-18))
        if roomy and self._compact_queue:
            self._compact_queue = False
            if not self.settings_panel.is_open() and not self.search_overlay.is_open():
                self._scrim.hide()
        self.queue_panel.setVisible(self._queue_enabled if roomy else self._compact_queue)
        self._queue_back.setGeometry(self.queue_panel.geometry().adjusted(-10, -8, 10, 8))
        self._queue_back.setVisible(not roomy and self._compact_queue)
        cx = int(w*(.543 if roomy and self._queue_enabled else .50))
        clock_h = int(min(225, max(65, h*.218)))
        clock_w = min(w-24, max(280, int(clock_h*2.3)))
        self.clock.setGeometry(cx-clock_w//2, max(48, int(h*.044)), clock_w, clock_h)
        self.clock.set_compact(h < 740)
        barw = max(70, min(1040, w-2*pad))
        self.player_bar.setGeometry((w-barw)//2, bary, barw, barh)
        bandtop = int(h*.295)
        bandbottom = min(bary-57, int(h*.72))
        band_h = max(110, bandbottom-bandtop)
        flow_width = min(w-2*pad, 1140)
        if roomy and self._queue_enabled:
            flow_width = min(flow_width, 2*(cx-(pad+qwidth+9)))
        self.coverflow.setGeometry(cx-flow_width//2, bandtop, flow_width, band_h)
        sw = min(660 if self.search_overlay.is_open() else 470, max(80, w-2*pad))
        sh = self.search_overlay.preferred_height()
        if self.search_overlay.is_open():
            sy, sx = min(max(15, int(h*.22)), max(15, h-sh-18)), (w-sw)//2
        else:
            sy, sx = min(bary-55, bandtop+band_h+max(4, int(h*.017))), cx-sw//2
        self.search_overlay.setGeometry(sx, sy, sw, sh)
        self.lyrics_overlay.setGeometry(self.rect())
        self._scrim.setGeometry(self.rect())
        dm = max(8, min(24, int(w*.02)))
        dw = min(390, max(150, w-dm*2))
        top = max(dm, 58) if self.windowed else dm  # leave the window buttons clear
        self.settings_panel.setGeometry(w-dw-dm, top, dw, max(80, h-top-dm))
        self._chrome.move(w-pad-self._chrome.width(), max(12, int(h*.023)))
        self.intro.setGeometry(self.rect())
        self._place_grips()

    def resizeEvent(self, event):
        self._layout()

    def paintEvent(self, event):
        # The backdrop is costly and rarely changes; the bounce repaints over it 30 times a second.
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio, self._back.cacheKey() if self._back else 0,
               self._old_back.cacheKey() if self._old_back else 0, self._fade_amount,
               repr(self._palette), self._source_label, bool(self._settings.get("wallpaper")))
        if key != self._backdrop_key:
            self._backdrop = QPixmap(self.size() * ratio)
            self._backdrop.setDevicePixelRatio(ratio)
            self._paint_backdrop(self._backdrop)
            self._backdrop_key = key
        p = QPainter(self)
        p.drawPixmap(0, 0, self._backdrop)
        self.bounce.paint(p, self._palette)
        radius = self.corner_radius()
        if radius:
            round_window(p, self.rect(), radius)
        p.end()

    def _layer(self, art):
        """``art`` scaled to fill the window, kept so a crossfade only has to blend two pictures."""
        ratio = self.devicePixelRatioF()
        key = (art.cacheKey(), self.width(), self.height(), ratio)
        if key not in self._layers:
            layer = QPixmap(self.size() * ratio)
            layer.setDevicePixelRatio(ratio)
            painter = QPainter(layer)
            draw_art(painter, art, QRectF(self.rect()))
            painter.end()
            while len(self._layers) > 1:  # the outgoing and incoming covers are all we need
                del self._layers[next(iter(self._layers))]
            self._layers[key] = layer
        return self._layers[key]

    def _paint_backdrop(self, surface):
        p = QPainter(surface)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(self.rect())
        palette = self._palette
        p.fillRect(r, QColor(13, 14, 19))
        if self._old_back:
            p.drawPixmap(0, 0, self._layer(self._old_back))
        if self._back:
            p.setOpacity(self._fade_amount)
            p.drawPixmap(0, 0, self._layer(self._back))
            p.setOpacity(1.)
        # The cover shows through more when it is the background; the veil keeps text readable.
        p.fillRect(r, QColor(6, 8, 14, 100 if self._settings.get("wallpaper") else 155))
        haze = QRadialGradient(w*.62, h*.49, max(w*.43, h*.57))
        haze.setColorAt(0, tint(QColor(*palette.secondary), 45))
        haze.setColorAt(.65, tint(QColor(*palette.primary), 15))
        haze.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(r, haze)
        veil = QLinearGradient(0, 0, w*.13, h)
        veil.setColorAt(0, QColor(7, 7, 11, 95))
        veil.setColorAt(.48, QColor(8, 9, 14, 10))
        veil.setColorAt(1, QColor(5, 6, 10, 216))
        p.fillRect(r, veil)
        x = max(18, min(55, int(w*.033)))
        y = max(18, int(h*.034))
        accent = QColor(*palette.accent)
        p.setPen(QPen(tint(accent, 201), 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(3):
            p.drawEllipse(QRectF(x+i*3, y+3+i*2, 22-i*4, 22-i*4))
        label(p, QRectF(x+33, y, 95, 28), "LUMEN", eyebrow(13), INK)
        if w >= 1000:
            p.setPen(QPen(tint(INK, 52), 1))
            p.drawLine(QPointF(x+112, y+9), QPointF(x+112, y+20))
            label(p, QRectF(x+126, y, 160, 28), "LISTENING ROOM", eyebrow(9), INK_DIM)
        if w >= 1380:
            label(p, QRectF(x, h-57, max(80, (w-1040)//2-x-10), 25), self._source_label.upper(), eyebrow(9), tint(INK, 115))
        p.end()
