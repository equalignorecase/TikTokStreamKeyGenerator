"""Queued Google Translate TTS player for LIVE chat comments and gifts."""
from collections import deque
import os
import re
import tempfile
import threading
from urllib.parse import urlencode

import requests
from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

GOOGLE_TTS_URL = "https://translate.google.com/translate_tts"
MAX_TTS_CHUNK_CHARS = 180
MAX_TTS_QUEUE = 15
TTS_REQUEST_TIMEOUT_SECONDS = 10
_TTS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://translate.google.com/",
}


_TIKTOK_EMOTE_RE = re.compile(r"\[[a-zA-Z0-9_]{2,32}\]")
_EMOJI_RE = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F680-\U0001F6FF"  # transport & map symbols
    "\U0001F700-\U0001F77F"  # alchemical symbols
    "\U0001F780-\U0001F7FF"  # geometric shapes extended
    "\U0001F800-\U0001F8FF"  # supplemental arrows-C
    "\U0001F900-\U0001F9FF"  # supplemental symbols & pictographs
    "\U0001FA00-\U0001FAFF"  # chess & symbols extended-A
    "\U00002600-\U000027BF"  # misc symbols & dingbats
    "\U00002300-\U000023FF"  # misc technical
    "\U00002B00-\U00002BFF"  # misc symbols & arrows
    "\U0000FE0E-\U0000FE0F"  # variation selectors
    "\U0000200D"             # zero-width joiner
    "\U000020E3"             # combining enclosing keycap
    "]+",
    flags=re.UNICODE,
)


def strip_emojis(text: str) -> str:
    """Remove Unicode emojis and TikTok [emote] tags so TTS reads smoothly."""
    result = _TIKTOK_EMOTE_RE.sub(" ", str(text or ""))
    result = _EMOJI_RE.sub(" ", result)
    return result


def clean_tts_text(text: str) -> str:
    """Strip emojis, collapse whitespace, and remove control characters."""
    cleaned = strip_emojis(text)
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def split_tts_text(text: str, max_chars: int = MAX_TTS_CHUNK_CHARS) -> list:
    """Split text into chunks that fit within Google TTS's per-request limit."""
    cleaned = clean_tts_text(text)
    if not cleaned:
        return []
    limit = max(20, int(max_chars))
    if len(cleaned) <= limit:
        return [cleaned]

    chunks = []
    remaining = cleaned
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        window = remaining[:limit]
        cut = max(window.rfind(" "), window.rfind(","), window.rfind("."), window.rfind("!"), window.rfind("?"))
        if cut < limit // 3:
            cut = limit
        chunk = remaining[:cut].strip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[cut:].strip()
    return chunks


def build_tts_url(text: str, lang: str = "th") -> str:
    """Build the Google Translate TTS URL for a single chunk."""
    params = {
        "ie": "UTF-8",
        "tl": str(lang or "th").strip() or "th",
        "client": "tw-ob",
        "q": clean_tts_text(text),
    }
    return f"{GOOGLE_TTS_URL}?{urlencode(params)}"


def format_chat_tts(name: str, text: str) -> str:
    clean_name = clean_tts_text(name)
    clean_body = clean_tts_text(text)
    if not clean_body:
        return ""
    if clean_name:
        return f"{clean_body}"
    return clean_body


def format_gift_tts(name: str, gift_name: str, quantity: int = 1) -> str:
    clean_name = clean_tts_text(name) or "ผู้ชม"
    clean_gift = clean_tts_text(gift_name) or "ของขวัญ"
    if quantity and int(quantity) > 0:
        return f"{clean_name} ส่ง {clean_gift} {int(quantity)} ชิ้น"
    return f"{clean_name} ส่ง {clean_gift}"


def format_social_tts(name: str, action: int = 1) -> str:
    clean_name = clean_tts_text(name) or "ผู้ชม"
    if int(action or 1) == 3:
        return f"{clean_name} ได้แชร์ LIVE"
    return f"{clean_name} กดติดตามคุณแล้ว"


def format_like_tts(name: str) -> str:
    clean_name = clean_tts_text(name) or "ผู้ชม"
    return f"{clean_name} กดไลก์แล้ว"


def _remove_file_quietly(path: str) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


