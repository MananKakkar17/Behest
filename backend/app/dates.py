"""Turns phrases such as "next week" into a date. Code does this, never the language model."""

import calendar
import re
from datetime import date, timedelta

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if name}
MONTHS |= {name.lower(): n for n, name in enumerate(calendar.month_abbr) if name}
MONTHS["sept"] = 9
NUMBERS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}
NUMBERS |= {"a": 1, "an": 1}
COUNT = r"(\d{1,3}|[a-z]+) (day|week|month)s?"
# "two days later" counts from something else, not from today.
AFTERWARDS = rf"{COUNT} (?:later|after|afterwards|after that|after it|after the task)"


def _add_months(day: date, months: int) -> date:
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _next_weekday(today: date, weekday: int) -> date:
    """The next such day after today, never today itself."""
    return today + timedelta((weekday - today.weekday() - 1) % 7 + 1)


def _named(day: int, month: int, year: int | None, today: date) -> date | None:
    try:
        found = date(year or today.year, month, day)
        if year is None and found < today:
            found = date(today.year + 1, month, day)
    except ValueError:
        return None
    return found


def _shift(start: date, count_word: str, unit: str) -> date | None:
    count = int(count_word) if count_word.isdigit() else NUMBERS.get(count_word)
    if count is None:
        return None
    if unit == "month":
        return _add_months(start, count)
    return start + timedelta(count * (7 if unit == "week" else 1))


def _clean(phrase: str) -> str:
    text = " ".join(phrase.lower().replace(",", " ").replace(".", " ").split())
    return re.sub(r"^(?:by|on|due|before|the) ", "", text)


def _parse(text: str, today: date) -> date | None:
    monday = today - timedelta(today.weekday())
    fixed = {
        "today": today,
        "tonight": today,
        "tomorrow": today + timedelta(1),
        "day after tomorrow": today + timedelta(2),
        "next week": monday + timedelta(7),
        "end of week": _next_weekday(today - timedelta(1), 4),
        "end of the week": _next_weekday(today - timedelta(1), 4),
        "next month": _add_months(today, 1).replace(day=1),
        "end of month": today.replace(day=calendar.monthrange(today.year, today.month)[1]),
        "end of the month": today.replace(day=calendar.monthrange(today.year, today.month)[1]),
    }
    if text in fixed:
        return fixed[text]
    if m := re.fullmatch(rf"(?:in )?{COUNT}(?: from now)?", text):
        return _shift(today, m[1], m[2])
    if m := re.fullmatch(r"(next |this |coming )?([a-z]+day)", text):
        if m[2] not in WEEKDAYS:
            return None
        weekday = WEEKDAYS.index(m[2])
        if m[1] == "next ":  # the one in next week
            return monday + timedelta(7 + weekday)
        return _next_weekday(today, weekday)
    if m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text):
        return _named(int(m[3]), int(m[2]), int(m[1]), today)
    if m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?(?: of)? ([a-z]+)(?: (\d{4}))?", text):
        day, month, year = m[1], m[2], m[3]
    elif m := re.fullmatch(r"([a-z]+) (\d{1,2})(?:st|nd|rd|th)?(?: (\d{4}))?", text):
        month, day, year = m[1], m[2], m[3]
    else:
        return None
    if month not in MONTHS:
        return None
    return _named(int(day), MONTHS[month], int(year) if year else None, today)


def resolve(phrase: str, today: date) -> date | None:
    """The date meant, or None if this function is not sure. A wrong date is worse than none."""
    try:
        found = _parse(_clean(phrase), today)
    except ValueError, OverflowError:
        return None
    return found if found and found >= today else None


def resolve_follow_up(phrase: str, today: date, task_due: date | None) -> date | None:
    """Like resolve, but "two days later" counts from the task's date, if it has one."""
    if m := re.fullmatch(AFTERWARDS, _clean(phrase)):
        try:
            return _shift(task_due, m[1], m[2]) if task_due else None
        except ValueError, OverflowError:
            return None
    return resolve(phrase, today)
