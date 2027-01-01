#!/usr/bin/env python3
"""Builds the fake NAS in dev/data/ from scratch, and writes down what the app should find there.

Transmission writes to its folder when it stops, so stop the stack before running this. `just reset`
does it in the right order.
"""

import argparse
import json
import os
import shutil
import sys
import time

# Python is run with -I, which leaves the script's own folder out of the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nas import (
    ARCHIVE,
    GB,
    KB,
    MB,
    NAMELESS,
    NORDBITS,
    OWNER,
    PEOPLE,
    SHARE,
    TVILLING,
    USERS,
    Library,
    Nas,
    Series,
    T,
    film,
    lone_download,
    passkey,
    quality,
    write_json,
)  # noqa: E402

MOVIES = Library("Movies", "movie", f"{SHARE}/movies", "/movies")
KIDS = Library("Kids", "movie", f"{SHARE}/kids", "/kids")
MUSIC = Library(
    "Concerts", "movie", f"{SHARE}/concerts", f"{SHARE}/concerts"
)  # Plex sees it as we do
OLD = Library("Archive", "movie", f"{ARCHIVE}/films", "/archive")
SHOWS = Library("TV Shows", "tv", f"{SHARE}/shows", "/shows")
TV_KIDS = Library("TV Kids", "tv", f"{SHARE}/tv-kids", "/tv-kids")
COURSES = Library("Courses", "other", f"{SHARE}/courses", None)
LIBRARIES = [MOVIES, KIDS, MUSIC, OLD, SHOWS, TV_KIDS, COURSES]

LISE, TOR, MATHILDE = "bestemor_lise", "tor-erik", "mathilde.s"
GOOD = T(ratio=3.4, days=210)
NEW = T(ratio=0.2, days=2)
SLOW = T(ratio=0.45, days=90, tracker=NORDBITS)
POOR = T(ratio=0.6, days=6, tracker=NORDBITS)

MARKER = ".cleanout-seed"
FOLDERS = ("share", "archive", "transmission", "app")


def clean(out):
    """Empties the folder, but keeps the folders that containers mount, since a mount follows the
    folder and not its name."""
    if os.path.isdir(out) and os.listdir(out) and not os.path.exists(os.path.join(out, MARKER)):
        sys.exit(f"{out} has files that this script didn't make, so it won't empty it")
    for name in FOLDERS:
        folder = os.path.join(out, name)
        os.makedirs(folder, exist_ok=True)
        for entry in os.scandir(folder):
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)
    for name in os.listdir(out):
        if name.endswith(".json"):
            os.unlink(os.path.join(out, name))
    with open(os.path.join(out, MARKER), "w"):
        pass
    for name in ("torrents", "resume"):
        os.makedirs(os.path.join(out, "transmission", name))


# ---- Films ----


def cross_seed(nas, title, ratio, folder=None, tracker=NORDBITS):
    """Seeds a title's download for another tracker too, with the same files or with links in `folder`."""
    entry = title["releases"][0]
    other = nas.cross_seed(entry, ratio, folder, tracker)
    if other is not entry:
        title["releases"].append(other)
        if title["location"] == "downloads":
            title["paths"].append(other.path)


def films_indexers(nas):
    """Where a torrent came from. The names are in the history, which cross-seeds don't have."""
    film(
        nas,
        MOVIES,
        "The Lodger",
        1927,
        9.3,
        case="indexer-named-differently",  # Sonarr has another name for it, see "Cold Meridian"
        torrents=[T(ratio=1.2, days=44, tracker=TVILLING)],
        added=45,
    )
    title = film(
        nas, MOVIES, "White Zombie", 1932, 7.1, case="indexer-host-two-names", torrents=[GOOD], added=215
    )
    cross_seed(nas, title, 0.8, "DL/cross-seed", TVILLING)
    title = film(
        nas, MOVIES, "Dementia 13", 1963, 6.9, case="indexer-host-no-name", torrents=[GOOD], added=216
    )
    cross_seed(nas, title, 0.5, tracker=NAMELESS)
    lone_download(
        nas, "The Ape Man", 1943, 5.8, case="indexer-none", dl="DL", torrent=T(ratio=0.3, tracker=None)
    )


def films_linked(nas):
    film(
        nas,
        MOVIES,
        "Nosferatu",
        1922,
        12.4,
        case="linked-high-ratio",
        torrents=[GOOD],
        added=220,
        views=[(OWNER, 190), (MATHILDE, 75)],
    )
    film(
        nas,
        MOVIES,
        "The General",
        1926,
        18.1,
        case="linked-low-ratio",
        torrents=[NEW],
        added=2,
        downloads_extras=(("release.nfo", 3 * KB), ("Subs/English.srt", 90 * KB)),
    )
    film(
        nas,
        MOVIES,
        "Night of the Living Dead",
        1968,
        21.7,
        case="linked-torrent-gone",
        torrents=[T(state="gone")],
        added=500,
        views=[(TOR, 430)],
    )
    film(
        nas,
        MOVIES,
        "Charade",
        1963,
        31.2,
        case="linked-stopped",
        torrents=[T(ratio=1.3, days=40, state="stopped")],
        added=45,
        views=[(OWNER, 30), (OWNER, 12)],
    )
    film(
        nas,
        MOVIES,
        "His Girl Friday",
        1940,
        14.9,
        case="linked-error",
        torrents=[T(ratio=0.8, days=120, state="error", tracker="gone.example.invalid")],
        added=130,
    )
    sample = (
        ("release.nfo", 5 * KB),
        ("Sample/his.girl.sample.mkv", 48 * MB),
        ("Subs/Norwegian.srt", 84 * KB),
        ("Screens/01.jpg", 420 * KB),
    )
    film(
        nas,
        MOVIES,
        "My Man Godfrey",
        1936,
        11.2,
        case="sample-and-subtitles",
        torrents=[GOOD],
        added=310,
        downloads_extras=sample,
    )
    extras = (
        ("The Cabinet of Dr. Caligari (1920)-trailer.mkv", 120 * MB),
        ("Behind The Scenes/Painting the Shadows.mkv", 1900 * MB),
        ("The Cabinet of Dr. Caligari (1920) Bluray-1080p.no.srt", 77 * KB),
    )
    film(
        nas,
        MOVIES,
        "The Cabinet of Dr. Caligari",
        1920,
        16.6,
        case="extras-in-library",
        torrents=[GOOD],
        added=260,
        extras=extras,
        views=[(OWNER, 250)],
    )
    film(
        nas,
        MOVIES,
        "Detour",
        1945,
        4.4,
        case="loose-file",
        loose=True,
        source="DVDRip",
        torrents=[GOOD],
        added=700,
        views=[(OWNER, 650)],
    )
    title = film(
        nas,
        MOVIES,
        "Sherlock Jr.",
        1924,
        9.8,
        case="same-files-two-torrents",
        torrents=[T(ratio=1.9, days=100)],
        added=101,
        views=[(OWNER, 99)],
    )
    cross_seed(nas, title, 0.3)

    title = film(
        nas,
        MOVIES,
        "The Phantom of the Opera",
        1925,
        23.3,
        case="cross-seed",
        torrents=[T(ratio=2.1, days=150)],
        added=151,
    )
    cross_seed(nas, title, 0.7, "DL/cross-seed")

    # Somebody moved the download into the library and told Transmission
    title = film(
        nas,
        MOVIES,
        "The Bigamist",
        1953,
        9.2,
        "library",
        case="library-seeding",
        added=270,
        views=[(TOR, 200), (LISE, 120)],
    )
    main = title["main"]
    files = [(os.path.basename(main), nas.sizes[main], nas.mtimes[main])]
    title["seeded"] = [nas.torrent(title["paths"][0], files, T(ratio=1.7, days=269), False)]

    title = film(
        nas,
        MOVIES,
        "The Kid",
        1921,
        8.3,
        case="name-outside",
        torrents=[GOOD],
        added=400,
        views=[(LISE, 380)],
    )
    nas.link(title["main"], f"{SHARE}/backup/keep/The Kid.mkv")

    title = film(
        nas,
        MOVIES,
        "Battleship Potemkin",
        1925,
        13.0,
        case="two-versions",
        second=("2160p", 44.0),
        added=90,
        views=[(OWNER, 80)],
    )
    title |= {"location": "partial", "resolution": "2160p"}


