from datetime import date

import pytest

from app import dates
from app.dates import resolve

TODAY = date(2026, 12, 28)  # a Monday


@pytest.mark.parametrize(
    "phrase, expected",
    [
        ("today", date(2026, 12, 28)),
        ("Tomorrow", date(2026, 12, 29)),
        ("day after tomorrow", date(2026, 12, 30)),
        ("next week", date(2027, 1, 4)),
        ("friday", date(2027, 1, 1)),
        ("by Friday", date(2027, 1, 1)),
        ("monday", date(2027, 1, 4)),
        ("next friday", date(2027, 1, 8)),
        ("end of week", date(2027, 1, 1)),
        ("end of month", date(2026, 12, 31)),
        ("next month", date(2027, 1, 1)),
        ("in 3 days", date(2026, 12, 31)),
        ("two weeks", date(2027, 1, 11)),
        ("in a month", date(2027, 1, 28)),
        ("10 January", date(2027, 1, 10)),
        ("on 10th of Jan.", date(2027, 1, 10)),
        ("January 10, 2027", date(2027, 1, 10)),
        ("31 December", date(2026, 12, 31)),
        ("2027-03-05", date(2027, 3, 5)),
    ],
)
def test_phrases_become_dates(phrase, expected):
    assert resolve(phrase, TODAY) == expected


@pytest.mark.parametrize(
    "phrase",
    [
        "",
        "soon",
        "someday",
        "31 February",
        "10 Smarch",
        "2020-01-01",
        "10 January 2026",
        "in 999 months please",
        "yesterday",
        "in many days",
        "99999-01-01",
        "holiday",
    ],
)
def test_it_does_not_guess(phrase):
    assert resolve(phrase, TODAY) is None


@pytest.mark.parametrize("phrase", ["two days later", "1 week after", "3 days after that", "a month later"])
def test_later_is_counted_from_the_task_never_from_today(phrase):
    today, due = date(2026, 12, 28), date(2027, 1, 4)
    assert dates.resolve(phrase, today) is None
    assert dates.resolve_follow_up(phrase, today, None) is None
    assert dates.resolve_follow_up(phrase, today, due) > due


def test_a_follow_up_phrase_counted_from_today_is_unchanged():
    today = date(2026, 12, 28)
    assert dates.resolve_follow_up("in 2 days", today, date(2027, 1, 4)) == date(2026, 12, 30)
    assert dates.resolve_follow_up("next week", today, None) == date(2027, 1, 4)
    assert dates.resolve_follow_up("two days later", today, date(2027, 1, 4)) == date(2027, 1, 6)
