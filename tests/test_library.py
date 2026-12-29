import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from conftest import Sample, add_sample
from implicated.library import SCHEMA, Library, NotFound
from implicated.lrc import TimedLine
from implicated.models import (
    AlbumIn,
    ArtistIn,
    BudgetIn,
    Cart,
    CartItemIn,
    FolderIn,
    MemberIn,
    PictureIn,
    PlaylistIn,
    SongIn,
    SongVideoIn,
)
from test_imagesize import png

# Artists


def test_artist_crud(lib: Library):
    artist = lib.create_artist(
        ArtistIn("  Massive Attack ", genres=["trip hop", " ", " electronic "], languages=["en"])
    )
    assert artist.name == "Massive Attack"
    assert artist.genres == ["trip hop", "electronic"]
    assert artist.languages == ["en"]
    assert artist.created_at

    updated = lib.update_artist(artist.id, ArtistIn("Massive Attack", "UK", 1988, favorite=True))
    assert (updated.country, updated.formed_year, updated.favorite) == ("UK", 1988, True)
    assert updated.genres == []

    lib.delete_artist(artist.id)
    with pytest.raises(NotFound):
        lib.get_artist(artist.id)


def test_artist_wiki(lib: Library):
    wiki = "https://en.wikipedia.org/wiki/Massive_Attack"
    artist = lib.create_artist(ArtistIn("Massive Attack", wiki=f" {wiki} "))
    assert artist.wiki == wiki
    with pytest.raises(ValueError, match="Wikipedia article"):
        lib.update_artist(artist.id, ArtistIn("Massive Attack", wiki="https://example.com/"))
    assert lib.get_artist(artist.id).wiki == wiki
    assert lib.update_artist(artist.id, ArtistIn("Massive Attack")).wiki is None


def test_artist_validation_and_missing(lib: Library):
    with pytest.raises(ValueError, match="name is required"):
        lib.create_artist(ArtistIn("   "))
    with pytest.raises(NotFound):
        lib.update_artist(99, ArtistIn("Nobody"))
    with pytest.raises(NotFound):
        lib.delete_artist(99)


def test_list_artists_counts_filter_and_order(lib: Library, sample: Sample):
    lib.create_artist(ArtistIn("Air"))
    fav = lib.create_artist(ArtistIn("Zero 7", favorite=True))
    lib.record_play(sample.song_ids[0])

    names = [a.artist.name for a in lib.list_artists()]
    assert names == ["Zero 7", "Air", "Portishead"]  # favorites first, then by name

    [portishead] = lib.list_artists("tish")
    assert (portishead.album_count, portishead.song_count, portishead.play_count) == (1, 2, 1)
    assert lib.list_artists("nothing like this") == []
    assert fav.id in {a.artist.id for a in lib.list_artists("")}


def test_find_artist_ignores_case(lib: Library, sample: Sample):
    assert lib.find_artist(" PORTISHEAD ").id == sample.artist_id
    assert lib.find_artist("Unknown") is None


# Members


def test_members_replace_in_order(lib: Library, sample: Sample):
    members = lib.set_members(
        sample.artist_id,
        [
            MemberIn(" Beth Gibbons ", ["Vocals", ""]),
            MemberIn("Geoff Barrow", ["Drums", "Production"], from_year=1991),
            MemberIn("Adrian Utley", ["Guitar"], from_year=1993, to_year=2020),
        ],
    )
    assert [m.name for m in members] == ["Beth Gibbons", "Geoff Barrow", "Adrian Utley"]
    assert members[0].roles == ["Vocals"]
    assert (members[2].from_year, members[2].to_year) == (1993, 2020)
    assert all(m.artist_id == sample.artist_id for m in members)

    assert [m.name for m in lib.set_members(sample.artist_id, [MemberIn("Solo")])] == ["Solo"]
    assert lib.list_members(sample.artist_id)[0].name == "Solo"


def test_members_validation(lib: Library, sample: Sample):
    with pytest.raises(ValueError, match="member name"):
        lib.set_members(sample.artist_id, [MemberIn(" ")])
    with pytest.raises(ValueError, match="cannot leave before joining"):
        lib.set_members(sample.artist_id, [MemberIn("Late", from_year=2000, to_year=1999)])
    with pytest.raises(NotFound):
        lib.set_members(99, [])


def test_members_go_with_their_artist(lib: Library, sample: Sample):
    lib.set_members(sample.artist_id, [MemberIn("Beth Gibbons")])
    lib.delete_artist(sample.artist_id)
    assert lib.list_members(sample.artist_id) == []


# Albums


def test_album_crud(lib: Library, sample: Sample):
    album = lib.create_album(AlbumIn(sample.artist_id, " Portishead ", 1997, "album", 4))
    assert album.title == "Portishead"
    assert album.cover is None

    updated = lib.update_album(album.id, AlbumIn(sample.artist_id, "Third", 2008, "live"))
    assert (updated.title, updated.year, updated.kind, updated.rating) == (
        "Third",
        2008,
        "live",
        None,
    )

    assert not updated.unreleased
    scrapped = AlbumIn(sample.artist_id, "Third", 2008, "live", unreleased=True)
    assert lib.update_album(album.id, scrapped).unreleased

    lib.delete_album(album.id)
    with pytest.raises(NotFound):
        lib.get_album(album.id)


@pytest.mark.parametrize(
    "data, message",
    [
        (AlbumIn(0, "  "), "title is required"),
        (AlbumIn(0, "Dummy", rating=6), "rating"),
        (AlbumIn(0, "Dummy", kind="mixtape"), "kind must be one of"),
    ],
)
def test_album_validation(lib: Library, sample: Sample, data: AlbumIn, message: str):
    with pytest.raises(ValueError, match=message):
        lib.create_album(replace(data, artist_id=sample.artist_id))


def test_album_needs_existing_artist(lib: Library):
    with pytest.raises(NotFound):
        lib.create_album(AlbumIn(99, "Orphan"))
    with pytest.raises(NotFound):
        lib.update_album(99, AlbumIn(99, "Orphan"))


def test_list_albums_filters_and_summaries(lib: Library, sample: Sample):
    other = lib.create_artist(ArtistIn("Massive Attack"))
    lib.create_album(AlbumIn(other.id, "Mezzanine", 1998, favorite=True))
    lib.create_album(AlbumIn(other.id, "Undated"))
    lib.record_play(sample.song_ids[0])
    lib.record_play(sample.song_ids[1])

    assert [a.album.title for a in lib.list_albums()] == ["Dummy", "Mezzanine", "Undated"]
    [dummy] = lib.list_albums(sample.artist_id)
    assert (dummy.artist_name, dummy.song_count, dummy.total_seconds, dummy.play_count) == (
        "Portishead",
        2,
        553,
        2,
    )
    assert [a.album.title for a in lib.list_albums(favorites=True)] == ["Mezzanine"]
    assert [a.album.title for a in lib.list_albums(q="massive")] == ["Mezzanine", "Undated"]
    assert [a.album.title for a in lib.list_albums(q="dum")] == ["Dummy"]


def test_find_album(lib: Library, sample: Sample):
    assert lib.find_album(sample.artist_id, "dummy").id == sample.album_id
    assert lib.find_album(sample.artist_id, "Third") is None


# Covers


def test_set_cover_stores_a_copy(lib: Library, sample: Sample, image):
    album = lib.set_cover(sample.album_id, image("dummy.JPG", b"first"))
    assert album.cover.startswith(f"{sample.album_id}-") and album.cover.endswith(".jpg")
    path = lib.cover_path(sample.album_id)
    assert path.parent == lib.covers_dir
    assert path.read_bytes() == b"first"

    # Same content again: nothing changes.
    assert lib.set_cover(sample.album_id, image("again.jpg", b"first")).cover == album.cover

    # New content: new file name, old file removed.
    replaced = lib.set_cover(sample.album_id, image("new.webp", b"second"))
    assert replaced.cover != album.cover
    assert [p.name for p in lib.covers_dir.iterdir()] == [replaced.cover]


def test_set_cover_rejects_other_files(lib: Library, sample: Sample, image):
    with pytest.raises(ValueError, match="cover must be one of"):
        lib.set_cover(sample.album_id, image("notes.txt"))
    with pytest.raises(NotFound):
        lib.set_cover(99, image())


def test_set_cover_data(lib: Library, sample: Sample):
    album = lib.set_cover_data(sample.album_id, b"uploaded", "Front.PNG")
    assert album.cover.endswith(".png")
    assert lib.cover_path(sample.album_id).read_bytes() == b"uploaded"
    with pytest.raises(ValueError, match="cover must be one of"):
        lib.set_cover_data(sample.album_id, b"text", "notes.txt")
    with pytest.raises(ValueError, match="is empty"):
        lib.set_cover_data(sample.album_id, b"", "empty.jpg")
    assert lib.get_album(sample.album_id).cover == album.cover


def test_covers_cannot_be_gifs(lib: Library, sample: Sample, image):
    with pytest.raises(ValueError, match=r"cover must be one of .avif, .jpg, .jpeg, .png, .webp$"):
        lib.set_cover(sample.album_id, image("animated.GIF"))
    with pytest.raises(ValueError, match="cover must be one of"):
        lib.set_cover_data(sample.album_id, b"gif", "animated.gif")
    assert lib.get_album(sample.album_id).cover is None
    assert lib.set_image(sample.artist_id, image("band.gif")).image.endswith(".gif")


def test_set_cover_accepts_avif(lib: Library, sample: Sample, image):
    assert lib.set_cover(sample.album_id, image("dummy.avif")).cover.endswith(".avif")


def test_artist_image(lib: Library, sample: Sample, image):
    with pytest.raises(NotFound, match="no image"):
        lib.image_path(sample.artist_id)
    artist = lib.set_image(sample.artist_id, image("band.AVIF", b"first"))
    assert artist.image.startswith(f"{sample.artist_id}-") and artist.image.endswith(".avif")
    assert lib.image_path(sample.artist_id).parent == lib.images_dir
    assert lib.image_path(sample.artist_id).read_bytes() == b"first"
    assert lib.set_image(sample.artist_id, image("again.avif", b"first")).image == artist.image

    replaced = lib.set_image(sample.artist_id, image("band.jpg", b"second"))
    assert [p.name for p in lib.images_dir.iterdir()] == [replaced.image]
    with pytest.raises(ValueError, match="image must be one of"):
        lib.set_image(sample.artist_id, image("band.txt"))
    with pytest.raises(NotFound):
        lib.set_image(99, image())

    lib.set_cover(sample.album_id, image("cover.jpg", b"cover"))
    lib.delete_artist(sample.artist_id)
    assert list(lib.images_dir.iterdir()) == []
    assert list(lib.covers_dir.iterdir()) == []


def test_cover_path_without_cover(lib: Library, sample: Sample, image):
    with pytest.raises(NotFound, match="no cover"):
        lib.cover_path(sample.album_id)
    lib.set_cover(sample.album_id, image())
    lib.cover_path(sample.album_id).unlink()
    with pytest.raises(NotFound, match="no cover"):
        lib.cover_path(sample.album_id)


def test_deleting_removes_cover_files(lib: Library, sample: Sample, image):
    lib.set_cover(sample.album_id, image("a.jpg", b"a"))
    lib.delete_album(sample.album_id)
    assert list(lib.covers_dir.iterdir()) == []

    album = lib.create_album(AlbumIn(sample.artist_id, "Third"))
    lib.set_cover(album.id, image("b.jpg", b"b"))
    lib.delete_artist(sample.artist_id)
    assert list(lib.covers_dir.iterdir()) == []


# Songs


def test_song_neighbors(lib: Library, sample: Sample):
    first, second = sample.song_ids
    third = lib.create_song(SongIn(sample.artist_id, "Strangers", sample.album_id, 3)).id

    def titles(pair):
        return tuple(s and s.title for s in pair)

    assert titles(lib.song_neighbors(first)) == (None, "Sour Times")
    assert titles(lib.song_neighbors(second)) == ("Mysterons", "Strangers")
    assert titles(lib.song_neighbors(third)) == ("Sour Times", None)
    single = lib.create_song(SongIn(sample.artist_id, "Single")).id
    assert lib.song_neighbors(single) == (None, None)
    with pytest.raises(NotFound):
        lib.song_neighbors(99)