def films_not_linked(nas):
    film(
        nas,
        MOVIES,
        "The Gold Rush",
        1925,
        19.5,
        "copied",
        case="copied",
        torrents=[T(ratio=1.1, days=33)],
        added=34,
        views=[(OWNER, 20)],
    )
    film(
        nas,
        MOVIES,
        "D.O.A.",
        1950,
        10.7,
        "symlinked",
        case="symlinked",
        torrents=[GOOD],
        added=365,
        views=[(OWNER, 300)],
    )
    lone_download(
        nas, "The Last Man on Earth", 1964, 15.3, case="downloads-seeding", torrent=T(ratio=1.6, days=80)
    )
    lone_download(nas, "House on Haunted Hill", 1959, 9.1, case="downloads-no-torrent", torrent=None)
    title = lone_download(
        nas, "The Devil Bat", 1940, 6.9, case="downloads-cross-seed", torrent=T(ratio=2.3, days=140)
    )
    cross_seed(nas, title, 0.2, "DL/cross-seed")
    lone_download(
        nas,
        "Untitled Nordic Thing",
        None,
        6.2,
        case="downloads-by-label",
        dl="DL",
        source="WEB-DL",
        torrent=T(ratio=0.9, days=25, labels=("radarr",)),
    )
    lone_download(
        nas,
        "The Bat",
        1959,
        5.5,
        case="downloads-loose",
        dl="DL",
        loose=True,
        resolution="720p",
        torrent=POOR,
    )

    # An import replaced the 1080p version, but its download stayed
    new = film(
        nas,
        MOVIES,
        "Safety Last!",
        1923,
        52.0,
        case="upgraded",
        resolution="2160p",
        torrents=[T(ratio=0.9, days=20)],
        added=21,
        views=[(OWNER, 300), (MATHILDE, 15)],
    )
    old = lone_download(
        nas,
        "Safety Last!",
        1923,
        14.2,
        case="old-version",
        related=new["paths"][0],
        arr_id=new["arr_id"],
        torrent=T(ratio=4.2, days=340),
        days=341,
    )
    replaced = f"{new['paths'][0]}/{new['paths'][0].rsplit('/', 1)[1]} Bluray-1080p.mkv"
    nas.history(
        "radarr",
        "movieFileDeleted",
        new["arr_id"],
        replaced,
        21,
        quality("BluRay", "1080p"),
        {"reason": "Upgrade", "size": old["files"][0][0]},
    )

    # Only Radarr's history can say what this one is
    new = film(
        nas,
        MOVIES,
        "Man with a Movie Camera",
        1929,
        38.5,
        case="upgraded-obfuscated",
        resolution="2160p",
        torrents=[GOOD],
        added=60,
    )
    title = lone_download(
        nas,
        "Man with a Movie Camera",
        1929,
        12.9,
        case="obfuscated-film",
        dl="DL",
        release="xyz-abc123",
        related=new["paths"][0],
        arr_id=new["arr_id"],
        torrent=T(ratio=1.2, days=400, labels=("other",)),
        days=401,
    )
    title["needs_arr"] = True

    waiting = nas.radarr_movie("Carnival of Souls", 1962, f"{MOVIES.path}/Carnival of Souls (1962)", True)
    title = lone_download(
        nas,
        "Carnival of Souls",
        1962,
        22.8,
        case="downloading",
        arr_id=waiting,
        days=0.2,
        part=".part",
        torrent=T(ratio=0.03, days=0.2, state="downloading", have=0.37),
    )

    # The same size as something else must not be enough to be called a copy
    title = film(nas, MOVIES, "Impact", 1949, 7.7, "library", case="same-size-library", views=[(OWNER, 600)])
    lone_download(
        nas, "Beat the Devil", 1953, 7.7, case="same-size-download", size=title["files"][0][0], torrent=SLOW
    )


def films_trilogy(nas):
    first = film(
        nas,
        MOVIES,
        "Paper Kingdom",
        2009,
        11.8,
        "library",
        case="trilogy-first",
        added=180,
        views=[(OWNER, 170)],
    )
    second = film(
        nas,
        MOVIES,
        "Paper Kingdom - The Long Winter",
        2011,
        13.1,
        "library",
        case="trilogy-second",
        added=180,
    )
    entry = nas.release("DL/radarr", "Paper.Kingdom.Trilogy.1080p.BluRay.x264-GRP")
    for title, name in ((first, "Paper.Kingdom.2009"), (second, "Paper.Kingdom.The.Long.Winter.2011")):
        entry.add(f"{name}.1080p.BluRay.x264-GRP.mkv", link=title["main"])
        title["files"][0] = (title["files"][0][0], "linked")
        title["location"] = "linked"
        title["releases"].append(entry)
    size = nas.size_near(12.5, "trilogy", 3)
    entry.add("Paper.Kingdom.Ashes.2014.1080p.BluRay.x264-GRP.mkv", size, age=180)
    entry.add("release.nfo", 6 * KB, age=180)
    first["files"] += [(size, "downloads_only"), (6 * KB, "downloads_only")]
    entry.linked = None  # Of the whole download or of this title? The contract doesn't say
    entry.shared_with = [first["paths"][0], second["paths"][0]]
    entry.seed(T(ratio=1.4, days=179))


