"""A paused Codex writer can append to the same descriptor after cleanup."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import codex_session_cleaner as cleaner


class OpenSessions(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "rollout with spaces.jsonl"
        self.path.write_text('{"type":"event_msg","payload":{"type":"token_count"}}\n'
                             '{"type":"message","text":"keep this"}\n')

    def test_idle_writer_keeps_its_inode_and_later_appends(self):
        for rewrite in (cleaner.clean_file, cleaner.compact_file):
            with self.subTest(rewrite=rewrite.__name__), self.path.open("a") as out:
                previous = self.path.read_bytes()
                result = rewrite(self.path)
                out.write("next turn\n")
                out.flush()
                self.assertEqual(self.path.stat().st_ino, os.fstat(out.fileno()).st_ino)
                self.assertEqual(self.path.read_bytes(), previous + b"next turn\n")
                self.assertIn("open", result[-1])

    def test_writer_opens_after_rewrite_started(self):
        real_mkstemp = tempfile.mkstemp
        def start_writer(*args, **kwargs):
            self.addCleanup(self.path.open("a").close)
            return real_mkstemp(*args, **kwargs)
        before = self.path.stat()
        with mock.patch.object(tempfile, "mkstemp", side_effect=start_writer):
            result = cleaner.compact_file(self.path)
        self.assertIn("open", result[-1])
        self.assertEqual(before.st_ino, self.path.stat().st_ino)
        self.assertFalse(list(self.path.parent.glob("*.tmp")))

    def test_unknown_open_state_is_not_permission_to_replace(self):
        before = self.path.stat()
        with mock.patch.object(cleaner.subprocess, "run", side_effect=OSError):
            result = cleaner.clean_file(self.path)
        self.assertIn("could not check", result[-1])
        self.assertEqual(before.st_ino, self.path.stat().st_ino)

    def test_replacement_with_matching_size_and_mtime_is_detected(self):
        original = self.path.stat()
        other = self.path.with_suffix(".other")
        other.write_bytes(self.path.read_bytes())
        os.utime(other, ns=(original.st_atime_ns, original.st_mtime_ns))
        other.replace(self.path)
        self.assertIn("changed", cleaner.rewrite_blocker(self.path, original))

    def test_writer_closed_can_compact(self):
        with self.path.open("a"):
            pass
        before, after, dropped, _, reason = cleaner.compact_file(self.path)
        self.assertIsNone(reason)
        self.assertEqual(dropped, 1)
        self.assertLess(after, before)