def test_song_crud(lib: Library, sample: Sample):
    song = lib.create_song(SongIn(sample.artist_id, " Glory Box ", sample.album_id, 3, 306))
    assert song.title == "Glory Box"

    single = lib.update_song(song.id, SongIn(sample.artist_id, "Glory Box", rating=5))
    assert (single.album_id, single.rating) == (None, 5)

    lib.delete_song(song.id)
    with pytest.raises(NotFound):
        lib.get_song(song.id)
    with pytest.raises(NotFound):
        lib.update_song(song.id, SongIn(sample.artist_id, "Gone"))


def test_featuring(lib: Library, sample: Sample):
    song_id = sample.song_ids[0]
    tricky = lib.create_artist(ArtistIn("Tricky"))
    massive = lib.create_artist(ArtistIn("Massive Attack"))
    assert lib.list_featuring(song_id) == []
    assert lib.featured_songs(tricky.id) == []

    featuring = lib.set_featuring(song_id, [tricky.id, massive.id, tricky.id])
    assert [a.name for a in featuring] == ["Tricky", "Massive Attack"]
    assert [s.song.title for s in lib.featured_songs(tricky.id)] == ["Mysterons"]
    assert lib.featured_songs(tricky.id)[0].artist_name == "Portishead"
    assert lib.list_songs(featuring=massive.id)[0].song.id == song_id
    assert lib.featured_songs(sample.artist_id) == []

    # In the order given, and replaced as a whole.
    assert [a.name for a in lib.set_featuring(song_id, [massive.id, tricky.id])] == [
        "Massive Attack", "Tricky",
    ]  # fmt: skip
    assert [a.name for a in lib.set_featuring(song_id, [massive.id])] == ["Massive Attack"]
    assert lib.featured_songs(tricky.id) == []

    # Editing the song keeps them; they go with the song or the featured artist.
    lib.update_song(song_id, SongIn(sample.artist_id, "Mysterons", sample.album_id, 1, rating=4))
    assert [a.id for a in lib.list_featuring(song_id)] == [massive.id]
    lib.delete_artist(massive.id)
    assert lib.list_featuring(song_id) == []
    lib.set_featuring(song_id, [tricky.id])
    lib.delete_song(song_id)
    assert lib.featured_songs(tricky.id) == []


def test_featuring_validation(lib: Library, sample: Sample):
    song_id = sample.song_ids[0]
    tricky = lib.create_artist(ArtistIn("Tricky"))
    lib.set_featuring(song_id, [tricky.id])
    with pytest.raises(ValueError, match="own artist"):
        lib.set_featuring(song_id, [sample.artist_id])
    with pytest.raises(NotFound):
        lib.set_featuring(song_id, [tricky.id, 99])
    assert [a.id for a in lib.list_featuring(song_id)] == [tricky.id]  # left as it was
    with pytest.raises(NotFound):
        lib.set_featuring(99, [tricky.id])
    with pytest.raises(NotFound):
        lib.list_featuring(99)
    with pytest.raises(NotFound):
        lib.featured_songs(99)

    # A featured artist who becomes the song's own artist stops being featured on it.
    album = lib.create_album(AlbumIn(tricky.id, "Maxinquaye"))
    lib.update_song(song_id, SongIn(tricky.id, "Mysterons", album.id))
    assert lib.list_featuring(song_id) == []


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"title": " "}, "title is required"),
        ({"rating": -1}, "rating"),
        ({"duration_seconds": -5}, "duration must be positive"),
    ],
)
def test_song_validation(lib: Library, sample: Sample, changes: dict, message: str):
    data = SongIn(sample.artist_id, "Roads", sample.album_id)
    with pytest.raises(ValueError, match=message):
        lib.create_song(replace(data, **changes))


def test_song_album_must_belong_to_artist(lib: Library, sample: Sample):
    other = lib.create_artist(ArtistIn("Tricky"))
    with pytest.raises(ValueError, match="different artist"):
        lib.create_song(SongIn(other.id, "Overcome", sample.album_id))
    with pytest.raises(NotFound):
        lib.create_song(SongIn(other.id, "Overcome", 99))
    with pytest.raises(NotFound):
        lib.create_song(SongIn(99, "Overcome"))


def test_list_songs_filters_and_orders(lib: Library, sample: Sample):
    first, second = sample.song_ids
    single = lib.create_song(SongIn(sample.artist_id, "All Mine", favorite=True))
    now = datetime.now(timezone.utc)
    lib.record_play(second, (now - timedelta(days=2)).isoformat())
    lib.record_play(second, (now - timedelta(days=1)).isoformat())
    lib.record_play(first, now.isoformat())

    def titles(**kwargs):
        return [s.song.title for s in lib.list_songs(**kwargs)]

    assert titles() == ["All Mine", "Mysterons", "Sour Times"]
    assert titles(order="track") == ["Mysterons", "Sour Times", "All Mine"]
    assert titles(order="plays") == ["Sour Times", "Mysterons", "All Mine"]
    assert titles(order="recent") == ["Mysterons", "Sour Times", "All Mine"]
    assert titles(album_id=sample.album_id) == ["Mysterons", "Sour Times"]
    assert titles(favorites=True) == ["All Mine"]
    assert titles(q="dummy") == ["Mysterons", "Sour Times"]  # album title
    assert titles(q="portis") == titles()  # artist name
    assert titles(q="sour") == ["Sour Times"]

    summary = lib.get_song_summary(single.id)
    assert (summary.album_title, summary.play_count, summary.last_played) == (None, 0, None)
    with pytest.raises(NotFound):
        lib.get_song_summary(99)


def test_find_song(lib: Library, sample: Sample):
    assert lib.find_song(sample.artist_id, sample.album_id, "sour times").id == sample.song_ids[1]
    assert lib.find_song(sample.artist_id, None, "Sour Times") is None
    single = lib.create_song(SongIn(sample.artist_id, "Sour Times"))
    assert lib.find_song(sample.artist_id, None, "Sour Times").id == single.id


def test_lyrics(lib: Library, sample: Sample):
    song_id = sample.song_ids[0]
    assert lib.get_song(song_id).lyrics is None
    assert lib.list_albums()[0].lyrics_count == 0

    lyrics = lib.set_lyrics(song_id, "\nTake a ride\nup the hill\n\n").lyrics
    assert lyrics == "Take a ride\nup the hill"
    assert lib.list_albums()[0].lyrics_count == 1
    lib.update_song(song_id, SongIn(sample.artist_id, "Mysterons", sample.album_id, rating=4))
    assert lib.get_song(song_id).lyrics == "Take a ride\nup the hill"  # edits keep them

    assert lib.set_lyrics(song_id, "  \n").lyrics is None
    assert lib.list_albums()[0].lyrics_count == 0
    with pytest.raises(NotFound):
        lib.set_lyrics(99, "words")


def test_lyrics_with_swearing_mark_the_song_explicit(lib: Library, sample: Sample):
    song_id = sample.song_ids[0]
    lib.set_lyrics(song_id, "Take a ride up the hill")
    assert not lib.get_song(song_id).explicit
    assert lib.set_lyrics(song_id, "Take a fucking ride").explicit

    # Unmarked by hand, it stays so while the words stay the same.
    lib.update_song(song_id, SongIn(sample.artist_id, "Mysterons", sample.album_id))
    assert not lib.set_lyrics(song_id, "Take a fucking ride\n").explicit
    assert lib.set_lyrics(song_id, "Take a fucking ride, shit").explicit
    # Clean words never unmark it, and detection can be turned off.
    assert lib.set_lyrics(song_id, "Clean words").explicit
    lib.update_song(song_id, SongIn(sample.artist_id, "Mysterons", sample.album_id))
    assert not lib.set_lyrics(song_id, "Bullshit", detect_explicit=False).explicit


def test_reloaded_lyrics_mark_the_song_explicit(files_lib: Library):
    song_id = add_sample(files_lib).song_ids[0]
    text = files_lib.lyrics_path(song_id)
    lrc = text.with_suffix(".lrc")
    lrc.write_text("[00:01.00]Timed shit")
    text.write_text("")
    assert files_lib.reload_lyrics(song_id).explicit  # from the .lrc file


# Plays and favorites


def test_plays(lib: Library, sample: Sample):
    play = lib.record_play(sample.song_ids[0])
    assert play.song_id == sample.song_ids[0]
    lib.record_play(sample.song_ids[1], "2020-01-01T00:00:00+00:00")

    recent = lib.recent_plays()
    assert next(p.id for p, _ in recent) == play.id
    assert recent[0][1].song.title == "Mysterons"
    assert len(lib.recent_plays(limit=1)) == 1
    with pytest.raises(NotFound):
        lib.record_play(99)


@pytest.mark.parametrize("kind", ["artist", "album", "song"])
def test_toggle_favorite(lib: Library, sample: Sample, kind: str):
    record_id = {"artist": sample.artist_id, "album": sample.album_id, "song": sample.song_ids[0]}
    assert lib.toggle_favorite(kind, record_id[kind]) is True
    assert lib.toggle_favorite(kind, record_id[kind]) is False
    with pytest.raises(NotFound):
        lib.toggle_favorite(kind, 99)


def test_set_rating(lib: Library, sample: Sample):
    records = {"artist": sample.artist_id, "album": sample.album_id, "song": sample.song_ids[0]}
    for kind, record_id in records.items():
        assert lib.set_rating(kind, record_id, 4) == 4
        assert lib.set_rating(kind, record_id, None) is None
        for bad in (0, 6):
            with pytest.raises(ValueError, match="between 1 and 5"):
                lib.set_rating(kind, record_id, bad)
        with pytest.raises(NotFound):
            lib.set_rating(kind, 99, 3)
    lib.set_rating("artist", sample.artist_id, 2)
    assert lib.get_artist(sample.artist_id).rating == 2
    assert lib.list_artists()[0].artist.rating == 2
    with pytest.raises(ValueError, match="rating"):
        lib.create_artist(ArtistIn("X", rating=9))


@pytest.mark.parametrize("kind", ["artist", "album", "song"])
def test_toggle_listen_later(lib: Library, sample: Sample, kind: str):
    record_id = {"artist": sample.artist_id, "album": sample.album_id, "song": sample.song_ids[0]}
    assert lib.toggle(kind, record_id[kind], "listen_later") is True
    assert lib.toggle(kind, record_id[kind], "listen_later") is False
    with pytest.raises(NotFound):
        lib.toggle(kind, 99, "listen_later")
    with pytest.raises(ValueError, match="flag"):
        lib.toggle(kind, record_id[kind], "rating")


def test_playing_a_song_clears_listen_later(lib: Library, sample: Sample):
    first, second = sample.song_ids
    lib.toggle("song", first, "listen_later")
    lib.toggle("song", second, "listen_later")
    assert [s.song.id for s in lib.list_songs(listen_later=True)] == [first, second]

    lib.record_play(first)
    assert not lib.get_song(first).listen_later
    assert lib.get_song(second).listen_later
    assert [s.song.id for s in lib.list_songs(listen_later=True)] == [second]


def test_artist_notes_and_listen_later(lib: Library, sample: Sample):
    artist = lib.update_artist(
        sample.artist_id, ArtistIn("Portishead", notes="Saw them live", listen_later=True)
    )
    assert (artist.notes, artist.listen_later) == ("Saw them live", True)


def test_album_ownership(lib: Library, sample: Sample):
    album = lib.get_album(sample.album_id)
    updated = lib.update_album(album.id, replace(album, cd="owned", vinyl="wanted"))
    assert (updated.cd, updated.vinyl) == ("owned", "wanted")
    other = lib.create_album(AlbumIn(sample.artist_id, "Third", vinyl="owned", listen_later=True))

    def titles(**filters):
        return [a.album.title for a in lib.list_albums(**filters)]

    assert titles(cd="owned") == ["Dummy"]
    assert titles(cd="wanted") == []
    assert titles(vinyl="wanted") == ["Dummy"]
    assert titles(vinyl="owned") == ["Third"]
    assert titles(listen_later=True) == ["Third"]
    assert titles(cd="owned", vinyl="owned") == []
    for field in ("cd", "vinyl"):
        with pytest.raises(ValueError, match=f"{field} must be one of"):
            lib.update_album(other.id, replace(other, **{field: "lost"}))