def one_row(nas, stays, extra, cleanable=True):
    """Two folders with the same file are one title in the app. The first of them stays in a cleanup."""
    nas.titles.remove(extra)
    stays["folders"] = [
        {
            "path": title["paths"][0],
            "library": title["library"],
            "app": title["arr"] and title["arr"]["app"],
            "in_plex": title["watch"]["state"] != "not_in_plex",
        }
        for title in (stays, extra)
    ]
    stays["cleanable"] = cleanable
    rest = extra["files"][1:]  # The first is the same file
    stays["extra_size"] = sum(size for size, _ in rest)
    stays["files"] += rest
    stays["paths"] += extra["paths"]
    stays["viewers"] |= extra["viewers"]
    seen = [title for title in (stays, extra) if title["watch"]["state"] != "not_in_plex"]
    stays["added_at"] = max(title["added_at"] for title in seen)
    newest = max(seen, key=lambda title: title["watch"]["last_viewed_at"] or 0)
    stays["watch"] = newest["watch"] | {"plays": sum(title["watch"]["plays"] for title in seen)}


def films_in_two_places(nas):
    both = film(
        nas,
        MOVIES,
        "Gulliver's Travels",
        1939,
        9.4,
        "library",
        case="two-libraries",
        added=800,
        views=[(OWNER, 700)],
    )
    other = film(
        nas,
        KIDS,
        "Gulliver's Travels",
        1939,
        9.4,
        "library",
        same_as=both["main"],
        added=790,
        arr=False,
        views=[(LISE, 40)],
    )
    one_row(nas, both, other)

    # Radarr has begun to put the ID in the names of folders, and Plex still shows the old one
    def renamed(name, year, gb, case, cleanable=True, newer=None, older=None, **more):
        folder = f"{name} ({year}) {{tmdb-{year}}}"
        new = film(
            nas, KIDS, name, year, gb, case=case, folder=folder, plex=False, added=150, second=newer, **more
        )
        old = film(
            nas,
            KIDS,
            name,
            year,
            gb,
            "library",
            same_as=new["main"],
            added=600,
            arr=False,
            views=[(LISE, 210), (MATHILDE, 75)],
            second=older,
        )
        one_row(nas, new, old, cleanable)
        if newer or older:
            new["resolution"] = (newer or older)[0]
            new["location"] = "partial"  # The other version was never in the downloads

    renamed("Battling Butler", 1926, 7.7, "duplicate", torrents=(SLOW,))
    renamed("Seven Chances", 1925, 6.9, "duplicate-two-versions", newer=("2160p", 31.5))
    renamed("Go West", 1925, 8.2, "duplicate-with-more", cleanable=False, older=("2160p", 28.4))

    first = film(
        nas,
        MOVIES,
        "The Lost World",
        1925,
        10.2,
        case="two-libraries-linked",
        downloads_extras=(),
        added=120,
    )
    second = film(
        nas,
        KIDS,
        "The Lost World",
        1925,
        10.2,
        "library",
        same_as=first["main"],
        added=119,
        arr=False,
    )
    one_row(nas, first, second)

    film(
        nas,
        MOVIES,
        "Metropolis",
        1927,
        17.2,
        "library",
        case="twice-first",
        added=900,
        views=[(OWNER, 820), (TOR, 410)],
    )
    title = film(
        nas,
        MOVIES,
        "Metropolis",
        1927,
        41.0,
        "library",
        case="twice-second",
        folder="Metropolis (1927) {edition-Restored}",
        resolution="2160p",
        added=150,
        arr=False,
    )
    del title["name"]  # The contract doesn't say what an edition does to the name


def films_odd(nas):
    film(
        nas,
        MOVIES,
        "Blåtårn og ærlige øyne",
        2011,
        7.9,
        case="odd-norwegian",
        torrents=[GOOD],
        release="Blåtårn.og.ærlige.øyne.2011.1080p.BluRay.x264-GRP",
        views=[(OWNER, 33)],
    )
    film(
        nas,
        MOVIES,
        'Who\'s "Afraid" & Why? 100% #1',
        1999,
        6.8,
        case="odd-punctuation",
        torrents=[GOOD],
        release='Who\'s "Afraid" & Why? 100% #1 (1999) [1080p]',
    )
    film(
        nas,
        MOVIES,
        "七人の友",
        1954,
        12.2,
        case="odd-japanese",
        torrents=[GOOD],
        release="七人の友.1954.1080p.BluRay.x264-GRP",
        views=[(MATHILDE, 5)],
    )
    film(
        nas,
        MOVIES,
        "A Film: The Sequel",
        2007,
        8.8,
        case="odd-colon",
        torrents=[SLOW],
        release="A Film: The Sequel (2007) 1080p BluRay",
    )
    long = "The Unreasonably Long and Winding Title of a Film That Nobody at the Studio Dared to Shorten Although Everyone Agreed That It Would Never Fit on a Poster or in a File Name on Most Computers"
    film(nas, MOVIES, long, 1988, 9.9, case="odd-long", torrents=[GOOD])
    film(
        nas,
        MOVIES,
        "Mission - Paper Moon",
        2004,
        14.0,
        "library",
        case="other-name-in-radarr",
        known_as="Mission: Paper Moon",
        added=95,
    )
    # Latin-1, from an old computer: not valid UTF-8
    bad = b"Caf\xe9 Noir".decode("utf-8", "surrogateescape")
    title = film(nas, MOVIES, bad, 1961, 3.3, "library", case="odd-invalid-utf8", plex=False, arr=False)
    del title["added_at"]


def films_watched(nas):
    """Films that are only in the library, in each way they can have been watched."""
    film(nas, MOVIES, "Scarlet Street", 1945, 13.6, "library", case="never-watched", added=640)
    film(
        nas,
        MOVIES,
        "The Stranger",
        1946,
        12.0,
        "library",
        case="watched-by-another",
        added=480,
        views=[(LISE, 350), (LISE, 9)],
    )
    film(nas, MOVIES, "The Hitch-Hiker", 1953, 8.1, "library", case="not-in-plex", plex=False, arr=False)
    film(
        nas,
        MOVIES,
        "Meet John Doe",
        1941,
        15.9,
        "library",
        case="watched-by-several",
        added=720,
        views=[(OWNER, 500), (TOR, 60), (MATHILDE, 200)],
    )

    title = film(nas, MOVIES, "Nothing Sacred", 1937, 10.1, "library", case="half-watched", added=70)
    nas.plex_sections["Movies"]["items"]["1"][-1] |= {"viewOffset": 2400000, "lastViewedAt": nas.ago(14)}
    title["watch"] = {"state": "partial", "plays": 0, "last_viewed_at": nas.ago(14), "last_viewed_by": OWNER}

    # Marked as watched by hand, which the history doesn't have
    title = film(nas, MOVIES, "Suddenly", 1954, 7.4, "library", case="marked-as-watched", added=610)
    nas.plex_sections["Movies"]["items"]["1"][-1] |= {"viewCount": 1, "lastViewedAt": nas.ago(590)}
    title["watch"] = {"state": "watched", "plays": 1, "last_viewed_at": nas.ago(590), "last_viewed_by": OWNER}

    # A folder that a clean-up left behind, and one with a link to a download that is gone
    base = f"{MOVIES.path}/The Vanished Reel (2003)"
    files = [
        (nas.sizes[nas.file(f"{base}/{name}", size, 1500)], "library_only")
        for name, size in (
            ("poster.jpg", 210 * KB),
            ("movie.nfo", 3 * KB),
            ("The Vanished Reel (2003).no.srt", 66 * KB),
        )
    ]
    nas.expect("leftovers", "movie", "The Vanished Reel", 2003, MOVIES, [base], "library", files)
    base = f"{MOVIES.path}/Plan 9 from Outer Space (1957)"
    nas.symlink(
        f"{SHARE}/DL/radarr/Plan.9.from.Outer.Space.1957.720p.BluRay.x264-GRP/plan9.mkv",
        f"{base}/Plan 9 from Outer Space (1957) Bluray-720p.mkv",
    )
    files = [(nas.sizes[nas.file(f"{base}/poster.jpg", 190 * KB, 1100)], "library_only")]
    title = nas.expect(
        "broken-symlink",
        "movie",
        "Plan 9 from Outer Space",
        1957,
        MOVIES,
        [base],
        "library",
        files,
        resolution="720p",
        has_symlinks=True,
    )
    title["skip"] = ["file_count"]  # Is a link to nothing a file?


