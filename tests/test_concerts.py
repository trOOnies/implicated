from datetime import date
from pathlib import Path

import pytest

from implicated.concerts import (
    add_concerts,
    clear_setlist,
    read_concerts,
    read_tours,
    rename_setlist,
    save_tour,
    set_setlist,
    set_status,
)
from implicated.models import Concert

TODAY = date(2026, 10, 28)


def test_read_concerts(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    assert read_concerts(path) == ([], [])  # no file yet
    path.write_text(
        "Date;Band;Country;City;Want to go;Going\n"
        "2027-05-11;Simple Plan;Argentina;Buenos Aires;true;false\n"
        "\n"
        "2026-07-18;My Chemical Romance;Spain;Madrid;TRUE;1\n"
        "2026-12-09;;Argentina;Buenos Aires;true;true\n"
        "2026-12-10;Short Row\n"
    )
    concerts, warnings = read_concerts(path)
    assert concerts == [  # by date
        Concert(date(2026, 7, 18), "My Chemical Romance", "Spain", "Madrid", True, True, line=4),
        Concert(date(2026, 12, 10), "Short Row", line=6),
        Concert(date(2027, 5, 11), "Simple Plan", "Argentina", "Buenos Aires", True, line=2),
    ]
    assert warnings == ["concerts.csv line 5: the band is missing"]


def test_concerts_with_commas_and_odd_columns(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    path.write_text("﻿date,band,venue\n2026-01-02,Air,Olympia\n", encoding="utf-8")
    concerts, warnings = read_concerts(path)
    assert concerts == [Concert(date(2026, 1, 2), "Air", line=2)]
    assert warnings == ["concerts.csv: unknown column 'venue'"]
    path.write_text("when;who\n2026-01-02;Air\n")
    concerts, warnings = read_concerts(path)
    assert concerts == [] and "the date and band column is missing" in warnings[-1]
    path.write_text("")
    assert read_concerts(path) == ([], [])


def test_concert_status(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    path.write_bytes(
        b"\xef\xbb\xbfdate;band;tour;Want to go;Going\r\n"
        b'2026-12-09;Sleeping With Sirens;"A; B";;\r\n'
        b"2026-01-01;Air;;true;false\r\n"
        b"2026-02-02;Zero 7;;true;true"
    )
    concert = read_concerts(path)[0][-1]
    assert (concert.tour, concert.status(TODAY)) == ("A; B", "")
    set_status(path, 2, date(2026, 12, 9), "Sleeping With Sirens", "want", TODAY)
    assert read_concerts(path)[0][-1].status(TODAY) == "want"
    set_status(path, 2, date(2026, 12, 9), "Sleeping With Sirens", "going", TODAY)
    set_status(path, 3, date(2026, 1, 1), "Air", "went", TODAY)
    set_status(path, 4, date(2026, 2, 2), "Zero 7", "", TODAY)
    # Only the two cells change; the rest of the file stays as it was.
    assert path.read_bytes() == (
        b"\xef\xbb\xbfdate;band;tour;Want to go;Going\r\n"
        b'2026-12-09;Sleeping With Sirens;"A; B";true;true\r\n'
        b"2026-01-01;Air;;true;true\r\n"
        b"2026-02-02;Zero 7;;true;false"
    )
    assert [c.status(TODAY) for c in read_concerts(path)[0]] == ["went", "", "going"]

    with pytest.raises(ValueError, match="not a status for a past concert"):
        set_status(path, 3, date(2026, 1, 1), "Air", "want", TODAY)
    with pytest.raises(ValueError, match="not a status for a coming concert"):
        set_status(path, 2, date(2026, 12, 9), "Sleeping With Sirens", "went", TODAY)
    with pytest.raises(ValueError, match="changed since the page was loaded"):
        set_status(path, 3, date(2026, 12, 9), "Sleeping With Sirens", "going", TODAY)
    with pytest.raises(ValueError, match="changed since"):
        set_status(path, 9, date(2026, 12, 9), "Sleeping With Sirens", "going", TODAY)
    path.write_text("date;band\n2026-12-09;Air\n")
    with pytest.raises(ValueError, match="needs a Want to go and a Going column"):
        set_status(path, 2, date(2026, 12, 9), "Air", "going", TODAY)


def test_add_concerts_creates_the_file(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    add_concerts(path, [Concert(date(2026, 12, 9), "Air", tour="Moon; Safari")])
    assert path.read_text() == (
        "date;band;tour;country;city;Want to go;Going\n"
        '2026-12-09;Air;"Moon; Safari";;;false;false\n'
    )


def test_add_concerts_adds_the_missing_columns(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    path.write_bytes(
        b"\xef\xbb\xbfdate;band;country;city;Want to go;Going\r\n"
        b"2026-07-18;MCR;Spain;Madrid;true;true\r\n\r\n2026-10-21;BTS"
    )
    concert = Concert(date(2026, 12, 9), "Air", "France", "Paris\nLyon", tour="Moon")
    add_concerts(path, [concert])
    assert path.read_bytes().decode() == (
        "\ufeffdate;band;tour;country;city;Want to go;Going\r\n"
        "2026-07-18;MCR;;Spain;Madrid;true;true\r\n\r\n"
        "2026-10-21;BTS;;;;;\r\n"
        "2026-12-09;Air;Moon;France;Paris Lyon;false;false\r\n"
    )
    concerts, warnings = read_concerts(path)
    assert not warnings and [c.line for c in concerts] == [2, 4, 5]
    set_status(path, 2, date(2026, 7, 18), "MCR", "went", date(2026, 8, 1))  # lines still match


def test_add_concerts_without_the_tour_column_in_use(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    path.write_text("date,band\n")
    add_concerts(path, [Concert(date(2026, 12, 9), "Air")])
    assert path.read_text() == "date,band\n2026-12-09,Air\n"
    path.write_text("band\n")
    with pytest.raises(ValueError, match="needs a date and a band column"):
        add_concerts(path, [Concert(date(2026, 12, 9), "Air")])


def test_setlists(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    path.write_bytes(
        b"date;band;Want to go;Going\r\n2026-12-09;Air;true;false\r\n2026-12-10;Air;;\r\n"
    )
    assert read_concerts(path)[0][0].setlist is None
    set_setlist(path, 2, date(2026, 12, 9), "Air", None)  # nothing to take away: no new column
    assert b"Setlist" not in path.read_bytes()

    # The column is added at the end, the first time a concert gets one.
    set_setlist(path, 2, date(2026, 12, 9), "Air", " Moon  Safari ")
    assert path.read_bytes() == (
        b"date;band;Want to go;Going;Setlist\r\n"
        b"2026-12-09;Air;true;false;Moon Safari\r\n"
        b"2026-12-10;Air;;;\r\n"
    )
    set_setlist(path, 3, date(2026, 12, 10), "Air", "moon safari")
    assert [c.setlist for c in read_concerts(path)[0]] == ["Moon Safari", "moon safari"]
    with pytest.raises(ValueError, match="changed since"):
        set_setlist(path, 3, date(2026, 12, 9), "Air", "Talkie Walkie")

    # Renaming the playlist renames every setlist naming it, ignoring case.
    assert rename_setlist(path, "Moon Safari", "Moon Safari (Live)") == 2
    assert [c.setlist for c in read_concerts(path)[0]] == ["Moon Safari (Live)"] * 2
    assert rename_setlist(path, "Nothing", "Else") == 0
    assert rename_setlist(tmp_path / "missing.csv", "A", "B") == 0

    # Deleting the playlist takes it away from its concerts, ignoring case.
    assert clear_setlist(path, "moon safari (live)") == 2
    assert [c.setlist for c in read_concerts(path)[0]] == [None, None]
    assert path.read_bytes().endswith(b"2026-12-09;Air;true;false;\r\n2026-12-10;Air;;;\r\n")
    assert clear_setlist(tmp_path / "missing.csv", "A") == 0
    set_setlist(path, 2, date(2026, 12, 9), "Air", "Moon Safari (Live)")

    set_setlist(path, 2, date(2026, 12, 9), "Air", None)
    assert read_concerts(path)[0][0].setlist is None
    assert not read_concerts(path)[1]  # a known column


def test_add_concerts_with_a_setlist(tmp_path: Path):
    path = tmp_path / "concerts.csv"
    add_concerts(path, [Concert(date(2026, 12, 9), "Air")])
    add_concerts(path, [Concert(date(2026, 12, 10), "Air", setlist="Moon Safari")])
    assert path.read_text() == (
        "date;band;tour;country;city;Want to go;Going;Setlist\n"
        "2026-12-09;Air;;;;false;false;\n"
        "2026-12-10;Air;;;;false;false;Moon Safari\n"
    )


def test_tours_file(tmp_path: Path):
    path = tmp_path / "tours.csv"
    assert read_tours(path) == []
    save_tour(path, "Air", "Moon; Safari")
    save_tour(path, "Air", "Talkie\nWalkie")
    assert path.read_text() == 'band;tour\nAir;"Moon; Safari"\nAir;Talkie Walkie\n'
    assert read_tours(path) == [("Air", "Moon; Safari"), ("Air", "Talkie Walkie")]

    path.write_bytes(b"band;tour\r\nAir;Moon\r\n;Nobody\r\n\r\nNone")
    assert read_tours(path) == [("Air", "Moon")]
    save_tour(path, "Blur", "Parklife")
    assert path.read_bytes().endswith(b"None\r\nBlur;Parklife\r\n")


def test_a_file_open_in_another_program(tmp_path, monkeypatch):
    """On Windows, Excel keeps the file it shows from being replaced: say so, change nothing."""
    path = tmp_path / "concerts.csv"
    path.write_text("date;band;Want to go;Going\n2026-12-09;Air;;\n")

    def refuse(source, target):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr("implicated.concerts.os.replace", refuse)
    with pytest.raises(OSError, match=r"concerts.csv is open in another program"):
        set_status(path, 2, date(2026, 12, 9), "Air", "want", TODAY)
    assert path.read_text() == "date;band;Want to go;Going\n2026-12-09;Air;;\n"
    assert [p.name for p in tmp_path.iterdir()] == ["concerts.csv"]