def test_song_music_video(lib: Library, sample: Sample):
    song = lib.get_song(sample.song_ids[0])
    updated = lib.update_song(song.id, replace(song, mv="https://youtu.be/dQw4w9WgXcQ"))
    assert updated.mv == "dQw4w9WgXcQ"
    with pytest.raises(ValueError, match="mv must be a YouTube"):
        lib.update_song(song.id, replace(song, mv="https://example.com/watch?v=dQw4w9WgXcQ"))
    assert lib.get_song(song.id).mv == "dQw4w9WgXcQ"
    assert lib.update_song(song.id, replace(song, mv=" ")).mv is None


def test_set_format(lib: Library, sample: Sample):
    assert lib.set_format(sample.album_id, "cd", "owned").cd == "owned"
    album = lib.set_format(sample.album_id, "vinyl", "wanted")
    assert (album.cd, album.vinyl) == ("owned", "wanted")
    assert lib.set_format(sample.album_id, "cd", None).cd is None
    with pytest.raises(ValueError, match="vinyl must be one of"):
        lib.set_format(sample.album_id, "vinyl", "lost")
    with pytest.raises(ValueError, match="cd or vinyl"):
        lib.set_format(sample.album_id, "tape", "owned")
    with pytest.raises(NotFound):
        lib.set_format(99, "cd", "owned")


# Song videos


def test_song_videos(lib: Library, sample: Sample):
    first, second = sample.song_ids
    lesson = lib.add_video(
        first, SongVideoIn("https://www.youtube.com/watch?v=aaaaaaaaaaa&t=1m30s", " Lesson ")
    )
    assert (lesson.youtube, lesson.title, lesson.start_seconds) == ("aaaaaaaaaaa", "Lesson", 90)
    assert (lesson.song_id, bool(lesson.created_at)) == (first, True)
    cover = lib.add_video(first, SongVideoIn("bbbbbbbbbbb", start_seconds=12))
    live = lib.add_video(first, SongVideoIn("https://youtu.be/ccccccccccc?t=30", start_seconds=5))
    assert (cover.title, cover.start_seconds, live.start_seconds) == (None, 12, 5)
    lib.add_video(second, SongVideoIn("ddddddddddd"))

    assert [v.id for v in lib.list_videos(first)] == [lesson.id, cover.id, live.id]
    lib.move_video(live.id, -1)
    assert [v.id for v in lib.list_videos(first)] == [lesson.id, live.id, cover.id]
    lib.move_video(lesson.id, 9)
    assert [v.id for v in lib.list_videos(first)] == [live.id, cover.id, lesson.id]
    counts = {s.song.id: s.video_count for s in lib.list_songs()}
    assert counts == {first: 3, second: 1}

    updated = lib.update_video(cover.id, SongVideoIn("eeeeeeeeeee", "Cover", 0))
    assert (updated.youtube, updated.title, updated.start_seconds) == ("eeeeeeeeeee", "Cover", None)
    for bad, message in [("", "video is required"), ("nope", "YouTube")]:
        with pytest.raises(ValueError, match=message):
            lib.add_video(first, SongVideoIn(bad))
    with pytest.raises(ValueError, match="start must be positive"):
        lib.update_video(cover.id, SongVideoIn("eeeeeeeeeee", start_seconds=-1))
    with pytest.raises(NotFound):
        lib.add_video(99, SongVideoIn("eeeeeeeeeee"))

    lib.delete_video(cover.id)
    with pytest.raises(NotFound):
        lib.get_video(cover.id)
    with pytest.raises(NotFound):
        lib.delete_video(cover.id)
    lib.delete_song(first)
    with pytest.raises(NotFound):
        lib.get_video(lesson.id)


# Playlists


def test_built_in_playlists(lib: Library, sample: Sample):
    favorites = lib.special_playlist("favorites")
    later = lib.special_playlist("listen_later")
    assert (favorites.name, later.name) == ("Favorites", "Listen Later")
    mine = lib.create_playlist(PlaylistIn("Mine"))
    assert [p.playlist.id for p in lib.list_playlists()] == [favorites.id, later.id, mine.id]
    for playlist in (favorites, later):
        with pytest.raises(ValueError, match="built-in playlist and cannot be deleted"):
            lib.delete_playlist(playlist.id)
        with pytest.raises(ValueError, match="cannot be renamed"):
            lib.update_playlist(playlist.id, PlaylistIn("Other"))
    for name in ("favorites", " Listen later "):
        with pytest.raises(ValueError, match="name of a built-in playlist"):
            lib.create_playlist(PlaylistIn(name))
    Library(lib.path)  # opening again keeps just the two
    assert len(lib.list_playlists()) == 3


def test_marks_fill_the_built_in_playlists(lib: Library, sample: Sample):
    first, second = sample.song_ids
    favorites = lib.special_playlist("favorites").id
    later = lib.special_playlist("listen_later").id

    lib.toggle_favorite("song", second)
    lib.toggle_favorite("song", first)
    lib.toggle_favorite("album", sample.album_id)  # only songs are in playlists
    assert lib.playlist_song_ids(favorites) == [second, first]
    lib.toggle_favorite("song", second)
    assert lib.playlist_song_ids(favorites) == [first]

    lib.update_song(second, replace(lib.get_song(second), listen_later=True))
    song = lib.create_song(SongIn(sample.artist_id, "New", favorite=True, listen_later=True))
    assert lib.playlist_song_ids(favorites) == [first, song.id]
    assert lib.playlist_song_ids(later) == [second, song.id]
    lib.record_play(second)
    assert lib.playlist_song_ids(later) == [song.id]
    lib.update_song(song.id, replace(lib.get_song(song.id), favorite=False))
    assert lib.playlist_song_ids(favorites) == [first]


def test_built_in_playlists_set_the_marks(lib: Library, sample: Sample):
    first, second = sample.song_ids
    favorites = lib.special_playlist("favorites").id
    later = lib.special_playlist("listen_later").id

    assert lib.add_to_playlist(favorites, [second]) == 1
    assert lib.get_song(second).favorite and not lib.get_song(first).favorite
    lib.add_album_to_playlist(later, sample.album_id)
    assert lib.get_song(first).listen_later and lib.get_song(second).listen_later
    lib.remove_from_playlist(later, first)
    assert not lib.get_song(first).listen_later
    lib.set_playlist_songs(favorites, [first])
    assert lib.get_song(first).favorite and not lib.get_song(second).favorite
    lib.move_in_playlist(favorites, first, 1)
    assert lib.get_song(first).favorite
    assert [s.song.id for s in lib.list_songs(favorites=True)] == [first]


def test_old_marks_fill_the_built_in_playlists(tmp_path):
    path = tmp_path / "library.db"
    lib = Library(path)
    sample = add_sample(lib)
    with lib.connect() as conn:  # marks set before the playlists existed
        conn.execute("UPDATE songs SET favorite = 1")
        conn.execute("DELETE FROM playlist_songs")
    lib = Library(path)
    assert lib.playlist_song_ids(lib.special_playlist("favorites").id) == sample.song_ids


def test_youtube_column_becomes_mv(tmp_path):
    path = tmp_path / "library.db"
    add_sample(Library(path))
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE songs RENAME COLUMN mv TO youtube")
        conn.execute("UPDATE songs SET youtube = 'dQw4w9WgXcQ' WHERE id = 1")
    conn.close()
    assert Library(path).get_song(1).mv == "dQw4w9WgXcQ"


def test_playlist_crud(lib: Library, sample: Sample):
    playlist = lib.create_playlist(PlaylistIn("  Night drive "))
    assert playlist.name == "Night drive"
    assert playlist.created_at
    assert lib.update_playlist(playlist.id, PlaylistIn("Late")).name == "Late"
    with pytest.raises(ValueError, match="name is required"):
        lib.create_playlist(PlaylistIn(" "))
    with pytest.raises(ValueError, match="name is required"):
        lib.update_playlist(playlist.id, PlaylistIn(""))
    with pytest.raises(NotFound):
        lib.update_playlist(99, PlaylistIn("X"))

    lib.add_to_playlist(playlist.id, sample.song_ids)
    lib.delete_playlist(playlist.id)
    with pytest.raises(NotFound):
        lib.get_playlist(playlist.id)
    assert len(lib.list_songs()) == 2  # the songs stay
    with pytest.raises(NotFound):
        lib.delete_playlist(playlist.id)


def _folders(lib: Library) -> dict[str, list[str]]:
    return {f.folder.name: [p.playlist.name for p in f.playlists] for f in lib.list_folders()}


def test_every_playlist_is_in_one_folder(lib: Library):
    default, setlists = lib.special_folder("default"), lib.special_folder("setlists")
    assert (default.name, setlists.name) == ("Default", "Setlists")
    mix = lib.create_playlist(PlaylistIn("Mix"))
    assert mix.folder_id == default.id
    rock = lib.create_folder(FolderIn("  Rock  n roll "))
    assert rock.name == "Rock n roll" and rock.kind is None
    lib.create_playlist(PlaylistIn("Loud"), folder_id=rock.id)
    lib.copy_playlist(mix.id, PlaylistIn("Mix copy"), folder_id=rock.id)
    assert _folders(lib) == {  # Default, Setlists, then yours A–Z
        "Default": ["Favorites", "Listen Later", "Mix"],
        "Setlists": [],
        "Rock n roll": ["Loud", "Mix copy"],
    }

    assert lib.move_playlist(mix.id, rock.id).folder_id == rock.id
    assert lib.move_playlist(mix.id, default.id).folder_id == default.id
    with pytest.raises(ValueError, match="Setlists only holds the concerts' setlists"):
        lib.move_playlist(mix.id, setlists.id)
    with pytest.raises(ValueError, match="Setlists only holds"):
        lib.create_playlist(PlaylistIn("Gig"), folder_id=setlists.id)
    with pytest.raises(ValueError, match="built-in playlist and cannot be moved"):
        lib.move_playlist(lib.special_playlist("favorites").id, rock.id)
    with pytest.raises(NotFound):
        lib.move_playlist(mix.id, 99)

    with pytest.raises(ValueError, match="already a folder called Rock n roll"):
        lib.create_folder(FolderIn("ROCK N ROLL"))
    with pytest.raises(ValueError, match="Setlists is the name of a built-in folder"):
        lib.create_folder(FolderIn("setlists"))
    with pytest.raises(ValueError, match="name is required"):
        lib.create_folder(FolderIn(" "))
    assert lib.update_folder(rock.id, FolderIn("rock n roll")).name == "rock n roll"
    for change in (lib.delete_folder, lambda fid: lib.update_folder(fid, FolderIn("X"))):
        for built_in in (default, setlists):
            with pytest.raises(ValueError, match="built-in folder"):
                change(built_in.id)

    lib.delete_folder(rock.id)  # its playlists go to Default
    assert _folders(lib) == {
        "Default": ["Favorites", "Listen Later", "Loud", "Mix", "Mix copy"],
        "Setlists": [],
    }
    with pytest.raises(NotFound):
        lib.get_folder(rock.id)


def test_setlists_folder_holds_exactly_the_concerts_setlists(tmp_path):
    lib = Library(tmp_path / "implicated.db", media_dir=tmp_path)
    rock = lib.create_folder(FolderIn("Rock"))
    gig = lib.create_playlist(PlaylistIn("Gig"), folder_id=rock.id)
    lib.create_playlist(PlaylistIn("gig"))  # the newer one of that name is not the setlist
    concerts = tmp_path / "concerts.csv"
    concerts.write_text(
        "date;band;Want to go;Going;Setlist\n"
        "2026-12-09;Portishead;true;true;GIG\n"
        "2026-12-10;Portishead;true;true;Nobody's\n"
    )
    assert _folders(lib)["Setlists"] == ["Gig"]
    assert _folders(lib)["Default"] == ["Favorites", "Listen Later", "gig"]
    with pytest.raises(ValueError, match="concert's setlist, so it stays in Setlists"):
        lib.move_playlist(gig.id, rock.id)

    # Taken off as a setlist (here by hand in the file), it goes to Default, not back to Rock.
    concerts.write_text("date;band;Want to go;Going;Setlist\n2026-12-09;Portishead;true;true;\n")
    assert _folders(lib) == {
        "Default": ["Favorites", "Listen Later", "Gig", "gig"],
        "Setlists": [],
        "Rock": [],
    }
    lib.sync_setlists([])  # without the file's concerts: none is a setlist
    assert lib.get_playlist(gig.id).folder_id == lib.special_folder("default").id
    concerts.write_bytes(b"\xff\xfe broken")  # an unreadable file changes nothing
    lib.move_playlist(gig.id, rock.id)
    assert lib.get_playlist(gig.id).folder_id == rock.id


