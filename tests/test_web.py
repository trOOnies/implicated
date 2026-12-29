import json
import os
import re
import signal
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import Sample
from implicated import inbox
from implicated.library import Library
from implicated.models import (
    AlbumIn,
    ArtistIn,
    BudgetIn,
    CartItemIn,
    FolderIn,
    Member,
    MemberIn,
    PictureIn,
    PlaylistIn,
    SongIn,
)
from implicated.web import editor, shutdown, views
from implicated.web.views import (
    _fingerprint,
    ago,
    days_until,
    duration,
    help_url,
    money,
    percent,
    stars,
    tenure,
    when,
)
from test_imagesize import png

# Template helpers


@pytest.mark.parametrize(
    "seconds, text", [(None, "–"), (0, "–"), (59, "0:59"), (306, "5:06"), (3723, "1:02:03")]
)
def test_duration(seconds, text):
    assert duration(seconds) == text


def test_stars_and_when():
    assert stars(None) == "–"
    assert stars(3) == "★★★☆☆"
    assert when(None) == "never"
    assert when("2024-05-01T13:45:10+00:00") == "2024-05-01 13:45"


def test_money_and_days_until():
    assert money(1299.5) == "$1,299.50" and money(0) == "$0.00"
    today = date.today()
    assert days_until(today) == "today" and days_until(today + timedelta(days=1)) == "tomorrow"
    assert days_until(today + timedelta(days=9)) == "in 9 days"
    assert days_until(today - timedelta(days=2)) == "2 days ago"


def test_percent():
    cases = [(0, 0), (0, 3), (2, 3), (3, 3)]
    assert [percent(part, whole) for part, whole in cases] == ["–", "0%", "66%", "100%"]


@pytest.mark.parametrize(
    "years, text",
    [
        ((None, None), ""),
        ((2002, None), "2002–"),
        ((2001, 2004), "2001–2004"),
        ((None, 2017), "–2017"),
    ],
)
def test_tenure(years, text):
    assert tenure(Member("X", from_year=years[0], to_year=years[1])) == text


# Pages


def test_empty_library_overview(client: TestClient):
    page = client.get("/")
    assert page.status_code == 200
    assert "Your library is empty" in page.text
    assert "Plays, last 30 days" not in page.text


def test_overview_needs_no_plays(client: TestClient, client_lib: Library, web_sample: Sample):
    page = client.get("/").text
    assert 'class="tile"' not in page  # no totals at the top
    # The showcase starts on the latest albums
    assert '<option value="album" selected>Album</option>' in page
    assert '<option value="latest" selected>Latest releases</option>' in page
    assert f'href="/albums/{web_sample.album_id}">' in page and "<strong>Dummy</strong>" in page
    assert "Songs per artist" in page and "Genres" in page and "Trip hop" in page
    assert "Album ratings" in page  # Dummy is rated
    assert "Plays, last 30 days" not in page
    for gone in ("Latest releases", "Recently played", "Favorite artists", "Artists to listen to"):
        assert f"<h2>{gone}</h2>" not in page, gone  # one showcase instead
    assert "Most played artists" not in page

    client_lib.record_play(web_sample.song_ids[0])
    page = client.get("/fragments/view").text
    assert "Plays, last 30 days" in page
    # Help icons by the charts, leading to the actions they come from
    for entry in ("rating", "log-a-listen"):
        assert f'class="help-link" href="/help/actions#{entry}"' in page, entry


