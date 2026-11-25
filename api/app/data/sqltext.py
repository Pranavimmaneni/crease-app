"""Small SQL text helpers that do not need a parser.

`scan()` walks the SQL once and knows what is inside a string, a quoted name or a comment.
The guard and the parameter translation both use it, so they agree on what is "code".
"""
import re
from dataclasses import dataclass

_PARAM = re.compile(r"(?<![:\w]):([A-Za-z_][A-Za-z0-9_]*)")


@dataclass(frozen=True)
class Scan:
    code: str  # the SQL with string contents and quoted names blanked out (same length as the input)
    semicolons: int  # semicolons outside strings and comments
    has_comment: bool  # `--` or `/* */` outside strings
    has_dollar_quote: bool  # Postgres $$ ... $$ or $tag$ ... $tag$
    unterminated: bool  # a string or quoted name that does not close


def scan(sql: str) -> Scan:
    out = []
    i, n = 0, len(sql)
    semicolons = 0
    has_comment = dollar = unterminated = False
    while i < n:
        c = sql[i]
        if c in ("'", '"'):
            quote = c
            j = i + 1
            closed = False
            while j < n:
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:  # '' or "" is an escaped quote
                        j += 2
                        continue
                    closed = True
                    break
                j += 1
            if not closed:
                unterminated = True
                out.append(quote + " " * (n - i - 1))
                break
            # keep the quotes, blank the content: the guard must not read words inside strings
            out.append(quote + " " * (j - i - 1) + quote)
            i = j + 1
            continue
        if c == "-" and sql.startswith("--", i):
            has_comment = True
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
            continue
        if c == "/" and sql.startswith("/*", i):
            has_comment = True
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(" " * (j - i))
            i = j
            continue
        if c == "$" and re.match(r"\$[A-Za-z_]*\$", sql[i:]):
            dollar = True
        if c == ";":
            semicolons += 1
        out.append(c)
        i += 1
    return Scan("".join(out), semicolons, has_comment, dollar, unterminated)


def param_names(sql: str) -> list[str]:
    """The `:name` parameters in SQL code (not inside strings, not `::type` casts)."""
    code = scan(sql).code
    return [m.group(1) for m in _PARAM.finditer(code)]


def to_backend_params(sql: str, style: str) -> str:
    """Rewrite `:name` parameters for a driver. style: 'duckdb' ($name) or 'psycopg' (%(name)s).

    Only code positions change. Text inside strings and quoted names stays as it is.
    """
    code = scan(sql).code
    # psycopg reads every % as a placeholder, also inside strings (LIKE 'a%'), so a literal % is doubled.
    keep = (lambda s: s) if style == "duckdb" else (lambda s: s.replace("%", "%%"))
    parts, last = [], 0
    for m in _PARAM.finditer(code):
        parts.append(keep(sql[last:m.start()]))
        name = m.group(1)
        parts.append(f"${name}" if style == "duckdb" else f"%({name})s")
        last = m.end()
    parts.append(keep(sql[last:]))
    return "".join(parts)