def test_old_playlists_go_to_default(tmp_path):
    path = tmp_path / "implicated.db"
    Library(path).create_playlist(PlaylistIn("Old"))
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE playlists SET folder_id = NULL")
    conn.close()
    lib = Library(path)
    default = lib.special_folder("default").id
    assert {p.playlist.folder_id for p in lib.list_playlists()} == {default}


def test_playlist_songs(lib: Library, sample: Sample):
    first, second = sample.song_ids
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    assert lib.add_to_playlist(playlist.id, [second]) == 1
    assert lib.add_to_playlist(playlist.id, [first, second, first]) == 1
    assert lib.playlist_song_ids(playlist.id) == [second, first]

    detail = lib.get_playlist_detail(playlist.id)
    assert [s.song.title for s in detail.songs] == ["Sour Times", "Mysterons"]
    assert detail.songs[0].artist_name == "Portishead"
    summary = lib.list_playlists()[-1]
    assert (summary.song_count, summary.total_seconds) == (2, 302 + 251)
    assert [p.name for p in lib.playlists_with_song(first)] == ["Mix"]

    lib.move_in_playlist(playlist.id, first, -1)
    assert lib.playlist_song_ids(playlist.id) == [first, second]
    lib.move_in_playlist(playlist.id, first, -5)  # stops at the top
    assert lib.playlist_song_ids(playlist.id) == [first, second]
    lib.move_in_playlist(playlist.id, first, 9)
    assert lib.playlist_song_ids(playlist.id) == [second, first]

    lib.remove_from_playlist(playlist.id, second)
    assert lib.playlist_song_ids(playlist.id) == [first]
    with pytest.raises(NotFound):
        lib.remove_from_playlist(playlist.id, second)
    with pytest.raises(NotFound):
        lib.move_in_playlist(playlist.id, second, 1)
    with pytest.raises(NotFound):
        lib.add_to_playlist(playlist.id, [99])
    with pytest.raises(NotFound):
        lib.add_to_playlist(99, [first])
    assert lib.playlist_song_ids(playlist.id) == [first]


def test_set_playlist_songs(lib: Library, sample: Sample):
    first, second = sample.song_ids
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    detail = lib.set_playlist_songs(playlist.id, [second, first])
    assert [s.song.id for s in detail.songs] == [second, first]
    assert lib.set_playlist_songs(playlist.id, []).songs == []
    with pytest.raises(ValueError, match="once"):
        lib.set_playlist_songs(playlist.id, [first, first])
    with pytest.raises(NotFound):
        lib.set_playlist_songs(playlist.id, [99])


def test_add_album_to_playlist(lib: Library, sample: Sample):
    first, second = sample.song_ids
    single = lib.create_song(SongIn(sample.artist_id, "Single"))
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    lib.add_to_playlist(playlist.id, [single.id, second])
    assert lib.add_album_to_playlist(playlist.id, sample.album_id) == 1
    assert lib.playlist_song_ids(playlist.id) == [single.id, second, first]
    assert lib.add_album_to_playlist(playlist.id, sample.album_id) == 0
    with pytest.raises(NotFound):
        lib.add_album_to_playlist(playlist.id, 99)


def test_playlists_lose_deleted_songs(lib: Library, sample: Sample):
    first, second = sample.song_ids
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    lib.add_to_playlist(playlist.id, [first, second])
    lib.delete_song(first)
    assert lib.playlist_song_ids(playlist.id) == [second]
    lib.delete_artist(sample.artist_id)
    assert lib.get_playlist_detail(playlist.id).songs == []


# Tier lists


def _tier_ids(tier_list) -> list[list[int]]:
    return [[s.song.id for s in row.songs] for row in tier_list.tiers]


def test_tier_list_levels(lib: Library, sample: Sample):
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    lib.add_to_playlist(playlist.id, sample.song_ids)
    assert not lib.has_tier_list("playlist", playlist.id)
    assert lib.get_tier_list("playlist", playlist.id).tiers == []
    with pytest.raises(NotFound):
        lib.add_tier("playlist", playlist.id)

    tier_list = lib.create_tier_list("playlist", playlist.id)
    assert [row.tier.name for row in tier_list.tiers] == ["S", "A", "B", "C", "D"]
    assert [s.song.id for s in tier_list.unassigned] == sample.song_ids
    assert lib.create_tier_list("playlist", playlist.id) == tier_list  # kept as it is

    # Added levels take the next letter no level has, up to 10 levels.
    s_tier = tier_list.tiers[0].tier
    lib.rename_tier(tier_list.tiers[2].tier.id, "  Meh  ")
    assert [lib.add_tier("playlist", playlist.id).name for _ in range(5)] == [
        "B",
        "E",
        "F",
        "G",
        "H",
    ]
    with pytest.raises(ValueError, match="at most 10"):
        lib.add_tier("playlist", playlist.id)

    for bad, message in (
        ("  ", "needs a name"),
        ("a", "already a level"),
        ("x" * 33, "at most 32"),
    ):
        with pytest.raises(ValueError, match=message):
            lib.rename_tier(s_tier.id, bad)
    assert lib.rename_tier(s_tier.id, "y" * 32).name == "y" * 32  # the longest
    assert lib.rename_tier(s_tier.id, "Top   tier").name == "Top tier"
    assert lib.rename_tier(s_tier.id, "top TIER").name == "top TIER"  # its own name is fine

    # Deleting a level sends its songs back to the unassigned ones; at least 3 levels stay.
    lib.place_song("playlist", playlist.id, sample.song_ids[0], s_tier.id)
    lib.delete_tier(s_tier.id)
    tier_list = lib.get_tier_list("playlist", playlist.id)
    assert len(tier_list.tiers) == 9 and len(tier_list.unassigned) == 2
    for row in tier_list.tiers[:-3]:
        lib.delete_tier(row.tier.id)
    with pytest.raises(ValueError, match="at least 3"):
        lib.delete_tier(tier_list.tiers[-1].tier.id)

    lib.delete_tier_list("playlist", playlist.id)
    assert not lib.has_tier_list("playlist", playlist.id)
    assert lib.playlist_song_ids(playlist.id) == sample.song_ids


def test_place_songs_in_a_tier_list(lib: Library, sample: Sample):
    first, second = sample.song_ids
    third = lib.create_song(SongIn(sample.artist_id, "Roads", sample.album_id, 3)).id
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    lib.add_to_playlist(playlist.id, [first, second, third])
    s, a, *_ = [row.tier.id for row in lib.create_tier_list("playlist", playlist.id).tiers]

    lib.place_song("playlist", playlist.id, first, s)
    lib.place_song("playlist", playlist.id, second, s)
    tier_list = lib.place_song("playlist", playlist.id, third, s, 0)
    assert _tier_ids(tier_list)[0] == [third, first, second]
    assert tier_list.unassigned == []
    # Moving within a level, to another one, and back to the unassigned songs.
    assert _tier_ids(lib.place_song("playlist", playlist.id, third, s, 99))[0] == [
        first,
        second,
        third,
    ]
    assert _tier_ids(lib.place_song("playlist", playlist.id, first, a))[:2] == [
        [second, third],
        [first],
    ]
    tier_list = lib.place_song("playlist", playlist.id, second, None)
    assert _tier_ids(tier_list)[:2] == [[third], [first]]
    assert [x.song.id for x in tier_list.unassigned] == [second]

    other = lib.create_playlist(PlaylistIn("Other"))
    other_tier = lib.create_tier_list("playlist", other.id).tiers[0].tier.id
    with pytest.raises(NotFound):
        lib.place_song("playlist", playlist.id, first, other_tier)
    with pytest.raises(NotFound):
        lib.place_song("playlist", other.id, first, other_tier)  # not in that playlist

    # Songs leaving the playlist leave its tier list; deleting the playlist deletes it.
    lib.remove_from_playlist(playlist.id, first)
    lib.set_playlist_songs(playlist.id, [third, first])
    assert _tier_ids(lib.get_tier_list("playlist", playlist.id))[:2] == [[third], []]
    lib.delete_playlist(playlist.id)
    with lib.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tiers").fetchone()[0] == 5  # Other's


def test_place_many_songs_at_once(lib: Library, sample: Sample):
    first, second = sample.song_ids
    more = [
        lib.create_song(SongIn(sample.artist_id, f"Song {n}", sample.album_id, n + 3)).id
        for n in range(3)
    ]
    s, a, *_ = [row.tier.id for row in lib.create_tier_list("album", sample.album_id).tiers]
    lib.place_songs("album", sample.album_id, [first, second], s)
    lib.place_songs("album", sample.album_id, [more[0]], a)

    # In the order given, before the song at position among the songs that stay, from any
    # level or the unassigned ones; duplicates count once.
    tier_list = lib.place_songs("album", sample.album_id, [more[2], first, more[1], more[2]], s, 1)
    assert _tier_ids(tier_list)[:2] == [[second, more[2], first, more[1]], [more[0]]]
    tier_list = lib.place_songs("album", sample.album_id, [second, more[0]], a, 0)
    assert _tier_ids(tier_list)[:2] == [[more[2], first, more[1]], [second, more[0]]]
    tier_list = lib.place_songs("album", sample.album_id, [first, more[0]], None)
    assert _tier_ids(tier_list)[:2] == [[more[2], more[1]], [second]]
    assert [x.song.id for x in tier_list.unassigned] == [first, more[0]]

    with pytest.raises(ValueError, match="pick a song"):
        lib.place_songs("album", sample.album_id, [], s)
    other = lib.create_song(SongIn(sample.artist_id, "Elsewhere")).id
    with pytest.raises(NotFound):  # nothing moves when one of them cannot
        lib.place_songs("album", sample.album_id, [second, other], s)
    assert _tier_ids(lib.get_tier_list("album", sample.album_id))[1] == [second]


def test_built_in_tier_lists_follow_the_marks(lib: Library, sample: Sample):
    first, _second = sample.song_ids
    favorites = lib.special_playlist("favorites")
    lib.toggle_favorite("song", first)
    top = lib.create_tier_list("playlist", favorites.id).tiers[0].tier.id
    lib.place_song("playlist", favorites.id, first, top)
    lib.toggle_favorite("song", first)
    assert _tier_ids(lib.get_tier_list("playlist", favorites.id))[0] == []


def test_auto_tier(lib: Library, sample: Sample):
    first, second = sample.song_ids
    other = lib.create_album(AlbumIn(sample.artist_id, "Third", 2008)).id
    more = [
        lib.create_song(SongIn(sample.artist_id, f"Song {n}", other, n + 1)).id for n in range(5)
    ]
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    lib.add_to_playlist(playlist.id, [first, second, *more])
    tiers = [row.tier.id for row in lib.create_tier_list("playlist", playlist.id).tiers]
    # Neither a favorite, on a favorite album, nor played: stays unassigned, and leaves the
    # level it was in; so do the levels after the third.
    lib.place_song("playlist", playlist.id, more[4], tiers[0])
    lib.place_song("playlist", playlist.id, more[3], tiers[4])
    plays = {first: 1, second: 5, more[0]: 2, more[1]: 9, more[2]: 3, more[3]: 4}
    for song_id, count in plays.items():
        for _ in range(count):
            lib.record_play(song_id)
    lib.toggle_favorite("song", more[0])
    lib.toggle_favorite("song", first)
    lib.toggle("album", sample.album_id, "favorite")
    levels = lib.auto_tier_levels("playlist", playlist.id)
    assert [[s.song.id for s in level] for level in levels] == [
        [more[0], first],
        [second],
        [more[1], more[3], more[2]],
    ]

    assert lib.auto_tier("playlist", playlist.id) == 6
    tier_list = lib.get_tier_list("playlist", playlist.id)
    # Favorites, then songs on favorite albums (Sour Times, as Mysterons is a favorite), then
    # played songs; each level by plays, most first.
    assert _tier_ids(tier_list) == [[more[0], first], [second], [more[1], more[3], more[2]], [], []]
    assert [s.song.id for s in tier_list.unassigned] == [more[4]]

    # A tier list of fewer than 3 levels (from before 3 was the least) gets a third one.
    with lib.connect() as conn:
        conn.execute("DELETE FROM tiers WHERE id IN (?, ?, ?)", tuple(tiers[2:]))
    lib.auto_tier("playlist", playlist.id)
    tier_list = lib.get_tier_list("playlist", playlist.id)
    assert [row.tier.name for row in tier_list.tiers] == ["S", "A", "B"]
    assert _tier_ids(tier_list)[2] == [more[1], more[3], more[2]]


