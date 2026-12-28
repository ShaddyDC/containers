"""tests for the exit code: a run that could not sync everything must exit 1.

uses a stub client and temp folders; nothing talks to a real qbittorrent.
"""

import logging
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import main  # noqa: E402


class StubClient:
    """stands in for qbittorrent.Client; `fail` names the calls that raise."""

    def __init__(self, torrents, fail=()):
        self._torrents = torrents
        self._fail = set(fail)

    def _maybe_fail(self, call, torrent_hash=None):
        if call in self._fail or (call, torrent_hash) in self._fail:
            raise RuntimeError(f"stub failure in {call}")

    def torrents(self, **filters):
        self._maybe_fail("torrents")
        return [{"hash": t["hash"], "name": t["name"]} for t in self._torrents]

    def _by_hash(self, torrent_hash):
        return next(t for t in self._torrents if t["hash"] == torrent_hash)

    def get_torrent_trackers(self, torrent_hash):
        self._maybe_fail("trackers", torrent_hash)
        return [{"url": self._by_hash(torrent_hash).get("tracker", "")}]

    def get_torrent(self, torrent_hash):
        self._maybe_fail("properties", torrent_hash)
        return {"save_path": "/unused"}

    def get_torrent_files(self, torrent_hash):
        self._maybe_fail("files", torrent_hash)
        return [{"name": name} for name in self._by_hash(torrent_hash)["files"]]


class ExitCodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.input_dir = self.tmp / "in"
        self.output_dir = self.tmp / "out"
        self.input_dir.mkdir()
        self.output_dir.mkdir()
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def add_source(self, relative):
        path = self.input_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")

    def run_main(self, client, trackers=()):
        cfg = {
            "input_dir": self.input_dir,
            "output_dir": self.output_dir,
            "desired_trackers": set(trackers),
            "link_mode": "hardlink",
        }
        with (
            mock.patch.dict(main.config, cfg),
            mock.patch.object(main, "connect_client", return_value=client),
            self.assertRaises(SystemExit) as raised,
        ):
            main.main()
        return raised.exception.code

    def test_clean_run_exits_0(self):
        self.add_source("alpha/one.txt")
        client = StubClient([{"hash": "a1", "name": "alpha", "files": ["alpha/one.txt"]}])
        self.assertEqual(self.run_main(client), 0)
        self.assertTrue((self.output_dir / "alpha" / "alpha" / "one.txt").exists())

    def test_no_connection_exits_1(self):
        self.assertEqual(self.run_main(None), 1)

    def test_failed_torrent_list_exits_1(self):
        client = StubClient([], fail={"torrents"})
        self.assertEqual(self.run_main(client), 1)

    def test_failed_tracker_lookup_exits_1_and_the_rest_is_synced(self):
        self.add_source("beta/two.txt")
        client = StubClient(
            [
                {"hash": "a1", "name": "alpha", "files": ["alpha/one.txt"]},
                {"hash": "b2", "name": "beta", "files": ["beta/two.txt"], "tracker": "https://wanted.example/announce"},
            ],
            fail={("trackers", "a1")},
        )
        self.assertEqual(self.run_main(client, trackers={"wanted.example"}), 1)
        self.assertTrue((self.output_dir / "beta" / "beta" / "two.txt").exists())

    def test_unwanted_tracker_is_not_a_failure(self):
        client = StubClient(
            [{"hash": "a1", "name": "alpha", "files": ["alpha/one.txt"], "tracker": "https://other.example/announce"}]
        )
        self.assertEqual(self.run_main(client, trackers={"wanted.example"}), 0)
        self.assertEqual(list(self.output_dir.iterdir()), [])

    def test_failed_properties_or_file_list_exits_1_and_the_rest_is_synced(self):
        self.add_source("gamma/three.txt")
        for call in ("properties", "files"):
            with self.subTest(call=call):
                client = StubClient(
                    [
                        {"hash": "a1", "name": "alpha", "files": ["alpha/one.txt"]},
                        {"hash": "c3", "name": "gamma", "files": ["gamma/three.txt"]},
                    ],
                    fail={(call, "a1")},
                )
                self.assertEqual(self.run_main(client), 1)
                self.assertTrue((self.output_dir / "gamma" / "gamma" / "three.txt").exists())

    def test_missing_source_file_exits_1_and_the_other_files_are_linked(self):
        self.add_source("alpha/one.txt")
        client = StubClient(
            [{"hash": "a1", "name": "alpha", "files": ["alpha/missing.txt", "alpha/one.txt"]}]
        )
        self.assertEqual(self.run_main(client), 1)
        self.assertTrue((self.output_dir / "alpha" / "alpha" / "one.txt").exists())
        self.assertFalse((self.output_dir / "alpha" / "alpha" / "missing.txt").exists())


class LogFormatTest(unittest.TestCase):
    def test_log_timestamps_show_the_time_of_day(self):
        formatter = logging.getLogger().handlers[0].formatter
        record = logging.LogRecord("qbit-sync", logging.INFO, __file__, 1, "msg", None, None)
        record.created = time.mktime((2026, 3, 4, 5, 6, 7, 0, 0, -1))
        self.assertEqual(formatter.formatTime(record, formatter.datefmt), "26-03-04 05:06:07")


if __name__ == "__main__":
    unittest.main()
