import threading
import unittest
from queue import Queue
from unittest.mock import patch

from syncleo import DeviceError, DeviceWorker, Endpoint, cached_endpoint, endpoint_settings


class FallbackTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = Endpoint("192.168.10.22", 41122, bytes(range(32)), "2.30", 86)

    def test_roundtrip(self):
        self.assertEqual(cached_endpoint(endpoint_settings(self.endpoint)), self.endpoint)

    def test_invalid_cached_address(self):
        for address in ("127.0.0.1", "0.0.0.0", "8.8.8.8", "::1", ""):
            with self.subTest(address=address):
                self.assertIsNone(cached_endpoint({**endpoint_settings(self.endpoint), "ip": address}))

    def test_successful_fallback_authenticates(self):
        events = Queue()
        worker = DeviceWorker("001122334455", bytes(16), events, 86, self.endpoint)
        with (patch("syncleo.Zeroconf"),
              patch("syncleo.find_device", side_effect=DeviceError("mDNS offline")),
              patch("syncleo.Connection") as connection,
              patch.object(worker, "_service", side_effect=lambda _: worker.stop.set())):
            worker.run()
        connection.assert_called_once_with(self.endpoint, worker.token, worker.stop, worker.emit)
        connection.return_value.connect.assert_called_once_with()
        self.assertIn(("online", self.endpoint), list(events.queue))

    def test_fallback_with_wrong_type_is_rejected(self):
        events = Queue()
        worker = DeviceWorker("001122334455", bytes(16), events, 57, self.endpoint)
        stop = threading.Event()
        stop.wait = lambda _: stop.set()
        worker.stop = stop
        with (patch("syncleo.Zeroconf"),
              patch("syncleo.find_device", side_effect=DeviceError("mDNS offline")),
              patch("syncleo.Connection") as connection):
            worker.run()
        connection.assert_not_called()
        self.assertIn("offline", [kind for kind, _ in events.queue])


if __name__ == "__main__":
    unittest.main()