def test_album_and_artist_tier_lists(lib: Library, sample: Sample):
    first, second = sample.song_ids
    single = lib.create_song(SongIn(sample.artist_id, "Single")).id
    later = lib.create_album(AlbumIn(sample.artist_id, "Third", 2008))
    roads = lib.create_song(SongIn(sample.artist_id, "Machine Gun", later.id, 1)).id
    with pytest.raises(NotFound):
        lib.create_tier_list("album", 9999)
    with pytest.raises(NotFound):
        lib.create_tier_list("song", first)

    # An album ranks its songs, in track order; an artist all of theirs, album by album.
    album = lib.create_tier_list("album", sample.album_id)
    assert album.name == "Dummy" and len(album.tiers) == 5
    assert [s.song.id for s in album.unassigned] == [first, second]
    artist = lib.create_tier_list("artist", sample.artist_id)
    assert artist.name == "Portishead"
    assert [s.song.id for s in artist.unassigned] == [first, second, roads, single]
    with pytest.raises(NotFound):
        lib.place_song("album", sample.album_id, roads, album.tiers[0].tier.id)

    # Each is its own: the same song has a place in both.
    lib.place_song("album", sample.album_id, first, album.tiers[0].tier.id)
    lib.place_song("artist", sample.artist_id, first, artist.tiers[4].tier.id)
    assert _tier_ids(lib.get_tier_list("album", sample.album_id))[0] == [first]
    assert _tier_ids(lib.get_tier_list("artist", sample.artist_id))[4] == [first]
    tier = lib.add_tier("album", sample.album_id)
    assert tier.owner == ("album", sample.album_id) and tier.name == "E"
    assert lib.get_tier(artist.tiers[0].tier.id).owner == ("artist", sample.artist_id)

    # A song moved to another album leaves the album's tier list (on the next change to it).
    song = lib.get_song(first)
    lib.update_song(first, replace(song, album_id=later.id))
    assert _tier_ids(lib.get_tier_list("album", sample.album_id))[0] == []
    assert _tier_ids(lib.get_tier_list("artist", sample.artist_id))[4] == [first]

    lib.record_play(second)
    assert lib.auto_tier("album", sample.album_id) == 1
    lib.delete_album(sample.album_id)
    lib.delete_artist(sample.artist_id)
    with lib.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tiers").fetchone()[0] == 0


def test_old_tier_lists_are_kept(tmp_path):
    """Tier lists were first of playlists only, their playlist_id required."""
    path = tmp_path / "old.db"
    lib = Library(path)
    pid = lib.create_playlist(PlaylistIn("Mix")).id
    song = lib.create_song(SongIn(lib.create_artist(ArtistIn("A")).id, "Song")).id
    lib.add_to_playlist(pid, [song])
    with sqlite3.connect(path) as conn:
        conn.executescript(
            f"""DROP TABLE tier_songs; DROP TABLE tiers;
            CREATE TABLE tiers (id INTEGER PRIMARY KEY,
                playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
                position INTEGER NOT NULL, name TEXT NOT NULL);
            CREATE TABLE tier_songs (
                tier_id INTEGER NOT NULL REFERENCES tiers(id) ON DELETE CASCADE,
                song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
                position INTEGER NOT NULL, PRIMARY KEY (tier_id, song_id));
            INSERT INTO tiers VALUES (7, {pid}, 0, 'Top'), (8, {pid}, 1, 'Bottom');
            INSERT INTO tier_songs VALUES (8, {song}, 0);"""
        )
    lib = Library(path)
    tier_list = lib.get_tier_list("playlist", pid)
    assert [row.tier.name for row in tier_list.tiers] == ["Top", "Bottom"]
    assert _tier_ids(tier_list) == [[], [song]]
    lib.create_tier_list("album", lib.create_album(AlbumIn(1, "New")).id)
    with sqlite3.connect(path) as conn:
        assert "tiers_new" not in str(conn.execute("SELECT sql FROM sqlite_master").fetchall())
    lib.delete_playlist(pid)
    with lib.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tier_songs").fetchone()[0] == 0


def test_tier_songs_pointing_at_a_renamed_table_are_repaired(tmp_path):
    """A first take on the migration renamed ``tiers`` away, and SQLite pointed
    ``tier_songs`` at the renamed table, then dropped."""
    path = tmp_path / "broken.db"
    lib = Library(path)
    pid = lib.create_playlist(PlaylistIn("Mix")).id
    song = lib.create_song(SongIn(lib.create_artist(ArtistIn("A")).id, "Song")).id
    lib.add_to_playlist(pid, [song])
    tier = lib.create_tier_list("playlist", pid).tiers[1].tier.id
    lib.place_song("playlist", pid, song, tier)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("ALTER TABLE tiers RENAME TO tiers_old")
        create = SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS tiers (") :].split(";")[0]
        conn.execute(create)
        conn.execute("INSERT INTO tiers SELECT * FROM tiers_old")
        conn.execute("DROP TABLE tiers_old")
        assert (
            "tiers_old"
            in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'tier_songs'").fetchone()[0]
        )
    with pytest.raises(sqlite3.OperationalError, match="tiers_old"), sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM tier_songs")

    lib = Library(path)
    assert _tier_ids(lib.get_tier_list("playlist", pid))[1] == [song]
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert "tiers_old" not in str(conn.execute("SELECT sql FROM sqlite_master").fetchall())
    lib.delete_playlist(pid)
    with lib.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tier_songs").fetchone()[0] == 0


# Stats


def test_stats_without_plays(lib: Library, sample: Sample):
    other = lib.create_artist(ArtistIn("Bristol Band", genres=["trip hop", "Rock"]))
    lib.create_artist(ArtistIn("Silent", genres=["rock"]))
    lib.create_album(AlbumIn(other.id, "Old", 1987))

    stats = lib.stats(days=7)
    assert (stats.artists, stats.albums, stats.songs, stats.plays) == (3, 2, 2, 0)
    assert stats.total_seconds == 553
    assert len(stats.plays_per_day) == 7 and all(p.value == 0 for p in stats.plays_per_day)
    assert stats.top_artists == []
    assert [(p.label, p.value) for p in stats.songs_per_artist] == [
        ("Portishead", 2),
        ("Bristol Band", 0),
        ("Silent", 0),
    ]
    # Spellings differing in case count together, under the first one seen; ties go A-Z.
    assert [(p.label, p.value) for p in stats.genres] == [("Rock", 2), ("Trip hop", 2)]
    assert [(p.label, p.value) for p in stats.albums_per_decade] == [("1980s", 1), ("1990s", 1)]
    assert next((p.label, p.value) for p in stats.ratings) == ("★★★★★", 1)


def test_stats_with_plays(lib: Library, sample: Sample):
    lib.record_play(sample.song_ids[0])
    lib.record_play(sample.song_ids[0])
    lib.record_play(sample.song_ids[1], "2000-01-01T00:00:00+00:00")  # outside the window

    stats = lib.stats(days=3, top=1)
    assert stats.plays == 3
    assert [p.value for p in stats.plays_per_day] == [0, 0, 2]
    assert [(p.label, p.value) for p in stats.top_artists] == [("Portishead", 3)]
    assert len(stats.songs_per_artist) == 1


# Storage


def test_transaction_commits_once_and_rolls_back(lib: Library, sample: Sample):
    with lib.transaction():
        lib.create_artist(ArtistIn("Kept"))
        with lib.transaction():  # nesting joins the outer transaction
            lib.create_artist(ArtistIn("Also kept"))
    assert lib.find_artist("Kept") and lib.find_artist("Also kept")

    with pytest.raises(RuntimeError), lib.transaction():
        lib.create_artist(ArtistIn("Rolled back"))
        lib.delete_song(sample.song_ids[0])
        raise RuntimeError
    assert lib.find_artist("Rolled back") is None
    assert lib.get_song(sample.song_ids[0])


def test_old_databases_get_new_columns(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """CREATE TABLE artists (id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT,
                   formed_year INTEGER, genres TEXT NOT NULL DEFAULT '[]', bio TEXT,
                   favorite INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
               CREATE TABLE albums (id INTEGER PRIMARY KEY, artist_id INTEGER NOT NULL,
                   title TEXT NOT NULL, year INTEGER, kind TEXT NOT NULL DEFAULT 'album',
                   rating INTEGER, notes TEXT, favorite INTEGER NOT NULL DEFAULT 0,
                   created_at TEXT NOT NULL);
               CREATE TABLE songs (id INTEGER PRIMARY KEY, artist_id INTEGER NOT NULL,
                   album_id INTEGER, title TEXT NOT NULL, track_number INTEGER,
                   duration_seconds INTEGER, rating INTEGER, notes TEXT,
                   favorite INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
               INSERT INTO artists (name, created_at) VALUES ('Old', '2020-01-01');
               INSERT INTO albums (artist_id, title, created_at) VALUES (1, 'Old album', '2020');
               INSERT INTO songs (artist_id, title, created_at) VALUES (1, 'Old song', '2020');"""
        )
    conn.close()

    lib = Library(path)
    assert lib.get_artist(1).languages == []
    assert lib.get_album(1).cover is None
    assert (lib.get_artist(1).wiki, lib.get_artist(1).image) == (None, None)
    assert lib.get_song(1).lyrics is None
    assert (lib.get_artist(1).notes, lib.get_artist(1).listen_later) == (None, False)
    assert lib.get_artist(1).rating is None
    album = lib.get_album(1)
    assert (album.cd, album.vinyl, album.listen_later, album.unreleased) == (
        None,
        None,
        False,
        False,
    )
    assert (lib.get_song(1).mv, lib.get_song(1).listen_later) == (None, False)
    assert [p.playlist.kind for p in lib.list_playlists()] == ["favorites", "listen_later"]
    Library(path)  # opening again is a no-op


# Lyrics files


@pytest.fixture
def files_lib(tmp_path) -> Library:
    return Library(tmp_path / "local" / "implicated.db", tmp_path / "local")


def test_songs_get_a_lyrics_file(files_lib: Library, tmp_path):
    sample = add_sample(files_lib)
    folder = tmp_path / "local" / "bands" / "Portishead" / "songs"
    assert sorted(p.name for p in folder.iterdir()) == ["Mysterons.txt", "Sour Times.txt"]
    assert files_lib.lyrics_path(sample.song_ids[0]) == folder / "Mysterons.txt"
    assert (folder / "Mysterons.txt").read_text() == ""

    # An existing file is used as it is, even when its case differs.
    (folder / "roads.txt").write_text("Oh, can't anybody see\n")
    roads = files_lib.create_song(SongIn(sample.artist_id, "Roads / Live"))
    assert files_lib.lyrics_path(roads.id) == folder / "Roads _ Live.txt"
    files_lib.update_song(roads.id, replace(roads, title="Roads"))
    assert files_lib.lyrics_path(roads.id) == folder / "roads.txt"
    assert files_lib.reload_lyrics(roads.id).lyrics == "Oh, can't anybody see"
    assert len(list(folder.iterdir())) == 4  # Roads _ Live.txt stays: Roads.txt existed


def test_renaming_a_song_moves_its_file(files_lib: Library, tmp_path):
    sample = add_sample(files_lib)
    folder = tmp_path / "local" / "bands" / "Portishead" / "songs"
    (folder / "Sour Times.txt").write_text("Nobody loves me\n")
    song = files_lib.get_song(sample.song_ids[1])
    files_lib.update_song(song.id, replace(song, title="Sour Times?"))  # same file name
    assert (folder / "Sour Times.txt").exists()
    files_lib.update_song(song.id, replace(song, title="Sour Times (Nobody Loves Me)"))
    assert not (folder / "Sour Times.txt").exists()
    assert files_lib.reload_lyrics(song.id).lyrics == "Nobody loves me"

    # The same song on another album shares the file, so renaming one copies it.
    single = files_lib.create_song(SongIn(sample.artist_id, "Sour Times (Nobody Loves Me)"))
    assert files_lib.lyrics_path(single.id) == folder / "Sour Times (Nobody Loves Me).txt"
    files_lib.update_song(single.id, replace(single, title="Sour Times (Edit)"))
    assert (folder / "Sour Times (Nobody Loves Me).txt").read_text() == "Nobody loves me\n"
    assert (folder / "Sour Times (Edit).txt").read_text() == "Nobody loves me\n"


def test_deleting_a_song_removes_only_an_empty_file(files_lib: Library, tmp_path):
    sample = add_sample(files_lib)
    folder = tmp_path / "local" / "bands" / "Portishead" / "songs"
    (folder / "Sour Times.txt").write_text("Nobody loves me\n")
    twin = files_lib.create_song(SongIn(sample.artist_id, "mysterons"))
    files_lib.delete_song(twin.id)
    assert (folder / "Mysterons.txt").exists()  # Mysterons still uses it
    for song_id in sample.song_ids:
        files_lib.delete_song(song_id)
    assert [p.name for p in folder.iterdir()] == ["Sour Times.txt"]


def test_reload_lyrics(files_lib: Library, lib: Library, sample: Sample):
    song_id = add_sample(files_lib).song_ids[0]
    path = files_lib.lyrics_path(song_id)
    path.unlink()
    files_lib.set_lyrics(song_id, "Kept")
    assert files_lib.reload_lyrics(song_id).lyrics == "Kept"  # the file is made from them
    assert path.read_text() == "Kept\n"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match=r"Mysterons.txt is not UTF-8"):
        files_lib.reload_lyrics(song_id)
    with pytest.raises(NotFound):
        files_lib.lyrics_path(99)

    # Without an info folder there are no files.
    assert lib.lyrics_path(sample.song_ids[0]) is None
    assert lib.reload_lyrics(sample.song_ids[0]).lyrics is None


