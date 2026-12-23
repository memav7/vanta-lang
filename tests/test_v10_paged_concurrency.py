import concurrent.futures
import threading
import unittest
from unittest.mock import patch
from vanta import data

class PageConcurrency(unittest.TestCase):
    def setUp(self):
        self.pages=data.PagedPacked(data.PackedInts.from_values([7]*32768),
             page_bytes=4096,cache_bytes=8192)
    def test_parallel_distinct_misses(self):
        original=data.gzip_decompress
        barrier=threading.Barrier(2,timeout=2)
        def inflate(raw,**kwargs):
            barrier.wait()
            return original(raw,**kwargs)
        with patch.object(data,'gzip_decompress',side_effect=inflate):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results=[pool.submit(lambda i:self.pages[i],i) for i in (0,4096)]
                self.assertEqual([f.result(timeout=3) for f in results],[7,7])
        self.assertLessEqual(self.pages.cached_payload_bytes,8192)
    def test_clear_cache_invalidates_inflight(self):
        original=data.gzip_decompress
        entered=threading.Event();release=threading.Event()
        def inflate(raw,**kwargs):
            entered.set()
            if not release.wait(2):raise AssertionError("test sync timeout")
            return original(raw,**kwargs)
        with patch.object(data,'gzip_decompress',side_effect=inflate):
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(lambda:self.pages[0])
                try:
                    self.assertTrue(entered.wait(2))
                    self.pages.clear_cache()
                finally:release.set()
                self.assertEqual(future.result(timeout=3),7)
        self.assertEqual(self.pages.cached_payload_bytes,0)
        self.assertEqual(self.pages[0],7)
        self.assertEqual(self.pages.cached_payload_bytes,4096)
    def test_failure_releases_page(self):
        with patch.object(data,'gzip_decompress',side_effect=data.DataError('synthetic failure')):
            with self.assertRaises(data.DataError):self.pages[0]
        self.assertEqual(self.pages[0],7)
