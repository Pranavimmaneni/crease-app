"""Turn a result into an answer: big number, one sentence, a table of up to 20 rows.

Model output is untrusted. The sentence template may only use {placeholders} that are result columns;
anything else is refused. The sentence is plain text (the UI never renders it as HTML).
"""
import decimal
import re
from dataclasses import dataclass

TABLE_ROWS = 20
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


class AnswerError(ValueError):
    pass


PLAIN_COLUMNS = re.compile(r"(^|_)(season|year|id)$")  # no thousands comma: 2023, not 2,023


def _text(value, column: str = "") -> str:
    if value is None:
        return "–"
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, float):
        return f"{value:g}" if value != int(value) else str(int(value))
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value) if PLAIN_COLUMNS.search(column) else f"{value:,}"
    return str(value)


def fill(template: str, columns: list[str], row: list) -> str:
    """Put first-row values into {column} placeholders. Unknown placeholders are refused."""
    values = dict(zip(columns, row))
    names = PLACEHOLDER.findall(template)
    unknown = [n for n in names if n not in values]
    if unknown:
        raise AnswerError(f"the answer uses names that are not result columns: {', '.join(unknown)}")
    text = PLACEHOLDER.sub(lambda m: _text(values[m.group(1)], m.group(1)), template)
    if "{" in text or "}" in text:
        raise AnswerError("the answer has broken placeholders")
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class Answer:
    sentence: str
    big_value: str | None
    big_label: str
    columns: list[str]
    rows: list[list]
    row_count: int


def build(template: str, big: str | None, big_label: str, columns: list[str], rows: list[list]) -> Answer:
    if not rows:
        return Answer("No balls or matches fit this question.", None, big_label, columns, [], 0)
    if big and big not in columns:
        raise AnswerError(f"the big number '{big}' is not a result column")
    sentence = fill(template, columns, rows[0]) if template else ""
    big_value = _text(rows[0][columns.index(big)], big) if big else None
    return Answer(sentence, big_value, big_label, columns, rows[:TABLE_ROWS], len(rows))
