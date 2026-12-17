import unittest
from unittest.mock import patch

from room_transport import RoomTransport


class RoomTransportTest(unittest.TestCase):
    def setUp(self):
        patcher = patch("room_transport.HTTPSConnection")
        self.addCleanup(patcher.stop)
        self.factory = patcher.start()
        self.connection = self.factory.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.transport = RoomTransport("https://voice.example:8443", "room-1", "x" * 43)

    def test_exact_device_protocol(self):
        self.response.status = 204
        self.transport.connect()
        self.factory.assert_called_once_with("voice.example", 8443, timeout=5)
        headers = {"Authorization": "Bearer " + "x" * 43, "X-Zalava-Room": "room-1"}
        self.connection.request.assert_called_once_with("GET", "/api/voice/room/status", headers=headers)
        self.response.status = 200
        self.response.headers.get_content_type.return_value = "audio/mpeg"
        self.response.length = 5
        self.response.read.return_value = b"audio"
        self.assertEqual(self.transport.turn(b"wav"), b"audio")
        self.connection.request.assert_called_with("POST", "/api/voice/room/turn", body=b"wav",
                                                   headers={**headers, "Content-Type": "audio/wav"})
        self.assertEqual(self.connection.close.call_count, 0)
        self.transport.close()
        self.assertEqual(self.connection.close.call_count, 1)

    def test_reuses_keep_alive_and_reconnects_once_on_stale_socket(self):
        from http.client import RemoteDisconnected

        self.response.status = 204
        self.transport.connect()
        self.factory.assert_called_once()
        self.response.status = 200
        self.response.headers.get_content_type.return_value = "audio/wav"
        self.response.length = 5
        self.response.read.return_value = b"audio"
        self.connection.request.side_effect = [RemoteDisconnected("closed"), None]
        self.assertEqual(self.transport.turn(b"wav"), b"audio")
        self.assertEqual(self.factory.call_count, 2)
        self.assertEqual(self.connection.close.call_count, 1)

    def test_rejects_bad_origin_credentials_and_oversized_input_before_io(self):
        for origin in ("http://host", "https://user@host", "https://host/path", "https://host?q=x"):
            with self.assertRaises(ValueError):
                RoomTransport(origin, "room", "x" * 43)
        with self.assertRaises(ValueError):
            RoomTransport("https://host", "room", "bad")
        with self.assertRaises(ValueError):
            self.transport.turn(bytes(RoomTransport.MAX_INPUT + 1))
        self.factory.assert_not_called()

    def test_no_retry_or_redirect_on_failure(self):
        for code in (302, 401, 503):
            self.response.status = code
            with self.assertRaises(OSError):
                self.transport.turn(b"wav")
        self.assertEqual(self.connection.request.call_count, 3)
        self.response.read.assert_not_called()

    def test_silent_recognition_has_no_audio(self):
        self.response.status = 204
        self.assertIsNone(self.transport.turn(b"wav"))
        self.response.read.assert_not_called()

    def test_only_complete_bounded_audio_can_play(self):
        self.response.status = 200
        self.response.headers.get_content_type.return_value = "audio/wav"
        self.response.read.return_value = b"x"
        for length in (0, RoomTransport.MAX_OUTPUT + 1, 2):
            self.response.length = length
            with self.assertRaises(ConnectionError):
                self.transport.turn(b"wav")
        self.response.length = None
        self.assertEqual(self.transport.turn(b"wav"), b"x")
        self.response.read.return_value = b"x" * (RoomTransport.MAX_OUTPUT + 1)
        with self.assertRaises(ConnectionError):
            self.transport.turn(b"wav")
        self.response.headers.get_content_type.return_value = "text/html"
        self.response.length = 1
        with self.assertRaises(ConnectionError):
            self.transport.turn(b"wav")
