"""Read the concerts listed in ``concerts.csv``, in the library folder, and keep track there of
which ones you want to go to and went to.

The file is read again on every visit to the Concerts page, so edits show straight away. Its
first line names the columns, separated by ``;`` (or ``,``)::

    date;band;tour;country;city;Want to go;Going
    2026-12-09;Sleeping With Sirens;Complete Collapse Tour;Argentina;Buenos Aires;true;true

Dates are ``YYYY-MM-DD``; *Want to go* and *Going* are ``true`` or ``false`` (also ``yes``/``no``,
``1``/``0``, or empty for false), and *Going* on a past concert means you went. Column names
ignore case, spaces and underscores; only ``date`` and ``band`` are required, and the tour is
optional. Concerts added on the page go at the end of the file, which is created if missing.

A concert can have a *Setlist*: the name of a playlist holding the songs played (or to be
played) there. The column is added the first time a concert gets one, and renaming the playlist
renames it here too (see ``rename_setlist``); deleting it takes it away from its concerts
(see ``clear_setlist``).

Tours have no dates of their own, so they are kept in ``tours.csv``, next to it, for the page to
offer them when adding a concert::

    band;tour
    Sleeping With Sirens;Complete Collapse Tour
"""

from __future__ import annotations

import csv
import io
import os
from datetime import date
from pathlib import Path

from implicated.models import CONCERT_STATUSES, PAST_CONCERT_STATUSES, Concert

CONCERTS_FILE = "concerts.csv"
TOURS_FILE = "tours.csv"
COLUMNS = ("date", "band", "tour", "country", "city", "want_to_go", "going", "setlist")
HEADER = ("date", "band", "tour", "country", "city", "Want to go", "Going")
TRUE = {"true", "yes", "y", "1", "x"}
FALSE = {"false", "no", "n", "0", ""}


def _column(name: str) -> str:
    return "_".join(name.strip().casefold().replace("_", " ").split())


def _flag(value: str | None, where: str, warnings: list[str]) -> bool:
    value = (value or "").strip().casefold()
    if value in TRUE:
        return True
    if value not in FALSE:
        warnings.append(f"{where}: {value!r} is not true or false; read as false")
    return False


def _read(path: Path) -> tuple[str, list[str], str]:
    """The file's text (without a byte order mark), its lines with their endings, and its
    delimiter."""
    with path.open(encoding="utf-8-sig", newline="") as file:  # keeping the line endings
        text = file.read()
    lines = text.splitlines(keepends=True)
    delimiter = ";" if lines and ";" in lines[0] else ","
    return text, lines, delimiter


def _cells(line: str, delimiter: str) -> list[str]:
    return next(csv.reader([line.rstrip("\r\n")], delimiter=delimiter), [])


def _line(cells: list[str], delimiter: str, ending: str) -> str:
    out = io.StringIO()
    csv.writer(out, delimiter=delimiter, lineterminator=ending).writerow(cells)
    return out.getvalue()


def _write(path: Path, lines: list[str]) -> None:
    """Replace the file in one go, keeping its byte order mark if it has one."""
    bom = "\ufeff" if path.is_file() and path.read_bytes().startswith(b"\xef\xbb\xbf") else ""
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(bom + "".join(lines), encoding="utf-8", newline="")
    try:
        os.replace(temp, path)
    except PermissionError:  # Windows, while a program like Excel has the file open
        temp.unlink(missing_ok=True)
        raise PermissionError(
            f"{path.name} is open in another program: close it there and try again"
        ) from None


def read_concerts(path: str | Path) -> tuple[list[Concert], list[str]]:
    """The concerts in the file, by date, and what could not be read in it; nothing (and no
    warnings) when there is no such file. Rows without a valid date or a band are skipped."""
    path = Path(path)
    if not path.is_file():
        return [], []
    _text, lines, delimiter = _read(path)
    if not lines:
        return [], []
    header = [_column(name) for name in _cells(lines[0], delimiter)]
    warnings = [f"{path.name}: unknown column {name!r}" for name in header if name not in COLUMNS]
    missing = [name for name in ("date", "band") if name not in header]
    if missing:
        warnings.append(f"{path.name}: the {' and '.join(missing)} column is missing")
        return [], warnings
    concerts = []
    for number, line in enumerate(lines[1:], start=2):
        row = _cells(line, delimiter)
        if not any(cell.strip() for cell in row):
            continue
        where = f"{path.name} line {number}"
        values = {name: cell.strip() for name, cell in zip(header, row, strict=False)}
        try:
            day = date.fromisoformat(values.get("date", ""))
        except ValueError:
            warnings.append(f"{where}: {values.get('date', '')!r} is not a date like 2026-12-09")
            continue
        if not values.get("band"):
            warnings.append(f"{where}: the band is missing")
            continue
        concerts.append(
            Concert(
                date=day,
                band=values["band"],
                country=values.get("country") or None,
                city=values.get("city") or None,
                want_to_go=_flag(values.get("want_to_go"), where, warnings),
                going=_flag(values.get("going"), where, warnings),
                tour=values.get("tour") or None,
                setlist=values.get("setlist") or None,
                line=number,
            )
        )
    concerts.sort(key=lambda c: (c.date, c.band.casefold()))
    return concerts, warnings


