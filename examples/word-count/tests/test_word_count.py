import pytest
import word_count


def test_words_are_counted() -> None:
    assert word_count.count("the quick brown fox") == 4
    assert word_count.count(" \n") == 0


def test_short_words_can_be_left_out() -> None:
    assert word_count.count("the quick brown fox", 4) == 2
    assert word_count.count("éé e", min_length=2) == 1


def test_a_negative_length_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="-1") as caught:
        word_count.count("fox", -1)
    assert caught.type is word_count.NegativeLength


def test_the_longest_word_is_found() -> None:
    assert word_count.longest("the quick brown fox") == "quick"
    assert word_count.longest("") is None
