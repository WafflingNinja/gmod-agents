"""Find the installed Garry's Mod maps with their thumbnails, and show them in a scrollable picker.

Maps come from garrysmod/maps, folder addons and subscribed Workshop addons (.gma archives). Archives are made by
strangers: every read is bounded and a broken one is skipped.
"""
from __future__ import annotations

import lzma
import re
import struct
import zlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

APPID = "4000"
MAP_RE = re.compile(r"^[\w.-]+$", re.ASCII)
MAX_TEXT = 1_000_000
MAX_FILES = 200_000
MAX_THUMB = 8_000_000
MAX_SKIP = 60_000_000  # do not unpack more than this from an old compressed addon just to get its picture
TILE = 128


@dataclass(frozen=True)
class GameMap:
    name: str
    source: str  # shown under the name: addon title or "Garry's Mod"
    png: bytes | None = None


# ----------------------------------------------------------------------------- archives


def _cstr(f: BinaryIO) -> str:
    out = bytearray()
    while (c := f.read(1)) != b"\0":
        if not c or len(out) >= MAX_TEXT:
            raise ValueError("bad string")
        out += c
    return out.decode("utf-8", "replace")


def _unpack(fmt: str, f: BinaryIO) -> tuple:
    return struct.unpack(fmt, f.read(struct.calcsize(fmt)))


def _open_gma(path: Path) -> BinaryIO:
    return lzma.open(path) if path.suffix == ".bin" else open(path, "rb")  # .bin: compressed .gma from old uploads


def read_gma(path: Path, only_thumbs: bool = False) -> list[GameMap]:
    """Maps in one Workshop archive (or, with only_thumbs, one entry per picture)."""
    with _open_gma(path) as f:
        if f.read(4) != b"GMAD":
            raise ValueError("not a gma")
        version = f.read(1)[0]
        f.read(16)
        while version > 1 and _cstr(f):
            pass
        title = _cstr(f)
        _cstr(f), _cstr(f), f.read(4)
        files, offset = {}, 0
        while _unpack("<I", f)[0]:
            name = _cstr(f).lower()
            size = _unpack("<qI", f)[0]
            if size < 0 or len(files) >= MAX_FILES:
                raise ValueError("bad file table")
            files[name] = (offset, size)
            offset += size
        start = f.tell()

        def picture(name: str) -> bytes | None:
            for p in (f"maps/thumb/{name}.png", f"maps/{name}.png"):
                off, size = files.get(p, (0, 0))
                if 0 < size <= MAX_THUMB and (path.suffix != ".bin" or off <= MAX_SKIP):
                    f.seek(start + off)
                    return f.read(size)
            return None

        pattern = r"maps/(?:thumb/)?([^/]+)\.png" if only_thumbs else r"maps/([^/]+)\.bsp"
        names = dict.fromkeys(m[1] for n in files if (m := re.fullmatch(pattern, n)) and MAP_RE.match(m[1]))
        return [GameMap(n, title, picture(n)) for n in names]


def read_vpk_thumbs(path: Path) -> dict[str, bytes]:
    """maps/thumb/*.png from one of the game's own *_dir.vpk archives."""
    out = {}
    with open(path, "rb") as f:
        sig, version, tree = _unpack("<III", f)
        if sig != 0x55AA1234:
            raise ValueError("not a vpk")
        if version == 2:
            f.read(16)
        data_start = f.tell() + tree
        while ext := _cstr(f):
            while folder := _cstr(f):
                while name := _cstr(f):
                    _, preload, archive, offset, size, _ = _unpack("<IHHIIH", f)
                    head = f.read(preload)
                    if ext != "png" or folder != "maps/thumb" or preload + size > MAX_THUMB:
                        continue
                    if archive == 0x7FFF:
                        here = f.tell()
                        f.seek(data_start + offset)
                        body = f.read(size)
                        f.seek(here)
                    else:
                        with open(path.with_name(path.name.replace("_dir.vpk", f"_{archive:03d}.vpk")), "rb") as part:
                            part.seek(offset)
                            body = part.read(size)
                    out[name.lower()] = head + body
    return out


# ----------------------------------------------------------------------------- finding maps

_BAD_ARCHIVE = (OSError, ValueError, IndexError, struct.error, lzma.LZMAError, EOFError, zlib.error)