def set_status(
    path: str | Path, line: int, day: date, band: str, status: str, today: date | None = None
) -> None:
    """Mark the concert on ``line`` of the file with ``status``: for one still to come, one of
    ``CONCERT_STATUSES`` (nothing, want to go, going); for a past one, one of
    ``PAST_CONCERT_STATUSES`` (the page's Went box: ticked or not). Only its Want to go and Going
    cells change.

    ``day`` and ``band`` must still be on that line, so a file edited since it was read is not
    changed in the wrong place."""
    path = Path(path)
    today = today or date.today()
    past = day < today
    if status not in (PAST_CONCERT_STATUSES if past else CONCERT_STATUSES):
        raise ValueError(f"{status!r} is not a status for a {'past' if past else 'coming'} concert")
    _text, lines, delimiter = _read(path)
    header = [_column(name) for name in _cells(lines[0], delimiter)] if lines else []
    if "want_to_go" not in header or "going" not in header:
        raise ValueError(f"{path.name} needs a Want to go and a Going column")
    row = _concert_row(path, lines, delimiter, header, line, day, band)
    if past:
        # Whether you wanted to go no longer shows, so it stays as it was.
        flags = {"going": status == "went"} | ({"want_to_go": True} if status == "went" else {})
    else:
        flags = {"want_to_go": status in ("want", "going"), "going": status == "going"}
    for name, value in flags.items():
        row[header.index(name)] = "true" if value else "false"
    lines[line - 1] = _line(row, delimiter, _ending(lines[line - 1]))
    _write(path, lines)


def _ending(line: str) -> str:
    return line[len(line.rstrip("\r\n")) :]


def _concert_row(
    path: Path, lines: list[str], delimiter: str, header: list[str], line: int, day: date, band: str
) -> list[str]:
    """The cells of the concert on ``line``, one per column; ``day`` and ``band`` must still be
    there, so a file edited since it was read is not changed in the wrong place."""
    row = _cells(lines[line - 1], delimiter) if 1 < line <= len(lines) else []
    row += [""] * (len(header) - len(row))
    values = dict(zip(header, (cell.strip() for cell in row), strict=False))
    if values.get("date") != day.isoformat() or values.get("band") != band:
        raise ValueError(f"{path.name} changed since the page was loaded; reload it")
    return row


def set_setlist(path: str | Path, line: int, day: date, band: str, setlist: str | None) -> None:
    """Make the playlist called ``setlist`` the setlist of the concert on ``line`` (``None``
    takes it away), adding the Setlist column at the end when the file lacks it. ``day`` and
    ``band`` must still be on that line."""
    path = Path(path)
    _text, lines, delimiter = _read(path)
    header = [_column(name) for name in _cells(lines[0], delimiter)] if lines else []
    if "date" not in header or "band" not in header:
        raise ValueError(f"{path.name} needs a date and a band column")
    _concert_row(path, lines, delimiter, header, line, day, band)  # still the same concert
    if "setlist" not in header:
        if setlist is None:
            return
        lines = _with_column(lines, delimiter, len(header), len(header), "Setlist")
        header.append("setlist")
    row = _concert_row(path, lines, delimiter, header, line, day, band)
    row[header.index("setlist")] = " ".join((setlist or "").split())
    lines[line - 1] = _line(row, delimiter, _ending(lines[line - 1]))
    _write(path, lines)


def rename_setlist(path: str | Path, old: str, new: str) -> int:
    """Point the concerts whose setlist is the playlist ``old`` (ignoring case) at ``new``, its
    new name; how many changed. Nothing happens without the file or its Setlist column."""
    path = Path(path)
    if not path.is_file():
        return 0
    _text, lines, delimiter = _read(path)
    header = [_column(name) for name in _cells(lines[0], delimiter)] if lines else []
    if "setlist" not in header:
        return 0
    index, changed = header.index("setlist"), 0
    for number, line in enumerate(lines[1:], start=1):
        row = _cells(line, delimiter)
        if index < len(row) and row[index].strip().casefold() == old.strip().casefold():
            row[index] = " ".join(new.split())
            lines[number] = _line(row, delimiter, _ending(line))
            changed += 1
    if changed:
        _write(path, lines)
    return changed


def clear_setlist(path: str | Path, name: str) -> int:
    """Take the playlist ``name`` (ignoring case) away from the concerts it is the setlist of,
    leaving them with none; how many changed. Nothing happens without the file or its Setlist
    column."""
    return rename_setlist(path, name, "")