def test_overview_showcase_types_and_orders(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    def showcase(kind: str, order: str) -> str:
        return client.get("/fragments/showcase", params={"type": kind, "order": order}).text

    def orders(page: str) -> list[str]:
        select = page.split('name="order"')[1].split("</select>")[0]
        return re.findall(r'<option value="\w+"[^>]*>([^<]+)</option>', select)

    assert orders(showcase("artist", "")) == [
        "Favorites",
        "Listen Later",
        "Most played",
        "Highest rated",
    ]
    assert orders(showcase("album", "")) == [
        "Latest releases",
        "Favorites",
        "Listen Later",
        "Recently played",
        "Most played",
        "Highest rated",
    ]
    assert orders(showcase("song", "")) == [
        "Favorites",
        "Listen Later",
        "Recently played",
        "Most played",
        "Highest rated",
    ]
    # An order the type lacks falls back to its first one, an unknown type to albums.
    assert '<option value="favorites" selected>' in showcase("artist", "latest")
    assert '<option value="album" selected>' in showcase("nope", "plays")

    artist, song = (
        f'href="/artists/{web_sample.artist_id}"',
        f'href="/songs/{web_sample.song_ids[0]}"',
    )
    assert artist not in showcase("artist", "favorites")
    assert "Mark artists with ♡" in showcase("artist", "favorites")
    client_lib.toggle_favorite("artist", web_sample.artist_id)
    assert artist in showcase("artist", "favorites")
    assert 'href="/help/actions#favorite"' in showcase("artist", "favorites")
    assert "No songs played yet" in showcase("song", "plays")
    client_lib.record_play(web_sample.song_ids[0])
    played = showcase("song", "plays")
    assert (
        played.count('href="/songs/') == 1
        and song in played
        and "<small>Portishead</small>" in played
    )
    assert 'href="/help/actions#log-a-listen"' in played
    assert f'href="/albums/{web_sample.album_id}"' in showcase("album", "recent")
    assert artist in showcase("artist", "plays")
    rated = showcase("album", "rating")  # Dummy is rated
    assert (
        f'href="/albums/{web_sample.album_id}"' in rated and 'href="/help/actions#rating"' in rated
    )
    assert "Rate artists to see them here" in showcase("artist", "rating")
    # The page opens on the type and order asked for, and keeps them when it refreshes.
    assert song in client.get("/", params={"type": "song", "order": "plays"}).text
    assert song in client.get("/fragments/view", params={"type": "song", "order": "plays"}).text
    assert 'hx-include="#showcase-filters"' in client.get("/").text


def test_overview_showcase_badges_follow_the_order(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    def showcase(kind: str, order: str) -> str:
        return client.get("/fragments/showcase", params={"type": kind, "order": order}).text

    song = web_sample.song_ids[0]
    client_lib.toggle_favorite("song", song)
    client_lib.toggle("song", song, "listen_later")
    favorites = showcase("song", "favorites")
    assert f'hx-post="/favorite/song/{song}"' in favorites and 'class="fav on"' in favorites
    later = showcase("song", "later")
    assert f'hx-post="/later/song/{song}"' in later and 'class="later on"' in later
    client_lib.record_play(song)
    client_lib.record_play(song)
    assert '<span class="badge" title="2 plays">▶ 2</span>' in showcase("song", "plays")
    assert ">just now</span>" in showcase("album", "recent")
    assert 'title="Rated' in showcase("album", "rating") and "★ " in showcase("album", "rating")
    assert 'title="Released in 1994">1994</span>' in showcase("album", "latest")


def test_ago_is_short():
    now = datetime.now(timezone.utc)
    assert ago(None) == "never" and ago(now.isoformat()) == "just now"
    assert ago((now - timedelta(minutes=5)).isoformat()) == "5m ago"
    assert ago((now - timedelta(hours=3)).isoformat()) == "3h ago"
    assert ago((now - timedelta(days=2)).isoformat()) == "2d ago"
    assert ago((now - timedelta(weeks=6)).isoformat()) == "6w ago"
    old = now - timedelta(days=400)
    assert ago(old.isoformat()) == old.strftime("%b %Y")


def test_artists_page_puts_add_artist_below_sooner(client: TestClient):
    assert '<div class="layout stack-early">' in client.get("/artists").text


def test_copy_playlist(client: TestClient, client_lib: Library, web_sample: Sample):
    songs = web_sample.song_ids[:2][::-1]
    source = client_lib.create_playlist(PlaylistIn("Road trip"))
    client_lib.set_playlist_songs(source.id, songs)

    page = client.get("/playlists").text
    assert f'hx-get="/fragments/playlists/{source.id}/copy"' in page
    assert 'aria-label="Copy Road trip"' in page and "<h2>New playlist</h2>" in page
    form = client.get(f"/fragments/playlists/{source.id}/copy").text
    assert "<h2>Copy playlist</h2>" in form and f'name="copy_of" value="{source.id}"' in form
    assert ">Road trip</a>" in form and "(2 songs)" in form
    assert 'hx-get="/fragments/playlists/new"' in form and ">Cancel</button>" in form
    cancel = client.get("/fragments/playlists/new").text
    assert "<h2>New playlist</h2>" in cancel and "copy_of" not in cancel and "Cancel" not in cancel

    missing = client.post("/playlists", data={"copy_of": source.id, "name": ""})
    assert missing.status_code == 422 and "<h2>Copy playlist</h2>" in missing.text
    made = client.post("/playlists", data={"copy_of": source.id, "name": "Road trip 2"})
    assert made.status_code == 200 and "playlists-changed" in made.headers["hx-trigger"]
    assert "<h2>New playlist</h2>" in made.text  # back to a new one
    copy = next(p for p in client_lib.list_playlists() if p.playlist.name == "Road trip 2")
    assert [s.song.id for s in client_lib.get_playlist_detail(copy.playlist.id).songs] == songs
    assert client.get("/fragments/playlists/999/copy").status_code == 404
    assert client.post("/playlists", data={"copy_of": 999, "name": "X"}).status_code == 404


def test_albums_page(client: TestClient, client_lib: Library, web_sample: Sample, image):
    other = client_lib.create_artist(ArtistIn("Air"))
    client_lib.create_album(AlbumIn(other.id, "Moon Safari", 1998))
    client_lib.set_cover(web_sample.album_id, image())

    page = client.get("/albums").text
    assert "Dummy" in page and "Moon Safari" in page
    assert f"/api/albums/{web_sample.album_id}/cover" in page
    filtered = client.get("/albums", params={"q": "air"}).text
    assert "Moon Safari" in filtered and "Dummy" not in filtered
    assert "No albums here yet" in client.get("/fragments/albums", params={"q": "zzz"}).text


def test_artist_pages(client: TestClient, client_lib: Library, web_sample: Sample):
    client_lib.set_members(web_sample.artist_id, [MemberIn("Beth Gibbons", ["Vocals"], 1991)])
    assert "No artists yet" in client.get("/artists", params={"q": "zzz"}).text
    assert "Portishead" in client.get("/fragments/artists").text

    page = client.get(f"/artists/{web_sample.artist_id}").text
    assert "Beth Gibbons" in page and "1991–" in page
    assert "Plays per album" not in page
    for removed in ("Album length (minutes)", "<h2>Songs</h2>", "<h2>Add song</h2>", "Sour Times"):
        assert removed not in page
    assert "<h2>Add album</h2>" in page

    client_lib.record_play(web_sample.song_ids[0])
    assert "Plays per album" in client.get(f"/artists/{web_sample.artist_id}").text
    assert client.get("/artists/99").status_code == 404

    base = f"/fragments/artists/{web_sample.artist_id}"
    assert "Beth Gibbons" in client.get(f"{base}/info").text
    assert 'name="languages"' in client.get(f"{base}/edit").text
    assert "Dummy" in client.get(f"{base}/albums").text
    assert client.get(f"{base}/songs").status_code == 404


def test_create_artist_form(client: TestClient, client_lib: Library):
    form = {"name": "Air", "genres": "electronic, downtempo", "languages": "French, English"}
    response = client.post("/artists", data=form | {"formed_year": "1995", "favorite": "on"})
    assert response.status_code == 200
    assert "artists-changed" in response.headers["hx-trigger"]
    artist = client_lib.find_artist("Air")
    assert (artist.genres, artist.languages) == (["electronic", "downtempo"], ["French", "English"])
    assert artist.favorite

    wiki = "https://en.wikipedia.org/wiki/Zero_7"
    client.post("/artists", data={"name": "Zero 7", "bio": "A duo.", "wiki": wiki})
    zero7 = client_lib.find_artist("Zero 7")
    assert (zero7.bio, zero7.wiki) == ("A duo.", wiki)
    page = client.get(f"/artists/{zero7.id}").text
    assert f'href="{wiki}"' in page and 'rel="noopener noreferrer nofollow"' in page

    error = client.post("/artists", data={"name": "Bad", "wiki": "https://evil.example.com/"})
    assert error.status_code == 422 and "Wikipedia article" in error.text
    assert client_lib.find_artist("Bad") is None

    error = client.post("/artists", data={"name": "Air", "formed_year": "soon"})
    assert error.status_code == 422 and "formed year must be a number" in error.text
    assert client.post("/artists", data={"name": " "}).status_code == 422


def test_add_artist_form_limits_the_year_and_takes_marks(client: TestClient, client_lib: Library):
    this_year = date.today().year
    form = client.get("/artists").text
    assert f'name="formed_year" type="number" min="1800" max="{this_year}"' in form
    assert 'name="listen_later"' in form
    # The same stars as saved artists, filling a hidden field.
    assert '<span class="rating" data-input' in form and form.count('class="star"') == 5
    assert "/static/stars.js?v=" in form

    future = client.post("/artists", data={"name": "Later", "formed_year": this_year + 1})
    assert future.status_code == 422 and "formed year cannot be in the future" in future.text
    assert client_lib.find_artist("Later") is None
    assert '<input type="hidden" name="rating" value="">' in future.text

    kept = client.post("/artists", data={"name": "Kept", "rating": "4", "formed_year": "soon"})
    assert '<input type="hidden" name="rating" value="4">' in kept.text  # kept on error
    assert kept.text.count('class="star on"') == 4
    data = {"name": "Air", "formed_year": this_year, "listen_later": "on", "rating": "4"}
    assert client.post("/artists", data=data).status_code == 200
    air = client_lib.find_artist("Air")
    assert (air.formed_year, air.listen_later, air.rating) == (this_year, True, 4)
    unrated = client.post("/artists", data={"name": "Zero 7", "rating": ""})
    assert unrated.status_code == 200 and client_lib.find_artist("Zero 7").rating is None
    assert client.post("/artists", data={"name": "Bad", "rating": "6"}).status_code == 422
    # Editing refuses a future year too.
    edit = client.post(f"/artists/{air.id}", data={"name": "Air", "formed_year": this_year + 1})
    assert edit.status_code == 422 and "in the future" in edit.text


def test_update_and_delete_artist(client: TestClient, client_lib: Library, web_sample: Sample):
    url = f"/artists/{web_sample.artist_id}"
    response = client.post(url, data={"name": "Portishead", "languages": "English"})
    assert response.status_code == 200 and "Sings in English" in response.text
    assert client.post(url, data={"name": ""}).status_code == 422
    assert client.post(url, data={"name": "P", "wiki": "javascript:alert(1)"}).status_code == 422
    assert client.post("/artists/99", data={"name": "X"}).status_code == 404

    deleted = client.post(f"{url}/delete")
    assert deleted.headers["hx-redirect"] == "/artists"
    assert client_lib.find_artist("Portishead") is None


def test_album_forms(client: TestClient, client_lib: Library, web_sample: Sample):
    created = client.post(
        "/albums", data={"artist_id": web_sample.artist_id, "title": "Third", "year": "2008"}
    )
    assert created.status_code == 200 and "albums-changed" in created.headers["hx-trigger"]
    third = client_lib.find_album(web_sample.artist_id, "Third")
    assert third.year == 2008

    assert client.post("/albums", data={"artist_id": "99", "title": "X"}).status_code == 422
    bad_kind = {"artist_id": web_sample.artist_id, "title": "X", "kind": "tape"}
    assert client.post("/albums", data=bad_kind).status_code == 422

    url = f"/albums/{third.id}"
    client_lib.set_rating("album", third.id, 4)
    assert 'name="rating"' not in client.get(f"/fragments/albums/{third.id}/edit").text
    update = {"artist_id": web_sample.artist_id, "title": "Third", "rating": "1", "notes": "!"}
    response = client.post(url, data=update)
    assert response.status_code == 200 and response.text.count('class="star on"') == 4
    assert client_lib.get_album(third.id).rating == 4  # the stars rate, not the form
    assert "tag unreleased" not in response.text
    response = client.post(url, data={**update, "unreleased": "on"})
    assert client_lib.get_album(third.id).unreleased and "tag unreleased" in response.text
    assert "tag unreleased" in client.get(f"/artists/{web_sample.artist_id}").text
    assert client.post(url, data={**update, "title": " "}).status_code == 422

    deleted = client.post(f"{url}/delete")
    assert deleted.headers["hx-redirect"] == f"/artists/{web_sample.artist_id}"
    assert client.post(f"{url}/delete").status_code == 404


def test_add_album_with_a_cover(client: TestClient, client_lib: Library, web_sample: Sample):
    form = client.get(f"/artists/{web_sample.artist_id}").text
    assert 'hx-encoding="multipart/form-data"' in form and 'name="cover"' in form
    data = {"artist_id": web_sample.artist_id, "title": "Third"}
    created = client.post("/albums", data=data, files={"cover": ("third.jpg", b"jpeg")})
    assert created.status_code == 200
    third = client_lib.find_album(web_sample.artist_id, "Third")
    assert client_lib.cover_path(third.id).read_bytes() == b"jpeg"

    # No file picked: browsers still send an empty, nameless part.
    data["title"] = "Roseland"
    assert client.post("/albums", data=data, files={"cover": ("", b"")}).status_code == 200
    assert client_lib.find_album(web_sample.artist_id, "Roseland").cover is None

    # A bad cover adds no album.
    data["title"] = "Bad"
    bad = client.post("/albums", data=data, files={"cover": ("notes.txt", b"text")})
    assert bad.status_code == 422 and "cover must be one of" in bad.text
    assert 'value="Bad"' in bad.text
    assert client_lib.find_album(web_sample.artist_id, "Bad") is None
    gif = client.post("/albums", data=data, files={"cover": ("bad.gif", b"gif")})
    assert gif.status_code == 422 and client_lib.find_album(web_sample.artist_id, "Bad") is None
    empty = client.post("/albums", data=data, files={"cover": ("empty.jpg", b"")})
    assert empty.status_code == 422 and client_lib.find_album(web_sample.artist_id, "Bad") is None


def test_set_cover_on_the_album_page(client: TestClient, client_lib: Library, web_sample: Sample):
    url = f"/albums/{web_sample.album_id}"
    assert ">\n        Set cover" in client.get(url).text
    response = client.post(f"{url}/cover", files={"cover": ("front.webp", b"front")})
    assert response.status_code == 200 and "albums-changed" in response.headers["hx-trigger"]
    cover = client_lib.get_album(web_sample.album_id).cover
    assert cover.endswith(".webp") and f"/cover?v={cover}" in response.text
    assert "Change cover" in response.text

    replaced = client.post(f"{url}/cover", files={"cover": ("back.jpg", b"back")})
    assert replaced.status_code == 200
    assert client_lib.cover_path(web_sample.album_id).read_bytes() == b"back"

    bad = client.post(f"{url}/cover", files={"cover": ("notes.txt", b"text")})
    assert bad.status_code == 422 and "cover must be one of" in bad.text
    gif = client.post(f"{url}/cover", files={"cover": ("anim.gif", b"gif")})
    assert gif.status_code == 422 and "cover must be one of" in gif.text
    assert 'accept=".avif,.jpg,.jpeg,.png,.webp"' in gif.text
    assert client_lib.cover_path(web_sample.album_id).read_bytes() == b"back"
    nothing = client.post(f"{url}/cover", files={"cover": ("", b"")})
    assert nothing.status_code == 422 and "Pick an image first." in nothing.text
    assert client.post("/albums/99/cover", files={"cover": ("a.jpg", b"a")}).status_code == 404


def test_album_pages(client: TestClient, client_lib: Library, web_sample: Sample, image):
    page = client.get(f"/albums/{web_sample.album_id}").text
    assert "Mysterons" in page and "cover big none" in page
    client_lib.set_cover(web_sample.album_id, image())
    base = f"/fragments/albums/{web_sample.album_id}"
    assert "cover big" in client.get(f"{base}/info").text
    assert 'name="kind"' in client.get(f"{base}/edit").text
    assert "Sour Times" in client.get(f"{base}/songs").text
    assert client.get("/albums/99").status_code == 404


def test_lyrics_on_album_pages(client: TestClient, client_lib: Library, web_sample: Sample):
    client_lib.lyrics_path(web_sample.song_ids[0]).write_text("Take a ride")
    client_lib.reload_lyrics(web_sample.song_ids[0])
    page = client.get(f"/albums/{web_sample.album_id}").text
    assert "50% with lyrics" in page
    assert page.count("missing lyrics</span>") == 1  # only Sour Times
    assert f'href="/songs/{web_sample.song_ids[0]}"' in page
    assert ">50%</td>" in client.get(f"/fragments/artists/{web_sample.artist_id}/albums").text
    assert "50% lyrics" in client.get("/albums").text
    # The artist's song list does not carry the mark; the Songs page has a column for it.
    assert "missing lyrics</span>" not in client.get(f"/artists/{web_sample.artist_id}").text
    songs = client.get("/songs").text
    assert "Missing lyrics</th>" in songs
    assert songs.count('<td data-sort="2"><span class="tag missing"') == 1
    assert songs.count('<td data-sort="0"></td>') == 1


def test_songs_with_no_lyrics(client: TestClient, client_lib: Library, web_sample: Sample):
    sour_times = client_lib.get_song(web_sample.song_ids[1])
    client_lib.update_song(sour_times.id, replace(sour_times, no_lyrics=True))
    # Mysterons has no lyrics yet; Sour Times has none to have, so it does not count.
    page = client.get(f"/albums/{web_sample.album_id}").text
    assert "0% with lyrics" in page and "1 have none to have" in page
    assert page.count("missing lyrics</span>") == 1 and page.count("no lyrics</span>") == 1
    songs = client.get("/songs").text
    assert songs.count('<td data-sort="1"><span class="tag none"') == 1
    assert "This song has no lyrics." in client.get(f"/songs/{sour_times.id}").text

    client_lib.lyrics_path(web_sample.song_ids[0]).write_text("Take a ride")
    client_lib.reload_lyrics(web_sample.song_ids[0])
    assert "100% with lyrics" in client.get(f"/albums/{web_sample.album_id}").text
    assert ">100%</td>" in client.get(f"/fragments/artists/{web_sample.artist_id}/albums").text

    # The edit row keeps the choice, and unticking it clears it.
    edit = client.get(f"/fragments/songs/{sour_times.id}/edit").text
    assert 'name="no_lyrics" checked' in edit
    form = {"title": "Sour Times", "album_id": web_sample.album_id}
    client.post(f"/songs/{sour_times.id}", data=form | {"no_lyrics": "on"})
    assert client_lib.get_song(sour_times.id).no_lyrics
    client.post(f"/songs/{sour_times.id}", data=form)
    assert not client_lib.get_song(sour_times.id).no_lyrics

    added = {"artist_id": web_sample.artist_id, "title": "Interlude", "no_lyrics": "on"}
    assert client.post("/songs", data=added).status_code == 200
    assert client_lib.find_song(web_sample.artist_id, None, "Interlude").no_lyrics


def test_tables_are_sortable(client: TestClient, web_sample: Sample):
    page = client.get(f"/artists/{web_sample.artist_id}").text
    assert page.count('<table class="sortable">') == 1  # discography
    assert client.get("/songs").text.count('<table class="songs sortable">') == 1
    assert "/static/sort.js" in page
    assert '<th data-type="number">Plays</th>' in page
    assert client.get("/static/sort.js").status_code == 200


def test_song_page(client: TestClient, client_lib: Library, web_sample: Sample):
    song_id = web_sample.song_ids[0]
    page = client.get(f"/songs/{song_id}").text
    assert "Mysterons" in page and "track 1 of" in page and "Dummy" in page
    assert "No lyrics yet" in page and str(Path("bands/Portishead/songs/Mysterons.txt")) in page

    lyrics_file = client_lib.lyrics_path(song_id)
    assert lyrics_file.read_text() == ""  # made along with the song
    lyrics_file.write_text("Take a ride\nup the hill\n")
    page = client.get(f"/songs/{song_id}").text
    assert "Take a ride\nup the hill" in page and "No lyrics yet" not in page
    assert client_lib.get_song(song_id).lyrics == "Take a ride\nup the hill"

    single = client_lib.create_song(SongIn(web_sample.artist_id, "Wandering Star / Live"))
    page = client.get(f"/songs/{single.id}").text
    assert "single" in page and "Wandering Star _ Live.txt" in page
    assert client.get("/songs/99").status_code == 404


def test_songs_page(client: TestClient, client_lib: Library, web_sample: Sample):
    page = client.get("/songs", params={"order": "bogus"}).text
    assert page.index("Mysterons") < page.index("Sour Times")

    client_lib.toggle_favorite("song", web_sample.song_ids[1])
    favorites = client.get("/fragments/songs", params={"favorites": "1", "order": "plays"}).text
    assert "Sour Times" in favorites and "Mysterons" not in favorites
    assert "No songs here yet" in client.get("/fragments/songs", params={"q": "zzz"}).text


def test_song_forms(client: TestClient, client_lib: Library, web_sample: Sample):
    on_album = {
        "artist_id": web_sample.artist_id,
        "album_id": web_sample.album_id,
        "fixed_album": "1",
        "title": "Roads",
        "track_number": "3",
        "duration": "5:05",
    }
    response = client.post("/songs", data=on_album)
    assert response.status_code == 200
    assert 'value="4"' in response.text  # the form moves on to the next track
    roads = client_lib.find_song(web_sample.artist_id, web_sample.album_id, "Roads")
    assert roads.duration_seconds == 305

    single = {"artist_id": web_sample.artist_id, "title": "Wandering Star", "duration": "293"}
    assert client.post("/songs", data=single).status_code == 200
    assert (
        client_lib.find_song(web_sample.artist_id, None, "Wandering Star").duration_seconds == 293
    )

    bad = client.post("/songs", data=single | {"duration": "long"})
    assert bad.status_code == 422 and "duration must look like 3:45" in bad.text
    assert client.post("/songs", data=single | {"track_number": "x"}).status_code == 422


def test_song_rows(client: TestClient, client_lib: Library, web_sample: Sample):
    song_id = web_sample.song_ids[0]
    assert "Mysterons" in client.get(f"/fragments/songs/{song_id}", params={"ctx": "album"}).text
    edit = client.get(f"/fragments/songs/{song_id}/edit", params={"ctx": "nonsense"}).text
    assert 'value="all"' in edit and "Dummy" in edit

    assert 'name="rating"' not in edit
    client_lib.set_rating("song", song_id, 5)
    form = {"title": "Mysterons", "album_id": web_sample.album_id, "rating": "2", "ctx": "artist"}
    updated = client.post(f"/songs/{song_id}", data=form)
    assert updated.status_code == 200 and updated.text.count('class="star on"') == 5
    assert client.post(f"/songs/{song_id}", data=form | {"title": " "}).status_code == 422
    assert client.post("/songs/99", data=form).status_code == 404

    played = client.post(f"/songs/{song_id}/play", data={"ctx": "all"})
    assert "plays-changed" in played.headers["hx-trigger"]
    assert client_lib.get_song_summary(song_id).play_count == 1

    deleted = client.post(f"/songs/{song_id}/delete")
    assert "songs-changed" in deleted.headers["hx-trigger"]
    assert client.post(f"/songs/{song_id}/delete").status_code == 404


def test_favorite_toggle(client: TestClient, web_sample: Sample):
    url = f"/favorite/album/{web_sample.album_id}"
    assert 'aria-pressed="true"' in client.post(url).text
    assert 'aria-pressed="false"' in client.post(url).text
    assert client.post("/favorite/playlist/1").status_code == 404
    assert client.post("/favorite/song/99").status_code == 404


def test_help_page_and_layout(client: TestClient):
    page = client.get("/help")
    assert page.status_code == 200
    assert "Importing from files" in page.text
    assert "does not host, upload or ship any copyrighted" in page.text
    assert 'class="help-logo" src="http://127.0.0.1/static/favicon.svg"' in page.text
    assert 'href="/help" aria-current="page"' in page.text
    assert 'href="/docs" target="_blank" rel="noopener">API</a>' in page.text
    assert "© 2026 Implicated by trOOnies" in page.text
    assert "Made with Claude Code" in page.text
    assert client.get("/docs").status_code == 200


def test_song_tab(client: TestClient, client_lib: Library, web_sample: Sample, monkeypatch):
    opened = []
    monkeypatch.setattr(editor, "open_file", opened.append)
    song_id = web_sample.song_ids[0]
    target = client_lib.new_tab_path(song_id)
    page = client.get(f"/songs/{song_id}").text
    assert "alphatab/alphaTab.min.js" in page and "tab.js" in page
    assert "No tab yet" in page and str(target) in page
    assert client.get(f"/api/songs/{song_id}/tab").status_code == 404
    assert (
        client.post(f"/songs/{song_id}/tab/open", headers={"HX-Request": "true"}).status_code == 404
    )

    target.parent.mkdir(parents=True)
    target.write_bytes(b"FICHIER GUITAR PRO")
    card = client.get(f"/fragments/songs/{song_id}/tab").text
    assert f'data-file="/api/songs/{song_id}/tab?v={target.stat().st_mtime_ns}"' in card
    assert "alphatab/soundfont/sonivox.sf2" in card and "No tab yet" not in card
    tab = client.get(f"/api/songs/{song_id}/tab")
    assert tab.content == b"FICHIER GUITAR PRO"
    assert tab.headers["cache-control"] == "no-cache"
    assert client.get("/api/songs/99/tab").status_code == 404

    url = f"/songs/{song_id}/tab/open"
    assert client.post(url).status_code == 403  # not from the page
    response = client.post(url, headers={"HX-Request": "true"})
    assert "Opened <code>Mysterons.gp5</code>" in response.text and opened == [target]

    def fail(path):
        raise OSError("no program to open files with")

    monkeypatch.setattr(editor, "open_file", fail)
    assert "no program to open files with" in client.post(url, headers={"HX-Request": "true"}).text


def test_open_lyrics_file(client: TestClient, client_lib: Library, web_sample: Sample, monkeypatch):
    opened = []
    monkeypatch.setattr(editor, "open_file", opened.append)
    song_id = web_sample.song_ids[0]
    url = f"/songs/{song_id}/lyrics/open"
    page = client.get(f"/songs/{song_id}").text
    assert f'hx-post="{url}"' in page and "Reload lyrics" in page

    assert client.post(url).status_code == 403  # not from the page
    path = client_lib.lyrics_path(song_id)
    path.unlink()
    response = client.post(url, headers={"HX-Request": "true"})
    assert response.status_code == 200 and "Opened <code>Mysterons.txt</code>" in response.text
    assert opened == [path] and path.exists()
    assert client.post("/songs/99/lyrics/open", headers={"HX-Request": "true"}).status_code == 404

    def fail(path):
        raise OSError("no program to open files with")

    monkeypatch.setattr(editor, "open_file", fail)
    failed = client.post(url, headers={"HX-Request": "true"})
    assert "no program to open files with" in failed.text

    path.write_text("Take a ride\n")
    assert "Take a ride" in client.get(f"/fragments/songs/{song_id}/lyrics").text
    path.write_bytes(b"\xff")
    broken = client.get(f"/fragments/songs/{song_id}/lyrics").text
    assert "Could not read the lyrics file" in broken and "Take a ride" in broken


def test_open_command(monkeypatch, tmp_path):
    path = tmp_path / "Song.txt"
    monkeypatch.setattr(editor.sys, "platform", "linux")
    monkeypatch.setattr(editor, "_is_wsl", lambda: False)
    monkeypatch.setattr(editor.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert editor.open_command(path) == ["xdg-open", str(path)]

    monkeypatch.setattr(editor, "_is_wsl", lambda: True)
    assert editor.open_command(path) == ["wslview", str(path)]

    monkeypatch.setattr(editor.shutil, "which", lambda name: None if name == "wslview" else name)
    monkeypatch.setattr(
        editor.subprocess,
        "run",
        lambda *a, **k: editor.subprocess.CompletedProcess(a, 0, "\\\\wsl$\\Song.txt\n"),
    )
    assert editor.open_command(path) == ["explorer.exe", "\\\\wsl$\\Song.txt"]

    monkeypatch.setattr(editor.sys, "platform", "darwin")
    assert editor.open_command(path) == ["open", str(path)]

    monkeypatch.setattr(editor.sys, "platform", "linux")
    monkeypatch.setattr(editor.shutil, "which", lambda name: None)
    with pytest.raises(OSError, match="no program"):
        editor.open_command(path)


def test_listen_later_toggle(client: TestClient, client_lib: Library, web_sample: Sample):
    for kind, record_id in [
        ("artist", web_sample.artist_id),
        ("album", web_sample.album_id),
        ("song", web_sample.song_ids[0]),
    ]:
        on = client.post(f"/later/{kind}/{record_id}")
        assert 'aria-pressed="true"' in on.text
        assert "library-changed" in on.headers["hx-trigger"]
    assert client_lib.get_album(web_sample.album_id).listen_later
    for kind, record_id in [
        ("artist", web_sample.artist_id),
        ("album", web_sample.album_id),
        ("song", web_sample.song_ids[0]),
    ]:
        overview = client.get("/", params={"type": kind, "order": "later"}).text
        assert f'href="/{kind}s/{record_id}"' in overview, kind
        assert 'class="help-link" href="/help/actions#listen-later"' in overview
    assert 'aria-pressed="false"' in client.post(f"/later/album/{web_sample.album_id}").text
    assert client.post("/later/playlist/1").status_code == 404
    assert client.post("/later/song/99").status_code == 404


def test_album_play_button_clears_its_listen_later(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    client.post(f"/later/album/{web_sample.album_id}")
    played = client.post(f"/albums/{web_sample.album_id}/play")
    assert "plays-changed" in played.headers["HX-Trigger"]  # the album's ⧗ refreshes
    assert not client_lib.get_album(web_sample.album_id).listen_later


def test_dark_mode_follows_the_system_with_a_switch_by_exit(client: TestClient):
    page = client.get("/").text
    assert '<html lang="en">' in page and "data-theme" not in page
    assert '<meta name="color-scheme" content="light dark">' in page
    assert 'localStorage.getItem("implicated-theme") ?? "light dark"' in page
    theme = page.index('class="theme"')
    assert theme < page.index('class="exit"')  # to the left of Exit
    assert 'class="moon"' in page and 'class="sun"' in page


def test_the_keyboard_can_skip_the_header(client: TestClient):
    page = client.get("/").text
    skip = page.index('<a class="skip-link" href="#main">Skip to content</a>')
    assert page.index("<body") < skip < page.index("<header")
    assert '<main id="main" tabindex="-1">' in page


def test_playing_clears_listen_later(client: TestClient, client_lib: Library, web_sample: Sample):
    song_id = web_sample.song_ids[0]
    client.post(f"/later/song/{song_id}")
    assert "Mysterons" in client.get("/fragments/songs", params={"later": "1"}).text
    row = client.post(f"/songs/{song_id}/play", data={"ctx": "album"}).text
    assert 'class="later"' in row
    assert not client_lib.get_song(song_id).listen_later
    assert "Mysterons" not in client.get("/fragments/songs", params={"later": "1"}).text

    client.post(f"/later/song/{song_id}")
    info = client.post(f"/songs/{song_id}/play", data={"ctx": "page"}).text
    assert 'id="song-info"' in info and "2 plays" in info and 'class="later"' in info


def test_album_ownership_forms_and_filters(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    album_id = web_sample.album_id
    page = client.get(f"/albums/{album_id}").text
    assert 'role="group" aria-label="CD"' in page and 'role="group" aria-label="Vinyl"' in page
    assert 'name="cd"' not in client.get(f"/fragments/albums/{album_id}/edit").text

    picked = client.post(f"/albums/{album_id}/formats/cd", data={"state": "owned"})
    assert picked.status_code == 200 and "library-changed" in picked.headers["hx-trigger"]
    assert 'class="owned on"' in picked.text and "compact" not in picked.text
    assert picked.text.count('aria-pressed="true"') == 1
    compact = client.post(
        f"/albums/{album_id}/formats/vinyl", data={"state": "wanted", "compact": "1"}
    )
    assert 'class="picker compact"' in compact.text and '"compact": "1"' in compact.text
    assert client.post(f"/albums/{album_id}/formats/cd", data={"state": "lost"}).status_code == 422
    assert (
        client.post(f"/albums/{album_id}/formats/tape", data={"state": "owned"}).status_code == 404
    )
    assert client.post("/albums/99/formats/cd", data={"state": "owned"}).status_code == 404
    info = client.get(f"/fragments/albums/{album_id}/info").text
    assert 'class="owned on"' in info and 'class="wanted on"' in info

    # Saving the edit form keeps the formats.
    form = {"artist_id": web_sample.artist_id, "title": "Dummy", "listen_later": "on"}
    assert client.post(f"/albums/{album_id}", data=form | {"cd": "wanted"}).status_code == 200
    album = client_lib.get_album(album_id)
    assert (album.cd, album.vinyl, album.listen_later) == ("owned", "wanted", True)
    new = {"artist_id": web_sample.artist_id, "title": "Third", "cd": "wanted", "vinyl": "wanted"}
    created = client.post("/albums", data=new)
    assert created.status_code == 200
    assert client_lib.find_album(web_sample.artist_id, "Third").cd == "wanted"

    page = client.get("/albums").text
    for label in ("Wanted (CD)", "Owned (CD)", "Wanted (Vinyl)", "Owned (Vinyl)"):
        assert f">{label}</option>" in page

    def shown(**params):
        text = client.get("/fragments/albums", params=params).text
        return [title for title in ("Dummy", "Third") if f"<strong>{title}</strong>" in text]

    assert shown() == ["Dummy", "Third"]
    assert shown(own="cd-owned") == ["Dummy"]
    assert shown(own="cd-wanted") == ["Third"]
    assert shown(own="vinyl-wanted") == ["Dummy", "Third"]
    assert shown(own="vinyl-owned") == []
    assert shown(own="nonsense") == ["Dummy", "Third"]
    assert shown(later="1") == ["Dummy"]
    assert shown(later="1", own="cd-wanted") == []
    assert 'value="cd-owned" selected' in client.get("/albums", params={"own": "cd-owned"}).text
    artist_page = client.get(f"/artists/{web_sample.artist_id}").text
    assert "<th>Formats</th>" in artist_page and 'class="picker compact"' in artist_page


def test_artist_notes(client: TestClient, client_lib: Library, web_sample: Sample):
    artist_id = web_sample.artist_id
    assert 'name="notes"' in client.get(f"/fragments/artists/{artist_id}/edit").text
    form = {"name": "Portishead", "notes": "Saw them in 2022", "listen_later": "on"}
    info = client.post(f"/artists/{artist_id}", data=form).text
    assert "Notes" in info and "Saw them in 2022" in info
    artist = client_lib.get_artist(artist_id)
    assert (artist.notes, artist.listen_later) == ("Saw them in 2022", True)


def test_song_featuring(client: TestClient, client_lib: Library, web_sample: Sample):
    song_id, other_id = web_sample.song_ids
    tricky = client_lib.create_artist(ArtistIn("Tricky"))
    massive = client_lib.create_artist(ArtistIn("Massive Attack"))
    assert "feat." not in client.get(f"/songs/{song_id}").text
    assert "Songs featured" not in client.get(f"/artists/{tricky.id}").text

    # The search offers every other artist, not the song's own, and nobody is a tag yet.
    edit = client.get(f"/fragments/songs/{song_id}/details").text
    assert 'class="feat-input"' in edit and 'name="featuring"' not in edit
    offered = re.search(
        r'<script type="application/json" class="feat-artists">(.*?)</script>', edit
    )
    assert json.loads(offered.group(1)) == [
        {"id": massive.id, "name": "Massive Attack"},
        {"id": tricky.id, "name": "Tricky"},
    ]

    form = {"notes": "Duet", "mv": "", "featuring": [str(massive.id), str(tricky.id)]}
    info = client.post(f"/songs/{song_id}/details", data=form)
    assert info.status_code == 200
    assert re.search(
        rf'feat\. <a href="/artists/{massive.id}">Massive Attack</a>, '
        rf'<a href="/artists/{tricky.id}">Tricky</a>',
        info.text,
    )
    assert [a.id for a in client_lib.list_featuring(song_id)] == [massive.id, tricky.id]
    assert client_lib.get_song(song_id).notes == "Duet"

    # Tags, in their order, when editing again.
    edit = client.get(f"/fragments/songs/{song_id}/details").text
    tags = edit[edit.index('class="feat-tags"') : edit.index('class="feat-search"')]
    assert tags.index(f'name="featuring" value="{massive.id}"') < tags.index(
        f'name="featuring" value="{tricky.id}"'
    )
    assert 'aria-label="Remove Tricky"' in tags

    # The featured artist's page lists the song, by its own artist, without editing it.
    page = client.get(f"/artists/{tricky.id}").text
    assert "Songs featured" in page and f'href="/songs/{song_id}">Mysterons</a>' in page
    assert f'href="/songs/{other_id}"' not in page
    card = page[page.index("Songs featured") :]
    assert "<th>Artist</th>" in card and "Portishead" in card
    assert f"/fragments/songs/{song_id}/edit" not in card and f"/songs/{song_id}/delete" not in card
    fragment = client.get(f"/fragments/artists/{tricky.id}/featured").text
    assert "Songs featured" in fragment and '"ctx": "featured"' in fragment
    played = client.post(f"/songs/{song_id}/play", data={"ctx": "featured"}).text
    assert "<td><a href" in played and "/delete" not in played
    assert client.get("/fragments/artists/99/featured").status_code == 404

    # Bad picks are refused and keep the form as it was.
    for featuring, message in [
        ([str(web_sample.artist_id)], "own artist"),
        (["99"], "no longer in the library"),
        (["x"], "artist ids"),
    ]:
        bad = client.post(
            f"/songs/{song_id}/details", data={"notes": "Changed", "featuring": featuring}
        )
        assert bad.status_code == 422 and message in bad.text and "Changed" in bad.text
    assert client_lib.get_song(song_id).notes == "Duet"
    assert len(client_lib.list_featuring(song_id)) == 2

    # Unticking every artist takes the credits away.
    client.post(f"/songs/{song_id}/details", data={"notes": "Duet"})
    assert client_lib.list_featuring(song_id) == []
    assert "Songs featured" not in client.get(f"/fragments/artists/{tricky.id}/featured").text


def test_song_notes_and_music_video(client: TestClient, client_lib: Library, web_sample: Sample):
    song_id = web_sample.song_ids[0]
    page = client.get(f"/songs/{song_id}").text
    assert "Edit details" in page and "Music video" not in page

    edit = client.get(f"/fragments/songs/{song_id}/details").text
    assert 'name="notes"' in edit and 'name="mv"' in edit
    form = {"notes": "Best on headphones", "mv": "https://youtu.be/dQw4w9WgXcQ?t=3"}
    info = client.post(f"/songs/{song_id}/details", data=form)
    assert info.status_code == 200 and "Best on headphones" in info.text
    assert "Music video" in info.text
    assert 'src="https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ"' in info.text
    assert 'href="https://www.youtube.com/watch?v=dQw4w9WgXcQ"' in info.text
    song = client_lib.get_song(song_id)
    assert (song.notes, song.mv, song.rating) == ("Best on headphones", "dQw4w9WgXcQ", None)

    bad = client.post(f"/songs/{song_id}/details", data={"mv": "https://evil.com/x"})
    assert bad.status_code == 422 and "YouTube" in bad.text and "https://evil.com/x" in bad.text
    assert client_lib.get_song(song_id).mv == "dQw4w9WgXcQ"
    assert client.post("/songs/99/details", data=form).status_code == 404
    assert ">MV</small>" in client.get(f"/fragments/songs/{song_id}").text

    # The edit row and the add form take it too, also as a bare id.
    row = {"title": "Mysterons", "mv": "a1B2c3D4e5F", "ctx": "album"}
    assert client.post(f"/songs/{song_id}", data=row).status_code == 200
    assert client_lib.get_song(song_id).mv == "a1B2c3D4e5F"
    assert client.post(f"/songs/{song_id}", data=row | {"mv": "short"}).status_code == 422
    new = {"artist_id": web_sample.artist_id, "title": "Roads", "mv": "a1B2c3D4e5F"}
    assert client.post("/songs", data=new).status_code == 200
    bad_new = client.post("/songs", data=new | {"title": "Glory Box", "mv": "nope"})
    assert bad_new.status_code == 422 and "YouTube" in bad_new.text


def test_song_videos(client: TestClient, client_lib: Library, web_sample: Sample):
    song_id = web_sample.song_ids[0]
    page = client.get(f"/songs/{song_id}").text
    assert "<h2>Videos</h2>" in page and "No videos yet" in page

    form = {"title": "Intro riff lesson", "youtube": "https://youtu.be/aaaaaaaaaaa?t=1m5s"}
    added = client.post(f"/songs/{song_id}/videos", data=form)
    assert added.status_code == 200 and "videos-changed" in added.headers["hx-trigger"]
    assert "Intro riff lesson" in added.text and "from 1:05" in added.text
    assert 'src="https://www.youtube-nocookie.com/embed/aaaaaaaaaaa?start=65"' in added.text
    assert 'href="https://www.youtube.com/watch?v=aaaaaaaaaaa&amp;t=65s"' in added.text
    client.post(f"/songs/{song_id}/videos", data={"youtube": "bbbbbbbbbbb", "start": "0:30"})
    second, first = client_lib.list_videos(song_id)[::-1]
    assert (second.start_seconds, second.title) == (30, None)

    bad = client.post(f"/songs/{song_id}/videos", data={"title": "Solo", "youtube": "nope"})
    assert bad.status_code == 422 and "YouTube" in bad.text and 'value="Solo"' in bad.text
    assert client.post(f"/songs/{song_id}/videos", data={"youtube": ""}).status_code == 422
    assert (
        client.post(
            f"/songs/{song_id}/videos", data={"youtube": "bbbbbbbbbbb", "start": "x"}
        ).status_code
        == 422
    )
    assert client.post("/songs/99/videos", data=form).status_code == 404
    assert "▷2" in client.get(f"/fragments/songs/{song_id}").text

    edit = client.get(f"/fragments/videos/{second.id}/edit").text
    assert f'hx-post="/videos/{second.id}"' in edit and 'value="0:30"' in edit
    saved = client.post(f"/videos/{second.id}", data={"youtube": "bbbbbbbbbbb", "title": "Cover"})
    assert saved.status_code == 200 and "Cover" in saved.text
    assert client_lib.get_video(second.id).start_seconds is None
    failed = client.post(f"/videos/{second.id}", data={"youtube": "nope"})
    assert failed.status_code == 422 and f'hx-post="/videos/{second.id}"' in failed.text

    moved = client.post(f"/videos/{second.id}/move", data={"offset": "-1"})
    assert moved.status_code == 200
    assert [v.id for v in client_lib.list_videos(song_id)] == [second.id, first.id]
    assert client.post(f"/videos/{second.id}/move", data={"offset": "x"}).status_code == 422
    deleted = client.post(f"/videos/{second.id}/delete")
    assert "Cover" not in deleted.text and "Intro riff lesson" in deleted.text
    assert client.post(f"/videos/{second.id}/delete").status_code == 404
    assert "Intro riff lesson" in client.get(f"/fragments/songs/{song_id}/videos").text


def test_playlist_pages(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    assert 'href="/playlists"' in client.get("/").text
    listing = client.get("/playlists").text
    assert "Favorites</a> <span" in listing and "Listen Later</a> <span" in listing
    assert client.post("/playlists", data={"name": " "}).status_code == 422
    assert client.post("/playlists", data={"name": "Favorites"}).status_code == 422
    created = client.post("/playlists", data={"name": "Night drive"})
    assert "playlists-changed" in created.headers["hx-trigger"]
    pid = client_lib.list_playlists()[-1].playlist.id
    assert "Night drive" in client.get("/fragments/playlists").text

    page = client.get(f"/playlists/{pid}").text
    assert "Night drive" in page and "No songs here yet" in page
    assert 'aria-current="page">Playlists' in page

    # Add one song from its page, then the whole album from the album page.
    song_page = client.get(f"/songs/{second}").text
    assert "Add to playlist" in song_page and "Night drive (0 songs)" in song_page
    assert "In no playlist yet." in song_page
    added = client.post(f"/songs/{second}/playlists", data={"playlist_id": pid})
    assert (
        "Added to Night drive." in added.text and "playlists-changed" in added.headers["hx-trigger"]
    )
    assert f'href="/playlists/{pid}">Night drive</a>' in added.text
    member_of = client.get(f"/fragments/songs/{second}/member-of").text
    assert f'href="/playlists/{pid}">Night drive</a>' in member_of
    again = client.post(f"/songs/{second}/playlists", data={"playlist_id": pid}).text
    assert "It is already in Night drive." in again
    assert client.post(f"/songs/{second}/playlists", data={}).status_code == 422
    assert client.post(f"/songs/{second}/playlists", data={"playlist_id": 99}).status_code == 404

    album_url = f"/albums/{web_sample.album_id}/playlists"
    assert "Add the album to a playlist" in client.get(f"/albums/{web_sample.album_id}").text
    added = client.post(album_url, data={"playlist_id": pid}).text
    assert "Added 1 song to Night drive. 1 of its 2 songs were already there." in added
    assert "Added 0 songs" in client.post(album_url, data={"playlist_id": pid}).text
    assert client.post(album_url, data={}).status_code == 422
    assert client_lib.playlist_song_ids(pid) == [second, first]

    songs = client.get(f"/fragments/playlists/{pid}/songs").text
    assert f'"playlist_id": {pid}' in songs and "Remove" in songs and "Edit</button>" not in songs
    moved = client.post(f"/playlists/{pid}/songs/{first}/move", data={"offset": "-1"})
    assert "playlists-changed" in moved.headers["hx-trigger"]
    assert client_lib.playlist_song_ids(pid) == [first, second]
    assert (
        client.post(f"/playlists/{pid}/songs/{first}/move", data={"offset": "x"}).status_code == 422
    )
    row = client.post(f"/songs/{first}/play", data={"ctx": "playlist", "playlist_id": pid}).text
    assert f"/playlists/{pid}/songs/{first}/remove" in row
    assert 'class="grip-cell" data-sort="1"' in row  # its place, for sorting by #

    # Dragging songs by their grips: the arrows are gone.
    songs = client.get(f"/fragments/playlists/{pid}/songs").text
    assert f'data-playlist="{pid}"' in songs and 'class="grip"' in songs and "Move up" not in songs
    assert 'data-sort="2"' in songs
    url = f"/playlists/{pid}/songs/reorder"
    moved = client.post(url, data={"song_id": [first]})  # no before: to the end
    assert "playlists-changed" in moved.headers["hx-trigger"]
    assert client_lib.playlist_song_ids(pid) == [second, first]
    client.post(url, data={"song_id": [first], "before": second})
    assert client_lib.playlist_song_ids(pid) == [first, second]
    assert client.post(url, data={}).status_code == 422
    assert client.post(url, data={"song_id": [first], "before": first}).status_code == 422
    assert client.post(url, data={"song_id": ["x"]}).status_code == 422
    assert client.post(url, data={"song_id": [99]}).status_code == 404
    assert client.post("/playlists/99/songs/reorder", data={"song_id": [first]}).status_code == 404
    client.post(f"/playlists/{pid}/songs/{first}/remove")
    assert client_lib.playlist_song_ids(pid) == [second]
    assert client.post(f"/playlists/{pid}/songs/{first}/remove").status_code == 404

    assert 'value="Night drive"' in client.get(f"/fragments/playlists/{pid}/edit").text
    assert client.post(f"/playlists/{pid}", data={"name": ""}).status_code == 422
    renamed = client.post(f"/playlists/{pid}", data={"name": "Late"}).text
    assert "Late" in renamed and "1 songs" in renamed
    assert "Late" in client.get(f"/fragments/playlists/{pid}/info").text
    deleted = client.post(f"/playlists/{pid}/delete")
    assert deleted.headers["hx-redirect"] == "/playlists"
    assert client.get(f"/playlists/{pid}").status_code == 404
    assert len(client_lib.list_songs()) == 2


def test_tier_list_pages(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    pid = client_lib.create_playlist(PlaylistIn("Mix")).id
    empty = client.get(f"/playlists/{pid}").text
    assert f'hx-post="/playlists/{pid}/tiers" hx-swap="none" disabled' in empty
    client_lib.add_to_playlist(pid, [first, second])
    assert (
        f'hx-post="/playlists/{pid}/tiers" hx-swap="none"\n' in client.get(f"/playlists/{pid}").text
    )

    page = client.get(f"/playlists/{pid}/tiers").text
    assert "has no tier list yet" in page and "Make a tier list" in page
    # How it works is in Help, which the page only links to, with the Help icon.
    assert 'class="help-link" href="/help/tier-lists"' in page
    assert 'aria-label="Help: Tier List"' in page and "Drag the songs" not in page
    help_page = client.get("/help/tier-lists").text
    assert 'id="fast-assign"' in help_page and "Fast assign" in help_page
    assert client.get(f"/fragments/playlists/{pid}/tiers").status_code == 404
    created = client.post(f"/playlists/{pid}/tiers")
    assert created.headers["hx-redirect"] == f"/playlists/{pid}/tiers"
    tiers = [row.tier.id for row in client_lib.get_tier_list("playlist", pid).tiers]
    page = client.get(f"/playlists/{pid}/tiers").text
    assert "tiers.js" in page and 'id="tier-board"' in page
    assert '<body class="wide-page">' in page
    assert '<body class="wide-page">' not in client.get(f"/playlists/{pid}").text
    assert page.count('class="tier-label"') == 5 and page.count('class="tier-song"') == 2
    assert "Unassigned <span" in page and "Mysterons" in page
    assert "data-select-all" in page and "data-clear-selection" in page
    assert "Autoadd</button>" in page and "No song is a favorite, on a favorite album" in page
    # The tools in order: Autoadd (+), Fast assign (⚡), Make playlist, Locking mode.
    tools = page.split('class="row wrap tier-tools"')[1].split('<div class="tiers">')[0]
    order = ['id="tier-autoadd"', "data-fast-assign", "tier-make-playlist", "tier-locking"]
    assert sorted(order, key=tools.index) == order
    assert '<path d="M12 5v14M5 12h14"/>' in tools.split("Autoadd</button>")[0]  # its +
    assert '<path d="M13 2 4 14h7l-1 8 9-12h-7z"' in tools.split("Fast assign</button>")[0]
    # Below the last level, a dotted Add Tier, and the count of levels.
    levels = page.split('<div class="tiers">')[1].split("tier-unassigned-title")[0]
    assert levels.index('class="tier-add"') > levels.rindex('class="tier-label"')
    assert f'hx-post="/playlists/{pid}/tiers/levels"' in levels and "Add Tier</button>" in levels
    assert "5 of 10 levels · at least 3" in levels and "Add level" not in page

    # Levels: add, rename, delete, within 3 to 10.
    for _ in range(5):
        board = client.post(f"/playlists/{pid}/tiers/levels")
    assert board.text.count('class="tier-label"') == 10 and 'class="tier-add"' not in board.text
    assert "10 of 10 levels: the most a tier list can have" in board.text
    refused = client.post(f"/playlists/{pid}/tiers/levels")
    assert refused.status_code == 422 and 'role="alert">a tier list has at most' in refused.text
    edit = client.get(f"/fragments/playlists/{pid}/tiers", params={"edit": tiers[0]}).text
    assert f'hx-post="/tiers/{tiers[0]}"' in edit and 'value="S"' in edit
    bad = client.post(f"/tiers/{tiers[0]}", data={"name": "A"})
    assert bad.status_code == 422 and "already a level A" in bad.text
    assert f'hx-post="/tiers/{tiers[0]}"' in bad.text  # the form stays open
    renamed = client.post(f"/tiers/{tiers[0]}", data={"name": "Best"})
    assert ">Best</button>" in renamed.text
    for row in client_lib.get_tier_list("playlist", pid).tiers[3:]:
        client.post(f"/tiers/{row.tier.id}/delete")
    last = client.post(f"/tiers/{tiers[1]}/delete")
    assert last.status_code == 422 and "at least 3 levels" in last.text

    # Placing songs.
    placed = client.post(
        f"/playlists/{pid}/tiers/place", data={"song_id": second, "tier_id": tiers[1]}
    )
    assert placed.status_code == 200 and 'id="tier-board"' in placed.text
    client.post(
        f"/playlists/{pid}/tiers/place",
        data={"song_id": first, "tier_id": tiers[1], "position": "0"},
    )
    assert [s.song.id for s in client_lib.get_tier_list("playlist", pid).tiers[1].songs] == [
        first,
        second,
    ]
    client.post(f"/playlists/{pid}/tiers/place", data={"song_id": first, "tier_id": ""})
    assert [s.song.id for s in client_lib.get_tier_list("playlist", pid).unassigned] == [first]
    assert client.post(f"/playlists/{pid}/tiers/place", data={}).status_code == 422
    # Many at once, as ids split by commas or given once each.
    client.post(
        f"/playlists/{pid}/tiers/place",
        data={"song_id": f"{second},{first}", "tier_id": tiers[0]},
    )
    assert [s.song.id for s in client_lib.get_tier_list("playlist", pid).tiers[0].songs] == [
        second,
        first,
    ]
    client.post(
        f"/playlists/{pid}/tiers/place",
        data={"song_id": [str(first), str(second)], "tier_id": ""},
    )
    assert len(client_lib.get_tier_list("playlist", pid).unassigned) == 2
    bad = client.post(f"/playlists/{pid}/tiers/place", data={"song_id": "1,x", "tier_id": ""})
    assert bad.status_code == 422
    client.post(f"/playlists/{pid}/tiers/place", data={"song_id": second, "tier_id": tiers[1]})
    assert (
        client.post(
            f"/playlists/{pid}/tiers/place", data={"song_id": first, "tier_id": 9999}
        ).status_code
        == 404
    )
    full = client.post(
        f"/playlists/{pid}/tiers/place", data={"song_id": first, "tier_id": tiers[1]}
    )
    assert "Its 2 songs go back to the unassigned ones" in full.text

    # Autoadd: favorites in the first level, the other played songs in the third.
    client_lib.record_play(first)
    client_lib.record_play(second)
    client_lib.record_play(second)
    client_lib.toggle_favorite("song", first)
    board = client.get(f"/fragments/playlists/{pid}/tiers").text
    assert "puts the 1 song marked favorite in Best, the 0 songs on favorite albums in A" in board
    assert "the 1 song played at least once in B" in board
    client.post(f"/playlists/{pid}/tiers/auto")
    assert [
        [s.song.id for s in row.songs] for row in client_lib.get_tier_list("playlist", pid).tiers
    ] == [[first], [], [second]]

    gone = client.post(f"/playlists/{pid}/tiers/delete")
    assert gone.headers["hx-redirect"] == f"/playlists/{pid}"
    assert not client_lib.has_tier_list("playlist", pid)


def test_album_and_artist_tier_lists(client: TestClient, client_lib: Library, web_sample: Sample):
    first, _second = web_sample.song_ids
    album, artist = web_sample.album_id, web_sample.artist_id
    assert f'hx-post="/albums/{album}/tiers"' in client.get(f"/albums/{album}").text
    assert f'hx-post="/artists/{artist}/tiers"' in client.get(f"/artists/{artist}").text
    lonely = client_lib.create_artist(ArtistIn("Nobody")).id
    assert (
        f'hx-post="/artists/{lonely}/tiers" hx-swap="none" disabled'
        in client.get(f"/artists/{lonely}").text
    )

    for owners, owner_id, name in (("albums", album, "Dummy"), ("artists", artist, "Portishead")):
        made = client.post(f"/{owners}/{owner_id}/tiers")
        assert made.headers["hx-redirect"] == f"/{owners}/{owner_id}/tiers"
        page = client.get(f"/{owners}/{owner_id}/tiers").text
        assert f"<title>Tier list of {name}" in page and 'class="tier-song"' in page
        assert f'data-place="/{owners}/{owner_id}/tiers/place"' in page
        assert 'aria-current="page">Artists' in page  # an album's section is its artist's
        board = client.post(
            f"/{owners}/{owner_id}/tiers/place",
            data={"song_id": first, "tier_id": client_lib.get_tier_list(owners[:-1], owner_id)
                  .tiers[0].tier.id},
        )  # fmt: skip
        assert board.status_code == 200
        assert (
            client.post(f"/{owners}/{owner_id}/tiers/levels").text.count('class="tier-label"') == 6
        )
    album_page = client.get(f"/albums/{album}/tiers").text
    crumbs = f'<a href="/artists">Artists</a> / <a href="/artists/{artist}">Portishead</a>'
    assert crumbs in album_page
    assert client.get("/songs/1/tiers").status_code == 404
    assert client.post("/concerts/1/tiers").status_code == 404
    assert client.get(f"/albums/{album + 99}/tiers").status_code == 404
    gone = client.post(f"/artists/{artist}/tiers/delete")
    assert gone.headers["hx-redirect"] == f"/artists/{artist}"
    assert client_lib.has_tier_list("album", album)


def test_built_in_playlist_pages(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    favorites = client_lib.special_playlist("favorites").id
    later = client_lib.special_playlist("listen_later").id
    page = client.get(f"/playlists/{favorites}").text
    assert "Every song marked ♥ is here" in page and "Rename</button>" not in page
    assert "Delete</button>" not in page
    assert client.post(f"/playlists/{favorites}/delete").status_code == 422
    assert client.post(f"/playlists/{later}", data={"name": "Other"}).status_code == 422
    assert client_lib.get_playlist(later).name == "Listen Later"

    # Marks fill the playlists, and they say so to the playlist pages.
    toggled = client.post(f"/favorite/song/{second}")
    assert "playlists-changed" in toggled.headers["hx-trigger"]
    assert (
        "playlists-changed"
        not in client.post(f"/favorite/album/{web_sample.album_id}").headers["hx-trigger"]
    )
    assert "Sour Times" in client.get(f"/fragments/playlists/{favorites}/songs").text
    client.post(f"/later/song/{first}")
    assert "Mysterons" in client.get(f"/fragments/playlists/{later}/songs").text
    played = client.post(f"/songs/{first}/play", data={"ctx": "playlist", "playlist_id": later})
    assert "playlists-changed" in played.headers["hx-trigger"]
    assert "Mysterons" not in client.get(f"/fragments/playlists/{later}/songs").text

    # Adding to and removing from the playlists sets the marks.
    client.post(f"/songs/{first}/playlists", data={"playlist_id": favorites})
    assert client_lib.get_song(first).favorite
    assert 'aria-pressed="true"' in client.get(f"/fragments/songs/{first}/info").text
    removed = client.post(f"/playlists/{favorites}/songs/{second}/remove")
    assert "library-changed" in removed.headers["hx-trigger"]
    assert not client_lib.get_song(second).favorite
    client.post(f"/albums/{web_sample.album_id}/playlists", data={"playlist_id": later})
    assert all(s.song.listen_later for s in client_lib.list_songs())
    assert 'id="song-info-slot"' in client.get(f"/songs/{first}").text


def test_rating_stars(client: TestClient, client_lib: Library, web_sample: Sample):
    records = {
        "artist": (web_sample.artist_id, f"/artists/{web_sample.artist_id}"),
        "album": (web_sample.album_id, f"/albums/{web_sample.album_id}"),
        "song": (web_sample.song_ids[0], f"/songs/{web_sample.song_ids[0]}"),
    }
    for kind, (record_id, page) in records.items():
        assert 'class="rating big"' in client.get(page).text
        url = f"/rating/{kind}/{record_id}"
        rated = client.post(url, data={"rating": "3", "size": "big"})
        assert rated.status_code == 200 and "library-changed" in rated.headers["hx-trigger"]
        assert rated.text.count('class="star on"') == 3 and 'class="rating big"' in rated.text
        assert 'aria-label="Rating: 3 of 5"' in rated.text
        # Clicking the current rating offers to take it away.
        assert '"rating": ""' in rated.text and 'aria-label="Remove the rating"' in rated.text
        cleared = client.post(url, data={"rating": ""})
        assert 'class="star on"' not in cleared.text and 'class="rating"' in cleared.text
        assert (
            client.post(url, data={"rating": "3", "size": "x onclick=1"}).text.count("onclick") == 0
        )
        for bad in ("0", "6", "x"):
            assert client.post(url, data={"rating": bad}).status_code == 422
        assert client.post(f"/rating/{kind}/99", data={"rating": "3"}).status_code == 404
    assert client.post("/rating/playlist/1", data={"rating": "3"}).status_code == 404

    client.post(f"/rating/artist/{web_sample.artist_id}", data={"rating": "5"})
    assert 'class="star on"' in client.get("/artists").text
    edit = client.post(f"/artists/{web_sample.artist_id}", data={"name": "Portishead"})
    assert edit.status_code == 200 and client_lib.get_artist(web_sample.artist_id).rating == 5


def test_song_page_shows_the_album_cover(
    client: TestClient, client_lib: Library, web_sample: Sample, image
):
    song_id = web_sample.song_ids[0]
    page = client.get(f"/songs/{song_id}").text
    cover_link = page.index(f'<a href="/albums/{web_sample.album_id}" title="Dummy">')
    assert page.index('<span class="cover big none"', cover_link) < page.index("</a>", cover_link)
    client_lib.set_cover(web_sample.album_id, image())
    cover = client_lib.get_album(web_sample.album_id).cover
    info = client.get(f"/fragments/songs/{song_id}/info").text
    assert f'src="/api/albums/{web_sample.album_id}/cover?v={cover}"' in info
    single = client_lib.create_song(SongIn(web_sample.artist_id, "Single"))
    single_page = client.get(f"/songs/{single.id}").text
    assert '<span class="cover big none" aria-hidden="true">♪</span>' in single_page
    assert "/cover?v=" not in single_page


def test_song_page_steps_through_the_album(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    first, second = web_sample.song_ids
    page = client.get(f"/songs/{first}").text
    assert '<span class="disabled" title="First song on the album"' in page
    assert f'<a href="/songs/{second}" rel="next" title="Next: Sour Times"' in page
    info = client.get(f"/fragments/songs/{second}/info").text  # kept when the info reloads
    assert f'<a href="/songs/{first}" rel="prev" title="Previous: Mysterons"' in info
    assert '<span class="disabled" title="Last song on the album"' in info
    single = client_lib.create_song(SongIn(web_sample.artist_id, "Single"))
    assert "step-nav" not in client.get(f"/songs/{single.id}").text


def test_album_page_steps_through_the_discography(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    artist_id, dummy = web_sample.artist_id, web_sample.album_id
    third = client_lib.create_album(AlbumIn(artist_id, "Third", 2008))
    undated = client_lib.create_album(AlbumIn(artist_id, "Demos"))
    portishead = client_lib.create_album(AlbumIn(artist_id, "Portishead", 1997))
    other = client_lib.create_artist(ArtistIn("Air"))
    client_lib.create_album(AlbumIn(other.id, "Moon Safari", 1998))  # another artist's

    page = client.get(f"/albums/{dummy}").text
    assert '<span class="disabled" title="First album in the discography"' in page
    assert f'<a href="/albums/{portishead.id}" rel="next" title="Next: Portishead"' in page
    info = client.get(f"/fragments/albums/{portishead.id}/info").text  # kept when it reloads
    assert f'<a href="/albums/{dummy}" rel="prev" title="Previous: Dummy"' in info
    assert f'<a href="/albums/{third.id}" rel="next" title="Next: Third"' in info
    last = client.get(f"/albums/{undated.id}").text  # albums without a year come last
    assert f'<a href="/albums/{third.id}" rel="prev"' in last
    assert '<span class="disabled" title="Last album in the discography"' in last
    assert "Moon Safari" not in page + info + last


def test_artist_filters(client: TestClient, client_lib: Library, web_sample: Sample):
    client_lib.create_artist(ArtistIn("Soda Stereo", "Argentina", None, ["Rock"], ["Spanish"]))
    page = client.get("/artists", params={"genre": "rock"}).text
    assert '<option value="Argentina" >Argentina</option>' in page
    assert '<option value="Rock" selected>Rock</option>' in page
    assert '<option value="Spanish" >Spanish</option>' in page
    assert "Soda Stereo" in page and "Portishead" not in page
    origin = client.get("/fragments/artists", params={"country": "United Kingdom"}).text
    assert "Portishead" in origin and "Soda Stereo" not in origin
    nobody = client.get("/fragments/artists", params={"language": "Spanish", "genre": "Trip hop"})
    assert "No artists" in nobody.text


def test_missing_lyrics_filters(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    client_lib.set_lyrics(first, "Did you really want")
    songs = client.get("/fragments/songs", params={"missing": "1"}).text
    assert "Sour Times" in songs and "Mysterons" not in songs
    assert 'name="missing" value="1" checked' in client.get("/songs?missing=1").text
    assert "Dummy" in client.get("/fragments/albums", params={"missing": "1"}).text
    client_lib.set_lyrics(second, "Nobody loves me")
    assert "No albums here yet" in client.get("/fragments/albums", params={"missing": "1"}).text
    assert 'name="missing" value="1" checked' in client.get("/albums?missing=1").text


def test_copy_album_button(client: TestClient, client_lib: Library, web_sample: Sample):
    page = client.get(f"/albums/{web_sample.album_id}").text
    assert f'hx-post="/albums/{web_sample.album_id}/copy"' in page
    assert 'hx-prompt="Name of the copy of Dummy"' in page
    url = f"/albums/{web_sample.album_id}/copy"
    response = client.post(url, headers={"HX-Prompt": "Dummy (Deluxe)"})
    copy = client_lib.find_album(web_sample.artist_id, "Dummy (Deluxe)")
    assert response.headers["HX-Redirect"] == f"/albums/{copy.id}"
    assert "Sour Times" in client.get(f"/fragments/albums/{copy.id}/songs").text
    response = client.post(url, headers={"HX-Prompt": "Dummy"})
    assert response.status_code == 422
    assert '<p class="error">the copy needs a name of its own</p>' in response.text
    client_lib.create_album(AlbumIn(web_sample.artist_id, "<b>Roseland</b>"))
    response = client.post(url, headers={"HX-Prompt": "<b>Roseland</b>"})
    assert "already an album called &lt;b&gt;Roseland&lt;/b&gt;" in response.text
    assert client.post("/albums/99/copy", headers={"HX-Prompt": "x"}).status_code == 404


def test_albums_without_their_own_cover(
    client: TestClient, client_lib: Library, web_sample: Sample, image
):
    deluxe = client_lib.create_album(AlbumIn(web_sample.artist_id, "Dummy (Deluxe)"))
    grid = client.get("/fragments/albums").text
    assert grid.count(">no cover</span>") == 2
    client_lib.set_cover(web_sample.album_id, image("dummy.jpg", b"dummy"))
    client_lib.set_cover(deluxe.id, image("dummy.jpg", b"dummy"))
    grid = client.get("/fragments/albums", params={"nocover": "1"}).text
    assert grid.count(">shared cover</span>") == 2 and "no cover" not in grid
    assert (
        'title="Same cover as Dummy (Deluxe)">shared cover'
        in client.get(f"/albums/{web_sample.album_id}").text
    )
    assert ">shared cover</span>" in client.get(f"/artists/{web_sample.artist_id}").text
    client_lib.set_cover(deluxe.id, image("deluxe.jpg", b"deluxe"))
    assert "No albums here yet" in client.get("/fragments/albums", params={"nocover": "1"}).text
    assert "shared cover" not in client.get(f"/albums/{web_sample.album_id}").text
    assert 'name="nocover" value="1" checked' in client.get("/albums?nocover=1").text


def test_song_rows_show_the_album_cover(
    client: TestClient, client_lib: Library, web_sample: Sample, image
):
    rows = client.get("/fragments/songs").text
    assert '<span class="cover mini none" aria-hidden="true">♪</span>\nDummy</a>' in rows
    client_lib.set_cover(web_sample.album_id, image())
    cover = client_lib.get_album(web_sample.album_id).cover
    rows = client.get("/fragments/songs").text
    src = f"/api/albums/{web_sample.album_id}/cover?v={cover}"
    assert f'<img class="cover mini" src="{src}"' in rows


def test_help_index_links_to_every_section(client: TestClient):
    page = client.get("/help").text
    assert 'id="index"' in page and "What is implicated?" in page
    links = re.findall(r'href="(/help/[\w-]+)"', page)
    assert set(links) == {s["url"] for s in views.HELP_SECTIONS[1:]}
    for group, _sections in views.HELP_GROUPS:  # pages come grouped
        assert f'<h3 class="help-group">{group}</h3>' in page
    for s in views.HELP_SECTIONS:
        section = client.get(s["url"])
        assert section.status_code == 200, s["url"]
        assert 'href="/help" aria-current="page"' in section.text
        assert 'id="index"' in section.text  # every page has the index
        assert f'href="{s["url"]}" aria-current="page"' in section.text  # marking its own entry
        assert f'<p class="help-group">{s["group"]}</p>' in section.text
        # The index lists the entries of the page in view, each once on it, and no others'.
        index = section.text.split('id="index"')[1].split("</nav>")[0]
        entries = re.findall(rf'href="{s["url"]}#([\w-]+)"', index)
        assert entries == [anchor for anchor, _name in s["entries"]], s["url"]
        for anchor in entries:
            assert section.text.count(f'id="{anchor}"') == 1, (s["url"], anchor)
        others = [o for o in views.HELP_SECTIONS if o is not s and o["entries"]]
        assert not any(f'href="{o["url"]}#' in index for o in others), s["url"]
    assert client.get("/help/nope").status_code == 404
    assert client.get("/help/pages").status_code == 404  # split into smaller pages


def test_help_links_between_pages_lead_somewhere(client: TestClient):
    """Help's pages link to one another's entries (and their own): each one exists."""
    pages = {s["url"]: client.get(s["url"]).text for s in views.HELP_SECTIONS}
    for url, page in pages.items():
        for path, anchor in re.findall(r'href="(/help(?:/[\w-]+)?)?#([\w-]+)"', page):
            target = pages.get(path or url)
            assert target is not None, (url, path)
            assert f'id="{anchor}"' in target, (url, path, anchor)


def test_help_icons_lead_to_help_entries_that_exist(client: TestClient):
    """Every Help icon (``help_link`` in the templates) names a Help page and an entry on it."""
    templates = Path(views.__file__).parent / "templates"
    calls = [
        re.match(r"""'([\w-]*)'(?:,\s*'([\w-]+)')?""", call).groups()
        for path in templates.rglob("*.html")
        if path.name != "_icons.html"
        for call in re.findall(r"help_link\((.*?)\)", path.read_text(encoding="utf-8"))
    ]
    for page in ("tier-lists", "albums", "artists", "songs", "playlists", "budget", "concerts"):
        assert (page, None) in calls, page  # by a page's heading, the top of its Help page
    assert {("duo", None), ("live-play", None), ("importing", "import-page")} <= set(calls)
    assert {("songs", "same-song"), ("albums", "editions"), ("artists", "pictures")} <= set(calls)
    assert ("getting-around", "showcase") in calls
    for entry in ("rating", "log-a-listen", "listen-later", "favorite"):  # on the Overview
        assert ("actions", entry) in calls, entry
    for section, anchor in calls:
        url = help_url(section, anchor)
        page = client.get(url.split("#")[0])
        assert page.status_code == 200, url
        if anchor:
            assert f'id="{anchor}"' in page.text, url
    assert help_url("") == "/help" and help_url("api") == "/help/api"
    with pytest.raises(ValueError, match="no Help section 'nope'"):
        help_url("nope")


def test_help_sections_link_to_their_neighbors(client: TestClient):
    landing = client.get("/help").text
    assert "<h2>🎧 What is implicated?</h2>" in landing  # the first page, not just an index
    assert '<a href="/help" aria-current="page">🎧 What is implicated?</a>' in landing
    assert 'rel="prev"' not in landing
    assert 'href="/help/getting-around" rel="next"><span>Next →</span>Getting around</a>' in landing
    page = client.get("/help/actions").text
    assert "<title>Everyday actions · Help · implicated</title>" in page
    assert (
        'href="/help/getting-around" rel="prev"><span>← Previous</span>Getting around</a>' in page
    )
    assert 'href="/help/artists" rel="next"><span>Next →</span>Artists</a>' in page
    assert "↑ Index" not in page
    first = client.get("/help/getting-around").text
    assert 'href="/help" rel="prev"><span>← Previous</span>What is implicated?</a>' in first
    assert 'href="/help/backups"' in first  # in the index
    last = client.get("/help/license").text
    assert 'rel="next"' not in last
    assert 'href="/help/api" rel="prev"' in last


def test_help_mentions_the_license_and_repo(client: TestClient):
    page = client.get("/help/license").text
    assert "GNU General Public License v3.0" in page
    assert 'href="https://github.com/trOOnies/implicated"' in page


def test_discography_is_full_width(client: TestClient, web_sample: Sample):
    page = client.get(f"/artists/{web_sample.artist_id}").text
    discography = page.index("<h2>Discography</h2>")
    assert discography < page.index('<div class="grid">')
    assert '<div class="table-scroll">' in page[discography:]


def test_bad_numbers_in_edit_forms_are_422(client: TestClient, web_sample: Sample):
    song = client.post(
        f"/songs/{web_sample.song_ids[0]}", data={"title": "Mysterons", "duration": "abc"}
    )
    assert song.status_code == 422 and "duration must look like 3:45" in song.text
    album = client.post(
        f"/albums/{web_sample.album_id}",
        data={"artist_id": web_sample.artist_id, "title": "Dummy", "year": "soon"},
    )
    assert album.status_code == 422 and "year must be a number" in album.text
    artist = client.post(
        f"/artists/{web_sample.artist_id}", data={"name": "Portishead", "formed_year": "x"}
    )
    assert artist.status_code == 422 and "formed year must be a number" in artist.text


def test_favicon(client: TestClient):
    page = client.get("/").text
    assert 'rel="icon" type="image/svg+xml"' in page
    assert "/static/favicon.svg" in page
    response = client.get("/static/favicon.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")


def test_budget_page(client: TestClient, client_lib: Library, web_sample: Sample):
    album_id = web_sample.album_id
    client_lib.set_format(album_id, "cd", "owned")
    client_lib.set_format(album_id, "vinyl", "wanted")
    page = client.get("/budget").text
    assert 'href="/budget" aria-current="page">Budget</a>' in page
    assert "The cart is empty" in page and "No budgets yet" in page
    # A single band with a single album: both are picked already, the format is left to pick.
    assert f'<option value="{web_sample.artist_id}" selected>Portishead · 1 wanted</option>' in page
    assert '<optgroup label="Wanted">' in page
    assert f'<option value="{album_id}" selected>Dummy (1994)</option>' in page
    assert "Pick a format…" in page and "CD · ⚠ owned" in page and "Vinyl · wanted" in page

    air = client_lib.create_artist(ArtistIn("Air"))
    for title, year in [("Talkie Walkie", 2004), ("Moon Safari", 1998)]:
        client_lib.create_album(AlbumIn(air.id, title, year))
    picker = client.get("/fragments/budget/picker").text
    assert "Pick a band…" in picker and "Pick a band first" in picker
    assert "Pick an album first" in picker
    picker = client.get("/fragments/budget/picker", params={"artist_id": air.id}).text
    assert picker.index("Moon Safari (1998)") < picker.index("Talkie Walkie (2004)")
    assert "Dummy" not in picker and "Pick an album first" in picker
    # An album of another band is not kept.
    stale = {"artist_id": air.id, "album_id": album_id, "format": "cd"}
    picker = client.get("/fragments/budget/picker", params=stale).text
    assert "Pick an album…" in picker and " selected>" not in picker.split('name="album_id"')[1]
    picked = {"artist_id": web_sample.artist_id, "album_id": album_id, "format": "vinyl"}
    picker = client.get("/fragments/budget/picker", params=picked).text
    assert '<option value="vinyl" selected>Vinyl · wanted</option>' in picker

    def add(**data):
        picks = {"artist_id": web_sample.artist_id, "format": "cd", "album_id": album_id}
        return client.post("/budget/items", data=picks | data)

    for price, error in [("abc", "must be a number"), ("1.234", "can have at most two decimals")]:
        added = add(price=price)
        assert added.status_code == 422 and f"price {error}" in added.text
    bad = add(price="3", quantity="0")
    assert bad.status_code == 422 and "quantity must be a whole number" in bad.text
    assert add(format="", price="3").status_code == 422
    assert "Pick an album." in add(album_id="", price="3").text
    assert add(album_id="99", price="3").status_code == 404

    cart = add(price="12,5", quantity="2").text
    # The band stays picked, and Dummy is only left on vinyl.
    assert f'<option value="{web_sample.artist_id}" selected>Portishead' in cart
    assert '<option value="vinyl" selected>Vinyl · wanted</option>' in cart
    cart = add(format="vinyl", price="$1,029.99", link="shop.example/dummy").text
    assert "You already own this on CD." in cart and cart.count("You already own this") == 1
    assert "1 of these is already in your collection" in cart
    assert "$25.00" in cart and "$1,029.99" in cart and "$1,054.99" in cart  # subtotal, total
    assert f'<option value="{air.id}" selected>Air</option>' in cart  # all that is left
    assert "Total · 3 items" in cart
    assert 'href="https://shop.example/dummy"' in cart
    assert "Make Budget" in cart and 'hx-post="/budget/cart/buy"' in cart

    item = client_lib.get_cart().lines[0].item
    edit = client.get(f"/fragments/budget/items/{item.id}/edit").text
    assert f'hx-post="/budget/items/{item.id}"' in edit and 'value="12.50"' in edit
    bad = client.post(f"/budget/items/{item.id}", data={"price": ""})
    assert bad.status_code == 422 and "price is required" in bad.text
    client.post(f"/budget/items/{item.id}", data={"price": "10", "quantity": "3"})
    assert client_lib.get_cart_item(item.id).quantity == 3

    # Make Budget saves the cart under its name and empties it.
    missing = client.post("/budget/cart/save", data={"name": ""})
    assert missing.status_code == 422 and "name is required" in missing.text
    saved = client.post("/budget/cart/save", data={"name": "Xmas"}).text
    assert "Saved Xmas." in saved and "The cart is empty" in saved
    assert "<strong>Xmas</strong>" in saved and "1,059.99" in saved
    budget = client_lib.list_budgets()[0].budget

    # Edit loads it into the cart, asking first when the cart has albums.
    client.post("/budget/items", data={"format": "cd", "album_id": album_id, "price": "1"})
    assert "Replace what is in the cart with Xmas?" in client.get("/fragments/budget").text
    edited = client.post(f"/budget/budgets/{budget.id}/edit").text
    assert "Editing Xmas" in edited and "Save Budget" in edited and 'value="Xmas"' in edited
    assert "Being edited in the cart" in edited
    refused = client.post(f"/budget/budgets/{budget.id}/buy")
    assert refused.status_code == 422 and "is being edited in the cart" in refused.text
    discarded = client.post("/budget/cart/delete").text
    assert "Editing Xmas" not in discarded and "The cart is empty" in discarded

    bought = client.post(f"/budget/budgets/{budget.id}/buy")
    assert "Bought Xmas: its albums are now owned." in bought.text
    assert bought.headers["hx-trigger"] == "albums-changed, library-changed"
    assert client_lib.get_album(album_id).vinyl == "owned"
    assert "Bought " in bought.text and "disabled" in bought.text

    client.post("/budget/items", data={"format": "cd", "album_id": album_id, "price": "1"})
    now = client.post("/budget/cart/buy", data={"name": "Now"})
    assert "Bought Now" in now.text and len(client_lib.list_budgets()) == 2
    empty = client.post("/budget/cart/buy", data={"name": "Empty"})
    assert empty.status_code == 422

    assert client.post(f"/budget/budgets/{budget.id}/fly").status_code == 404
    assert client.post("/budget/budgets/99/delete").status_code == 404
    gone = client.post(f"/budget/budgets/{budget.id}/delete").text
    assert "<strong>Xmas</strong>" not in gone and "<strong>Now</strong>" in gone


def test_cart_quantity_buttons(client: TestClient, client_lib: Library, web_sample: Sample):
    item = client_lib.add_to_cart(CartItemIn(web_sample.album_id, "cd", 10))
    url = f"/budget/items/{item.id}/quantity"
    page = client.get("/budget").text
    assert "🛒 Cart" in page and "🧾 Budgets" in page
    assert page.count(f'hx-post="{url}"') == 2
    assert "That was the last copy. Remove Dummy (CD) from the cart?" in page  # - at 1 asks

    more = client.post(url, data={"offset": "1"}).text
    assert client_lib.get_cart_item(item.id).quantity == 2 and "20.00" in more
    assert "That was the last copy" not in more  # at 2, - just takes one off
    client.post(url, data={"offset": "-1"})
    gone = client.post(url, data={"offset": "-1"}).text
    assert "The cart is empty" in gone and client_lib.get_cart().lines == []
    assert client.post(url, data={"offset": "1"}).status_code == 404


def test_buy_asks_about_other_budgets(client: TestClient, client_lib: Library, web_sample: Sample):
    album_id = web_sample.album_id
    other = client_lib.create_album(AlbumIn(web_sample.artist_id, "Portishead", 1997))
    for name, albums in [("Gifts", [album_id]), ("Mix", [album_id, other.id])]:
        for each in albums:
            client_lib.add_to_cart(CartItemIn(each, "cd", 10))
        client_lib.make_budget(BudgetIn(name))
    client_lib.add_to_cart(CartItemIn(album_id, "cd", 12))

    asked = client.post("/budget/cart/buy", data={"name": "Today"}).text
    assert "Some of these albums are in other budgets" in asked
    assert (
        "<strong>Gifts</strong>:" in asked and "holds nothing else, so it would be deleted" in asked
    )
    assert asked.count("holds nothing else") == 1  # Mix keeps Portishead
    assert 'name="others" value="drop"' in asked and 'value="Today"' in asked
    assert client_lib.get_cart().lines  # nothing bought yet

    bought = client.post("/budget/cart/buy", data={"name": "Today", "others": "drop"}).text
    assert "Bought Today" in bought and "Took them out of Mix." in bought
    assert "Deleted Gifts, which held nothing else." in bought
    assert [b.budget.name for b in client_lib.list_budgets()] == ["Mix", "Today"]

    # Buying a saved budget asks too; "keep" leaves the others alone.
    client_lib.add_to_cart(CartItemIn(other.id, "cd", 8))
    client_lib.make_budget(BudgetIn("Again"))
    mix = client_lib.list_budgets()[1].budget
    assert mix.name == "Mix"
    url = f"/budget/budgets/{mix.id}/buy"
    assert "<strong>Again</strong>:" in client.post(url).text
    kept = client.post(url, data={"others": "keep"}).text
    assert "Bought Mix" in kept and "Took them out" not in kept
    assert "<strong>Again</strong>" in kept and client_lib.get_album(other.id).cd == "owned"

    # With nothing in common, Buy goes straight through.
    client_lib.add_to_cart(CartItemIn(album_id, "vinyl", 30))
    assert "Bought Solo" in client.post("/budget/cart/buy", data={"name": "Solo"}).text


def test_add_songs_to_a_playlist(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    pid = client_lib.create_playlist(PlaylistIn("Night drive")).id
    client_lib.add_to_playlist(pid, [second])
    page = client.get(f"/playlists/{pid}").text
    assert '<section id="playlist-songs-add"' in page and "To add (0)" in page
    assert '<button type="submit" disabled>Add songs</button>' in page  # waits for a list

    # Searching leaves out the songs already in the playlist.
    url = f"/fragments/playlists/{pid}/add-songs"
    assert 'id="playlist-song-search"' in page and 'hx-include="#playlist-pending"' in page
    found = client.get(f"{url}/results", params={"q": "portishead"}).text
    assert "Mysterons" in found and "Sour Times" not in found
    assert "No other songs match" in client.get(f"{url}/results", params={"q": "zzz"}).text
    for blank in ({}, {"q": "   "}):  # Enter on an empty search clears the hits
        assert client.get(f"{url}/results", params=blank).text.strip() == ""
    for short in ("so", " s o "):  # spaces do not count
        hint = client.get(f"{url}/results", params={"q": short}).text
        assert "Type at least 3 characters" in hint and "Mysterons" not in hint
    assert "Mysterons" in client.get(f"{url}/results", params={"q": " mys "}).text

    # Filters, as tags (f) or typed: alone they are a search, and they make short text enough.
    assert "Mysterons" in client.get(f"{url}/results", params={"f": "artist:portis"}).text
    assert "Mysterons" in client.get(f"{url}/results", params={"q": "from:1990 my"}).text
    assert "No other songs match" in client.get(f"{url}/results", params={"q": "from:1995"}).text
    bad = client.get(f"{url}/results", params={"q": "stars:7"}).text
    assert "stars: needs a number of stars from 1 to 5." in bad
    tagged = client.get(url, params={"q": "artist:portishead mys"}).text
    assert 'name="f" value="artist:portishead"' in tagged and 'value="mys"' in tagged
    assert 'id="search-chip"' in tagged

    single = client_lib.create_song(SongIn(web_sample.artist_id, "Single"))
    listed = client.get(url, params={"q": "portishead", "add": first}).text
    assert f'name="song_id" value="{first}"' in listed and "To add (1)" in listed
    # Listing a song clears the search's text, ready for the next one, and focuses the box.
    assert 'value="portishead"' not in listed and 'name="q" value=""' in listed
    assert 'class="song-results"' not in listed and "autofocus" in listed  # no hits left
    tagged = client.get(url, params={"f": "artist:portishead", "q": "mys", "add": single.id}).text
    assert 'name="f" value="artist:portishead"' in tagged  # the filter tags stay
    assert 'name="q" value=""' in tagged and 'class="song-results"' in tagged
    dropped = client.get(url, params={"q": "portishead", "song_id": first, "drop": first}).text
    assert 'value="portishead"' in dropped and "autofocus" not in dropped  # only listing clears
    listed = client.get(url, params={"song_id": first, "add": single.id}).text
    assert "To add (2)" in listed
    assert listed.index(f'value="{first}"') < listed.index(f'value="{single.id}"')
    dropped = client.get(url, params={"song_id": [first, single.id], "drop": first}).text
    assert "To add (1)" in dropped and f'name="song_id" value="{first}"' not in dropped
    assert "To add (0)" in client.get(url).text  # Drop songs empties the list

    nothing = client.post(f"/playlists/{pid}/songs")
    assert nothing.status_code == 422 and "List some songs to add first." in nothing.text
    added = client.post(f"/playlists/{pid}/songs", data={"song_id": [single.id, first, second]})
    assert "Added 2 songs to Night drive. 1 of them were already there." in added.text
    assert "To add (0)" in added.text
    assert added.headers["hx-trigger"] == "playlists-changed, library-changed"
    assert client_lib.playlist_song_ids(pid) == [second, single.id, first]

    assert client.get("/fragments/playlists/99/add-songs").status_code == 404


def test_concerts_page(client: TestClient, client_lib: Library, web_sample: Sample, image):
    concerts = client_lib.media_dir / "concerts.csv"
    empty = client.get("/concerts").text
    assert 'href="/concerts" aria-current="page">Concerts</a>' in empty
    assert "No concerts yet" in empty and str(concerts) in empty

    today = date.today()
    soon, gone = today + timedelta(days=3), today - timedelta(days=30)
    client_lib.set_image(web_sample.artist_id, image("band.jpg"))
    concerts.write_text(
        "date;band;tour;country;city;Want to go;Going\n"
        f"{soon};Portishead;Roseland Tour;Argentina;Buenos Aires;true;true\n"
        f"{today};Air;;France;Paris;yes;false\n"
        f"{gone};Portishead;;Spain;Madrid;false;true\n"
        "someday;Nobody;;;;true;true\n"
        f"{soon};Zero 7;;;;maybe;\n"
    )
    page = client.get("/concerts").text
    upcoming, past = page.split("🕰️ Past")
    assert upcoming.index("Paris") < upcoming.index("Buenos Aires")  # soonest first
    assert "today" in upcoming and "in 3 days" in upcoming and "Madrid" not in upcoming
    assert "Madrid" in past and "30 days ago" in past and "Roseland Tour" in upcoming
    assert f'<a href="/artists/{web_sample.artist_id}">Portishead</a>' in upcoming
    assert f'src="/api/artists/{web_sample.artist_id}/image?v=' in upcoming  # the band's image
    assert '<td data-sort="Air">Air</td>' in upcoming  # not in the library
    assert "3 concerts · going to 1" in upcoming
    assert "every time this page opens" not in page  # Help explains the file
    assert "line 5: &#39;someday&#39; is not a date" in page and "Nobody" not in page
    assert "line 6: &#39;maybe&#39; is not true or false" in page
    # Coming concerts are nothing, want to go or going; past ones nothing or went.
    assert '<option value="going" selected>Going</option>' in upcoming
    assert '<option value="want" selected>Want to go</option>' in upcoming  # Air
    assert '<option value="" selected>–</option>' in upcoming  # Zero 7
    assert "<th>Went</th>" in past and "<th>Status</th>" not in past
    assert 'name="status" value="went" aria-label="Went to Portishead' in past
    assert " checked>" in past and "Want to go" not in past and '<select name="status"' not in past

    url, htmx = "/concerts/{}/status", {"HX-Request": "true"}
    assert client.post(url.format(3), data={"status": "going"}).status_code == 403
    air = {"date": str(today), "band": "Air"}
    changed = client.post(url.format(3), data=air | {"status": "going"}, headers=htmx)
    assert changed.status_code == 200 and "3 concerts · going to 2" in changed.text
    assert f"{today};Air;;France;Paris;true;true\n" in concerts.read_text()
    madrid = {"date": str(gone), "band": "Portishead"}
    client.post(url.format(4), data=madrid | {"status": ""}, headers=htmx)
    assert f"{gone};Portishead;;Spain;Madrid;false;false\n" in concerts.read_text()
    refused = client.post(url.format(4), data=madrid | {"status": "going"}, headers=htmx)
    assert refused.status_code == 422 and "not a status for a past concert" in refused.text
    moved = client.post(url.format(2), data=air | {"status": ""}, headers=htmx)
    assert moved.status_code == 422 and "changed since the page was loaded" in moved.text


def test_exit_button_stops_the_server(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    stopped = []
    monkeypatch.setattr(shutdown, "stop", lambda: stopped.append(True))
    page = client.get("/").text
    assert 'hx-post="/exit"' in page and 'data-confirm-title="Save and exit?"' in page
    assert 'id="confirm-dialog"' in page and "confirm.js" in page  # the app's own dialog
    assert client.post("/exit").status_code == 403 and not stopped  # only from the page
    bye = client.post("/exit", headers={"HX-Request": "true"})
    assert "implicated has stopped" in bye.text and "window.close()" in bye.text
    # The logo is in the page, as the stopped server could not send it afterwards.
    assert '<div class="goodbye-logo"' in bye.text and "<svg" in bye.text
    assert "favicon.svg" not in bye.text
    assert stopped == [True]  # after the answer was sent


def test_shutdown_signals_the_server_process(monkeypatch: pytest.MonkeyPatch):
    kills = []
    monkeypatch.setattr(shutdown.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    monkeypatch.delenv(shutdown.SERVER_PID, raising=False)
    shutdown.stop()
    monkeypatch.setenv(shutdown.SERVER_PID, "4242")  # the reloader, with --reload
    shutdown.stop()
    assert kills == [(os.getpid(), signal.SIGINT), (4242, signal.SIGINT)]


def test_favorite_albums_come_first(client: TestClient, client_lib: Library, web_sample: Sample):
    older = client_lib.create_album(AlbumIn(web_sample.artist_id, "Older", 1980))
    assert client.get("/albums").text.index("Older") < client.get("/albums").text.index("Dummy")
    client_lib.toggle_favorite("album", web_sample.album_id)
    for page in (client.get("/albums").text, client.get("/fragments/albums").text):
        assert page.index("Dummy") < page.index("Older")
    assert client_lib.list_albums()[0].album.id == older.id  # only the Albums page changes


def test_artists_and_songs_are_paginated(client: TestClient, client_lib: Library):
    artists = [client_lib.create_artist(ArtistIn(f"Band {n:03}")) for n in range(25)]
    for n in range(51):
        client_lib.create_song(SongIn(artists[0].id, f"Song {n:03}"))

    first = client.get("/artists").text
    assert "Band 023" in first and "Band 024" not in first
    assert 'id="artists-page" name="page" value="1"' in first
    assert 'hx-push-url="/artists?page=2"' in first and "25 artists" in first
    assert 'class="pager top"' in first and 'class="pager bottom"' in first
    assert first.count('id="artists-page"') == 1
    assert first.count('aria-label="Previous page" disabled') == 2  # the first page
    last = client.get("/fragments/artists", params={"page": 2}).text
    assert "Band 024" in last and "Band 023" not in last
    assert last.count('aria-label="Next page" disabled') == 2  # the last page
    assert "Band 024" in client.get("/artists", params={"page": 99}).text  # past the end
    assert "Band 000" in client.get("/artists", params={"page": -1}).text

    filtered = client.get("/fragments/artists", params={"q": "Band 01", "page": 1}).text
    assert "Pages of artists" not in filtered  # ten fit on one page

    first = client.get("/songs", params={"order": "title", "q": "Song"}).text
    assert "Song 049" in first and "Song 050" not in first
    assert 'hx-push-url="/songs?order=title&amp;q=Song&amp;page=2"' in first
    assert 'class="pager top"' in first and 'class="pager bottom"' in first
    last = client.get("/fragments/songs", params={"order": "title", "page": 2}).text
    assert "Song 050" in last and "Song 049" not in last
    assert last.count('aria-current="page">2</button>') == 2


def test_album_played_button(client: TestClient, client_lib: Library, web_sample: Sample):
    page = client.get(f"/albums/{web_sample.album_id}").text
    assert f'hx-post="/albums/{web_sample.album_id}/play"' in page
    response = client.post(f"/albums/{web_sample.album_id}/play")
    assert response.status_code == 200
    assert "songs-changed" in response.headers["HX-Trigger"]
    assert [s.play_count for s in client_lib.list_songs(album_id=web_sample.album_id)] == [1, 1]
    assert client.post("/albums/99/play").status_code == 404


def test_playlist_played_button(client: TestClient, client_lib: Library, web_sample: Sample):
    playlist = client_lib.create_playlist(PlaylistIn("Mix")).id
    url = f"/playlists/{playlist}"
    assert f'hx-post="{url}/play"' in client.get(url).text  # disabled while empty
    client_lib.add_to_playlist(playlist, web_sample.song_ids)
    page = client.get(url).text
    assert f'hx-post="{url}/play"' in page and "takes them all out of it" not in page
    response = client.post(f"{url}/play")
    assert response.status_code == 200
    assert "plays-changed" in response.headers["HX-Trigger"]
    assert [s.play_count for s in client_lib.list_songs(playlist_id=playlist)] == [1, 1]
    later = client_lib.special_playlist("listen_later").id
    assert "takes them all out of it" in client.get(f"/playlists/{later}").text
    assert client.post("/playlists/999/play").status_code == 404


def test_live_play_is_only_reached_from_albums_and_playlists(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    assert "/live/" not in client.get("/").text and "Live Play" not in client.get("/").text
    album_page = client.get(f"/albums/{web_sample.album_id}").text
    assert f'hx-post="/live/album/{web_sample.album_id}"' in album_page
    playlist = client_lib.create_playlist(PlaylistIn("Mix"))
    assert "Live Play" in client.get(f"/playlists/{playlist.id}").text  # disabled while empty
    assert "disabled" in client.get(f"/playlists/{playlist.id}").text
    assert client.post(f"/live/playlist/{playlist.id}").status_code == 422
    assert client.post("/live/album/99").status_code == 404
    assert client.get("/live/artist/1").status_code == 404


def test_live_play(client: TestClient, client_lib: Library, web_sample: Sample, image):
    first, second = web_sample.song_ids
    album = web_sample.album_id
    client_lib.set_cover(album, image())
    client_lib.lyrics_path(second).write_text("Sour lyrics")

    def plays() -> list[int]:
        return [s.play_count for s in client_lib.list_songs(album_id=album, order="track")]

    started = client.post(f"/live/album/{album}")
    url = started.headers["HX-Redirect"]
    assert url == f"/live/album/{album}?queue={first}%2C{second}&at=1"
    assert plays() == [1, 0]

    page = client.get(url).text
    assert "Live Play: <a" in page and ">Dummy</a>" in page
    assert '<span aria-current="page">Live Play</span>' not in page  # not a tab
    assert '<body class="live-page">' in page and "<body>" in client.get("/songs").text
    assert f"/api/albums/{album}/cover" in page
    assert '</div> <span class="muted">5:02</span></div>' in page  # beside the bar
    assert ">Portishead</a>" in page
    assert f'plays · <a href="/albums/{album}">Dummy</a></p>' in page
    assert f'hx-post="/favorite/song/{first}"' in page
    assert 'id="live-toggle" data-seconds="302" title="Pause"' in page  # keeps time with the song
    assert "/static/live.js?v=" in page
    assert plays() == [1, 0]  # looking at the page logs nothing

    queue = f"{first},{second}"
    step = client.post(f"/live/album/{album}", data={"queue": queue, "at": "2"})
    assert 'id="lyrics"' in step.text and "Sour lyrics" in step.text
    assert step.headers["HX-Push-Url"] == f"/live/album/{album}?queue={first}%2C{second}&at=2"
    assert 'aria-label="Next song" disabled' in step.text  # the last song
    assert plays() == [1, 1]

    client.post(f"/live/album/{album}", data={"queue": queue, "at": "2"})  # replay
    client.post(f"/live/album/{album}", data={"queue": queue, "at": "1"})  # previous
    assert plays() == [2, 2]

    client_lib.delete_song(first)
    assert "Sour Times" in client.get(url).text
    client_lib.delete_song(second)
    assert "The songs of this list are gone" in client.get(url).text


def test_live_play_keeps_its_songs_while_the_playlist_changes(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    first, second = web_sample.song_ids
    for song_id in (first, second):
        client_lib.toggle("song", song_id, "listen_later")
    later = client_lib.special_playlist("listen_later").id

    url = client.post(f"/live/playlist/{later}").headers["HX-Redirect"]
    assert client_lib.playlist_song_ids(later) == [second]  # the play took it off the list
    page = client.get(url).text
    assert "Mysterons" in page and "Sour Times" in page
    step = client.post(
        f"/live/playlist/{later}", data={"queue": f"{first},{second}", "at": "2"}
    ).text
    assert "Sour Times" in step and 'aria-label="Next song" disabled' in step


def test_budget_shipping(client: TestClient, client_lib: Library, web_sample: Sample):
    item = {"album_id": web_sample.album_id, "format": "cd", "price": "10.00", "quantity": "2"}
    assert client.post("/budget/items", data=item).status_code == 200
    page = client.get("/budget").text
    assert 'name="shipping"' in page and 'value="0.00"' in page and "$20.00" in page

    page = client.post("/budget/cart/shipping", data={"shipping": "4,50"}).text
    assert 'value="4.50"' in page and "$24.50" in page
    bad = client.post("/budget/cart/shipping", data={"shipping": "soon"})
    assert bad.status_code == 422 and "shipping must be a number" in bad.text
    assert client.post("/budget/cart/shipping", data={"shipping": ""}).status_code == 200
    assert client_lib.get_cart().shipping == 0
    client.post("/budget/cart/shipping", data={"shipping": "4.50"})

    page = client.post("/budget/cart/save", data={"name": "Trip"}).text
    assert "$4.50" in page and "$24.50" in page and client_lib.get_cart().shipping == 0


def test_add_concert_and_tour(client: TestClient, client_lib: Library, web_sample: Sample):
    concerts = client_lib.media_dir / "concerts.csv"
    tours = client_lib.media_dir / "tours.csv"
    headers = {"HX-Request": "true"}
    assert client.post("/concerts", data={}).status_code == 403
    assert client.post("/concerts/tours", data={}).status_code == 403
    page = client.get("/concerts").text
    assert "<h2>Add concert</h2>" in page and "<h2>Add tour</h2>" in page
    assert '<option value="Portishead">' in page
    form = page.split('id="add-concert"')[1].split("</section>")[0]
    names = ['name="band"', 'name="tour"', 'name="date"', 'name="country"', 'name="city"']
    names.append('name="playlist_id"')
    assert sorted(names, key=form.index) == names
    assert 'name="dates"' not in page and "(optional)" not in form

    day = date.today() + timedelta(days=5)
    data = {
        "date": str(day),
        "band": "Portishead",
        "tour": "Roseland",
        "city": "Paris",
        "country": "France",
    }
    page = client.post("/concerts", data=data, headers=headers).text
    assert f"Added Portishead on {day}." in page and "Paris" in page
    assert concerts.read_text().splitlines() == [
        "date;band;tour;country;city;Want to go;Going",
        f"{day};Portishead;Roseland;France;Paris;false;false",
    ]

    bad = client.post("/concerts", data={**data, "date": "soon"}, headers=headers)
    assert bad.status_code == 422 and "date must look like" in bad.text
    assert 'value="Portishead"' in bad.text  # the form keeps what was typed
    bad = client.post("/concerts", data={**data, "band": " "}, headers=headers)
    assert bad.status_code == 422 and "band is required" in bad.text
    bad = client.post("/concerts", data={**data, "tour": " "}, headers=headers)
    assert bad.status_code == 422 and "tour is required" in bad.text

    tour = {"band": "Air", "tour": "Moon"}
    page = client.post("/concerts/tours", data=tour, headers=headers).text
    assert "Added Moon for Air." in page
    assert tours.read_text().splitlines() == ["band;tour", "Air;Moon"]
    assert len(concerts.read_text().splitlines()) == 2  # no concert until it has a date
    form = page.split('id="add-concert"')[1].split("</section>")[0]
    assert 'value="Air"' in form and 'value="Moon"' in form  # ready for its first date

    bad = client.post("/concerts/tours", data={**tour, "tour": "MOON"}, headers=headers)
    assert bad.status_code == 422 and "Air already has MOON" in bad.text
    bad = client.post("/concerts/tours", data={**tour, "tour": " "}, headers=headers)
    assert bad.status_code == 422 and "tour is required" in bad.text
    bad = client.post(
        "/concerts/tours", data={"band": "portishead", "tour": "roseland"}, headers=headers
    )
    assert bad.status_code == 422  # concerts name tours too
    assert len(tours.read_text().splitlines()) == 2


def test_add_concert_offers_the_bands_tours(client: TestClient, client_lib: Library):
    (client_lib.media_dir / "tours.csv").write_text(
        "band;tour\nAir;Moon\nAir;Talkie\nBlur;Parklife\n"
    )
    (client_lib.media_dir / "concerts.csv").write_text(
        "date;band;tour\n2026-12-09;Air;Virgin Suicides\n2026-12-10;air;moon\n"
    )
    offered = client.get("/fragments/concerts/tours", params={"band": " AIR "}).text
    assert offered.count("<option") == 3 and 'id="concert-tours"' in offered
    assert offered.index("Talkie") < offered.index("Virgin Suicides")
    assert "Parklife" not in offered
    assert "<option" not in client.get("/fragments/concerts/tours", params={"band": "Nobody"}).text


def test_copying_a_concert_fills_add_concert(client: TestClient, client_lib: Library):
    (client_lib.media_dir / "concerts.csv").write_text(
        "date;band;tour;country;city;Want to go;Going\n"
        f'{date.today() + timedelta(days=5)};A & B;It\'s "Live";France;Paris;true;true\n'
        f"{date.today() - timedelta(days=5)};Air;;;;false;false\n"
    )
    page = client.get("/concerts").text
    assert page.count('title="Copy to Add concert"') == 2  # past concerts too
    url = re.search(r'hx-get="(/fragments/concerts/form\?[^"]*)"', page)[1]
    form = client.get(url.replace("&amp;", "&")).text
    assert 'id="add-concert"' in form and "Copied." in form and "autofocus" in form
    for value in ("A &amp; B", "It&#39;s &#34;Live&#34;", "France", "Paris"):
        assert f'value="{value}"' in form
    assert f'value="{date.today() + timedelta(days=5)}"' in form
    assert 'name="status"' not in form


def test_playlist_folders(client: TestClient, client_lib: Library):
    default, setlists = client_lib.special_folder("default"), client_lib.special_folder("setlists")
    listing = client.get("/playlists").text
    assert "📁 Default</h2>" in listing and "📁 Setlists</h2>" in listing
    assert "New folder" in listing and 'name="folder_id"' in listing

    created = client.post("/folders", data={"name": "Road"})
    assert "Added the folder Road." in created.text
    triggers = set(created.headers["hx-trigger"].split(", "))
    assert {"playlists-changed", "folders-changed"} <= triggers
    road = client_lib.find_folder("Road")
    assert "already a folder called Road" in client.post("/folders", data={"name": "road"}).text
    options = client.get("/fragments/folders/options", params={"folder_id": road.id}).text
    assert f'<option value="{road.id}" selected>Road</option>' in options
    assert f'value="{setlists.id}"' not in options  # nothing is put in Setlists by hand

    # New playlist goes in the folder picked, which stays picked for the next one.
    made = client.post("/playlists", data={"name": "Drive", "folder_id": road.id})
    assert f'<option value="{road.id}" selected>Road</option>' in made.text
    drive = client_lib.list_folders()[2].playlists[0].playlist
    assert (drive.name, drive.folder_id) == ("Drive", road.id)
    refused = client.post("/playlists", data={"name": "Gig", "folder_id": setlists.id})
    assert refused.status_code == 422 and "Setlists only holds" in refused.text

    # Moving, from the Playlists page and from the playlist's own page.
    moved = client.post(f"/playlists/{drive.id}/folder", data={"folder_id": default.id})
    assert moved.status_code == 200 and "📁 Road</h2>" in moved.text
    assert client_lib.get_playlist(drive.id).folder_id == default.id
    target = {"HX-Target": "playlist-info"}
    moved = client.post(
        f"/playlists/{drive.id}/folder", data={"folder_id": road.id}, headers=target
    )
    assert 'id="playlist-info"' in moved.text
    assert f'<option value="{road.id}" selected>Road</option>' in moved.text
    bad = client.post(f"/playlists/{drive.id}/folder", data={"folder_id": setlists.id})
    assert bad.status_code == 422 and "Setlists only holds" in bad.text
    favorites = client_lib.special_playlist("favorites")
    page = client.get(f"/playlists/{favorites.id}").text
    assert f'📁 In <a href="/playlists#folder-{default.id}">Default</a>' in page

    renamed = client.post(f"/folders/{road.id}", data={"name": "Road trips"})
    assert "📁 Road trips</h2>" in renamed.text
    assert "folders-changed" in renamed.headers["hx-trigger"]
    taken = client.post(f"/folders/{road.id}", data={"name": "Default"})
    assert taken.status_code == 422 and "name of a built-in folder" in taken.text
    assert client.post(f"/folders/{default.id}/delete").status_code == 422
    assert client.post("/folders/99/delete").status_code == 404
    gone = client.post(f"/folders/{road.id}/delete")
    assert gone.status_code == 200 and "Road trips" not in gone.text
    assert client_lib.get_playlist(drive.id).folder_id == default.id


def test_setlists_folder_follows_the_concerts(client: TestClient, client_lib: Library):
    concerts = client_lib.media_dir / "concerts.csv"
    soon = date.today() + timedelta(days=5)
    concerts.write_text(f"date;band;tour;country;city;Want to go;Going\n{soon};Air;Moon;;;;\n")
    road = client_lib.create_folder(FolderIn("Road"))
    gig = client_lib.create_playlist(PlaylistIn("Gig"), folder_id=road.id)
    setlists, default = client_lib.special_folder("setlists"), client_lib.special_folder("default")
    htmx, air = {"HX-Request": "true"}, {"date": str(soon), "band": "Air"}

    client.post("/concerts/2/setlist", data=air | {"playlist_id": gig.id}, headers=htmx)
    assert client_lib.get_playlist(gig.id).folder_id == setlists.id
    page = client.get(f"/playlists/{gig.id}").text
    assert "Setlists</a>, while it is a concert's setlist" in page
    stuck = client.post(f"/playlists/{gig.id}/folder", data={"folder_id": road.id})
    assert stuck.status_code == 422 and "stays in Setlists" in stuck.text

    client.post("/concerts/2/setlist", data=air | {"playlist_id": ""}, headers=htmx)
    assert client_lib.get_playlist(gig.id).folder_id == default.id  # not back to Road

    # A setlist written in the file by hand counts too, once a page reads it.
    concerts.write_text(f"date;band;Setlist\n{soon};Air;gig\n")
    assert "📁 Setlists" in client.get("/playlists").text
    assert client_lib.get_playlist(gig.id).folder_id == setlists.id

    # Deleting a setlist takes it away from its concert, unless another playlist has its name.
    twin = client_lib.create_playlist(PlaylistIn("GIG"))
    client.post(f"/playlists/{gig.id}/delete")
    assert concerts.read_text() == f"date;band;Setlist\n{soon};Air;gig\n"
    client.post(f"/playlists/{twin.id}/delete")
    assert concerts.read_text() == f"date;band;Setlist\n{soon};Air;\n"


def test_concert_setlists(client: TestClient, client_lib: Library, web_sample: Sample):
    concerts = client_lib.media_dir / "concerts.csv"
    soon, gone = date.today() + timedelta(days=5), date.today() - timedelta(days=5)
    concerts.write_text(
        "date;band;tour;country;city;Want to go;Going\n"
        f"{soon};Portishead;Roseland;France;Paris;true;true\n"
        f"{gone};Portishead;Roseland;Spain;Madrid;true;true\n"
    )
    setlist = client_lib.create_playlist(PlaylistIn("Roseland setlist"))
    client_lib.add_to_playlist(setlist.id, web_sample.song_ids)
    favorites = client_lib.special_playlist("favorites")
    page = client.get("/concerts").text
    assert (
        "<th>Setlist</th>" in page and page.count('name="playlist_id"') == 3
    )  # rows + Add concert
    assert f'<option value="{setlist.id}">Roseland setlist</option>' in page
    assert f'<option value="{favorites.id}"' not in page  # only your own playlists

    url, htmx = "/concerts/{}/setlist", {"HX-Request": "true"}
    paris = {"date": str(soon), "band": "Portishead"}
    assert client.post(url.format(2), data=paris | {"playlist_id": setlist.id}).status_code == 403
    changed = client.post(url.format(2), data=paris | {"playlist_id": setlist.id}, headers=htmx)
    assert changed.status_code == 200
    assert f'<option value="{setlist.id}" selected>Roseland setlist</option>' in changed.text
    assert f'href="/playlists/{setlist.id}" title="Open the setlist"' in changed.text
    assert concerts.read_text().splitlines() == [
        "date;band;tour;country;city;Want to go;Going;Setlist",
        f"{soon};Portishead;Roseland;France;Paris;true;true;Roseland setlist",
        f"{gone};Portishead;Roseland;Spain;Madrid;true;true;",
    ]
    madrid = {"date": str(gone), "band": "Portishead", "playlist_id": setlist.id}
    assert client.post(url.format(3), data=madrid, headers=htmx).status_code == 200  # past too
    builtin = client.post(url.format(3), data=madrid | {"playlist_id": favorites.id}, headers=htmx)
    assert builtin.status_code == 422 and "cannot be a setlist" in builtin.text
    assert (
        client.post(url.format(3), data=madrid | {"playlist_id": 99}, headers=htmx).status_code
        == 404
    )
    moved = client.post(url.format(2), data=madrid, headers=htmx)
    assert moved.status_code == 422 and "changed since" in moved.text

    # The playlist page says which concerts it is the setlist of.
    info = client.get(f"/playlists/{setlist.id}").text
    assert f'Setlist of <a href="/concerts">Portishead, {gone} in Madrid</a>' in info
    assert f"Portishead, {soon} in Paris" in info

    # Renaming the playlist renames it in the file; another playlist with the old name keeps it.
    client.post(f"/playlists/{setlist.id}", data={"name": "Roseland 2026"})
    assert concerts.read_text().count(";Roseland 2026") == 2
    twin = client_lib.create_playlist(PlaylistIn("Roseland 2026"))
    client.post(f"/playlists/{twin.id}", data={"name": "Other"})
    assert concerts.read_text().count(";Roseland 2026") == 2
    client_lib.update_playlist(twin.id, PlaylistIn("Roseland 2026"))
    page = client.get("/concerts").text
    assert "2 playlists have that name; it is the oldest" in page
    assert f'<option value="{setlist.id}" selected>' in page

    # Deleting the setlist takes it away from its concerts, once no playlist has its name.
    client_lib.delete_playlist(twin.id)
    assert concerts.read_text().count(";Roseland 2026") == 2
    client_lib.delete_playlist(setlist.id)
    assert ";Roseland 2026" not in concerts.read_text()
    assert concerts.read_text().splitlines()[1].endswith(";true;true;")

    # A setlist written by hand that no playlist has is shown as missing; picking none takes it
    # away.
    concerts.write_text(concerts.read_text().replace(";true;true;\n", ";true;true;Gone\n", 1))
    page = client.get("/concerts").text
    assert "there is no playlist with that name" in page
    assert '<option value="" selected>Gone (missing)</option>' in page
    client.post(url.format(2), data=paris | {"playlist_id": ""}, headers=htmx)
    assert concerts.read_text().splitlines()[1].endswith(";true;true;")

    # Add concert takes one too, and copying a concert carries its setlist along.
    again = client_lib.create_playlist(PlaylistIn("Encore"))
    data = {"band": "Air", "tour": "Moon", "date": str(soon), "playlist_id": again.id}
    assert client.post("/concerts", data=data, headers=htmx).status_code == 200
    assert concerts.read_text().splitlines()[-1].endswith(";false;false;Encore")
    page = client.get("/concerts").text
    copy = re.findall(r'hx-get="(/fragments/concerts/form\?[^"]*)"', page)
    form = client.get(next(u for u in copy if "Air" in u).replace("&amp;", "&")).text
    assert f'<option value="{again.id}" selected>Encore</option>' in form


def test_albums_tab_has_the_favorite_button(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    page = client.get("/albums").text
    assert f'hx-post="/favorite/album/{web_sample.album_id}"' in page
    client_lib.toggle_favorite("album", web_sample.album_id)
    assert 'title="Remove from favorites"' in client.get("/fragments/albums").text


def test_songs_tab(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    client_lib.toggle_favorite("song", second)
    page = client.get("/fragments/songs").text
    assert page.index("Sour Times") < page.index("Mysterons")
    client_lib.record_play(first)
    page = client.get("/fragments/songs", params={"order": "plays"}).text
    assert page.index("Mysterons") < page.index("Sour Times")  # the order picked wins
    page = client.get("/songs").text
    assert page.count('class="song-title"') == 2
    assert f"/fragments/songs/{first}/edit" not in page
    assert f'hx-post="/songs/{first}/delete"' in page

    album = client.get(f"/albums/{web_sample.album_id}").text
    assert f"/fragments/songs/{first}/edit" in album and 'class="song-title"' not in album


def test_live_play_listen_later_and_lyrics(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    first, second = web_sample.song_ids
    url = client.post(f"/live/album/{web_sample.album_id}").headers["HX-Redirect"]
    page = client.get(url).text
    assert f'hx-post="/later/song/{first}"' in page
    assert 'aria-label="Previous song" disabled' in page
    assert 'aria-label="Next song" disabled' not in page

    client_lib.lyrics_path(first).write_text("New words")
    assert "New words" in client.get(f"/fragments/songs/{first}/lyrics").text  # Reload lyrics
    assert client_lib.get_song_summary(first).play_count == 1

    client.post(f"/later/album/{web_sample.album_id}")
    client.post(f"/later/artist/{web_sample.artist_id}")
    client.post(url.split("?")[0], data={"queue": f"{first},{second}", "at": "1"})
    assert client_lib.get_album(web_sample.album_id).listen_later  # not at the end yet
    last = client.post(url.split("?")[0], data={"queue": f"{first},{second}", "at": "2"}).text
    assert 'aria-label="Previous song" disabled' not in last
    assert 'aria-label="Next song" disabled' in last
    # Reaching the album's last song takes the album, not its artist, off Listen Later.
    assert not client_lib.get_album(web_sample.album_id).listen_later
    assert client_lib.get_artist(web_sample.artist_id).listen_later


def test_live_play_timed_lyrics(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    client_lib.update_song(
        second,
        SongIn(web_sample.artist_id, "Sour Times", web_sample.album_id, duration_seconds=None),
    )
    for song_id in web_sample.song_ids:
        lrc = client_lib.lyrics_path(song_id).with_suffix(".lrc")
        lrc.write_text("[00:01.50]Timed <words>\n[00:03.00]")
    url = client.post(f"/live/album/{web_sample.album_id}").headers["HX-Redirect"]

    page = client.get(url).text
    assert '<button type="button" data-at="1500"' in page and "Timed &lt;words&gt;</button>" in page
    assert ">♪</button>" in page
    assert f'/songs/{first}/lyrics?live=1"' in page
    assert f'/songs/{first}/lyrics/open?live=1"' in page
    assert "Mysterons.lrc</code>" in page

    # Reloading the lyrics in Live Play keeps the lines, and they need a clock to follow.
    assert "data-at" in client.get(f"/fragments/songs/{first}/lyrics?live=1").text
    assert "data-at" not in client.get(f"/fragments/songs/{first}/lyrics").text
    assert "data-at" not in client.get(f"/songs/{first}").text
    assert "Timed &lt;words&gt;" in client.get(f"/songs/{first}").text
    assert "data-at" not in client.get(url.replace("at=1", "at=2")).text

    client_lib.lyrics_path(first).with_suffix(".lrc").write_bytes(b"\xff\xfe")
    assert "Mysterons.lrc is not UTF-8" in client.get(url).text


def test_live_play_without_timed_lyrics_stays_plain(client: TestClient, web_sample: Sample):
    url = client.post(f"/live/album/{web_sample.album_id}").headers["HX-Redirect"]
    page = client.get(url).text
    assert "data-at" not in page and "lyrics-timed" not in page


def test_open_lyrics_opens_the_timed_file(
    client: TestClient, client_lib: Library, web_sample: Sample, monkeypatch
):
    opened = []
    monkeypatch.setattr(editor, "open_file", opened.append)
    song_id = web_sample.song_ids[0]
    path = client_lib.lyrics_path(song_id).with_suffix(".lrc")
    path.write_text("[00:01.00]Words")

    url = f"/songs/{song_id}/lyrics/open?live=1"
    response = client.post(url, headers={"HX-Request": "true"})
    assert opened == [path]
    assert "Opened <code>Mysterons.lrc</code>" in response.text and "data-at" in response.text


def test_live_play_list_skips_to_each_song_with_its_length(client: TestClient, web_sample: Sample):
    first, second = web_sample.song_ids
    album = web_sample.album_id
    url = client.post(f"/live/album/{album}").headers["HX-Redirect"]
    tracks = client.get(url).text.split('<ol class="live-list">')[1].split("</ol>")[0]
    assert tracks.count("<li") == 2 and tracks.count('<span class="muted">') == 2
    assert "/songs/" not in tracks  # they play the song in Live Play instead
    for at in (1, 2):
        href = f"/live/album/{album}?queue={first}%2C{second}&amp;at={at}"
        assert f'<a href="{href}" hx-post="/live/album/{album}"' in tracks
        assert f'hx-vals=\'{{"queue": "{first},{second}", "at": {at}}}\'' in tracks


def test_stylesheet_url_changes_with_the_file(client: TestClient):
    match = re.search(r'href="([^"]*/static/style\.css\?v=\d+)"', client.get("/").text)
    assert match and client.get(match[1]).status_code == 200


def test_shipping_shows_with_an_empty_cart_and_on_budgets(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    page = client.get("/budget").text
    assert 'name="shipping"' in page and 'value="0.00"' in page
    assert 'value="3.00"' in client.post("/budget/cart/shipping", data={"shipping": "3"}).text
    client.post("/budget/cart/shipping", data={"shipping": "0"})

    item = {"album_id": web_sample.album_id, "format": "cd", "price": "10", "quantity": "1"}
    client.post("/budget/items", data=item)
    page = client.post("/budget/cart/save", data={"name": "Trip"}).text
    assert '<th colspan="5">Shipping</th>' in page and "$0.00" in page


def test_the_logo_replaces_the_overview_tab(client: TestClient):
    page = client.get("/").text
    assert '<a class="brand" href="/" title="Overview" aria-current="page">' in page
    assert 'favicon.svg" width="26"' in page and ">Overview</a>" not in page


def test_overview_showcase_stops_at_its_size(client: TestClient, client_lib: Library):
    size = views.SHOWCASE_SIZE
    artist = client_lib.create_artist(ArtistIn("Air"))
    albums = [
        client_lib.create_album(AlbumIn(artist.id, f"A{n}", 1900 + n)) for n in range(size + 1)
    ]
    songs = [client_lib.create_song(SongIn(artist.id, title=f"S{n}")) for n in range(size + 1)]
    for album in albums:
        client_lib.toggle_favorite("album", album.id)
        client_lib.toggle("album", album.id, "listen_later")
    for song in songs:
        client_lib.toggle_favorite("song", song.id)
        client_lib.toggle("song", song.id, "listen_later")

    page = client.get("/fragments/view").text
    assert page.count('<a href="/albums/') == size
    assert f"<strong>A{size}</strong>" in page and "<strong>A0</strong>" not in page
    for kind, order, href in (
        ("album", "latest", "/albums?order=latest"),
        ("album", "later", "/albums?later=1"),
        ("album", "favorites", "/albums?favorites=1"),
        ("song", "later", "/songs?later=1"),
        ("song", "favorites", "/songs?favorites=1&amp;order=plays"),
    ):
        shown = client.get("/fragments/showcase", params={"type": kind, "order": order}).text
        assert f'<a href="{href}">See more...</a>' in shown, href
    assert "See more" not in client.get("/fragments/showcase", params={"type": "artist"}).text

    client_lib.delete_album(albums[0].id)
    page = client.get("/fragments/view").text
    assert "See more" not in page  # they all fit


def test_see_more_of_artists_opens_them_filtered(client: TestClient, client_lib: Library):
    artists = [
        client_lib.create_artist(ArtistIn(f"Band {n:02}")) for n in range(views.SHOWCASE_SIZE + 1)
    ]
    other = client_lib.create_artist(ArtistIn("Other"))
    for artist in artists:
        client_lib.toggle_favorite("artist", artist.id)
        client_lib.toggle("artist", artist.id, "listen_later")
    for order in ("favorites", "later"):
        page = client.get("/fragments/showcase", params={"type": "artist", "order": order}).text
        assert f'<a href="/artists?{order}=1">See more...</a>' in page

    for params in ({"favorites": "1"}, {"later": "1"}):
        full = client.get("/artists", params=params).text
        assert "Band 10" in full and f"/artists/{other.id}" not in full
        assert 'value="1" checked' in full
        assert "Band 10" in client.get("/fragments/artists", params=params).text
    assert other.id in {a.artist.id for a in client_lib.list_artists()}
    assert client_lib.count_artists(favorites=True) == client_lib.count_artists(listen_later=True)
    assert client.get("/api/artists", params={"favorites": True}).json()[0]["artist"]["favorite"]


def test_artist_cards_have_their_picture_behind(
    client: TestClient, client_lib: Library, web_sample: Sample, image
):
    other = client_lib.create_artist(ArtistIn("Air"))
    client_lib.set_image(web_sample.artist_id, image())
    page = client.get("/artists").text
    assert page.count('class="artist-bg"') == 1
    assert f'class="artist-bg" src="/api/artists/{web_sample.artist_id}/image?v=' in page
    assert f'src="/api/artists/{other.id}/image' not in page


def test_albums_are_paginated(client: TestClient, client_lib: Library, web_sample: Sample):
    artist = web_sample.artist_id
    for n in range(48):
        client_lib.create_album(AlbumIn(artist, f"Album {n:03}", 2000))
    favorite = client_lib.find_album(artist, "Album 040")
    client_lib.toggle_favorite("album", favorite.id)

    first = client.get("/albums").text
    assert "Page 1 of 2 · 49 albums" in first and 'class="pager top"' in first
    assert 'class="pager bottom"' in first and 'id="albums-page"' in first
    assert first.index("Album 040") < first.index("Dummy")  # favorites go first over all pages
    assert "Album 047" not in first  # the one left for page 2
    last = client.get("/fragments/albums", params={"page": 2}).text
    assert "Album 047" in last and "Dummy" not in last and "Page 2 of 2" in last
    assert "Album 047" in client.get("/albums", params={"page": 99}).text  # past the end

    filtered = client.get("/fragments/albums", params={"q": "Album 04"}).text
    assert "Album 047" in filtered and "Pages of albums" not in filtered  # ten fit on one page
    paged = client.get("/fragments/albums", params={"order": "latest"}).text
    assert 'hx-push-url="/albums?order=latest&amp;page=2"' in paged
    assert client_lib.count_albums(q="Album") == 48
    assert client_lib.count_albums(favorites=True) == 1 and client_lib.count_albums(cd="owned") == 0
    assert client_lib.count_albums(no_own_cover=True) == 49  # none has a cover


def test_albums_can_go_newest_first(client: TestClient, client_lib: Library, web_sample: Sample):
    client_lib.create_album(AlbumIn(web_sample.artist_id, "Third", 2008))
    undated = client_lib.create_album(AlbumIn(web_sample.artist_id, "Undated"))
    client_lib.toggle_favorite("album", web_sample.album_id)
    page = client.get("/albums", params={"order": "latest"}).text
    assert page.index("Third") < page.index("Dummy") < page.index("Undated")
    assert '<option value="latest" selected>' in page
    assert client_lib.list_albums(order="latest")[-1].album.id == undated.id
    page = client.get("/albums").text  # the favorite goes first again
    assert page.index("Dummy") < page.index("Third")


def test_cart_picker_puts_favorites_and_wanted_albums_first(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    artist = web_sample.artist_id
    zed = client_lib.create_artist(ArtistIn("Zed"))
    client_lib.create_album(AlbumIn(zed.id, "Zed Album", 2000))
    aba = client_lib.create_artist(ArtistIn("Aba"))
    client_lib.create_album(AlbumIn(aba.id, "Aba Album", 2000))

    page = client.get("/budget").text
    assert "<optgroup" not in page.split('name="album_id"')[0]  # no favorites: a plain list
    client_lib.toggle_favorite("artist", zed.id)
    picker = client.get("/fragments/budget/picker", params={"artist_id": artist}).text
    bands = picker.split('name="album_id"')[0]
    assert '<optgroup label="Favorites">' in bands and '<optgroup label="Other bands">' in bands
    assert bands.index("Zed") < bands.index("Aba") < bands.index("Portishead")

    owned = client_lib.create_album(AlbumIn(artist, "Mine", 1990))
    client_lib.set_format(owned.id, "cd", "owned")
    wanted = client_lib.create_album(AlbumIn(artist, "Wish", 2005))
    client_lib.set_format(wanted.id, "cd", "owned")
    client_lib.set_format(wanted.id, "vinyl", "wanted")  # wanted beats owned
    picker = client.get("/fragments/budget/picker", params={"artist_id": artist}).text
    albums = picker.split('name="album_id"')[1].split('name="format"')[0]
    assert albums.index('label="Wanted"') < albums.index("Wish") < albums.index('label="Neither"')
    assert albums.index('label="Neither"') < albums.index("Dummy") < albums.index('label="Owned"')
    assert albums.index('label="Owned"') < albums.index("Mine")

    only = client.get("/fragments/budget/picker", params={"artist_id": zed.id}).text
    assert '<optgroup label="Neither">' in only and '<optgroup label="Wanted">' not in only


def test_budget_discount(client: TestClient, client_lib: Library, web_sample: Sample):
    page = client.get("/budget").text
    assert 'name="discount"' in page and 'hx-post="/budget/cart/discount"' in page  # empty cart

    item = {"album_id": web_sample.album_id, "format": "cd", "price": "10", "quantity": "2"}
    client.post("/budget/items", data=item)
    client.post("/budget/cart/shipping", data={"shipping": "4.50"})
    page = client.post("/budget/cart/discount", data={"discount": "2,50"}).text
    assert 'value="2.50"' in page and "$22.00" in page
    bad = client.post("/budget/cart/discount", data={"discount": "soon"})
    assert bad.status_code == 422 and "discount must be a number" in bad.text

    page = client.post("/budget/cart/save", data={"name": "Trip"}).text
    assert '<th colspan="5">Discount</th>' in page and "−$2.50" in page and "$22.00" in page
    assert client_lib.get_cart().discount == 0

    client.post("/budget/cart/delete")
    client.post("/budget/cart/discount", data={"discount": ""})
    assert client_lib.get_cart().discount == 0


def test_no_discount_stays_off_saved_budgets(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    item = {"album_id": web_sample.album_id, "format": "cd", "price": "10", "quantity": "1"}
    client.post("/budget/items", data=item)
    page = client.post("/budget/cart/save", data={"name": "Trip"}).text
    assert '<th colspan="5">Discount</th>' not in page.split("🧾 Budgets")[1]


# Import


def _inbox(client: TestClient) -> Path:
    return Path(client.app.state.info_dir)


def _zip(files: dict[str, str]) -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buffer.getvalue()


def test_import_page_preview_accept_and_archives(client: TestClient, client_lib: Library):
    page = client.get("/import").text
    assert "Empty." in page and 'href="/import"' in page and "None yet." in page

    batch = _zip(
        {
            "bands.yaml": "bands:\n- name: Portishead\n  creation_year: 1991\n",
            "bands/Portishead/albums.yaml": (
                "Dummy:\n  release_year: 1994\n  songs:\n  - name: Roads\n"
            ),
            "bands/Portishead/songs/Roads.txt": "Oh, can't anybody see",
        }
    )
    uploaded = client.post("/import/upload", files={"file": ("batch.zip", batch)})
    assert uploaded.status_code == 200 and uploaded.url.path == "/import"  # redirected to it
    assert "Importing it would do this" in uploaded.text
    assert "Song: Portishead / Dummy / Roads" in uploaded.text
    assert client_lib.list_artists() == []  # only a preview

    # Change something in the app, then preview again: the file's change shows next to it.
    fingerprint = uploaded.text.split('name="fingerprint" value="')[1].split('"')[0]
    accepted = client.post("/import/accept", data={"fingerprint": fingerprint})
    assert accepted.status_code == 200 and "Imported" in accepted.text
    artist = client_lib.find_artist("Portishead")
    assert artist.formed_year == 1991
    assert client_lib.list_songs()[0].song.lyrics == "Oh, can't anybody see"
    assert inbox_files(client) == []
    archive = inbox.list_archives(_inbox(client))[0].name
    assert archive in accepted.text

    client_lib.update_artist(artist.id, replace(artist, formed_year=1990))
    client.post(
        "/import/upload",
        files={"file": ("bands.yaml", b"bands:\n- name: Portishead\n  creation_year: 1991\n")},
    )
    preview = client.get("/import?preview=1").text
    assert "<td>Portishead</td><td>formed year</td><td>1990</td><td>1991</td>" in preview
    stale = client.post("/import/accept", data={"fingerprint": "old"})
    assert stale.status_code == 409 and "changed since the preview" in stale.text
    assert client_lib.get_artist(artist.id).formed_year == 1990

    page = client.get("/import").text
    assert f'action="/import/archives/{archive}/delete"' in page
    assert "for good?" in page and 'onsubmit="return confirm(this.dataset.confirm)"' in page
    assert client.post("/import/archives/../../etc/delete").status_code == 404
    client.post(f"/import/archives/{archive}/delete")
    assert inbox.list_archives(_inbox(client)) == []


def inbox_files(client: TestClient) -> list[Path]:
    return inbox.list_files(_inbox(client))


def test_import_page_errors(client: TestClient, client_lib: Library):
    assert client.post("/import/upload", files={"file": ("notes.txt", b"hi")}).status_code == 422
    client.post("/import/upload", files={"file": ("bands.yaml", b"bands: [\n")})
    broken = client.get("/import?preview=1")
    assert broken.status_code == 422 and "not valid YAML" in broken.text
    assert "Accept and import" not in broken.text
    fingerprint = _fingerprint(_inbox(client))
    failed = client.post("/import/accept", data={"fingerprint": fingerprint})
    assert failed.status_code == 422 and "Nothing was imported" in failed.text
    assert inbox_files(client) == [Path("bands.yaml")]  # kept, to fix


def test_download_backup_and_export(client: TestClient, web_sample):
    import io
    import zipfile

    got = client.get("/import/backup")
    assert got.status_code == 200 and got.headers["content-type"] == "application/zip"
    assert "implicated-backup-" in got.headers["content-disposition"]
    assert "implicated.db" in zipfile.ZipFile(io.BytesIO(got.content)).namelist()

    got = client.get("/import/export?owner=Sol")
    names = zipfile.ZipFile(io.BytesIO(got.content)).namelist()
    assert {"bands.yaml", "bands/Portishead/albums.yaml", "userdata.json"} <= set(names)


# Pictures


def test_artist_pictures_pages(client: TestClient, client_lib: Library, web_sample: Sample):
    artist_url = f"/artists/{web_sample.artist_id}"
    page = client.get(artist_url).text
    assert f'href="{artist_url}/pictures">Add pictures' in page

    url = f"{artist_url}/pictures"
    empty = client.get(url)
    assert empty.status_code == 200 and "No pictures of Portishead yet" in empty.text
    assert 'name="picture"' in empty.text and 'hx-encoding="multipart/form-data"' in empty.text

    data = {"name": "", "description": "Live at Roseland", "tags": "live, 1997"}
    added = client.post(url, data=data, files={"picture": ("roseland.jpg", b"jpeg")})
    assert added.status_code == 200 and added.headers["hx-trigger"] == "pictures-changed"
    picture = client_lib.list_pictures(web_sample.artist_id)[0]
    assert (picture.name, picture.tags) == ("roseland", ["live", "1997"])
    image = client.get(f"/api/pictures/{picture.id}/image")
    assert image.status_code == 200 and image.content == b"jpeg"

    for i in range(25):
        client_lib.add_picture(web_sample.artist_id, PictureIn(f"Shot {i}"), b"%d" % i, "shot.png")
    page = client.get(artist_url).text
    assert "See all 26 pictures" in page and page.count("/api/pictures/") == 6

    listing = client.get(url).text
    assert listing.count('<a href="/pictures/') == 24 and "Page 1 of 2 · 26 pictures" in listing
    assert '<option value="live" >live (1)</option>' in listing
    second = client.get(f"/fragments{url}?page=2").text
    assert second.count('<a href="/pictures/') == 2 and f'href="/pictures/{picture.id}"' in second

    # Searching finds tags, and the tag picker keeps the pictures with that tag.
    found_live = client.get(f"/fragments{url}?q=199").text
    assert found_live.count('<a href="/pictures/') == 1 and "roseland" in found_live
    tagged = client.get(f"{url}?tag=LIVE").text
    assert tagged.count('<a href="/pictures/') == 1 and 'value="live" selected' in tagged
    none = client.get(f"/fragments{url}?q=nothing").text
    assert "No pictures match." in none
    tags = client.get(f"/fragments{url}/tags?tag=gone").text
    assert 'value="gone" selected' in tags and "live (1)" in tags

    bad = client.post(url, data={"name": "Notes"}, files={"picture": ("notes.txt", b"text")})
    assert bad.status_code == 422 and "picture must be one of" in bad.text
    assert 'value="Notes"' in bad.text
    nothing = client.post(url, data={"name": "x"}, files={"picture": ("", b"")})
    assert nothing.status_code == 422 and "Pick an image first." in nothing.text
    assert client_lib.count_pictures(web_sample.artist_id) == 26
    assert client.get("/artists/99/pictures").status_code == 404


def test_picture_page(client: TestClient, client_lib: Library, web_sample: Sample):
    picture = client_lib.add_picture(
        web_sample.artist_id,
        PictureIn("Roseland", "Live in <NYC>", ["live show"]),
        b"jpeg",
        "roseland.jpg",
    )
    url = f"/pictures/{picture.id}"
    page = client.get(url).text
    assert "<h1>Roseland</h1>" in page and "<code>roseland.jpg</code>" in page
    assert "Live in &lt;NYC&gt;" in page
    assert f'href="/artists/{web_sample.artist_id}/pictures?tag=live+show"' in page
    assert f'href="/artists/{web_sample.artist_id}/pictures">Pictures</a>' in page

    edit = client.get(f"/fragments{url}/edit").text
    assert 'value="live show"' in edit
    saved = client.post(url, data={"name": "NYC", "description": "", "tags": "a, b"})
    assert saved.status_code == 200 and "<h1>NYC</h1>" in saved.text
    assert client_lib.get_picture(picture.id).tags == ["a", "b"]
    bad = client.post(url, data={"name": " "})
    assert bad.status_code == 422 and "name is required" in bad.text

    deleted = client.post(f"{url}/delete")
    assert deleted.headers["hx-redirect"] == f"/artists/{web_sample.artist_id}/pictures"
    assert client.get(url).status_code == 404
    assert client.get(f"/api/pictures/{picture.id}/image").status_code == 404


def test_artist_profile_picture_upload_and_pick(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    artist_id = web_sample.artist_id
    page = client.get(f"/artists/{artist_id}").text
    assert f'hx-post="/artists/{artist_id}/image"' in page and "Set picture" in page
    assert f'hx-get="/fragments/artists/{artist_id}/pictures-card"' in page

    files = {"image": ("me.png", png(400, 400), "image/png")}
    uploaded = client.post(f"/artists/{artist_id}/image", files=files)
    assert uploaded.status_code == 200 and "Change picture" in uploaded.text
    assert "pictures-changed" in uploaded.headers["HX-Trigger"]
    (kept,) = client_lib.list_pictures(artist_id)
    card = client.get(f"/fragments/artists/{artist_id}/pictures-card").text
    assert f'href="/pictures/{kept.id}"' in card and "See all 1 pictures" in card
    bad = client.post(f"/artists/{artist_id}/image", files={"image": ("x.txt", b"x", "text/plain")})
    assert bad.status_code == 422 and "image must be one of" in bad.text
    empty = client.post(f"/artists/{artist_id}/image", files={"image": ("", b"", "image/png")})
    assert empty.status_code == 422 and "Pick an image first." in empty.text

    # The profile picture says so; another square one can take its place; a wide one cannot.
    assert "Profile picture</span>" in client.get(f"/pictures/{kept.id}").text
    square = client_lib.add_picture(artist_id, PictureIn("Live"), png(300, 300), "live.png")
    wide = client_lib.add_picture(artist_id, PictureIn("Wide"), png(600, 300), "wide.png")
    page = client.get(f"/pictures/{square.id}").text
    assert f'hx-post="/pictures/{square.id}/profile"' in page
    made = client.post(f"/pictures/{square.id}/profile")
    assert made.status_code == 200 and "Profile picture</span>" in made.text
    assert "artists-changed" in made.headers["HX-Trigger"]
    assert client_lib.image_path(artist_id).read_bytes() == png(300, 300)
    assert (
        "Only a square picture can be the profile picture"
        in client.get(f"/pictures/{wide.id}").text
    )
    refused = client.post(f"/pictures/{wide.id}/profile")
    assert refused.status_code == 422 and client_lib.is_profile_picture(square.id)
    assert client.post("/pictures/99/profile").status_code == 404


def test_tier_list_makes_a_playlist_of_its_top_levels(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    first, second = web_sample.song_ids
    album = web_sample.album_id
    client.post(f"/albums/{album}/tiers")
    tier_list = client_lib.get_tier_list("album", album)
    s_level, a_level = (row.tier.id for row in tier_list.tiers[:2])
    url = f"/albums/{album}/tiers/playlist"

    page = client.get(f"/albums/{album}/tiers").text
    assert 'id="tier-playlist"' in page and f'hx-post="{url}"' in page
    assert '<option value="0">S (0 songs)</option>' in page
    assert '<option value="4" selected>D (0 songs)</option>' in page
    empty = client.post(url, data={"last": "1"})
    assert empty.status_code == 422 and "have no songs yet" in empty.text
    assert client.post(url, data={"last": "5"}).status_code == 422
    assert client.post(url, data={}).status_code == 422
    assert client.post("/albums/999/tiers/playlist", data={"last": "0"}).status_code == 404

    client_lib.place_song("album", album, second, s_level)
    client_lib.place_song("album", album, first, a_level)
    page = client.get(f"/albums/{album}/tiers").text
    assert '<option value="0">S (1 song)</option>' in page
    assert '<option value="1">A (2 songs)</option>' in page

    def playlist_named(name: str):
        return next(p.playlist for p in client_lib.list_playlists() if p.playlist.name == name)

    # Only the top level: S. Named after what is ranked, to rename on its page.
    made = client.post(url, data={"last": "0"}).text
    name = f"{tier_list.name} (Tier list)"
    assert "Made" in made and name in made and "with 1 song:" in made and "Rename it" in made
    top = playlist_named(name)
    assert client_lib.playlist_song_ids(top.id) == [second]

    # From S down to B, B included: the songs in level order, top first, in a new playlist.
    made = client.post(url, data={"last": "2"}).text
    assert "Made" in made and "with 2 songs:" in made
    playlist = playlist_named(f"{name} 2")
    assert client_lib.playlist_song_ids(playlist.id) == [second, first]

    # A copy, not a link: changing or deleting the tier list leaves the playlists as they are,
    # and making another one makes a new playlist, never refilling an old one.
    client_lib.place_song("album", album, first, None)
    assert client_lib.playlist_song_ids(playlist.id) == [second, first]
    client.post(url, data={"last": "2"})
    assert client_lib.playlist_song_ids(playlist_named(f"{name} 3").id) == [second]
    client.post(f"/albums/{album}/tiers/delete")
    assert client_lib.playlist_song_ids(top.id) == [second]
    assert client_lib.playlist_song_ids(playlist.id) == [second, first]


def test_locked_songs_look_decided(client: TestClient):
    css = client.get("/static/style.css").text
    assert ".tier-song.locked img { filter: grayscale(1); }" in css
    assert ".tier-song.locked .tier-lock { opacity: 1; background: var(--muted);" in css


def test_tier_list_locks_on_the_board(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    album = web_sample.album_id
    client.post(f"/albums/{album}/tiers")
    top = client_lib.get_tier_list("album", album).tiers[0].tier.id
    client_lib.place_song("album", album, first, top)
    page = client.get(f"/albums/{album}/tiers").text
    assert 'class="tier-board locking"' in page and 'name="on" value="1" checked' in page
    assert page.count('class="tier-lock"') == 2 and "data-lock-selection" in page

    locked = client.post(f"/albums/{album}/tiers/lock", data={"song_id": f"{first},{second}"})
    assert locked.text.count('class="tier-song locked"') == 2 and "(2 locked)" in locked.text
    refused = client.post(f"/albums/{album}/tiers/place", data={"song_id": first, "tier_id": ""})
    assert refused.status_code == 422 and "is locked" in refused.text
    client.post(f"/albums/{album}/tiers/lock", data={"song_id": second, "locked": "0"})
    assert client_lib.get_tier_list("album", album).locked == {first}

    off = client.post(f"/albums/{album}/tiers/locking", data={})
    assert 'class="tier-board"' in off.text and 'class="tier-lock"' not in off.text
    assert 'class="tier-song locked"' not in off.text and "data-lock-selection" not in off.text
    assert client.post(f"/albums/{album}/tiers/lock", data={"song_id": second}).status_code == 422
    moved = client.post(f"/albums/{album}/tiers/place", data={"song_id": first, "tier_id": ""})
    assert moved.status_code == 200
    on = client.post(f"/albums/{album}/tiers/locking", data={"on": "1"})
    assert on.text.count('class="tier-song locked"') == 1
    assert client.post(f"/albums/{album}/tiers/lock", data={"song_id": "x"}).status_code == 422
    # Quietly, from the page that already shows the lock: nothing to swap in.
    quiet = client.post(f"/albums/{album}/tiers/lock", data={"song_id": second, "quiet": "1"})
    assert quiet.status_code == 204 and quiet.text == ""
    assert client_lib.get_tier_list("album", album).locked == {first, second}
    page = client.get(f"/albums/{album}/tiers").text
    assert 'data-board="/fragments/albums/' in page and 'id="tier-autoadd"' in page
    assert "hx-post" not in page.split('class="tier-lock"')[1].split("</button>")[0]


def test_tier_list_greys_decided_levels_and_offers_fast_assign(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    first, second = web_sample.song_ids
    album = web_sample.album_id
    client.post(f"/albums/{album}/tiers")
    tiers = [row.tier.id for row in client_lib.get_tier_list("album", album).tiers]
    client_lib.place_song("album", album, first, tiers[0])
    client_lib.place_song("album", album, second, tiers[1])
    decided = lambda html: html.count(' decided" data-name=')  # noqa: E731

    # In locking mode, the empty levels are decided; the ones with an unlocked song are not.
    page = client.get(f"/albums/{album}/tiers").text
    assert decided(page) == len(tiers) - 2
    assert 'class="tier tier-0" data-name="' in page
    locked = client.post(f"/albums/{album}/tiers/lock", data={"song_id": str(first)}).text
    assert decided(locked) == len(tiers) - 1 and 'class="tier tier-0 decided"' in locked
    # Out of locking mode, nothing is.
    off = client.post(f"/albums/{album}/tiers/locking", data={}).text
    assert decided(off) == 0

    # Fast assign runs in the page; the board gives it a button, a place to warn, and each
    # song's artist.
    assert "data-fast-assign" in off and 'class="warning tier-warning" role="alert" hidden' in off
    assert off.count('data-artist="') == 2


def test_explicit_songs(client: TestClient, client_lib: Library, web_sample: Sample):
    first, second = web_sample.song_ids
    album = web_sample.album_id
    badge = '<abbr class="explicit" title="Explicit">E</abbr>'
    assert badge not in client.get(f"/albums/{album}").text

    # Ticked in the edit row, it shows by the title in tracklists, on its page and in tier lists.
    form = {"title": client_lib.get_song(first).title, "album_id": album}
    client.post(f"/songs/{first}", data=form | {"explicit": "on"})
    assert client_lib.get_song(first).explicit
    assert client.get(f"/albums/{album}").text.count(badge) == 1
    assert client.get("/songs").text.count(badge) == 1
    assert badge in client.get(f"/songs/{first}").text
    assert 'name="explicit" checked' in client.get(f"/fragments/songs/{first}/edit").text
    client.post(f"/albums/{album}/tiers")
    tiers = client.get(f"/albums/{album}/tiers").text
    assert tiers.count("tier-explicit") == 1 and " · explicit" in tiers
    client.post(f"/songs/{first}", data=form)
    assert not client_lib.get_song(first).explicit

    # On the song page's details, which keep the rest of the song as it is.
    assert 'name="explicit" checked' not in client.get(f"/fragments/songs/{second}/details").text
    client.post(f"/songs/{second}/details", data={"notes": "loud", "explicit": "on"})
    song = client_lib.get_song(second)
    assert song.explicit and song.notes == "loud" and song.album_id == album
    assert 'name="explicit" checked' in client.get(f"/fragments/songs/{second}/details").text

    added = {"artist_id": web_sample.artist_id, "title": "Bonus", "explicit": "on"}
    assert client.post("/songs", data=added).status_code == 200
    assert client_lib.find_song(web_sample.artist_id, None, "Bonus").explicit


def test_reloaded_lyrics_mark_the_song_explicit(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    song_id = web_sample.song_ids[0]
    page = client.get(f"/songs/{song_id}").text
    assert "song-changed from:body" in page and 'class="explicit"' not in page
    url = f"/fragments/songs/{song_id}/lyrics"
    assert "HX-Trigger" not in client.get(url).headers

    client_lib.lyrics_path(song_id).write_text("Take a fucking ride\n")
    response = client.get(url)
    assert response.headers["HX-Trigger"] == "song-changed"
    assert client_lib.get_song(song_id).explicit
    assert 'class="explicit"' in client.get(f"/fragments/songs/{song_id}/info").text
    assert "HX-Trigger" not in client.get(url).headers  # already marked


def test_lyrics_title_marks_the_file_the_words_are_in(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    song_id = web_sample.song_ids[0]
    url = f"/fragments/songs/{song_id}/lyrics"
    client_lib.ensure_lyrics_file(song_id)
    page = client.get(url).text
    assert "📄" not in page and "🎤" not in page  # an empty lyrics file holds no words
    client_lib.lyrics_path(song_id).write_text("Words\n")
    page = client.get(url).text
    assert "📄" in page and "🎤" not in page
    client_lib.lyrics_path(song_id).with_suffix(".lrc").write_text("[00:01.00]Words\n")
    page = client.get(f"/songs/{song_id}").text
    card = page[page.index('<section id="lyrics"') :]
    card = card[: card.index("</h2>")]
    assert "🎤" in card and "📄" not in card


def test_reload_lyrics_of_an_album_or_artist(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    first, second = web_sample.song_ids
    album_url, artist_url = f"/albums/{web_sample.album_id}", f"/artists/{web_sample.artist_id}"
    assert f'hx-post="{album_url}/lyrics/reload"' in client.get(album_url).text
    assert f'hx-post="{artist_url}/lyrics/reload"' in client.get(artist_url).text

    # Files written by hand count once they are read again: an empty lyrics file takes the
    # words of its timed lyrics.
    client_lib.lyrics_path(first).write_text("Words\n")
    client_lib.ensure_lyrics_file(second)
    client_lib.lyrics_path(second).with_suffix(".lrc").write_text("[00:01.00]Timed words\n")
    response = client.post(f"{album_url}/lyrics/reload")
    assert response.headers["HX-Trigger"] == "songs-changed"
    assert "Read the lyrics of 2 songs again." in response.text
    assert client_lib.get_song(first).lyrics == "Words"
    assert client_lib.get_song(second).lyrics == "Timed words"

    client_lib.lyrics_path(first).write_bytes(b"\xff\xfe bad")
    response = client.post(f"{artist_url}/lyrics/reload")
    assert response.headers["HX-Trigger"] == "songs-changed, albums-changed"
    assert "Could not read 1 of 2 lyrics files" in response.text and "not UTF-8" in response.text
    assert client_lib.get_song(first).lyrics == "Words"  # kept
    assert client.post("/albums/999/lyrics/reload").status_code == 404
    assert client.post("/artists/999/lyrics/reload").status_code == 404


def test_playlist_cover_on_the_playlist_page(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    playlist = client_lib.create_playlist(PlaylistIn("Mix"))
    url = f"/playlists/{playlist.id}"
    page = client.get(url).text
    assert "Set cover" in page and 'class="cover big none"' in page  # empty: the placeholder

    # With songs, the cover of the album it has the most songs of.
    client_lib.add_to_playlist(playlist.id, web_sample.song_ids)
    album = client_lib.set_cover_data(web_sample.album_id, b"dummy", "dummy.jpg")
    page = client.get(url).text
    assert f"/api/albums/{album.id}/cover?v={album.cover}" in page
    assert "From the album it has the most songs of" in page
    listing = client.get("/playlists").text
    assert f"/api/albums/{album.id}/cover?v={album.cover}" in listing

    wide = client.post(f"{url}/cover", files={"cover": ("wide.png", png(800, 400))})
    assert wide.status_code == 422 and "must be square" in wide.text
    nothing = client.post(f"{url}/cover", files={"cover": ("", b"")})
    assert nothing.status_code == 422 and "Pick an image first." in nothing.text

    done = client.post(f"{url}/cover", files={"cover": ("front.png", png(400, 400))})
    cover = client_lib.get_playlist(playlist.id).cover
    assert done.status_code == 200 and f"/api/playlists/{playlist.id}/cover?v={cover}" in done.text
    assert "Change cover" in done.text and "Remove cover" in done.text
    served = client.get(f"/api/playlists/{playlist.id}/cover")
    assert served.status_code == 200 and served.content == png(400, 400)

    removed = client.post(f"{url}/cover/delete")
    assert removed.status_code == 200 and client_lib.get_playlist(playlist.id).cover is None
    assert f"/api/albums/{album.id}/cover" in removed.text
    assert client.get(f"/api/playlists/{playlist.id}/cover").status_code == 404


def test_setlist_cover_is_the_bands_picture(
    client: TestClient, client_lib: Library, web_sample: Sample
):
    soon = date.today() + timedelta(days=5)
    concerts = client_lib.media_dir / "concerts.csv"
    concerts.write_text(f"date;band;Setlist\n{soon};portishead;Gig\n")
    gig = client_lib.create_playlist(PlaylistIn("Gig"))
    client_lib.add_to_playlist(gig.id, web_sample.song_ids)
    client_lib.set_cover_data(web_sample.album_id, b"dummy", "dummy.jpg")

    # Without a picture of the band, the album's cover.
    assert f"/api/albums/{web_sample.album_id}/cover" in client.get(f"/playlists/{gig.id}").text

    artist = client_lib.set_image_data(web_sample.artist_id, png(300, 300), "band.png")
    picture = f"/api/artists/{artist.id}/image?v={artist.image}"
    page = client.get(f"/playlists/{gig.id}").text
    assert picture in page and "The band's picture, as it is a setlist" in page
    assert picture in client.get("/playlists").text