def films_ordinary(nas):
    plain = [
        # library, title, year, GB, how, torrents, added days ago, views
        (MOVIES, "A Trip to the Moon", 1902, 4.0, "library", (), 1400, [(OWNER, 1300)]),
        (MOVIES, "Sunrise", 1927, 27.4, "linked", [GOOD], 280, [(MATHILDE, 260)]),
        (MOVIES, "The Passion of Joan of Arc", 1928, 33.8, "linked", [T(ratio=0.9, days=300)], 301, []),
        (MOVIES, "Intolerance", 1916, 48.6, "linked", [T(ratio=0.1, days=11)], 12, []),
        (MOVIES, "Broken Blossoms", 1919, 10.9, "library", (), 980, [(OWNER, 960)]),
        (MOVIES, "The Mark of Zorro", 1920, 15.2, "linked", [SLOW], 92, [(TOR, 50)]),
        (MOVIES, "The Thief of Bagdad", 1924, 35.1, "library", (), 1230, []),
        (MOVIES, "The Wind", 1928, 9.7, "linked", [GOOD], 212, [(OWNER, 30)]),
        (MOVIES, "The Man Who Laughs", 1928, 17.7, "library", (), 660, [(OWNER, 640), (OWNER, 220)]),
        (MOVIES, "Steamboat Bill, Jr.", 1928, 12.1, "linked", [POOR], 7, []),
        (MOVIES, "The Navigator", 1924, 11.6, "library", (), 777, [(LISE, 770)]),
        (MOVIES, "The Brain That Wouldn't Die", 1962, 6.1, "linked", [GOOD], 240, []),
        (MOVIES, "Teenagers from Outer Space", 1959, 5.3, "library", (), 1020, [(OWNER, 1010)]),
        (MOVIES, "Angel and the Badman", 1947, 9.0, "copied", [GOOD], 430, [(OWNER, 420)]),
        (
            MOVIES,
            "The Little Shop of Horrors",
            1960,
            8.0,
            "linked",
            [T(ratio=2.2, days=9)],
            10,
            [(OWNER, 8), (MATHILDE, 8.1)],
        ),
        (KIDS, "Jack and the Beanstalk", 1952, 6.6, "linked", [GOOD], 320, [(LISE, 21)]),
        (
            KIDS,
            "Pip and the Paper Boat",
            2016,
            14.3,
            "linked",
            [T(ratio=1.8, days=60)],
            61,
            [(MATHILDE, 50), (LISE, 11), (LISE, 4)],
        ),
        (KIDS, "The Snow Goose Express", 2019, 18.9, "library", (), 560, [(LISE, 100)]),
        (KIDS, "Santa Claus Conquers the Martians", 1964, 7.2, "library", (), 375, [(OWNER, 372)]),
        (KIDS, "Olive and the Thunder", 2022, 58.2, "linked", [T(ratio=0.4, days=12)], 13, []),
        (MUSIC, "Night Train to Bergen - Live", 2018, 22.0, "linked", [GOOD], 410, [(OWNER, 400)]),
        (MUSIC, "Brass Under the Bridge", 2015, 16.4, "library", (), 900, []),
        (MUSIC, "The Choir Upstairs", 2021, 31.5, "linked", [SLOW], 91, [(TOR, 77)]),
        (OLD, "Faust", 1926, 20.8, "library", (), 1600, [(OWNER, 1500)]),
        (OLD, "The Hands of Orlac", 1924, 9.9, "library", (), 1600, []),
        (OLD, "Greed", 1924, 69.0, "library", (), 1550, []),
    ]
    made = {}
    for library, title, year, gb, how, torrents, added, views in plain:
        source = "WEB-DL" if year > 2000 else "BluRay"
        resolution = "2160p" if gb > 30 else "720p" if gb < 6.5 else "1080p"
        if views:
            views = views + nas.audience(added, 4, title)
        made[title] = film(
            nas,
            library,
            title,
            year,
            gb,
            how,
            torrents=torrents,
            added=added,
            views=views,
            source=source,
            resolution=resolution,
            arr=library in (MOVIES, KIDS),
            monitored=added < 1000,
            case="same-path-in-plex" if title.startswith("Night Train") else None,
        )
    for title, ratio, folder in (
        ("Sunrise", 1.2, None),
        ("The Wind", 0.1, None),
        ("Pip and the Paper Boat", 0.6, None),
        ("The Brain That Wouldn't Die", 0.9, "DL/cross-seed"),
        ("Jack and the Beanstalk", 2.8, "DL/cross-seed"),
        ("Night Train to Bergen - Live", 0.4, "DL/cross-seed"),
    ):
        cross_seed(nas, made[title], ratio, folder)
    # On another disk a hard link can't be made, so every import becomes a copy
    film(
        nas,
        OLD,
        "Wings",
        1927,
        24.6,
        "copied",
        case="archive-copied",
        torrents=[T(ratio=1.2, days=300)],
        added=301,
        arr=False,
        views=[(OWNER, 280)],
    )


# ---- Series ----


