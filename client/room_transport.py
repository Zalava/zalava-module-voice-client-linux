"""Persistent keep-alive device requests. No cookies or redirects."""

from http.client import CannotSendRequest, HTTPSConnection, RemoteDisconnected
import re
from urllib.parse import urlsplit


_STALE_SOCKET_ERRORS = (RemoteDisconnected, CannotSendRequest, BrokenPipeError, ConnectionResetError)


class RoomTransport:
    MAX_INPUT = 44 + 32_000 * 21
    MAX_OUTPUT = 10 * 1024 * 1024
    AUDIO = {"audio/wav", "audio/mpeg", "audio/ogg"}

    def __init__(self, origin, room, token):
        url = urlsplit(origin)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.path not in ("", "/")
                or url.query or url.fragment or url.port == 0):
            raise ValueError("a bare HTTPS origin is required")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", room):
            raise ValueError("invalid room identifier")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("invalid room credential")
        self._host = url.hostname
        self._port = url.port
        self._room = room
        self._token = token
        self._connection = None

    def connect(self):
        self._request(None)

    def turn(self, audio_wav):
        if not audio_wav or len(audio_wav) > self.MAX_INPUT:
            raise ValueError("invalid microphone audio size")
        return self._request(audio_wav)

    def close(self):
        connection, self._connection = self._connection, None
        if connection is not None:
            connection.close()

    def _acquire_connection(self, timeout):
        if self._connection is not None:
            self._connection.timeout = timeout
            if getattr(self._connection, "sock", None) is not None:
                self._connection.sock.settimeout(timeout)
            return self._connection, True
        self._connection = HTTPSConnection(self._host, self._port, timeout=timeout)
        return self._connection, False

    def _request(self, audio):
        headers = {"Authorization": "Bearer " + self._token, "X-Zalava-Room": self._room}
        timeout = 5 if audio is None else 75
        for attempt in range(2):
            connection, reused = self._acquire_connection(timeout)
            try:
                if audio is None:
                    connection.request("GET", "/api/voice/room/status", headers=headers)
                else:
                    headers["Content-Type"] = "audio/wav"
                    connection.request("POST", "/api/voice/room/turn", body=audio, headers=headers)
                response_ctx = connection.getresponse()
            except _STALE_SOCKET_ERRORS:
                self.close()
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                self.close()
                raise
            keep_alive = False
            try:
                with response_ctx as response:
                    if response.status in (401, 403):
                        raise PermissionError("room credential rejected")
                    if audio is None and response.status == 204:
                        keep_alive = getattr(response, "will_close", False) is not True
                        return
                    if audio is not None and response.status == 204:
                        keep_alive = getattr(response, "will_close", False) is not True
                        return None
                    if audio is None or response.status != 200:
                        raise ConnectionError("room service unavailable")
                    if response.headers.get_content_type() not in self.AUDIO:
                        raise ConnectionError("unexpected reply type")
                    length = response.length
                    if length is not None and not 0 < length <= self.MAX_OUTPUT:
                        raise ConnectionError("invalid reply length")
                    data = response.read(self.MAX_OUTPUT + 1 if length is None else length)
                    if not data or len(data) > self.MAX_OUTPUT or (length is not None and len(data) != length):
                        raise ConnectionError("incomplete reply")
                    keep_alive = getattr(response, "will_close", False) is not True
                    return data
            finally:
                if not keep_alive:
                    self.close()
