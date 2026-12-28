"""Map list: which maps are found, their pictures, and that broken addons do no harm."""

import lzma
import struct
import zlib

import pytest

import map_picker as mp


def png(w=256, h=256):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + b"\x40\x90\x40" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


PNG = png()


def gma(title, files):
    out = b"GMAD\x03" + b"\0" * 16 + b"\0" + title.encode() + b"\0desc\0author\0" + struct.pack("<i", 1)
    for i, (name, data) in enumerate(files.items(), 1):
        out += struct.pack("<I", i) + name.encode() + b"\0" + struct.pack("<qI", len(data), 0)
    return out + struct.pack("<I", 0) + b"".join(files.values())


def vpk(files):
    tree, data = b"png\0maps/thumb\0", b""
    for name, body in files.items():
        tree += name.encode() + b"\0" + struct.pack("<IHHIIH", 0, 0, 0x7FFF, len(data), len(body), 0xFFFF)
        data += body
    tree += b"\0\0\0"
    return struct.pack("<III", 0x55AA1234, 1, len(tree)) + tree + data


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "steamapps" / "common" / "GarrysMod"
    for d in ("maps", "cfg", "cache/workshop", "addons"):
        (root / "garrysmod" / d).mkdir(parents=True)
    content = tmp_path / "steamapps" / "workshop" / "content" / "4000"

    def workshop(item, data, name="a.gma"):
        (content / item).mkdir(parents=True)
        (content / item / name).write_bytes(data)

    return root, workshop


def found(root):
    return {m.name: m for m in mp.find_maps(str(root))}


def test_finds_base_folder_workshop_and_old_compressed_maps(game):
    root, workshop = game
    base = root / "garrysmod"
    (base / "maps" / "gm_construct.bsp").write_bytes(b"x")
    (base / "pak_dir.vpk").write_bytes(vpk({"gm_construct": PNG, "other": b"no"}))
    (base / "addons" / "mine" / "maps" / "thumb").mkdir(parents=True)
    (base / "addons" / "mine" / "maps" / "gm_mine.bsp").write_bytes(b"x")
    (base / "addons" / "mine" / "maps" / "thumb" / "gm_mine.png").write_bytes(PNG)
    workshop("1", gma("Big Mall", {"lua/a.lua": b"abc", "maps/GM_Mall.bsp": b"bsp", "maps/thumb/gm_mall.png": PNG}))
    workshop("2", lzma.compress(gma("Old", {"maps/gm_old.bsp": b"bsp", "maps/gm_old.png": PNG}), lzma.FORMAT_ALONE), "9_legacy.bin")
    workshop("3", gma("No picture", {"maps/gm_plain.bsp": b"bsp"}))
    workshop("4", gma("Not a map", {"lua/a.lua": b"abc"}))
    maps = found(root)
    assert list(maps) == ["gm_construct", "gm_mall", "gm_mine", "gm_old", "gm_plain"]
    assert maps["gm_mall"].source == "Big Mall"
    assert {n for n, m in maps.items() if m.png == PNG} == set(maps) - {"gm_plain"}


def test_only_subscribed_and_enabled_workshop_maps(game):
    root, workshop = game
    for i in "123":
        workshop(i, gma(i, {f"maps/m{i}.bsp": b"x"}))
    (root.parent.parent / "workshop" / "appworkshop_4000.acf").write_text('"A"\n{\n\t"W"\n\t{\n\t\t"1"\n\t\t{\n\t\t}\n\t\t"2"\n\t\t{\n\t\t}\n\t}\n}\n')
    (root / "garrysmod" / "cfg" / "addonnomount.txt").write_text('"addonnomount"\n{\n\t"2"\t\t"1"\n}\n')
    assert list(found(root)) == ["m1"]


def test_server_cache_gives_pictures_but_no_maps(game):
    root, workshop = game
    workshop("1", gma("a", {"maps/m1.bsp": b"x"}))
    (root / "garrysmod/cache/workshop/5.gma").write_bytes(
        gma("b", {"maps/m1.bsp": b"x", "maps/thumb/m1.png": PNG, "maps/not_mine.bsp": b"x"}))
    maps = found(root)
    assert list(maps) == ["m1"] and maps["m1"].png == PNG


@pytest.mark.parametrize("junk", [b"", b"GMAD", b"nope" * 50, gma("t", {"maps/a.bsp": b"x"})[:60],
                                  b"GMAD\x03" + b"\0" * 16 + b"\0t\0d\0a\0" + b"\1\0\0\0" * 2 + b"maps/a.bsp\0" + struct.pack("<qI", -5, 0)])
def test_broken_addons_and_unsafe_names_are_skipped(game, junk):
    root, workshop = game
    workshop("1", junk)
    workshop("2", junk, "2_legacy.bin")
    (root / "garrysmod" / "bad_dir.vpk").write_bytes(junk)
    workshop("3", gma("evil", {"maps/a b;quit.bsp": b"x", "maps/ok.bsp": b"x"}))
    assert list(found(root)) == ["ok"]


def test_no_game_folder_means_no_maps(tmp_path):
    assert mp.find_maps(str(tmp_path / "nothing")) == []


# ---------- window (needs a display) ----------
COLORS = {"bg": "#111111", "card": "#222222", "fg": "#ffffff", "muted": "#888888", "accent": "#00ff00"}


@pytest.fixture
def tkroot():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    yield tk, root
    root.destroy()


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def test_picker_scrolls_searches_and_picks(tkroot):
    tk, root = tkroot
    maps = [mp.GameMap(f"gm_{i:02d}", "Mall" if i == 7 else "x", [PNG, None, b"\x89PNG\r\n\x1a\nbroken" + b"\0" * 20][i % 3]) for i in range(40)]
    picked = []
    win = mp.open_picker(root, maps, "gm_03", picked.append, COLORS)
    win.transient("")  # the root is hidden here, which would hide the picker too
    win.overrideredirect(True)  # a tiling window manager would change the size below
    win.geometry("760x640")
    win.deiconify()
    for _ in range(20):
        win.update()
    canvas = next(w for w in walk(win) if isinstance(w, tk.Canvas))
    entry = next(w for w in walk(win) if isinstance(w, tk.Entry))
    assert canvas.yview()[1] < 1  # more maps than fit
    tiles = [b for b in walk(win) if isinstance(b, tk.Button) and b.winfo_manager() == "grid"]
    assert max(b.winfo_x() + b.winfo_width() for b in tiles) <= canvas.winfo_width()  # no column cut off
    win.event_generate("<Button-5>")
    win.update()
    assert canvas.yview()[0] > 0
    entry.insert(0, "mall")
    win.update()
    shown = [b for b in walk(win) if isinstance(b, tk.Button) and b.winfo_manager() == "grid"]
    assert [b["text"].split("\n")[0] for b in shown] == ["gm_07"]
    shown[0].invoke()
    assert picked == ["gm_07"] and not win.winfo_exists()


def test_icons_fit_the_tile(tkroot):
    tk, root = tkroot
    for size in ((64, 64), (256, 256), (1000, 500)):
        icon = mp.make_icon(tk, root, mp.GameMap("a", "", png(*size)))
        assert icon.width() <= mp.TILE and icon.height() <= mp.TILE
    assert mp.make_icon(tk, root, mp.GameMap("a", "")).width() == mp.TILE