def series_linked(nas):
    s = Series(nas, SHOWS, "Harbour Lights", 2016, case="season-packs", added=420)
    for number, torrent in ((1, GOOD), (2, T(ratio=1.7, days=260)), (3, T(ratio=0.5, days=8))):
        s.season(number, 8, 1.9)
        s.pack(number, torrents=[torrent])
    s.finish(
        "linked",
        views=[
            (MATHILDE, 1, range(1, 9), 200),
            (MATHILDE, 2, range(1, 9), 150),
            (MATHILDE, 3, range(1, 9), 3),
        ],
    )

    s = Series(
        nas,
        SHOWS,
        "The Lighthouse Keepers",
        2008,
        case="older-seasons-library-only",
        added=900,
        source="BluRay",
    )
    for number in range(1, 6):
        s.season(number, 6, 2.6)
    s.pack(4, torrents=[T(ratio=0.8, days=45)])
    s.pack(5, torrents=[T(ratio=0.3, days=5)])
    s.finish("partial", views=[(OWNER, 1, range(1, 7), 800), (OWNER, 2, range(1, 7), 700)])

    s = Series(
        nas,
        SHOWS,
        "North of Nowhere",
        2011,
        folder="North of Nowhere",
        case="single-episodes",
        added=150,
        ended=False,
    )
    s.season(1, 10, 1.2)
    s.single(1, [f"E{n:02}" for n in range(1, 11)], torrent=T(ratio=1.1, days=100))
    s.finish("linked", views=[(OWNER, 1, range(1, 11), 60)])

    s = Series(nas, SHOWS, "Signal Station", 2019, case="mixed-delivery", added=130, ended=False)
    s.season(1, 6, 1.6).season(2, 5, 1.5).season(3, 8, 1.7)
    s.pack(1, torrents=[GOOD])
    s.single(2, ["E01", "E02"], torrent=T(ratio=1.4, days=60))
    s.single(2, ["E03", "E04", "E05"], dl="DL", loose=True, torrent=T(ratio=0.9, days=50))
    # The singles came first, and then a pack. Two of its episodes are of another release than the
    # ones in the library, and the third is the very same file as the single.
    s.single(3, ["E01", "E02"], torrent=T(ratio=0.6, days=30))
    s.single(3, ["E03"], dl="DL", loose=True, torrent=T(ratio=0.4, days=29))
    s.pack(3, other=("E01", "E02"), torrents=[T(ratio=0.2, days=10)])
    s.finish("linked", views=[(OWNER, 1, range(1, 7), 90), (OWNER, 2, range(1, 4), 30)])

    s = Series(nas, SHOWS, "Night Ferry", 2021, case="loose-episodes", added=70, ended=False)
    s.season(1, 6, 0.9)
    s.single(1, None, dl="DL", loose=True, torrent=T(ratio=0.7, days=20))
    s.finish("linked", views=[(TOR, 1, range(1, 3), 15)])

    s = Series(nas, SHOWS, "The Clockmakers", 2003, case="complete-torrent", added=640, source="BluRay")
    s.season(1, 6, 2.2).season(2, 6, 2.3).season(3, 6, 2.1).season(4, 5, 2.4)
    s.pack(1, 2, 3, 4, torrents=[T(ratio=1.9, days=600)], subfolders=True)
    s.finish("linked", views=[(OWNER, 1, range(1, 7), 500)])


def series_special(nas):
    s = Series(nas, SHOWS, "Kelp and Iron", 2023, case="episode-torrents", added=120, ended=False)
    s.season(1, 4, 1.4)
    s.pack(1, codes=("E01", "E02"), torrents=[T(ratio=1.3, days=70)])
    s.single(1, ["E01"], torrent=T(ratio=0.4, days=80))
    s.single(1, ["E03"], dl="DL", loose=True, torrent=T(ratio=2.1, days=75))
    s.finish("partial", views=[("emil", 1, range(1, 3), 40), (OWNER, 1, [1], 22)])

    # Only Plex can say which IDs this one has
    s = Series(nas, TV_KIDS, "Pebble and Kite", 2019, case="series-only-in-plex", added=210, arr=False)
    s.season(1, 5, 0.6).season(2, 5, 0.6)
    s.pack(1, torrents=[GOOD])
    s.finish("partial", views=[(LISE, 1, range(1, 6), 70)])

    # Three people's idea of a season folder. The last one was moved here while it was seeding
    s = Series(nas, SHOWS, "Tern Island", 2020, case="season-folder-names", added=190)
    s.season(1, 6, 1.3, folder="Season 1").season(2, 6, 1.4).season(3, 5, 1.5, folder="release")
    s.pack(1, torrents=[GOOD])
    s.cross_seed(s.pack(2, torrents=[T(ratio=1.6, days=140)]), [2], 0.5, "DL/cross-seed")
    s.seed_from_library(3, T(ratio=0.8, days=100))
    s.finish("partial", views=[("sindre", 1, range(1, 7), 90), ("hytta", 2, range(1, 3), 20)])

    s = Series(
        nas, SHOWS, "Double Feature Theatre", 1998, case="multi-episode-files", added=330, source="DVDRip"
    )
    s.season(1, ["E01E02", "E03-E04", "E05", "E06"], 0.7).season(2, ["E01-E03", "E04"], 0.7)
    s.pack(1, torrents=[GOOD])
    s.finish("partial", views=[(OWNER, 1, range(1, 4), 120)], resolution=None)

    s = Series(nas, SHOWS, "Fjord Patrol", 2014, case="specials-half-watched", added=510)
    s.season(0, 4, 0.8).season(1, 8, 1.8).season(2, 8, 1.8)
    s.pack(1, torrents=[GOOD])
    s.pack(2, torrents=[SLOW])
    s.finish(
        "partial",
        views=[(OWNER, 1, range(1, 9), 300), (OWNER, 2, range(1, 4), 280), (LISE, 1, range(1, 3), 40)],
    )

    s = Series(nas, SHOWS, "Salt and Timber", 2017, case="copied-season", added=230)
    s.season(1, 6, 1.4).season(2, 6, 1.5)
    s.pack(1, torrents=[GOOD])
    s.pack(2, torrents=[T(ratio=1.0, days=70)], copy=True)
    s.finish("copied", season_locations={2: "copied"})

    s = Series(nas, SHOWS, "Bridge to Bergen", 2018, case="watched-by-another-series", added=390)
    s.season(1, 6, 2.0).season(2, 6, 2.0)
    s.pack(1, torrents=[GOOD])
    s.pack(2, torrents=[GOOD])
    bridge = s.finish("linked", views=[(LISE, 1, range(1, 7), 200), (LISE, 2, range(1, 7), 6)])
    # An earlier version of an episode, with a name that only Sonarr's history can explain
    odd_episode(nas, s, bridge)

    s = Series(
        nas,
        SHOWS,
        "Winterland",
        2013,
        folder="Winterland",
        case="upgraded-series",
        added=100,
        source="BluRay",
    )
    s.season(1, 8, 2.9)
    s.pack(1, torrents=[T(ratio=0.5, days=99)])
    new = s.finish("linked")
    s = Series(
        nas, None, "Winterland", None, case="old-season-pack", resolution="720p", source="HDTV", added=700
    )
    s.season(1, 8, 0.9)
    s.pack(1, torrents=[T(ratio=5.5, days=690)])
    title = s.finish("downloads", related=new["paths"][0])
    title["skip"] = ["year"]  # Sonarr's history may or may not give it
    entry, torrent = s.releases[0], s.releases[0].torrents[0]
    for file in s.files:
        episode = next(
            e["id"]
            for e in nas.sonarr["episode"]
            if e["seriesId"] == new["arr_id"] and e["episodeNumber"] == file.numbers[0]
        )
        nas.downloaded(
            "sonarr",
            new["arr_id"],
            entry,
            torrent,
            s.quality,
            690,
            [(file.path, f"{new['paths'][0]}/Season 01/Winterland - S01{file.code} - HDTV-720p.mkv")],
            episode,
        )


