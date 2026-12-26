import unittest

from launcher.hotkeywatch import CHORD_PAIRS, chord_triggered


class TestChord(unittest.TestCase):
    def test_standard_pair(self):
        self.assertTrue(chord_triggered({314, 315}))
        self.assertFalse(chord_triggered({312, 313}))

    def test_single_buttons_do_not_trigger(self):
        self.assertFalse(chord_triggered(set()))
        self.assertFalse(chord_triggered({314}))
        self.assertFalse(chord_triggered({315, 304, 305}))
        self.assertFalse(chord_triggered({312}))

    def test_pairs_defined(self):
        self.assertIn((314, 315), CHORD_PAIRS)


if __name__ == "__main__":
    unittest.main()