def _workshop_archives(gmod: Path) -> Iterator[Path]:
    """Subscribed and enabled Workshop addons of this install."""
    workshop = gmod.parent.parent / "workshop"
    try:
        acf = (workshop / f"appworkshop_{APPID}.acf").read_text(encoding="utf-8", errors="replace")
        subscribed = set(re.findall(r'^\t\t"(\d+)"', acf, re.M))
    except OSError:
        subscribed = None
    try:
        disabled = set(re.findall(r'"(\d+)"\s+"', (gmod / "garrysmod/cfg/addonnomount.txt").read_text(errors="replace")))
    except OSError:
        disabled = set()
    for folder in sorted((workshop / "content" / APPID).glob("*")):
        if (subscribed is None or folder.name in subscribed) and folder.name not in disabled:
            yield from sorted([*folder.glob("*.gma"), *folder.glob("*_legacy.bin")])


def _folder_maps(folder: Path, source: str) -> Iterator[GameMap]:
    for bsp in folder.glob("*.bsp"):
        pics = (folder / "thumb" / f"{bsp.stem}.png", folder / f"{bsp.stem}.png")
        png = next((p.read_bytes() for p in pics if p.is_file() and p.stat().st_size <= MAX_THUMB), None)
        yield GameMap(bsp.stem.lower(), source, png)


def find_maps(gmod: str) -> list[GameMap]:
    """Every map the game can load, by name, with a picture where one exists."""
    root = Path(gmod)
    base = root / "garrysmod"
    found: dict[str, GameMap] = {}

    def add(maps) -> None:
        for m in maps:
            old = found.get(m.name)
            if MAP_RE.match(m.name) and (old is None or (old.png is None and m.png)):
                found[m.name] = m if old is None else replace(old, png=m.png)

    add(_folder_maps(base / "maps", "Garry's Mod"))
    for folder in sorted(base.glob("addons/*/maps")):
        add(_folder_maps(folder, folder.parent.name))
    for archive in [*sorted(base.glob("addons/*.gma")), *_workshop_archives(root)]:
        try:
            add(read_gma(archive))
        except _BAD_ARCHIVE:
            continue  # damaged or half-downloaded addon: the game cannot load it either
    _add_missing_pictures(base, found)
    return sorted(found.values(), key=lambda m: m.name)


def _add_missing_pictures(base: Path, found: dict[str, GameMap]) -> None:
    def fill(pics: dict[str, bytes | None]) -> None:
        for name, png in pics.items():
            if png and name in found and found[name].png is None:
                found[name] = replace(found[name], png=png)

    for archive in sorted(base.glob("cache/workshop/*.gma")):
        if all(m.png for m in found.values()):
            return
        try:
            fill({m.name: m.png for m in read_gma(archive, only_thumbs=True)})
        except _BAD_ARCHIVE:
            continue
    for vpk in sorted(base.glob("*_dir.vpk"), reverse=True):
        try:
            fill(read_vpk_thumbs(vpk))
        except _BAD_ARCHIVE:
            continue


# ----------------------------------------------------------------------------- picker window


def png_size(png: bytes) -> tuple[int, int]:
    if png[:8] != b"\x89PNG\r\n\x1a\n" or len(png) < 24:
        raise ValueError("not a png")
    return struct.unpack(">II", png[16:24])