def odd_episode(nas, series, title):
    entry = nas.release("DL", "q7h2m9x4t1")
    size = nas.size_near(1.1, "odd episode")
    dropped = entry.add("q7h2m9x4t1.mkv", size, age=380)
    torrent = entry.seed(T(ratio=2.6, days=379, labels=("other",)))
    imported = f"{title['paths'][0]}/Season 01/Bridge to Bergen - S01E04 - Northbound HDTV-720p.mkv"
    nas.downloaded(
        "sonarr",
        title["arr_id"],
        entry,
        torrent,
        quality("HDTV", "720p"),
        380,
        [(dropped, imported)],
        series.episode_ids[1, 4],
    )
    episode = {"path": entry.path + "/q7h2m9x4t1.mkv", "file_name": "q7h2m9x4t1.mkv", "size": size}
    nas.expect(
        "obfuscated-episode", "tv", "Bridge to Bergen", None, None, [entry.path], "downloads", [(size, "downloads_only")],
        releases=[entry], related=title["paths"][0], needs_arr=True, skip=["year", "season_count", "resolution"],
        episodes=[episode | {"location": "downloads"}],
    )  # fmt: skip


def series_downloads_only(nas):
    s = Series(nas, None, "Copper Street", None, case="downloads-series", added=75)
    s.season(1, 8, 1.3)
    s.pack(1, torrents=[T(ratio=1.2, days=74)])
    s.finish("downloads")

    s = Series(nas, None, "Quiet Meridian", None, case="downloads-series-mixed", added=55, source="WEBRip")
    s.season(1, 6, 1.5).season(2, 3, 1.5)
    s.pack(1, torrents=[T(ratio=1.5, days=50)])
    s.single(2, ["E01"], dl="DL", loose=True, torrent=T(ratio=0.8, days=12))
    s.single(2, ["E02"], torrent=T(ratio=0.5, days=5))
    s.single(2, ["E03"], lower=True, torrent=None)
    s.finish("downloads")


def series_ordinary(nas):
    s = Series(nas, SHOWS, "Cold Meridian", 2022, added=44, ended=False, resolution="2160p")
    s.season(1, 6, 4.6)
    s.single(1, None, torrent=T(ratio=0.3, days=7, tracker=TVILLING))
    s.finish("linked", views=[(OWNER, 1, range(1, 7), 2)])
    s = Series(nas, SHOWS, "The Radio Village", 1961, added=1300, source="DVDRip", monitored=False)
    s.season(1, 12, 0.6).season(2, 12, 0.6)
    s.finish("library", resolution=None)
    s = Series(nas, SHOWS, "Timber Town Tales", 2009, added=1100, monitored=False)
    s.season(1, 10, 1.1).season(2, 10, 1.1).season(3, 10, 1.2)
    s.finish(
        "library",
        views=[
            (OWNER, 1, range(1, 11), 1000),
            ("solveig99", 2, range(1, 11), 950),
            ("onkel.arne", 3, range(1, 11), 900),
            ("ingrid.t", 1, range(1, 11), 700),
        ],
    )
    s = Series(nas, SHOWS, "Unlisted Evenings", 2010, arr=False, case="series-not-in-plex", added=850)
    s.season(1, 5, 1.0)
    s.finish("library", plex=False)
    for title, year, how, views in (
        ("Pip and Pine", 2018, "pack", [(LISE, 1, range(1, 11), 1), ("Nina & Per", 1, range(1, 11), 41)]),
        ("Tiny Tugboats", 2020, "single", [(MATHILDE, 1, range(1, 5), 33), ("emil", 1, range(1, 8), 12)]),
        ("The Moss Family", 2012, None, []),
        ("Captain Puddle", 2016, "cross-seeded", [("Åse Marie", 1, range(1, 11), 64)]),
    ):
        s = Series(nas, TV_KIDS, title, year, added=350, resolution="720p")
        s.season(1, 10, 0.5)
        if how == "pack":
            s.pack(1, torrents=[GOOD])
        elif how == "cross-seeded":
            s.cross_seed(s.pack(1, torrents=[GOOD]), [1], 1.1)
        elif how == "single":
            s.single(1, None, torrent=SLOW)
        s.finish("linked" if how else "library", views=views)


# ---- The rest ----


def others(nas):
    def library_title(name, files, case=None):
        base = f"{COURSES.path}/{name}"
        sizes = [
            (nas.sizes[nas.file(f"{base}/{inside}", size, 500)], "library_only") for inside, size in files
        ]
        return nas.expect(case, "other", name, None, COURSES, [base], "library", sizes)

    library_title(
        "Woodworking Basics",
        [(f"{n:02} - Lesson {n}.mp4", nas.size_near(0.8, "wood", n)) for n in range(1, 9)]
        + [("plans.pdf", 12 * MB)],
        "other-library",
    )
    library_title("Home videos", [(f"2014/clip {n}.mov", nas.size_near(1.5, "clip", n)) for n in range(1, 5)])
    lessons = [(f"{n:02} - Bread {n}.mp4", nas.size_near(0.6, "bread", n)) for n in range(1, 6)]
    title = library_title("Bread Baking Masterclass", lessons, "other-library-linked")
    entry = nas.release("DL", "Bread.Baking.Masterclass-GRP")
    for inside, _ in lessons:
        entry.add(inside, link=f"{title['paths'][0]}/{inside}")
    entry.linked = sum(size for _, size in lessons)
    entry.seed(T(ratio=1.3, days=40, labels=("courses",)))
    title |= {
        "files": [(size, "linked") for size, _ in title["files"]],
        "location": "linked",
        "releases": [entry],
    }

    def download(case, name, files, torrent, loose=False, folder="DL", resolution=None):
        entry = nas.release(folder, name, loose)
        for inside, size in files:
            entry.add(inside, size, age=90)
        if torrent:
            entry.seed(torrent)
        nas.expect(
            case,
            "other",
            None,
            None,
            None,
            [entry.path],
            "downloads",
            [(size, "downloads_only") for _, size in files],
            releases=[entry],
            resolution=resolution,
            skip=["name", "year"],
        )

    tracks = [(f"{n:02} - Tidal Song {n}.flac", nas.size_near(0.03, "song", n)) for n in range(1, 11)]
    download(
        "other-music",
        "Lydia Fjord - Tidal Songs (2019) [FLAC]",
        [*tracks, ("cover.jpg", 800 * KB)],
        T(ratio=6.1, days=300, labels=("music",)),
    )
    download(
        "other-software",
        "penguin-desktop-27.04-amd64.iso",
        [("", 5_912_435_712)],
        T(ratio=11.3, days=70, labels=("iso",)),
        loose=True,
    )
    download(
        "other-no-torrent", "Budget Planner v4.2", [("setup.exe", 88 * MB), ("readme.txt", 2 * KB)], None
    )

    album = [(f"{n:02} - Ebb {n}.flac", nas.size_near(0.04, "ebb", n)) for n in range(1, 9)]
    download(
        "lidarr-album", "Lydia Fjord - Ebb (2022) [FLAC]", album, T(ratio=2.4, days=88), folder="DL/lidarr"
    )
    # By its name it could be a film, but the folder says that it is music
    concert = "Lydia.Fjord.Live.in.Bergen.2020.1080p.WEB-DL.x264-GRP"
    size = nas.size_near(5.4, "concert")
    files = [(f"{concert}.mkv", size)]
    torrent = T(ratio=0.7, days=31)
    download("lidarr-concert", concert, files, torrent, folder="DL/lidarr", resolution="1080p")
    # No torrent reports this folder, so only the configuration says that it groups downloads
    book = [(f"Chapter {n:02}.m4b", nas.size_near(0.1, "chapter", n)) for n in range(1, 13)]
    download("readarr-audiobook", "Some Author - The Long Tide", book, None, folder="DL/readarr")
    name = "Another Author - Short Days (2018).epub"
    download("readarr-loose", name, [("", 2 * MB)], None, loose=True, folder="DL/readarr")


