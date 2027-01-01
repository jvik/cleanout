import os
from pathlib import Path
from typing import Any

import pytest

from cleanout import config
from cleanout.config import ConfigError, PathMap, load, parse

EXAMPLE = Path(__file__).parents[2] / "config.example.yml"
FILMS = {"name": "Films", "kind": "movie", "path": "/nas/films"}


def check(problem: str, environ: dict[str, str] | None = None, **data: Any) -> None:
    with pytest.raises(ConfigError, match=problem):
        parse({"libraries": [FILMS], **data}, environ or {})


def test_any_number_of_libraries_of_each_kind() -> None:
    libraries = [
        {"name": f"{kind} {n}", "kind": kind, "path": f"/nas/{kind}{n}"}
        for kind in ("tv", "other", "movie")
        for n in (1, 2, 3)
    ]
    config = parse({"libraries": libraries}, {})
    assert [root.name for root in config.libraries] == [library["name"] for library in libraries]
    assert len({root.id for root in config.libraries}) == 9
    assert config.downloads == []


def test_no_libraries_at_all() -> None:
    config = parse({"downloads": [{"path": "/nas/dl"}]}, {})
    assert config.libraries == []
    assert [root.path for root in config.downloads] == ["/nas/dl"]


def test_paths_are_relative_to_the_share_or_absolute() -> None:
    libraries = [FILMS | {"path": "films"}, FILMS | {"name": "B", "path": "/b/f"}]
    config = parse({"share": "/nas", "libraries": libraries}, {})
    assert [root.path for root in config.roots] == ["/nas/films", "/b/f"]


def test_containers_and_exclude_are_below_the_downloads() -> None:
    config = parse({"share": "/nas", "downloads": [{"path": "DL", "containers": ["a/b"], "exclude": ["c/"]}]}, {})
    assert config.downloads[0].containers == {"/nas/DL/a/b"}
    assert config.downloads[0].exclude == {"/nas/DL/c"}


def test_defaults_are_safe() -> None:
    config = parse({"libraries": [FILMS]}, {})
    assert config.allow_delete is False
    assert config.transmission is config.plex is config.radarr is config.sonarr is None
    assert "@Recycle" in config.ignore
    assert config.files_hours == 1


def test_plex_has_our_path_when_no_other_is_given() -> None:
    libraries = [
        {"name": "A", "kind": "movie", "path": "/nas/a", "plex_path": "/media"},
        {"name": "B", "kind": "movie", "path": "/media/b"},
    ]
    plex = parse({"libraries": libraries, "plex": {"url": "http://plex"}}, {"CLEANOUT_PLEX_TOKEN": "x"}).plex
    assert plex
    for ours, theirs in (("/nas/a/Film", "/media/Film"), ("/media/b/Film", "/media/b/Film")):
        assert (plex.path_map.ours(theirs), plex.path_map.theirs(ours)) == (ours, theirs)


@pytest.mark.parametrize(
    ("problem", "data"),
    [
        ("Unknown key `librarys`", {"librarys": []}),
        ("Unknown key `plexpath` in libraries\\[0\\]", {"libraries": [FILMS | {"plexpath": "/x"}]}),
        ("Unknown key `min` in seeding", {"seeding": {"min": 1}}),
        ("Unknown key `username` in plex", {"plex": {"url": "http://plex", "username": "me"}}),
        ("must be movie, tv or other", {"libraries": [FILMS | {"kind": "film"}]}),
        ("`name` is missing", {"libraries": [{"kind": "tv", "path": "/x"}]}),
        ("`share` isn't set", {"libraries": [FILMS | {"path": "films"}]}),
        ("absolute path", {"share": "nas"}),
        ("can't contain `..`", {"libraries": [FILMS | {"path": "/nas/../etc"}]}),
        ("nothing to show", {"libraries": [], "downloads": []}),
        ("too alike: “Films” and “films”", {"libraries": [FILMS, FILMS | {"name": "films", "path": "/nas/b"}]}),
        ("are the same folder", {"libraries": [FILMS, FILMS | {"name": "B", "path": "/nas/films/"}]}),
        ("is inside the library “Films”", {"libraries": [FILMS, FILMS | {"name": "B", "path": "/nas/films/b"}]}),
        ("is inside the downloads folder", {"downloads": [{"path": "/nas"}]}),
        ("root of the file system", {"libraries": [FILMS | {"path": "/"}]}),
        ("must name folders inside", {"downloads": [{"path": "/dl", "exclude": ["../films"]}]}),
        ("must name folders inside", {"downloads": [{"path": "/dl", "containers": ["/dl/x"]}]}),
        ("must be true or false", {"allow_delete": "yes"}),
        ("must be a number above 0", {"refresh": {"torrents_seconds": 0}}),
        ("must be a number", {"seeding": {"min_ratio": "1"}}),
        ("must start with http", {"plex": {"url": "plex:32400"}}),
        ("plex has a URL but no secret", {"plex": {"url": "http://plex"}}),
        ("transmission has a URL but no secret", {"transmission": {"url": "http://t", "username": "me"}}),
        ("Can't read `token_file`", {"plex": {"url": "http://plex", "token_file": "/no/such/file"}}),
        ("must be a list", {"libraries": {"name": "Films"}}),
    ],
)
def test_mistakes_get_a_clear_message(problem: str, data: dict[str, Any]) -> None:
    check(problem, **data)