def test_timed_lyrics(files_lib: Library, lib: Library, sample: Sample):
    song_id = add_sample(files_lib).song_ids[0]
    text = files_lib.lyrics_path(song_id)
    assert files_lib.lrc_path(song_id) is None and files_lib.timed_lyrics(song_id) == []

    lrc = text.with_name("mysterons.lrc")  # names match ignoring case
    lrc.write_text("[00:01.00]Timed words\n[00:02.00]")
    assert files_lib.lrc_path(song_id) == lrc
    assert files_lib.timed_lyrics(song_id) == [TimedLine(1000, "Timed words"), TimedLine(2000, "")]

    # An empty lyrics file takes the words, so they are not missing; written lyrics stay.
    assert files_lib.reload_lyrics(song_id).lyrics == "Timed words"
    assert text.read_text() == ""
    text.write_text("Written words")
    assert files_lib.reload_lyrics(song_id).lyrics == "Written words"

    text.write_text("")
    lrc.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match=r"(?i)mysterons.lrc is not UTF-8"):
        files_lib.reload_lyrics(song_id)
    lrc.unlink()
    assert files_lib.reload_lyrics(song_id).lyrics is None

    assert lib.lrc_path(sample.song_ids[0]) is None  # no info folder, no files
    assert lib.timed_lyrics(sample.song_ids[0]) == []


def test_renamed_songs_take_their_timed_lyrics(files_lib: Library):
    sample = add_sample(files_lib)
    song_id = sample.song_ids[0]
    old = files_lib.lyrics_path(song_id).with_suffix(".lrc")
    old.write_text("[00:01.00]Words")

    def rename(id_: int, title: str) -> None:
        song = files_lib.get_song(id_)
        files_lib.update_song(id_, SongIn(song.artist_id, title, album_id=song.album_id))

    rename(song_id, "Renamed")
    moved = old.with_name("Renamed.lrc")
    assert moved.is_file() and not old.exists()

    # Another song with the same title keeps its file: this one takes a copy.
    twin = files_lib.create_song(SongIn(sample.artist_id, "Renamed"))
    rename(twin.id, "Copied")
    assert moved.is_file() and moved.with_name("Copied.lrc").read_text() == "[00:01.00]Words"


def test_tab_path(files_lib: Library, lib: Library, sample: Sample, tmp_path):
    song_id = add_sample(files_lib).song_ids[0]
    folder = tmp_path / "local" / "bands" / "Portishead" / "tabs"
    assert files_lib.tab_path(song_id) is None  # no tabs folder yet
    assert files_lib.new_tab_path(song_id) == folder / "Mysterons.gp5"

    folder.mkdir()
    (folder / "Sour Times.gp5").write_bytes(b"other song")
    (folder / "MYSTERONS.gpx").write_bytes(b"gpx")
    assert files_lib.tab_path(song_id) == folder / "MYSTERONS.gpx"  # case does not matter
    (folder / "Mysterons.gp5").write_bytes(b"gp5")
    assert files_lib.tab_path(song_id) == folder / "Mysterons.gp5"  # .gp5 goes first
    with pytest.raises(NotFound):
        files_lib.tab_path(99)

    # Without an info folder there are no tabs.
    assert lib.tab_path(sample.song_ids[0]) is None
    assert lib.new_tab_path(sample.song_ids[0]) is None


def test_renaming_a_song_moves_its_tab(files_lib: Library, tmp_path):
    sample = add_sample(files_lib)
    folder = tmp_path / "local" / "bands" / "Portishead" / "tabs"
    folder.mkdir()
    (folder / "Sour Times.gp").write_bytes(b"tab")
    song = files_lib.get_song(sample.song_ids[1])
    files_lib.update_song(song.id, replace(song, title="Sour Times (Nobody Loves Me)"))
    assert [p.name for p in folder.iterdir()] == ["Sour Times (Nobody Loves Me).gp"]

    # The same song on another album shares the tab, so renaming one copies it.
    single = files_lib.create_song(SongIn(sample.artist_id, "Sour Times (Nobody Loves Me)"))
    files_lib.update_song(single.id, replace(single, title="Sour Times (Edit)"))
    assert files_lib.tab_path(single.id) == folder / "Sour Times (Edit).gp"
    assert files_lib.tab_path(song.id) == folder / "Sour Times (Nobody Loves Me).gp"

    # Deleting a song keeps its tab, like lyrics someone wrote.
    files_lib.delete_song(single.id)
    assert (folder / "Sour Times (Edit).gp").read_bytes() == b"tab"


def test_list_artists_by_origin_genre_and_language(lib: Library, sample: Sample):
    lib.create_artist(ArtistIn("Soda Stereo", "Argentina", genres=["Rock"], languages=["Spanish"]))
    lib.create_artist(ArtistIn("Air", "France", genres=["Trip hop"], languages=["English"]))

    def names(**filters):
        return [a.artist.name for a in lib.list_artists(**filters)]

    assert names(country="argentina") == ["Soda Stereo"]
    assert names(genre="trip HOP") == ["Air", "Portishead"]
    assert names(language="English") == ["Air"]
    assert names(genre="Trip hop", country="France") == ["Air"]
    assert names(genre="Rock", language="English") == []
    assert names(country="", genre=None) == ["Air", "Portishead", "Soda Stereo"]


def test_copy_album(lib: Library, sample: Sample, image):
    first, second = sample.song_ids
    lib.update_album(
        sample.album_id,
        AlbumIn(sample.artist_id, "Dummy", 1994, rating=5, notes="Bristol", cd="owned"),
    )
    lib.set_cover(sample.album_id, image("dummy.jpg", b"dummy"))
    lib.toggle_favorite("song", first)
    lib.set_lyrics(first, "Did you really want")
    lib.add_video(first, SongVideoIn("aaaaaaaaaaa", "Lesson", 12))
    lib.record_play(second)
    tricky = lib.create_artist(ArtistIn("Tricky"))
    lib.set_featuring(second, [tricky.id])

    copy = lib.copy_album(sample.album_id, " Dummy (Deluxe) ")
    assert copy.id != sample.album_id
    assert (copy.title, copy.year, copy.rating, copy.notes, copy.cd) == (
        "Dummy (Deluxe)",
        1994,
        5,
        "Bristol",
        "owned",
    )
    assert copy.cover and copy.cover != lib.get_album(sample.album_id).cover
    assert lib.same_cover_albums(copy.id)[0].id == sample.album_id
    songs = lib.list_songs(album_id=copy.id, order="track")
    assert [(s.song.title, s.song.track_number, s.song.duration_seconds) for s in songs] == [
        ("Mysterons", 1, 302),
        ("Sour Times", 2, 251),
    ]
    mysterons, sour_times = (s.song for s in songs)
    assert (mysterons.favorite, mysterons.lyrics) == (True, "Did you really want")
    video = lib.list_videos(mysterons.id)[0]
    assert (video.youtube, video.title, video.start_seconds) == ("aaaaaaaaaaa", "Lesson", 12)
    assert songs[1].play_count == 0  # plays stay with the original
    assert [a.id for a in lib.list_featuring(sour_times.id)] == [tricky.id]
    assert len(lib.featured_songs(tricky.id)) == 2
    assert len(lib.list_songs(album_id=sample.album_id)) == 2


def test_copy_album_needs_a_new_name(lib: Library, sample: Sample):
    lib.create_album(AlbumIn(sample.artist_id, "Third"))
    for title in ("Dummy", " dummy ", "", "third"):
        with pytest.raises(ValueError):
            lib.copy_album(sample.album_id, title)
    with pytest.raises(NotFound):
        lib.copy_album(99, "Anything")
    assert len(lib.list_albums()) == 2


def test_no_own_cover_filter(lib: Library, sample: Sample, image):
    deluxe = lib.create_album(AlbumIn(sample.artist_id, "Dummy (Deluxe)"))
    third = lib.create_album(AlbumIn(sample.artist_id, "Third"))

    def albums():
        return {a.album.title: a.shared_cover for a in lib.list_albums(no_own_cover=True)}

    assert albums() == {"Dummy": False, "Dummy (Deluxe)": False, "Third": False}
    lib.set_cover(sample.album_id, image("dummy.jpg", b"dummy"))
    lib.set_cover(deluxe.id, image("dummy.jpg", b"dummy"))
    assert albums() == {"Dummy": True, "Dummy (Deluxe)": True, "Third": False}
    assert [a.title for a in lib.same_cover_albums(sample.album_id)] == ["Dummy (Deluxe)"]
    assert lib.same_cover_albums(third.id) == []
    lib.set_cover(deluxe.id, image("deluxe.jpg", b"deluxe"))
    lib.set_cover(third.id, image("third.jpg", b"third"))
    assert albums() == {}
    assert not any(a.shared_cover for a in lib.list_albums())


def test_missing_lyrics_filters(lib: Library, sample: Sample):
    first, second = sample.song_ids
    other = lib.create_album(AlbumIn(sample.artist_id, "Third"))
    lib.create_song(SongIn(sample.artist_id, "Threads", album_id=other.id, no_lyrics=True))

    def songs():
        return [s.song.title for s in lib.list_songs(missing_lyrics=True)]

    def albums():
        return [a.album.title for a in lib.list_albums(missing_lyrics=True)]

    assert (songs(), albums()) == (["Mysterons", "Sour Times"], ["Dummy"])
    lib.set_lyrics(first, "Did you really want")
    assert (songs(), albums()) == (["Sour Times"], ["Dummy"])
    lib.set_lyrics(second, "Nobody loves me")
    assert (songs(), albums()) == ([], [])