def ignored(nas):
    """Files that must not become titles."""
    entry = nas.release("DL/chaptarr", "Some Author - A Long Book (2020) [EPUB]")
    entry.add("book.epub", 3 * MB)
    entry.seed(T(ratio=2.0, days=100, labels=("books",)))
    for path, size in (
        ("@Recycle/movies/Thrown Away (2001)/Thrown Away (2001).mkv", 9 * GB),
        ("movies/@Recycle/Thrown Out (2002)/Thrown Out (2002).mkv", 8 * GB),
        ("movies/.@__thumb/default.jpg", 20 * KB),
        ("movies/Scarlet Street (1945)/.@__thumb/poster.jpg", 9 * KB),
        ("DL/@Recycle/Old.Thing.2001.1080p-GRP/old.mkv", 7 * GB),
        ("backup/keep/letters.zip", 30 * MB),
        ("anime/Paper Cranes (2015)/Season 01/Paper Cranes - S01E01.mkv", 1 * GB),
        ("anime/Paper Cranes (2015)/Season 01/Paper Cranes - S01E02.mkv", 1 * GB),
    ):
        nas.file(f"{SHARE}/{path}", size, 500)
    # It isn't part of the title's size, but it has to go when the whole folder does
    next(title for title in nas.titles if title["case"] == "never-watched")["ignored_size"] = 9 * KB
    # The music library isn't in the app's configuration, so what seeds from it is none of its business
    folder = f"{SHARE}/music/Lydia Fjord/Harbour Songs (2017)"
    paths = [nas.file(f"{folder}/{n:02} - Quay {n}.flac", 30 * MB + n * KB, 600) for n in range(1, 10)]
    files = [(os.path.basename(path), nas.sizes[path], nas.mtimes[path]) for path in paths]
    nas.torrent(folder, files, T(ratio=3.1, days=590), False)
    path = nas.file(f"{SHARE}/music/Lydia Fjord - Foghorn (Single).flac", 41 * MB, 300)
    nas.torrent(path, [("", nas.sizes[path], nas.mtimes[path])], T(ratio=0.2, days=299), True)
    # A torrent whose files somebody deleted by hand
    size = nas.size_near(14, "missing")
    nas.torrent(
        f"{SHARE}/DL/radarr/The.Golem.1920.1080p.BluRay.x264-GRP",
        [("the.golem.1920.mkv", size, nas.ago(300))],
        T(ratio=1.5, days=300, state="error"),
        False,
    )


def services(nas):
    for number, path in enumerate((MOVIES.path, KIDS.path), 1):
        nas.radarr["root_folders"].append(
            {
                "id": number,
                "path": path,
                "accessible": True,
                "freeSpace": 2 * 1000 * GB,
                "unmappedFolders": [],
            }
        )
    # With and without a slash at the end, as they come. Nobody has told the app about the last one
    for number, path in enumerate(("/data/shows/", "/data/tv-kids", "/data/anime"), 1):
        nas.sonarr["root_folders"].append(
            {
                "id": number,
                "path": path,
                "accessible": True,
                "freeSpace": 2 * 1000 * GB,
                "totalSpace": 16 * 1000 * GB,
                "unmappedFolders": [],
            }
        )
    # Something that was watched and then deleted keeps its place in Plex's history, without a key
    gone = {
        "title": "A Film That Was Deleted",
        "type": "movie",
        "librarySectionID": "1",
        "accountID": USERS[TOR],
        "deviceID": 7,
    }
    nas.plex_history.append({"historyKey": "/status/sessions/history/80001", "viewedAt": nas.ago(1), **gone})


def requests(nas):
    """Who asked for what in Seerr. This comes after all the titles, as it needs to find them."""
    cases = {title["case"]: title for title in nas.titles if title["case"]}
    me, lise, arne, guest = "Kapteinen", "Bestemor Lise", "Onkel Arne", "Berit på hytta"
    for case, who, days, seasons in (
        ("linked-high-ratio", MATHILDE, 222, None),  # Watched it
        ("linked-low-ratio", lise, 3, None),  # Hasn't
        ("watched-by-several", lise, 730, None),
        ("watched-by-several", TOR, 725, None),
        ("never-watched", guest, 641, None),
        # The owner has another number at plex.tv than on the server
        ("linked-stopped", me, 46, None),
        ("watched-by-another", me, 481, None),
        ("archive-copied", MATHILDE, 302, None),  # Radarr doesn't know it
        ("two-libraries", TOR, 801, None),  # The same film in two libraries
        ("duplicate", MATHILDE, 610, None),  # Watched it in the folder that Plex shows
        ("other-name-in-radarr", arne, 97, None),
        ("season-packs", MATHILDE, 425, [1]),
        ("season-packs", TOR, 200, [2, 3]),
        ("series-only-in-plex", lise, 212, [1]),
        ("series-only-in-plex", guest, 90, [2]),
        ("episode-torrents", arne, 121, [1]),
    ):
        nas.ask(cases[case], who, days, seasons, status=1 if days < 5 else 5 if days < 100 else 2)
    nas.ask(cases["mixed-delivery"], me, 131, [1, 2, 3], tvdb=False)  # Seerr doesn't always have this ID
    # Plex couldn't match this one, and Sonarr only knows its ID at TVDB
    nas.ask(cases["single-episodes"], lise, 152, [1])
    next(s for s in nas.sonarr["items"] if s["title"] == "North of Nowhere")["tmdbId"] = 0
    shows = nas.plex_sections["TV Shows"]["items"]["2"]
    del next(show for show in shows if show["title"] == "North of Nowhere")["Guid"]

    nas.ask(cases["same-size-library"], TOR, 400, status=3)
    nas.ask(cases["linked-high-ratio"], arne, 230, status=3)
    nas.request("movie", 999001, None, TOR, 6)
    nas.request("tv", 999002, 888002, lise, 30, [1, 2])
    nas.request("movie", 999003, None, guest, 800, status=5)


