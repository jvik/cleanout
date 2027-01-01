import pytest

from cleanout import names


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        ("Some Film (2019)", ("Some Film", 2019)),
        ("2001 A Space Odyssey (1968)", ("2001 A Space Odyssey", 1968)),
        ("Blade Runner 2049 (2017) {tmdb-335984}", ("Blade Runner 2049", 2017)),
        ("Nosferatu (1922) Bluray-1080p.mkv", ("Nosferatu", 1922)),
        ("Some.Film.2019.1080p.BluRay.x264-GRP.mkv", ("Some Film", 2019)),
        ("The Office", ("The Office", None)),
        ("Mr. Robot", ("Mr. Robot", None)),
        ("千と千尋の神隠し (2001)", ("千と千尋の神隠し", 2001)),
    ],
)
def test_library_folders(folder: str, expected: tuple[str, int | None]) -> None:
    assert names.parse_folder(folder) == expected


@pytest.mark.parametrize(
    ("release", "name", "year", "is_tv"),
    [
        ("Some.Film.2019.1080p.BluRay.x264-GRP", "Some Film", 2019, False),
        ("Some Film (2019) [1080p] [BluRay]", "Some Film", 2019, False),
        ("Blade.Runner.2049.2017.2160p.UHD.BluRay", "Blade Runner 2049", 2017, False),
        ("2001.A.Space.Odyssey.1968.1080p", "2001 A Space Odyssey", 1968, False),
        ("1917.2019.1080p.WEB-DL", "1917", 2019, False),
        ("Dr. Strangelove (1964) 720p.mkv", "Dr. Strangelove", 1964, False),
        ("No.Year.Here.1080p.WEB-DL.x264-GRP", "No Year Here", None, False),
        ("www.site.example - Some.Film.2019.1080p", "Some Film", 2019, False),
        ("Some.Film.1920x1080.BluRay", "Some Film", None, False),
        ("Some.Film.2019.1920x800.x264", "Some Film", 2019, False),
        ("Some.Film.2019x264-GRP", "Some Film", 2019, False),
        ("Some.Show.S01.1080p.WEB-DL.x264-GRP", "Some Show", None, True),
        ("Some.Show.S01E02.1080p.WEB-DL.x264-GRP.mkv", "Some Show", None, True),
        ("Some.Show.2019.S01E02.1080p", "Some Show", 2019, True),
        ("1923.S01E01.1080p", "1923", None, True),
        ("Some.Show.S01-S03.COMPLETE.1080p", "Some Show", None, True),
        ("Some Show Season 2 1080p", "Some Show", None, True),
        ("Some.Show.1x02.HDTV", "Some Show", None, True),
        ("xyz-abc123", "xyz-abc123", None, False),
        ("S01E01.mkv", "S01E01.mkv", None, True),
    ],
)
def test_releases(release: str, name: str, year: int | None, is_tv: bool) -> None:
    found = names.parse_release(release)
    assert (found.name, found.year, found.is_tv) == (name, year, is_tv)
    assert found.named == (release != "S01E01.mkv")


@pytest.mark.parametrize(
    ("text", "season", "episodes"),
    [
        ("Show - S01E02 - Name", 1, (2,)),
        ("show.s01e01e02.1080p", 1, (1, 2)),
        ("Show.S01E01-E03.1080p", 1, (1, 2, 3)),
        ("Show.S01E03-E04", 1, (3, 4)),
        ("Show.S01E01-03.1080p", 1, (1, 2, 3)),
        ("Show - S02E01 - E02 - Name", 2, (1, 2)),
        ("Show.S01E05-720p", 1, (5,)),
        ("Show.S01E05-10bit", 1, (5,)),
        ("Show.S00E01", 0, (1,)),
        ("Show.S2019E12", 2019, (12,)),
        ("Show 3x07", 3, (7,)),
        ("Show 1920x1080", None, ()),
        ("Show.S01.1080p", None, ()),
    ],
)
def test_episodes(text: str, season: int | None, episodes: tuple[int, ...]) -> None:
    assert names.parse_episodes(text) == (season, episodes)


@pytest.mark.parametrize(
    ("path", "season"),
    [
        ("Season 01/Show - S01E02.mkv", 1),
        ("Specials/Show - S01E02.mkv", 0),  # The folder decides, as in Plex
        ("Season 2/extra.nfo", 2),
        ("Show.S03.1080p/show.s03e01.mkv", 3),
        ("Show.S03.1080p/release.nfo", 3),
        ("Show.S01-S03.COMPLETE/Show.S02E01.mkv", 2),
        ("Show.S01-S03.COMPLETE/Season 3/Show.E01.mkv", 3),
        ("Show.S01-S03.COMPLETE/release.nfo", None),
        ("poster.jpg", None),
    ],
)
def test_seasons(path: str, season: int | None) -> None:
    assert names.file_info(path).season == season


@pytest.mark.parametrize(
    ("path", "main"),
    [
        ("Film.mkv", True),
        ("Film.mkv.part", True),
        ("Film.srt", False),
        ("sample.mkv", False),
        ("film-sample.mkv", False),
        ("Sample/film.mkv", False),
        ("Resample.mkv", True),
        ("Film-trailer.mp4", False),
        ("Behind The Scenes/Making of.mkv", False),
        ("Season 01/Show - S01E01 - The Other.mkv", True),
    ],
)
def test_main_files(path: str, main: bool) -> None:
    assert names.file_info(path).main == main


@pytest.mark.parametrize(
    ("path", "sample"),
    [
        ("film-sample.mkv", True),
        ("Sample/film.mkv", True),
        ("Film/Samples/film.mkv", True),
        ("Sample/film.rar", False),
        ("Resample.mkv", False),
        ("Extras/film.mkv", False),
        ("film-trailer.mkv", False),
    ],
)
def test_samples(path: str, sample: bool) -> None:
    assert names.file_info(path).sample == sample


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("Mike & Molly", "Mike.and.Molly"),
        ("Schitt's Creek", "Schitts Creek"),
        ("Amélie", "Amelie"),
        ("Brødre på Ærlig", "Brodre pa Aerlig"),
        ("WALL·E", "wall-e"),
        ("Blåfjell", "Bla\u030afjell"),
    ],
)
def test_names_that_are_the_same(one: str, other: str) -> None:
    assert names.normalize(one) == names.normalize(other)


def test_names_that_differ() -> None:
    assert names.normalize("Alien") != names.normalize("Aliens")
    assert names.normalize("千と千尋") != names.normalize("もののけ姫")
    assert names.normalize("???") != names.normalize("!!!")


def test_sort_name() -> None:
    assert names.sort_name("The General") == "general"
    assert names.sort_name("A") == "a"
    assert names.sort_name("Andromeda") == "andromeda"


@pytest.mark.parametrize(
    ("text", "height"),
    [("Film Bluray-1080p", 1080), ("film.2160p.uhd", 2160), ("Film 4K", 2160), ("Film.1080i", 1080), ("Film", None)],
)
def test_resolution(text: str, height: int | None) -> None:
    assert names.resolution(text) == height
