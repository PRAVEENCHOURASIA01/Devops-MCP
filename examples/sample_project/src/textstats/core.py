import math
import re
from collections import Counter

WORD_PATTERN = re.compile(r"[a-z']+")


def words(text: str) -> list[str]:
    return WORD_PATTERN.findall(text.lower())


def word_count(text: str) -> int:
    return len(words(text))


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    if n < 1:
        raise ValueError("n must be at least 1")
    counts = Counter(words(text))
    return counts.most_common(n)


def reading_time_minutes(text: str, words_per_minute: int = 200) -> int:
    if words_per_minute < 1:
        raise ValueError("words_per_minute must be at least 1")
    return max(1, math.ceil(word_count(text) / words_per_minute))