def test_one_folder_in_two_places(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As with two volumes in Docker. Deleting a file in one of them would delete it in the other."""
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    libraries = [{"name": name, "kind": "movie", "path": str(tmp_path / name)} for name in ("one", "two")]
    assert len(parse({"libraries": libraries}, {}).roots) == 2
    real = os.stat
    monkeypatch.setattr(config.os, "stat", lambda path: real(tmp_path / "one"))
    with pytest.raises(ConfigError, match="are the same folder"):
        parse({"libraries": libraries}, {})


def test_secrets_from_files_and_the_environment(tmp_path: Path) -> None:
    (tmp_path / "token").write_text("from-file\n")
    plex = {"url": "http://plex/", "token_file": str(tmp_path / "token")}
    from_file = parse({"libraries": [FILMS], "plex": plex}, {})
    from_environment = parse({"libraries": [FILMS], "plex": plex}, {"CLEANOUT_PLEX_TOKEN": "from-env"})
    assert from_file.plex and from_file.plex.secret == "from-file"
    assert from_environment.plex and from_environment.plex.secret == "from-env"
    assert "from-file" not in repr(from_file)


def test_seerr(tmp_path: Path) -> None:
    (tmp_path / "key").write_text("from-file\n")
    seerr = {"url": "http://seerr:5055/", "api_key_file": str(tmp_path / "key")}
    from_file = parse({"libraries": [FILMS], "seerr": seerr}, {}).seerr
    from_environment = parse({"libraries": [FILMS], "seerr": seerr}, {"CLEANOUT_SEERR_API_KEY": "from-env"}).seerr
    assert from_file and (from_file.url, from_file.secret) == ("http://seerr:5055", "from-file")
    assert from_environment and from_environment.secret == "from-env"
    assert "from-file" not in repr(from_file)
    assert parse({"libraries": [FILMS]}, {}).seerr is None
    check("seerr has a URL but no secret", seerr={"url": "http://seerr"})
    check("Unknown key `path_map` in seerr", {"CLEANOUT_SEERR_API_KEY": "key"}, seerr=seerr | {"path_map": {}})


def test_the_example_works() -> None:
    services = ("TRANSMISSION_PASSWORD", "PLEX_TOKEN", "RADARR_API_KEY", "SONARR_API_KEY", "SEERR_API_KEY")
    config = load(str(EXAMPLE), {f"CLEANOUT_{name}": "secret" for name in services})
    assert config.allow_delete is False
    assert all((config.transmission, config.plex, config.radarr, config.sonarr, config.seerr))
    assert len(config.libraries) == 3


def test_a_file_that_is_not_yaml(tmp_path: Path) -> None:
    path = tmp_path / "config.yml"
    path.write_text("libraries: [")
    with pytest.raises(ConfigError, match="isn't valid YAML"):
        load(str(path))
    with pytest.raises(ConfigError, match="Can't read"):
        load(str(tmp_path / "missing.yml"))


def test_symlinks_to_the_folders_are_resolved_once(tmp_path: Path) -> None:
    (tmp_path / "real/films").mkdir(parents=True)
    (tmp_path / "share").symlink_to(tmp_path / "real")
    config = parse({"share": str(tmp_path / "share"), "libraries": [FILMS | {"path": "films"}]}, {})
    assert config.roots[0].path == str(tmp_path / "real/films")


def test_path_map_uses_the_longest_prefix() -> None:
    paths = PathMap({"/data": "/nas", "/data/films/": "/other/films"})
    assert paths.ours("/data/tv/x") == "/nas/tv/x"
    assert paths.ours("/data/films/x") == "/other/films/x"
    assert paths.ours("/data/films") == "/other/films"
    assert paths.ours("/database/x") == "/database/x"
    assert paths.theirs("/other/films/x") == "/data/films/x"
    assert paths.theirs("/nas/tv") == "/data/tv"


def test_path_map_with_the_root() -> None:
    assert PathMap({"/": "/nas"}).ours("/films/x") == "/nas/films/x"
    assert PathMap({"/": "/nas"}).theirs("/nas/films/x") == "/films/x"
