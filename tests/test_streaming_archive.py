import gzip
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evidence_storage import compact, compare_archive, MIB, read_day

NOW=int(datetime(2026,1,1,tzinfo=timezone.utc).timestamp())


class StreamingArchiveTests(unittest.TestCase):
    def fixture(self, root, raw):
        folder=root/"ledger"
        folder.mkdir()
        path=folder/"2025-12-01.jsonl"
        path.write_bytes(raw)
        return path,path.with_suffix(".jsonl.gz")

    def test_large_archive_uses_bounded_reads_and_exact_bytes(self):
        with TemporaryDirectory() as d:
            raw=(b'{"id":"kept"}\n'*(MIB//7))+b"tail"
            p,gz=self.fixture(Path(d),raw)
            with patch.object(Path,"read_bytes",side_effect=AssertionError("whole-file read")), patch("gzip.decompress",side_effect=AssertionError("whole-file inflate")):
                moved=compact(Path(d),NOW)
            self.assertEqual(moved[0]["raw_bytes"],len(raw))
            self.assertEqual(gzip.decompress(gz.read_bytes()),raw)
            self.assertEqual(gz.with_suffix(".gz.sha256").read_text(),hashlib.sha256(raw).hexdigest()+"\n")
            self.assertFalse(p.exists())
            self.assertEqual(read_day(p),raw.decode().splitlines())

    def test_existing_archive_reused_unchanged(self):
        with TemporaryDirectory() as d:
            raw=b"a"*MIB+b"last"
            p,gz=self.fixture(Path(d),raw)
            old=gzip.compress(raw,compresslevel=1,mtime=0)
            gz.write_bytes(old)
            compact(Path(d),NOW)
            self.assertEqual(gz.read_bytes(),old)
            self.assertFalse(p.exists())

    def test_conflicting_tail_or_bad_crc_preserves_source(self):
        for variant in ("extra","crc","stamp"):
            with self.subTest(variant=variant), TemporaryDirectory() as d:
                raw=b"a"*MIB+b"last"
                p,gz=self.fixture(Path(d),raw)
                data=gzip.compress(raw+(b"x" if variant=="extra" else b""),mtime=0)
                if variant=="crc":
                    data=data[:-8]+bytes([data[-8]^1])+data[-7:]
                gz.write_bytes(data)
                if variant=="stamp":
                    gz.with_suffix(".gz.sha256").write_text("wrong")
                with self.assertRaises((ValueError,OSError,EOFError)):
                    compact(Path(d),NOW)
                self.assertEqual(p.read_bytes(),raw)
                self.assertEqual(gz.read_bytes(),data)

    def test_bad_preexisting_stamp_does_not_publish_new_archive(self):
        with TemporaryDirectory() as d:
            p,gz=self.fixture(Path(d),b"original")
            gz.with_suffix(".gz.sha256").write_text("wrong")
            with self.assertRaisesRegex(ValueError,"checksum conflict"):
                compact(Path(d),NOW)
            self.assertEqual(p.read_bytes(),b"original")
            self.assertFalse(gz.exists())
