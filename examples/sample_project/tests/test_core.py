import pytest

from textstats import reading_time_minutes, top_words, word_count


def test_word_count_ignores_punctuation_and_case() -> None:
    assert word_count("The cat, the HAT!") == 4


def test_word_count_of_empty_text_is_zero() -> None:
    assert word_count("") == 0


def test_top_words_returns_most_frequent_first() -> None:
    assert top_words("b a b c b a", 2) == [("b", 3), ("a", 2)]


def test_top_words_rejects_non_positive_n() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        top_words("text", 0)


def test_reading_time_rounds_up_and_is_at_least_one_minute() -> None:
    assert reading_time_minutes("word " * 401) == 3
    assert reading_time_minutes("short") == 1