class GoogleChatTTS(QObject):
    """Downloads Google TTS MP3 chunks asynchronously and plays them sequentially."""

    _audio_ready = Signal(int, str)
    _fetch_failed = Signal(int, str)
    status_changed = Signal(str)

    def __init__(self, parent=None, *, lang: str = "th", volume: int = 80, fetcher=None):
        super().__init__(parent)
        self._lang = str(lang or "th")
        self._volume = max(0, min(100, int(volume)))
        self._fetcher = fetcher or self._download_mp3
        self._queue = deque()
        self._busy = False
        self._generation = 0
        self._current_file = ""
        self._audio_output = None
        self._player = None

        self._audio_ready.connect(self._on_audio_ready)
        self._fetch_failed.connect(self._on_fetch_failed)

    def _ensure_player(self):
        if self._player is not None:
            return
        self._audio_output = QAudioOutput(self)
        self._audio_output.setVolume(self._volume / 100.0)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio_output)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._player.errorOccurred.connect(self._on_player_error)

    def set_volume(self, percent: int) -> None:
        self._volume = max(0, min(100, int(percent)))
        if self._audio_output is not None:
            self._audio_output.setVolume(self._volume / 100.0)

    def volume(self) -> int:
        return self._volume

    def set_language(self, lang: str) -> None:
        self._lang = str(lang or "th").strip() or "th"

    def enqueue(self, text: str, *, lang: str = None, priority: bool = False) -> int:
        chunks = split_tts_text(text)
        if not chunks:
            return 0
        target_lang = str(lang or self._lang or "th")
        if priority:
            for chunk in reversed(chunks):
                self._queue.appendleft((chunk, target_lang))
            while len(self._queue) > MAX_TTS_QUEUE:
                self._queue.pop()
        else:
            for chunk in chunks:
                if len(self._queue) >= MAX_TTS_QUEUE:
                    self._queue.popleft()
                self._queue.append((chunk, target_lang))
        if not self._busy:
            self._process_next()
        return len(chunks)

    def stop(self) -> None:
        self._generation += 1
        self._queue.clear()
        self._busy = False
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        self._cleanup_current_file()
        self.status_changed.emit("")

    def close(self) -> None:
        self.stop()

    def _cleanup_current_file(self) -> None:
        if self._current_file:
            _remove_file_quietly(self._current_file)
            self._current_file = ""

    def _process_next(self) -> None:
        if not self._queue:
            self._busy = False
            self.status_changed.emit("")
            return
        self._busy = True
        chunk, lang = self._queue.popleft()
        generation = self._generation

        def worker():
            try:
                path = self._fetcher(chunk, lang)
                self._audio_ready.emit(generation, path)
            except Exception as exc:
                self._fetch_failed.emit(generation, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _download_mp3(text: str, lang: str) -> str:
        url = build_tts_url(text, lang=lang)
        response = requests.get(url, headers=_TTS_HEADERS, timeout=TTS_REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        if not response.content:
            raise RuntimeError("Empty audio response from Google TTS")
        fd, path = tempfile.mkstemp(prefix="tiktok_tts_", suffix=".mp3")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(response.content)
        except Exception:
            _remove_file_quietly(path)
            raise
        return path

    def _on_audio_ready(self, generation: int, path: str) -> None:
        if generation != self._generation:
            _remove_file_quietly(path)
            return
        self._cleanup_current_file()
        self._current_file = path
        try:
            self._ensure_player()
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        except Exception as exc:
            self._cleanup_current_file()
            self.status_changed.emit(f"TTS error: {exc}")
            self._process_next()

    def _on_fetch_failed(self, generation: int, error: str) -> None:
        if generation != self._generation:
            return
        self.status_changed.emit(f"TTS error: {error}")
        self._process_next()

    def _on_media_status_changed(self, status) -> None:
        if status in (QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia):
            if self._player is not None:
                self._player.setSource(QUrl())
            self._cleanup_current_file()
            self._process_next()

    def _on_player_error(self, _error, error_string: str) -> None:
        if self._player is not None:
            self._player.setSource(QUrl())
        self._cleanup_current_file()
        if error_string:
            self.status_changed.emit(f"TTS error: {error_string}")
        self._process_next()