def make_icon(tk, master, m: GameMap, size: int = TILE):
    """The map's picture shrunk to fit, or a drawn landscape in a colour of its own."""
    try:
        w, h = png_size(m.png or b"")
        if 0 < w <= 4096 and 0 < h <= 4096:
            step = max(1, -(-max(w, h) // size))
            return tk.PhotoImage(master=master, data=m.png).subsample(step)
    except (ValueError, tk.TclError):
        pass
    hue = zlib.crc32(m.name.encode())
    ground = "#{:02x}{:02x}{:02x}".format(*(60 + (hue >> s) % 110 for s in (0, 8, 16)))
    img = tk.PhotoImage(master=master, width=size, height=size)
    img.put("#2b3a4a", to=(0, 0, size, size))
    img.put("#e8d9a0", to=(size * 3 // 4, size // 8, size * 7 // 8, size // 4))
    for x in range(size):
        ridge = min(abs(x - size // 3), abs(x - size * 3 // 4) + size // 8)
        img.put(ground, to=(x, size // 2 + ridge // 2, x + 1, size))
    return img


def open_picker(root, maps: list[GameMap], current: str, on_pick: Callable[[str], None], colors: dict[str, str]):
    """Scrollable grid of maps with a search box. Calls on_pick(name) and closes. Returns the window."""
    import tkinter as tk

    bg, card, fg, muted, accent = (colors[k] for k in ("bg", "card", "fg", "muted", "accent"))
    win = tk.Toplevel(root, bg=bg)
    win.title("Choose a map")
    win.geometry("760x640")
    win.minsize(380, 320)
    win.transient(root)
    top = tk.Frame(win, bg=bg)
    top.pack(fill="x", padx=16, pady=(14, 8))
    tk.Label(top, text="Search", bg=bg, fg=muted).pack(side="left")
    query = tk.StringVar(master=win)
    box = tk.Entry(top, textvariable=query, bg="#0f1217", fg=fg, insertbackground=fg, relief="flat", highlightthickness=1,
                   highlightbackground=muted, highlightcolor=accent)
    box.pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=5)
    info = tk.Label(win, bg=bg, fg=muted, anchor="w")
    info.pack(fill="x", padx=16)
    body = tk.Frame(win, bg=bg)
    body.pack(fill="both", expand=True, padx=(16, 6), pady=(6, 12))
    canvas = tk.Canvas(body, bg=bg, highlightthickness=0)
    bar = tk.Scrollbar(body, command=canvas.yview, bg=card, troughcolor=bg, activebackground=accent, width=16)
    canvas.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    grid = tk.Frame(canvas, bg=bg)
    item = canvas.create_window(0, 0, window=grid, anchor="nw")

    def pick(name: str) -> None:
        win.destroy()
        on_pick(name)

    icons, tiles = [], []
    for m in maps:
        icons.append(make_icon(tk, win, m))
        label = m.name if m.source.lower() == m.name else f"{m.name}\n{m.source if len(m.source) <= 36 else m.source[:35] + '…'}"
        chosen = m.name == current.lower()
        t = tk.Button(grid, image=icons[-1], text=label, compound="top", width=170, height=210, wraplength=164, padx=2,
                      command=lambda n=m.name: pick(n), bg=card, fg=accent if chosen else fg, activebackground="#353d49",
                      activeforeground=fg, relief="flat", bd=0, highlightthickness=2,
                      highlightbackground=accent if chosen else card, highlightcolor=fg, cursor="hand2")
        t.bind("<Return>", lambda _e, n=m.name: pick(n))
        t.bind("<FocusIn>", lambda e: show(e.widget))
        tiles.append((m, t))
    win.icons = icons  # tkinter drops images nobody references
    anyway = tk.Button(grid, bg=card, fg=fg, relief="flat", padx=12, pady=10)
    columns = 0

    def show(widget) -> None:
        total = max(1, grid.winfo_height())
        y, h, view = widget.winfo_y(), widget.winfo_height(), canvas.winfo_height()
        if y < canvas.canvasy(0):
            canvas.yview_moveto(y / total)
        elif y + h > canvas.canvasy(0) + view:
            canvas.yview_moveto((y + h - view) / total)

    def layout(*_args) -> None:
        q = query.get().strip().lower()
        shown = [t for m, t in tiles if q in m.name or q in m.source.lower()]
        for w in grid.winfo_children():
            w.grid_forget()
        for i, t in enumerate(shown):
            t.grid(row=i // columns, column=i % columns, padx=5, pady=5)
        if q and not shown and MAP_RE.match(q):  # e.g. a map of a mounted game
            anyway.config(text=f"No installed map matches. Use “{q}” anyway", command=lambda: pick(q))
            anyway.grid(row=0, column=0, columnspan=columns, pady=20)
        info.config(text=f"{len(shown)} of {len(maps)} maps. Click one to choose it.")
        grid.update_idletasks()
        canvas.configure(scrollregion=(0, 0, grid.winfo_reqwidth(), grid.winfo_reqheight()))

    def resize(e) -> None:
        nonlocal columns
        tile = max((t.winfo_reqwidth() for _, t in tiles), default=180) + 10  # 10: grid padding
        new = max(1, e.width // tile)
        canvas.itemconfigure(item, width=e.width)
        if new != columns:
            columns = new
            layout()

    def scroll(units: int) -> None:
        if grid.winfo_reqheight() > canvas.winfo_height():
            canvas.yview_scroll(units, "units")

    def search(*_args) -> None:
        if columns:
            layout()
            canvas.yview_moveto(0)

    canvas.configure(yscrollincrement=40)
    canvas.bind("<Configure>", resize)
    query.trace_add("write", search)
    win.bind("<Button-4>", lambda _e: scroll(-2))
    win.bind("<Button-5>", lambda _e: scroll(2))
    win.bind("<MouseWheel>", lambda e: scroll(-2 if e.delta > 0 else 2))
    win.bind("<Prior>", lambda _e: canvas.yview_scroll(-1, "pages"))
    win.bind("<Next>", lambda _e: canvas.yview_scroll(1, "pages"))
    win.bind("<Escape>", lambda _e: win.destroy())
    box.focus_set()
    return win
