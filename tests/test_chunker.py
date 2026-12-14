import unittest

from app import config
from app.orchestrator.chunker import chunk_text, needs_chunking


class ChunkerTests(unittest.TestCase):
    def test_short_text_single_chunk(self):
        self.assertEqual(chunk_text("hello world", size=100), ["hello world"])
        self.assertFalse(needs_chunking("hello", size=100))

    def test_long_text_multiple_chunks(self):
        text = "x" * (config.CHUNK_CHARS * 3)
        chunks = chunk_text(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= config.CHUNK_CHARS for c in chunks))

    def test_overlap_present(self):
        text = "abcdefghij" * 50
        chunks = chunk_text(text, size=100, overlap=20)
        self.assertGreater(len(chunks), 1)


if __name__ == "__main__":
    unittest.main()
