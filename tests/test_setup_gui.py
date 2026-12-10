"""Setup GUI logic (no display needed: only the helpers are imported)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_gui as g  # noqa: E402


def make_gmod(tmp_path):
    gmod = tmp_path / "GarrysMod"
    (gmod / "garrysmod" / "addons").mkdir(parents=True)
    return str(gmod)


def test_library_paths_reads_extra_steam_libraries(tmp_path):
    steam = tmp_path / "Steam"
    (steam / "steamapps").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text('"libraryfolders"\n{\n "1"\n {\n  "path"\t\t"/games/lib2"\n }\n}\n')
    assert Path("/games/lib2") in g.library_paths([steam])


def test_find_gmod_prefers_most_recently_used(tmp_path):
    import os
    old, new = tmp_path / "a", tmp_path / "b"
    for lib in (old, new):
        (lib / "steamapps" / "common" / "GarrysMod" / "garrysmod").mkdir(parents=True)
    os.utime(old / "steamapps" / "common" / "GarrysMod" / "garrysmod", (1, 1))
    assert g.find_gmod([old, new]) == str(new / "steamapps" / "common" / "GarrysMod")
    assert g.find_gmod([tmp_path / "none"]) == ""


def test_install_and_remove_addon(tmp_path):
    gmod = make_gmod(tmp_path)
    assert g.addon_state(gmod) == "not installed"
    g.install_addon(gmod)
    assert g.addon_state(gmod).startswith("installed")
    assert (g.addon_dir(gmod) / "lua" / "autorun" / "gmai_autorun.lua").exists()
    g.install_addon(gmod)  # re-install over an existing install must work
    g.remove_addon(gmod)
    assert g.addon_state(gmod) == "not installed"
    assert g.ADDON_SRC.exists()  # removing a link must never delete the source


def test_game_files_secret_only_for_network_hosts(tmp_path):
    gmod = make_gmod(tmp_path)
    data = Path(gmod) / "garrysmod" / "data"
    g.write_game_files(gmod, "192.0.2.5", "s3cret")
    assert (data / "gmai_daemon_url.txt").read_text().strip() == f"http://192.0.2.5:{g.PORT}"
    assert (data / "gmai_token.txt").read_text().strip() == "s3cret"
    g.write_game_files(gmod, g.LOOPBACK, "s3cret")
    assert not (data / "gmai_token.txt").exists()


def test_host_label_and_bots():
    assert "this PC only" in g.host_label(g.LOOPBACK)
    assert "VPN/Tailscale" in g.host_label("100.100.1.2")
    assert "LAN" in g.host_label("10.1.2.3")
    assert g.read_bots()
    assert any(name == "mock" for _, name, _ in g.BRAINS)