def _for_adding(path: Path, header: tuple[str, ...]) -> tuple[list[str], str, str]:
    """A file's lines, each ending its line and starting with ``header`` when the file is empty or
    missing, then its delimiter and line ending, to add rows at the end."""
    lines, delimiter = [], ";"
    if path.is_file():
        _text, lines, delimiter = _read(path)
    if not lines:
        lines = [_line(list(header), delimiter, "\n")]
    ending = lines[0][len(lines[0].rstrip("\r\n")) :] or "\n"
    return (
        [line if line.endswith(("\n", "\r")) else line + ending for line in lines],
        delimiter,
        ending,
    )


def add_concerts(path: str | Path, concerts: list[Concert]) -> None:
    """Add the concerts at the end of the file, with their Want to go and Going marks, creating
    it when missing.
    The columns they need and the file lacks are added after the band (the Setlist one at the
    end)."""
    path = Path(path)
    lines, delimiter, ending = _for_adding(path, HEADER)
    header = [_column(name) for name in _cells(lines[0], delimiter)]
    if "date" not in header or "band" not in header:
        raise ValueError(f"{path.name} needs a date and a band column")
    for name in ("city", "country", "tour"):
        if name not in header and any(getattr(c, name) for c in concerts):
            lines = _with_column(lines, delimiter, len(header), header.index("band") + 1, name)
            header.insert(header.index("band") + 1, name)
    if "setlist" not in header and any(c.setlist for c in concerts):
        lines = _with_column(lines, delimiter, len(header), len(header), "Setlist")
        header.append("setlist")
    for concert in concerts:
        values = {
            "date": concert.date.isoformat(),
            "band": concert.band,
            "tour": concert.tour,
            "country": concert.country,
            "city": concert.city,
            "want_to_go": "true" if concert.want_to_go else "false",
            "going": "true" if concert.going else "false",
            "setlist": concert.setlist,
        }
        # Lines are read one by one, so a line break in a value would split the row.
        cells = [" ".join((values.get(name) or "").split()) for name in header]
        lines.append(_line(cells, delimiter, ending))
    _write(path, lines)


def read_tours(path: str | Path) -> list[tuple[str, str]]:
    """The (band, tour) pairs in the file; nothing when there is no such file."""
    path = Path(path)
    if not path.is_file():
        return []
    _text, lines, delimiter = _read(path)
    rows = [[cell.strip() for cell in _cells(line, delimiter)] for line in lines[1:]]
    return [(row[0], row[1]) for row in rows if len(row) > 1 and row[0] and row[1]]


def save_tour(path: str | Path, band: str, tour: str) -> None:
    """Add the tour at the end of the file, creating it when missing."""
    path = Path(path)
    lines, delimiter, ending = _for_adding(path, ("band", "tour"))
    # Lines are read one by one, so a line break in a value would split the row.
    lines.append(_line([" ".join(band.split()), " ".join(tour.split())], delimiter, ending))
    _write(path, lines)


def _with_column(lines: list[str], delimiter: str, width: int, index: int, name: str) -> list[str]:
    """The file's ``width`` columns with a new, empty one at ``index``, called ``name``."""
    out = []
    for number, line in enumerate(lines):
        cells = _cells(line, delimiter)
        if not cells:
            out.append(line)  # blank lines stay
            continue
        cells += [""] * (width - len(cells))
        cells.insert(index, "" if number else name)
        out.append(_line(cells, delimiter, line[len(line.rstrip("\r\n")) :]))
    return out


def _concert_key(concert: Concert) -> tuple[str, str, str]:
    return (concert.date.isoformat(), concert.band.casefold(), (concert.city or "").casefold())


def merge_concerts(
    target: str | Path, source: str | Path, dry: bool = False
) -> tuple[int, list[str]]:
    """Add the concerts of ``source`` that ``target`` lacks (same date, band and city) to it,
    with their marks and setlists, creating it when missing; with ``dry``, only count them. The
    number added, and the warnings reading ``source`` gave."""
    concerts, warnings = read_concerts(source)
    have = {_concert_key(c) for c in read_concerts(target)[0]} if Path(target).is_file() else set()
    # In the order of the file, not the page's.
    new = sorted((c for c in concerts if _concert_key(c) not in have), key=lambda c: c.line)
    if new and not dry:
        add_concerts(target, new)
    return len(new), warnings


def merge_tours(target: str | Path, source: str | Path, dry: bool = False) -> int:
    """Add the tours of ``source`` that ``target`` lacks (ignoring case), or with ``dry`` only
    count them; the number added."""
    have = {(b.casefold(), t.casefold()) for b, t in read_tours(target)}
    added = 0
    for band, tour in read_tours(source):
        if (band.casefold(), tour.casefold()) not in have:
            if not dry:
                save_tour(target, band, tour)
            have.add((band.casefold(), tour.casefold()))
            added += 1
    return added
