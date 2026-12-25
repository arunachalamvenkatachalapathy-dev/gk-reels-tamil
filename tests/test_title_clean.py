"""Gate tests for Tamil stock title cleaning. No network, no credentials."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import stock_publish as sp

VERSE = '"Neelamani midatru oruvan pola manuga perum"\nWho is praised by whom in the above lines of purananutrupaadal?'
LONG = ("Which listed provisions enable special measures for socially and educationally backward "
        "classes, or reservation for appointments in public services?")


class TitleCleaning(unittest.TestCase):
    def test_verse_never_reaches_the_title(self):
        bad = '"Neelamani midatru oruvan pola manuga perum"\nWho is praised by whom in the above lines of\u2026 #Shorts'
        self.assertEqual(sp.clean_title(bad, VERSE),
                         "Who is praised by whom in the above lines of purananutrupaadal? #Shorts")

    def test_clean_title_untouched(self):
        self.assertEqual(sp.clean_title("Who wrote Kuraloviyam? #Shorts", "Who wrote Kuraloviyam?"),
                         "Who wrote Kuraloviyam? #Shorts")

    def test_long_question_cut_at_word_boundary(self):
        out = sp.clean_title(LONG, LONG)
        self.assertLessEqual(len(out), 100)
        self.assertTrue(out.endswith("#Shorts"))
        self.assertNotIn("\u2026", out)
        self.assertEqual(out.count("#Shorts"), 1)
        self.assertFalse(out.replace(" #Shorts", "").endswith(("th", "of", "the", "in", "a")))

    def test_missing_question_falls_back_without_ellipsis(self):
        out = sp.clean_title('Who wrote the kural\u2026 #Shorts', None)
        self.assertLessEqual(len(out), 100)
        self.assertNotIn("\u2026", out)
        self.assertEqual(out.count("#Shorts"), 1)


if __name__ == "__main__":
    unittest.main()