def generated(nas, count):
    """Many more of the same, to test speed."""
    for n in range(1, count + 1):
        how = ("linked", "linked", "linked", "library", "library", "copied")[n % 6]
        views = nas.audience(n % 1500 + 5, 5, n) if n % 3 else []
        if views and n % 4 == 0:
            views.append((OWNER, n % 900 + 1))
        torrents = [T(ratio=(n % 40) / 10, days=n % 300 + 1)]
        title = film(
            nas,
            (MOVIES, KIDS, MUSIC)[n % 3],
            f"Generated Film {n:05}",
            1950 + n % 75,
            4 + n % 60,
            how,
            torrents=torrents,
            added=n % 1500 + 5,
            views=views,
        )
        if n % 4 == 0:
            nas.ask(title, list(PEOPLE)[n % len(PEOPLE)], n % 1500 + 8)
        if n % 18 < 2:
            cross_seed(nas, title, (n % 11) / 10, "DL/cross-seed" if n % 18 else None)
    for n in range(1, count // 8 + 1):
        s = Series(
            nas, (SHOWS, TV_KIDS)[n % 2], f"Generated Series {n:04}", 1980 + n % 45, added=n % 1200 + 100
        )
        for season in range(1, 5):
            s.season(season, 10, 1.1)
            if n % 4:
                s.pack(season, torrents=[T(ratio=(n % 30) / 10, days=n % 300 + 1)])
        viewer = list(USERS)[n % len(USERS)]
        s.finish("linked" if n % 4 else "library", views=[(viewer, 1, range(1, n % 10 + 1), n % 700 + 1)])


def write(nas, out):
    settings = {
        "alt-speed-enabled": False,
        "bind-address-ipv4": "0.0.0.0",
        "blocklist-enabled": False,
        "dht-enabled": False,
        "download-dir": f"{SHARE}/DL",
        "download-queue-enabled": False,
        "encryption": 1,
        "idle-seeding-limit-enabled": False,
        "incomplete-dir-enabled": False,
        "lpd-enabled": False,
        "message-level": 2,
        "peer-port": 51413,
        "pex-enabled": False,
        "port-forwarding-enabled": False,
        "preallocation": 1,
        "queue-stalled-enabled": False,
        "ratio-limit-enabled": False,
        "rename-partial-files": True,
        # The image rewrites the lines about logins and whitelists, so they have to be here, and not last
        "rpc-authentication-required": True,
        "rpc-bind-address": "0.0.0.0",
        "rpc-enabled": True,
        "rpc-host-whitelist": "",
        "rpc-host-whitelist-enabled": False,
        "rpc-password": "dev",
        "rpc-port": 9091,
        "rpc-url": "/transmission/",
        "rpc-username": "dev",
        "rpc-whitelist": "",
        "rpc-whitelist-enabled": False,
        "seed-queue-enabled": False,
        "start-added-torrents": True,
        "umask": 2,
        "utp-enabled": False,
        "watch-dir-enabled": False,
    }
    with open(os.path.join(out, "transmission", "settings.json"), "w") as file:
        json.dump(settings, file, indent=4)
    accounts = [
        {"id": 0, "key": "/accounts/0", "name": "", "defaultAudioLanguage": "en", "autoSelectAudio": True}
    ]
    accounts += [
        {
            "id": number,
            "key": f"/accounts/{number}",
            "name": name,
            "defaultAudioLanguage": "no",
            "autoSelectAudio": True,
        }
        for name, number in USERS.items()
    ]
    write_json(
        os.path.join(out, "plex.json"),
        {
            "token": "dev-plex-token",
            "accounts": accounts,
            "sections": list(nas.plex_sections.values()),
            "history": nas.plex_history,
        },
    )
    write_json(os.path.join(out, "radarr.json"), {"api_key": "dev-radarr-key", **nas.radarr})
    write_json(os.path.join(out, "sonarr.json"), {"api_key": "dev-sonarr-key", **nas.sonarr})
    seerr = {"api_key": "dev-seerr-key", "version": "3.0.1", "requests": nas.seerr}
    write_json(os.path.join(out, "seerr.json"), seerr)
    expected = {
        "seeded_at": nas.now,
        "libraries": [{"name": library.name, "kind": library.kind} for library in LIBRARIES],
        "suggested_libraries": [{"path": f"{SHARE}/anime", "kind": "tv", "app": "sonarr"}],
        "titles": nas.finish_titles(),
        "torrents": nas.torrents,
        "passkeys": [passkey(host) for host in sorted({h for t in nas.torrents for h in t["trackers"]})],
    }
    write_json(os.path.join(out, "expected.json"), expected)
    return expected


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--scale", type=int, default=0, metavar="N", help="add N generated films and N/8 series"
    )
    parser.add_argument(
        "--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"), metavar="DIR"
    )
    options = parser.parse_args()
    started = time.monotonic()
    os.makedirs(options.out, exist_ok=True)
    clean(options.out)
    nas = Nas(options.out, int(time.time()))
    for library in LIBRARIES:
        nas.folder(library.path)
        if library.plex_path:
            nas.plex_section(library)
    for scenario in (
        films_linked, films_indexers, films_not_linked, films_trilogy, films_in_two_places, films_odd, films_watched, films_ordinary,
        series_linked, series_special, series_downloads_only, series_ordinary, others, ignored, services, requests,
    ):  # fmt: skip
        scenario(nas)
    generated(nas, options.scale)
    titles = write(nas, options.out)["titles"]
    kinds = {kind: sum(1 for title in titles if title["kind"] == kind) for kind in ("movie", "tv", "other")}
    size = sum(title["size"] for title in titles) / GB / 1000
    print(
        f"Seeded {kinds['movie']} films, {kinds['tv']} series and {kinds['other']} others with {len(nas.sizes)} files and {len(nas.torrents)} torrents, {size:.1f} TB on paper, in {time.monotonic() - started:.1f} s"
    )


if __name__ == "__main__":
    main()
