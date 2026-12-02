"""The verbatim check for quotes. Stdlib only.

A quote is kept only when its words appear in the transcript, in that order, with nothing added or dropped, and when its
timestamp is within TOLERANCE_SECONDS of the segment where the quote starts. Case, punctuation and spacing do not count:
"Let the flour" matches "let the flour", but a changed or missing word does not match. A quote shorter than MIN_WORDS
words is refused: too short to show where it came from.
"""

import bisect
import re
import unicodedata

MIN_WORDS = 4
TOLERANCE_SECONDS = 90
_NOT_A_WORD = re.compile(r"[\W_]+")


def normal(text: str) -> str:
    """The words of a text, lowercase, with every run of punctuation or spacing as one space."""
    folded = unicodedata.normalize("NFKC", str(text)).casefold()
    return _NOT_A_WORD.sub(" ", folded).strip()


class Index:
    """The normalised transcript as one string, with where each segment starts in it."""

    def __init__(self, segments):
        self.seconds = []
        self.starts = []
        parts = []
        position = 1  # a leading space, so a quote at the start matches a space before it
        for segment in segments:
            words = normal(segment.text)
            if not words:
                continue
            self.starts.append(position)
            self.seconds.append(segment.seconds)
            parts.append(words)
            position += len(words) + 1
        self.text = " " + " ".join(parts) + " "

    def segment_at(self, position: int) -> int:
        return bisect.bisect_right(self.starts, position) - 1


def check(quote: str, seconds: int, index: Index) -> str:
    """"" when the quote is verbatim at its timestamp; otherwise the reason it is refused."""
    words = normal(quote)
    if len(words.split()) < MIN_WORDS:
        return f"fewer than {MIN_WORDS} words"
    needle = " " + words + " "
    found = index.text.find(needle)
    if found < 0:
        return "not verbatim in the transcript"
    while found >= 0:
        segment = index.segment_at(found + 1)
        if abs(index.seconds[segment] - seconds) <= TOLERANCE_SECONDS:
            return ""
        found = index.text.find(needle, found + 1)
    return f"the timestamp is more than {TOLERANCE_SECONDS} seconds from the words"