def test_cart(lib: Library, sample: Sample):
    other = lib.create_album(AlbumIn(sample.artist_id, "Portishead", 1997, cd="wanted"))
    lib.set_format(sample.album_id, "cd", "owned")
    options = [(o.album.title, o.format, o.state) for o in lib.cart_options()]
    assert options == [
        ("Portishead", "cd", "wanted"),  # wanted first
        ("Dummy", "vinyl", None),
        ("Portishead", "vinyl", None),
        ("Dummy", "cd", "owned"),  # owned last
    ]
    assert [(o.album.title, o.state) for o in lib.cart_options("cd")] == [
        ("Portishead", "wanted"),
        ("Dummy", "owned"),
    ]
    with pytest.raises(ValueError, match="format must be one of cd, vinyl"):
        lib.cart_options("tape")

    lib.add_to_cart(CartItemIn(other.id, "cd", 19.99, "shop.example/portishead"))
    owned = lib.add_to_cart(CartItemIn(sample.album_id, "cd", 0.1, quantity=3))
    lib.add_to_cart(CartItemIn(sample.album_id, "vinyl", 0.2))
    cart = lib.get_cart()
    assert cart.total == 20.49  # added up in cents, so no 20.490000000000002
    assert [
        (line.album.title, line.item.format, line.subtotal, line.owned) for line in cart.lines
    ] == [
        ("Portishead", "cd", 19.99, False),
        ("Dummy", "cd", 0.3, True),
        ("Dummy", "vinyl", 0.2, False),
    ]
    assert cart.lines[0].item.link == "https://shop.example/portishead"
    assert cart.editing is None
    assert [(o.album.title, o.format) for o in lib.cart_options()] == [("Portishead", "vinyl")]

    with pytest.raises(ValueError, match="Dummy on CD is already in the cart"):
        lib.add_to_cart(CartItemIn(sample.album_id, "cd", 5))
    with pytest.raises(ValueError, match="format must be one of cd, vinyl"):
        lib.add_to_cart(CartItemIn(other.id, "tape", 5))
    with pytest.raises(ValueError, match="price must be a number, 0 or more"):
        lib.add_to_cart(CartItemIn(other.id, "vinyl", -1))
    for quantity in (0, -2, True):
        with pytest.raises(ValueError, match="quantity must be a whole number, 1 or more"):
            lib.add_to_cart(CartItemIn(other.id, "vinyl", 5, quantity=quantity))
    with pytest.raises(ValueError, match="link must be a web address"):
        lib.add_to_cart(CartItemIn(other.id, "vinyl", 5, "javascript:alert(1)"))
    with pytest.raises(NotFound):
        lib.add_to_cart(CartItemIn(99, "cd", 5))

    updated = lib.update_cart_item(owned.id, replace(owned, price=12.5, link=None, quantity=2))
    assert (updated.price, updated.link, updated.quantity) == (12.5, None, 2)
    lib.remove_from_cart(owned.id)
    with pytest.raises(NotFound):
        lib.remove_from_cart(owned.id)
    lib.delete_album(other.id)  # takes its cart item along
    assert [line.item.format for line in lib.get_cart().lines] == ["vinyl"]
    lib.clear_cart()
    assert lib.get_cart().lines == []


def test_budgets(lib: Library, sample: Sample):
    with pytest.raises(ValueError, match="the cart is empty"):
        lib.make_budget(BudgetIn("Nothing"))
    lib.set_format(sample.album_id, "cd", "owned")
    lib.add_to_cart(CartItemIn(sample.album_id, "vinyl", 30, quantity=2))
    lib.add_to_cart(CartItemIn(sample.album_id, "cd", 10, "shop.example/cd"))
    with pytest.raises(ValueError, match="name is required"):
        lib.make_budget(BudgetIn("  "))
    birthday = lib.make_budget(BudgetIn(" Birthday "))
    assert birthday.name == "Birthday" and not birthday.bought_at
    assert lib.get_cart().lines == []  # saved and emptied
    detail = lib.get_budget_detail(birthday.id)
    assert detail.total == 70
    assert [(line.item.format, line.item.quantity, line.owned) for line in detail.lines] == [
        ("vinyl", 2, False),
        ("cd", 1, True),
    ]
    assert detail.lines[1].item.link == "https://shop.example/cd"

    # Editing loads it into the cart, replacing what was there; saving puts it back.
    lib.add_to_cart(CartItemIn(sample.album_id, "vinyl", 1))
    cart = lib.edit_budget(birthday.id)
    assert cart.editing.name == "Birthday" and cart.total == 70
    with pytest.raises(ValueError, match="Birthday is being edited in the cart"):
        lib.buy_budget(birthday.id)
    cd = cart.lines[1].item
    lib.remove_from_cart(cd.id)
    saved = lib.make_budget(BudgetIn("Birthday gift"))
    assert saved.id == birthday.id and saved.name == "Birthday gift" and not saved.in_cart
    assert lib.get_budget_detail(birthday.id).total == 60
    assert lib.get_cart() == Cart()

    # Deleting the cart while editing leaves the budget as it was saved.
    lib.edit_budget(birthday.id)
    lib.clear_cart()
    assert not lib.get_budget(birthday.id).in_cart
    assert lib.get_budget_detail(birthday.id).total == 60

    # Buying marks the albums owned and keeps the budget, bought.
    bought = lib.buy_budget(birthday.id)
    assert bought.bought_at
    assert lib.get_album(sample.album_id).vinyl == "owned"
    for change in (lib.buy_budget, lib.edit_budget):
        with pytest.raises(ValueError, match="already bought"):
            change(birthday.id)
    assert not any(line.owned for line in lib.get_budget_detail(birthday.id).lines)

    # Buying the cart saves it as a bought budget.
    other = lib.create_album(AlbumIn(sample.artist_id, "Portishead", 1997, vinyl="wanted"))
    lib.add_to_cart(CartItemIn(other.id, "vinyl", 25))
    later = lib.make_budget(BudgetIn("Later"))
    lib.add_to_cart(CartItemIn(other.id, "cd", 15))
    now = lib.buy_cart(BudgetIn("Now"))
    assert now.bought_at and lib.get_album(other.id).cd == "owned"
    assert lib.get_album(other.id).vinyl == "wanted"  # only in Later, not bought yet
    assert [b.budget.name for b in lib.list_budgets()] == ["Later", "Now", "Birthday gift"]

    lib.delete_budget(later.id)
    with pytest.raises(NotFound):
        lib.get_budget(later.id)
    with pytest.raises(NotFound):
        lib.edit_budget(99)


def test_cart_quantity_steps(lib: Library, sample: Sample):
    item = lib.add_to_cart(CartItemIn(sample.album_id, "cd", 10))
    assert lib.change_cart_quantity(item.id, 1).quantity == 2
    assert lib.change_cart_quantity(item.id, -1).quantity == 1
    assert lib.change_cart_quantity(item.id, -1) is None  # no copies left: out of the cart
    assert lib.get_cart().lines == []
    with pytest.raises(NotFound):
        lib.change_cart_quantity(item.id, 1)


def test_buying_drops_albums_from_other_budgets(lib: Library, sample: Sample):
    other = lib.create_album(AlbumIn(sample.artist_id, "Portishead", 1997))

    def budget(name, *items):
        for album_id, fmt in items:
            lib.add_to_cart(CartItemIn(album_id, fmt, 10))
        return lib.make_budget(BudgetIn(name))

    only_dummy = budget("Only Dummy", (sample.album_id, "cd"))
    both = budget("Both", (sample.album_id, "cd"), (other.id, "cd"))
    vinyl = budget("Vinyl", (sample.album_id, "vinyl"))  # another format: not the same
    bought = budget("Bought", (sample.album_id, "cd"))
    lib.buy_budget(bought.id)  # a record, never touched

    lib.add_to_cart(CartItemIn(sample.album_id, "cd", 12))
    overlaps = lib.budget_overlaps()
    assert [
        (o.budget.name, [line.album.title for line in o.lines], o.emptied) for o in overlaps
    ] == [
        ("Both", ["Dummy"], False),
        ("Only Dummy", ["Dummy"], True),
    ]
    # The budget being bought, or edited in the cart, is not another budget.
    assert [o.budget.name for o in lib.budget_overlaps(only_dummy.id)] == ["Both"]
    lib.buy_cart(BudgetIn("Today"), drop_from_others=True)
    with pytest.raises(NotFound):
        lib.get_budget(only_dummy.id)  # left empty, so deleted
    assert [line.album.title for line in lib.get_budget_detail(both.id).lines] == ["Portishead"]
    assert len(lib.get_budget_detail(vinyl.id).lines) == 1
    assert len(lib.get_budget_detail(bought.id).lines) == 1

    # Without dropping, the other budgets keep them.
    lib.add_to_cart(CartItemIn(other.id, "cd", 9))
    lib.buy_cart(BudgetIn("Keep"))
    assert [line.album.title for line in lib.get_budget_detail(both.id).lines] == ["Portishead"]
    assert lib.budget_overlaps(both.id) == []  # the others holding it were bought


def test_record_album_play(lib: Library, sample: Sample):
    song_id = sample.song_ids[0]
    lib.toggle("song", song_id, "listen_later")
    plays = lib.record_album_play(sample.album_id)
    assert [p.song_id for p in plays] == sample.song_ids
    assert [s.play_count for s in lib.list_songs(album_id=sample.album_id)] == [1, 1]
    assert not lib.get_song(song_id).listen_later
    with pytest.raises(NotFound):
        lib.record_album_play(99)


def test_record_playlist_play(lib: Library, sample: Sample):
    first, second = sample.song_ids
    playlist = lib.create_playlist(PlaylistIn("Mix")).id
    lib.add_to_playlist(playlist, [second, first])
    lib.toggle("song", first, "listen_later")
    plays = lib.record_playlist_play(playlist)
    assert [p.song_id for p in plays] == [second, first]  # in the playlist's order
    assert {s.song.id: s.play_count for s in lib.list_songs(playlist_id=playlist)} == {
        first: 1,
        second: 1,
    }
    assert not lib.get_song(first).listen_later
    assert lib.record_playlist_play(lib.create_playlist(PlaylistIn("Empty")).id) == []
    with pytest.raises(NotFound):
        lib.record_playlist_play(99)


def test_playing_an_album_clears_its_listen_later_but_not_its_artists(lib: Library, sample: Sample):
    lib.toggle("album", sample.album_id, "listen_later")
    lib.toggle("artist", sample.artist_id, "listen_later")
    lib.record_play(sample.song_ids[0])  # one song is not the album
    assert lib.get_album(sample.album_id).listen_later

    lib.record_album_play(sample.album_id)
    assert not lib.get_album(sample.album_id).listen_later
    assert lib.get_artist(sample.artist_id).listen_later  # only ever taken off by hand
    with pytest.raises(NotFound):
        lib.finish_album(99)


def test_lists_page_by_page(lib: Library, sample: Sample):
    lib.create_artist(ArtistIn("Air", country="France", genres=["Electronic"]))
    assert [a.artist.name for a in lib.list_artists(limit=1)] == ["Air"]
    assert [a.artist.name for a in lib.list_artists(limit=1, offset=1)] == ["Portishead"]
    assert lib.count_artists() == 2 and lib.count_artists(country="france") == 1
    assert lib.artist_options() == {
        "countries": ["France", "United Kingdom"],
        "genres": ["Electronic", "Trip hop"],
        "languages": [],
    }

    assert [s.song.title for s in lib.list_songs(limit=1, offset=1)] == ["Sour Times"]
    assert lib.count_songs() == 2 and lib.count_songs(q="sour") == 1
    only = lib.list_songs(song_ids=[sample.song_ids[1]])
    assert [s.song.id for s in only] == [sample.song_ids[1]]


def test_shipping_follows_the_cart_into_budgets(lib: Library, sample: Sample):
    lib.add_to_cart(CartItemIn(sample.album_id, "cd", 10.1))
    cart = lib.set_shipping(0.2)
    assert (cart.shipping, cart.total) == (0.2, 10.3)
    with pytest.raises(ValueError, match="shipping must be a number"):
        lib.set_shipping(-1)

    budget = lib.make_budget(BudgetIn("Trip"))
    assert budget.shipping == 0.2 and lib.get_budget_detail(budget.id).total == 10.3
    assert lib.get_cart().shipping == 0

    assert lib.edit_budget(budget.id).shipping == 0.2
    lib.set_shipping(1)
    budget = lib.make_budget(BudgetIn("Trip"))
    assert budget.shipping == 1 and lib.get_budget_detail(budget.id).total == 11.1

    lib.edit_budget(budget.id)
    lib.clear_cart()  # discards the changes; the budget stays as it was saved
    assert lib.get_cart().shipping == 0 and lib.get_budget(budget.id).shipping == 1


def test_discount_follows_the_cart_into_budgets(lib: Library, sample: Sample):
    lib.add_to_cart(CartItemIn(sample.album_id, "cd", 10.1))
    lib.set_shipping(1)
    cart = lib.set_discount(0.1)
    assert (cart.discount, cart.total) == (0.1, 11.0)
    with pytest.raises(ValueError, match="discount must be a number"):
        lib.set_discount(-1)
    assert lib.set_discount(50).total == 0  # never below nothing
    lib.set_discount(0.1)

    budget = lib.make_budget(BudgetIn("Trip"))
    assert budget.discount == 0.1 and lib.get_budget_detail(budget.id).total == 11.0
    assert lib.get_cart().discount == 0

    assert lib.edit_budget(budget.id).discount == 0.1
    lib.set_discount(2)
    budget = lib.make_budget(BudgetIn("Trip"))
    assert budget.discount == 2 and lib.get_budget_detail(budget.id).total == 9.1

    lib.edit_budget(budget.id)
    lib.clear_cart()
    assert lib.get_cart().discount == 0 and lib.get_budget(budget.id).discount == 2


