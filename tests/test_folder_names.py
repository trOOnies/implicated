"""Artists whose name can't be a folder's on Windows: their folders are named without what it
refuses, on every system, so a library can move from one to another."""

import io
import zipfile
from pathlib import Path

import pytest

from implicated import backup, inbox
from implicated.importer import accept
from implicated.library import Library
from implicated.models import AlbumIn, ArtistIn, SongIn, folder_name, folder_names


@pytest.fixture
def files_lib(tmp_path: Path) -> Library:
    return Library(tmp_path / "local" / "implicated.db", tmp_path / "local")


def add_song(lib: Library, artist: str, words: str = "") -> tuple[int, int]:
    """The ids of a new artist and of their song Hello, on an album, with these lyrics."""
    artist_id = lib.create_artist(ArtistIn(artist)).id
    album_id = lib.create_album(AlbumIn(artist_id, "First", 1990)).id
    song_id = lib.create_song(SongIn(artist_id, "Hello", album_id, 1, 60)).id
    if words:
        lib.lyrics_path(song_id).write_text(words)
        lib.reload_lyrics(song_id)
    return artist_id, song_id


@pytest.mark.parametrize(
    "artist, folder",
    [
        ("Miranda!", "Miranda!"),
        ("Therapy?", "Therapy"),
        ("Panic: Live", "Panic Live"),
        ("AC/DC", "AC_DC"),
        ("R.E.M.", "R.E.M"),
        ("???", "_"),
        ("...", "_"),
        ("../covers", ".._covers"),
    ],
)
def test_folder_of_an_artist(files_lib: Library, artist: str, folder: str):
    assert folder_name(artist) == folder
    _, song_id = add_song(files_lib, artist)
    bands = files_lib.media_dir / "bands"
    assert files_lib.lyrics_path(song_id).is_file()
    assert [p.name for p in bands.iterdir()] == [folder]


def test_names_that_lead_elsewhere_are_not_looked_for():
    assert folder_names("Therapy?") == ["Therapy?", "Therapy"]
    for name in ("..", "../covers", "/etc", ".", "..."):
        assert folder_names(name) == [folder_name(name)]


def test_folders_named_before_are_still_used(files_lib: Library):
    folder = files_lib.media_dir / "bands" / "AC" / "DC"  # how AC/DC's used to be
    (folder / "songs").mkdir(parents=True)
    (folder / "songs" / "Hello.txt").write_text("Old words")
    _, song_id = add_song(files_lib, "AC/DC")
    assert files_lib.lyrics_path(song_id) == folder / "songs" / "Hello.txt"
    assert files_lib.reload_lyrics(song_id).lyrics == "Old words"


def test_renaming_leaves_a_shared_folder_to_the_other_artist(files_lib: Library):
    _, other = add_song(files_lib, "Therapy", "Words")
    artist_id, song_id = add_song(files_lib, "Therapy?")
    files_lib.update_artist(artist_id, ArtistIn("Therapy (NI)"))
    assert files_lib.lyrics_path(song_id).parent.parent.name == "Therapy (NI)"
    assert files_lib.lyrics_path(other).read_text() == "Words"


def test_exports_use_folders_any_system_can_have(files_lib: Library, tmp_path: Path):
    add_song(files_lib, "Therapy?", "Words")
    add_song(files_lib, "What?", "Other words")
    add_song(files_lib, "What", "Its own words")  # What? can't take its folder
    target = tmp_path / "export.zip"
    backup.write_export(files_lib, target)
    with zipfile.ZipFile(target) as z:
        folders = {name.split("/")[1] for name in z.namelist() if name.startswith("bands/")}
    assert folders == {"Therapy", "What?", "What"}


def test_an_export_comes_back(files_lib: Library, tmp_path: Path):
    add_song(files_lib, "Therapy?", "Words")
    target = tmp_path / "export.zip"
    backup.write_export(files_lib, target)
    fresh = Library(tmp_path / "fresh" / "implicated.db", tmp_path / "fresh")
    inbox.add_upload(tmp_path / "info", "export.zip", target.read_bytes())
    report, _ = accept(fresh, tmp_path / "info")
    assert report.warnings == []
    [song] = fresh.list_songs()
    assert song.song.lyrics == "Words"


def test_a_zip_with_folders_named_before(files_lib: Library, tmp_path: Path):
    """One made on Linux, uploaded there or on Windows (where the folder loses its ``?``)."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("bands.yaml", "bands:\n- name: Therapy?\n")
        albums = "First:\n  songs:\n  - name: Hello\n    duration: 1:00\n"
        z.writestr("bands/Therapy?/albums.yaml", albums)
        z.writestr("bands/Therapy?/songs/Hello.txt", "Words")
    inbox.add_upload(tmp_path / "info", "old.zip", data.getvalue())
    report, _ = accept(files_lib, tmp_path / "info")
    assert report.warnings == []
    assert [s.song.title for s in files_lib.list_songs()] == ["Hello"]