def test_old_databases_get_discounts(tmp_path):
    path = tmp_path / "old.db"
    Library(path)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE budgets DROP COLUMN discount_cents")
        conn.execute("ALTER TABLE cart DROP COLUMN discount_cents")
    assert Library(path).get_cart().discount == 0


def test_old_databases_get_shipping(tmp_path):
    path = tmp_path / "old.db"
    Library(path)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE budgets DROP COLUMN shipping_cents")
        conn.execute("DROP TABLE cart")
    assert Library(path).get_cart().shipping == 0


def test_favorite_songs_first(lib: Library, sample: Sample):
    lib.toggle_favorite("song", sample.song_ids[1])
    assert [s.song.title for s in lib.list_songs()] == ["Mysterons", "Sour Times"]
    ordered = lib.list_songs(favorites_first=True)
    assert [s.song.title for s in ordered] == ["Sour Times", "Mysterons"]


# Pictures


def test_uploaded_profile_pictures_go_to_pictures(lib: Library, sample: Sample):
    square, wide = png(400, 400), png(800, 400)
    artist = lib.set_image_data(sample.artist_id, square, "me.png")
    (kept,) = lib.list_pictures(sample.artist_id)
    assert (kept.name, kept.tags, kept.file_name) == ("Profile picture", ["profile"], "me.png")
    assert lib.picture_path(kept.id).read_bytes() == square
    assert lib.is_profile_picture(kept.id) and lib.picture_is_square(kept.id)
    # The same image again adds nothing; imports (``set_image``) never add pictures.
    assert lib.set_image_data(sample.artist_id, square, "again.png").image == artist.image
    assert lib.count_pictures(sample.artist_id) == 1

    # Any square picture can become the profile picture; a wide one cannot.
    other = lib.add_picture(sample.artist_id, PictureIn("Live"), png(500, 500), "live.png")
    poster = lib.add_picture(sample.artist_id, PictureIn("Poster"), wide, "poster.png")
    artist = lib.make_profile_picture(other.id)
    assert lib.image_path(sample.artist_id).read_bytes() == png(500, 500)
    assert lib.is_profile_picture(other.id) and not lib.is_profile_picture(kept.id)
    assert lib.count_pictures(sample.artist_id) == 3  # no copy of it is added
    with pytest.raises(ValueError, match="Only a square picture"):
        lib.make_profile_picture(poster.id)
    assert lib.get_artist(sample.artist_id).image == artist.image
    assert [p.name for p in lib.images_dir.iterdir()] == [artist.image]  # the old one is gone
    with pytest.raises(NotFound):
        lib.make_profile_picture(99)


def test_pictures_are_saved_searched_and_deleted(lib: Library, sample: Sample):
    live = lib.add_picture(
        sample.artist_id,
        PictureIn("Roseland", "Live in NYC", ["live", " 1997 ", "Live"]),
        b"one",
        "C:\\photos\\roseland.JPG",
    )
    assert live.file_name == "roseland.JPG" and live.tags == ["live", "1997"]
    assert live.file.startswith(f"{live.id}-") and live.file.endswith(".jpg")
    assert lib.picture_path(live.id).read_bytes() == b"one"
    poster = lib.add_picture(
        sample.artist_id, PictureIn("", tags=["Poster", "LIVE"]), b"two", "dummy-tour.gif"
    )
    assert poster.name == "dummy-tour" and poster.description is None

    # Newest first; ``q`` finds names, file names, descriptions and tags, ``tag`` a whole tag.
    assert [p.id for p in lib.list_pictures(sample.artist_id)] == [poster.id, live.id]
    assert [p.id for p in lib.list_pictures(sample.artist_id, q="nyc")] == [live.id]
    assert [p.id for p in lib.list_pictures(sample.artist_id, q="tour")] == [poster.id]
    assert [p.id for p in lib.list_pictures(sample.artist_id, q="post")] == [poster.id]
    assert [p.id for p in lib.list_pictures(sample.artist_id, tag="live")] == [poster.id, live.id]
    assert lib.list_pictures(sample.artist_id, tag="liv") == []
    assert lib.count_pictures(sample.artist_id, q="199") == 1
    assert [p.id for p in lib.list_pictures(sample.artist_id, limit=1, offset=1)] == [live.id]
    assert [(t.label, t.value) for t in lib.picture_tags(sample.artist_id)] == [
        ("live", 2),
        ("1997", 1),
        ("Poster", 1),
    ]

    updated = lib.update_picture(live.id, PictureIn(" Roseland NYC ", "  ", ["b", "a"]))
    assert (updated.name, updated.description, updated.tags) == ("Roseland NYC", None, ["b", "a"])
    assert updated.file == live.file and updated.file_name == "roseland.JPG"
    with pytest.raises(ValueError, match="name is required"):
        lib.update_picture(live.id, PictureIn(" "))

    lib.delete_picture(live.id)
    assert not (lib.pictures_dir / live.file).exists()
    with pytest.raises(NotFound):
        lib.get_picture(live.id)
    # Deleting the artist takes the rest along, files included.
    lib.delete_artist(sample.artist_id)
    assert not (lib.pictures_dir / poster.file).exists()
    with pytest.raises(NotFound):
        lib.get_picture(poster.id)


def test_bad_pictures_are_refused(lib: Library, sample: Sample):
    with pytest.raises(ValueError, match="picture must be one of"):
        lib.add_picture(sample.artist_id, PictureIn("x"), b"text", "notes.txt")
    with pytest.raises(ValueError, match="is empty"):
        lib.add_picture(sample.artist_id, PictureIn("x"), b"", "empty.png")
    with pytest.raises(NotFound):
        lib.add_picture(999, PictureIn("x"), b"data", "a.png")
    assert lib.count_pictures(sample.artist_id) == 0


# Tier list locks


def test_tier_list_locks(lib: Library, sample: Sample):
    first, second = sample.song_ids
    third = lib.create_song(SongIn(sample.artist_id, "Roads", sample.album_id, 3)).id
    tier_list = lib.create_tier_list("album", sample.album_id)
    s, a, b = [row.tier.id for row in tier_list.tiers[:3]]
    assert tier_list.locking and tier_list.locked == set()  # on, from the start

    lib.place_songs("album", sample.album_id, [first, second], s)
    tier_list = lib.set_locked("album", sample.album_id, [first, second], True)
    assert tier_list.locked == {first, second}
    with pytest.raises(ValueError, match="Mysterons is locked"):
        lib.place_song("album", sample.album_id, first, a)
    with pytest.raises(ValueError, match="locked"):
        lib.place_songs("album", sample.album_id, [third, second], a)
    # Other songs go anywhere, between locked ones too.
    tier_list = lib.place_song("album", sample.album_id, third, s, 1)
    assert _tier_ids(tier_list)[0] == [first, third, second]

    # Locking mode off: every song moves, and the locks are kept for later.
    tier_list = lib.set_locking("album", sample.album_id, False)
    assert not tier_list.locking and tier_list.locked == {first, second}
    with pytest.raises(ValueError, match="locking mode on"):
        lib.set_locked("album", sample.album_id, [third], True)
    lib.place_song("album", sample.album_id, first, b)
    lib.place_song("album", sample.album_id, second, None)
    # On again: locked again where they are now.
    tier_list = lib.set_locking("album", sample.album_id, True)
    assert tier_list.locked == {first, second}
    assert _tier_ids(tier_list)[2] == [first] and [x.song.id for x in tier_list.unassigned] == [
        second
    ]
    with pytest.raises(ValueError, match="locked"):
        lib.place_song("album", sample.album_id, second, s)

    # Autoadd leaves locked songs where they are, first in their level.
    lib.record_play(third)
    lib.record_play(first)
    lib.set_locked("album", sample.album_id, [second], False)
    lib.record_play(second)
    assert lib.auto_tier("album", sample.album_id) == 2
    tier_list = lib.get_tier_list("album", sample.album_id)
    assert _tier_ids(tier_list)[:3] == [[], [], [first, second, third]]
    lib.set_locking("album", sample.album_id, False)
    lib.auto_tier("album", sample.album_id)
    assert _tier_ids(lib.get_tier_list("album", sample.album_id))[2] == [first, second, third]

    # A new tier list starts again in locking mode, with nothing locked.
    lib.set_locking("album", sample.album_id, True)
    with pytest.raises(NotFound):
        lib.set_locked("album", sample.album_id, [9999], True)
    lib.set_locked("album", sample.album_id, [first], True)
    lib.delete_tier_list("album", sample.album_id)
    tier_list = lib.create_tier_list("album", sample.album_id)
    assert tier_list.locking and tier_list.locked == set()


def test_locks_of_songs_that_leave(lib: Library, sample: Sample):
    first, second = sample.song_ids
    playlist = lib.create_playlist(PlaylistIn("Mix")).id
    lib.add_to_playlist(playlist, [first, second])
    top = lib.create_tier_list("playlist", playlist).tiers[0].tier.id
    lib.place_song("playlist", playlist, first, top)
    lib.set_locked("playlist", playlist, [first], True)
    lib.remove_from_playlist(playlist, first)
    lib.add_to_playlist(playlist, [first])
    assert lib.get_tier_list("playlist", playlist).locked == set()
    # Tier lists from before locks: in locking mode.
    with lib.connect() as conn:
        conn.execute("DELETE FROM tier_lists")
    tier_list = lib.set_locked("playlist", playlist, [second], True)
    assert tier_list.locking and tier_list.locked == {second}


def test_playlist_cover(lib: Library, sample: Sample):
    playlist = lib.create_playlist(PlaylistIn("Mix"))
    with pytest.raises(ValueError, match="must be square"):
        lib.set_playlist_cover_data(playlist.id, png(800, 400), "wide.png")
    with pytest.raises(ValueError, match="at most 2 MB"):
        lib.set_playlist_cover_data(playlist.id, png(10, 10) + b"\0" * (2 * 1024 * 1024), "big.png")
    with pytest.raises(ValueError, match="cover must be one of"):
        lib.set_playlist_cover_data(playlist.id, png(10, 10), "anim.gif")
    cover = lib.set_playlist_cover_data(playlist.id, png(400, 400), "front.png").cover
    assert cover.endswith(".png") and lib.playlist_cover_path(playlist.id).is_file()

    replaced = lib.set_playlist_cover_data(playlist.id, png(500, 500), "other.png").cover
    assert replaced != cover and not (lib.playlist_covers_dir / cover).exists()
    assert lib.remove_playlist_cover(playlist.id).cover is None
    assert not (lib.playlist_covers_dir / replaced).exists()
    with pytest.raises(NotFound):
        lib.playlist_cover_path(playlist.id)

    lib.set_playlist_cover_data(playlist.id, png(400, 400), "front.png")
    lib.delete_playlist(playlist.id)
    assert not any(lib.playlist_covers_dir.iterdir())


def test_playlist_default_albums(lib: Library, sample: Sample):
    empty = lib.create_playlist(PlaylistIn("Empty"))
    mix = lib.create_playlist(PlaylistIn("Mix"))
    other = lib.create_album(AlbumIn(sample.artist_id, "Portishead", 1997))
    extra = [
        lib.create_song(SongIn(sample.artist_id, title, other.id, n)).id
        for n, title in enumerate(["Cowboys", "Undenied"], 1)
    ]
    # Albums without a cover are skipped.
    lib.set_playlist_songs(mix.id, [extra[0], sample.song_ids[0], extra[1]])
    assert lib.playlist_default_albums() == {}

    lib.set_cover_data(sample.album_id, b"dummy", "dummy.jpg")
    assert lib.playlist_default_albums()[mix.id].id == sample.album_id
    lib.set_cover_data(other.id, b"portishead", "p.jpg")
    defaults = lib.playlist_default_albums()
    assert defaults[mix.id].id == other.id and empty.id not in defaults  # 2 songs against 1

    # On a tie, the album whose song comes first.
    lib.set_playlist_songs(mix.id, [sample.song_ids[0], extra[0]])
    assert lib.playlist_default_albums(mix.id)[mix.id].id == sample.album_id
