"""写 m4a 标签（mutagen）。"""
from __future__ import annotations

from pathlib import Path


def write_tags(path: str | Path, song: dict, album: dict | None, *, cover: bytes | None = None,
               cover_format: str = "jpg", lyrics: str = "", album_date: str = "full",
               playlist: dict | None = None, playlist_index: int = 0,
               extra: dict | None = None) -> None:
    from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

    a = song.get("attributes") or {}
    al = (album or {}).get("attributes") or {}
    mp4 = MP4(str(path))
    tags = mp4.tags if mp4.tags is not None else mp4.add_tags() or mp4.tags
    assert tags is not None

    def put(key: str, val) -> None:
        if val not in (None, "", [], 0):
            tags[key] = val if isinstance(val, list) else [val]

    put("\xa9nam", a.get("name"))
    put("\xa9ART", a.get("artistName"))
    put("\xa9alb", a.get("albumName") or al.get("name"))
    put("aART", al.get("artistName") or a.get("artistName"))
    put("\xa9wrt", a.get("composerName"))
    put("\xa9gen", (a.get("genreNames") or [""])[0])
    put("cprt", al.get("copyright"))
    date = a.get("releaseDate") or al.get("releaseDate") or ""
    if album_date == "year":
        date = date[:4]
    if album_date != "none":
        put("\xa9day", date)
    track_no = a.get("trackNumber") or 0
    track_total = al.get("trackCount") or 0
    if track_no:
        tags["trkn"] = [(int(track_no), int(track_total))]
    disc_no = a.get("discNumber") or 0
    if disc_no:
        disc_total = 0
        rel = ((album or {}).get("relationships") or {}).get("tracks") or {}
        if rel.get("data"):
            disc_total = max(((t.get("attributes") or {}).get("discNumber") or 1) for t in rel["data"])
        tags["disk"] = [(int(disc_no), int(disc_total or disc_no))]
    if al.get("isCompilation"):
        tags["cpil"] = True
    rating = a.get("contentRating")
    if rating == "explicit":
        tags["rtng"] = [1]
    elif rating == "clean":
        tags["rtng"] = [2]
    if lyrics:
        tags["\xa9lyr"] = [lyrics]
    if playlist:
        pa = playlist.get("attributes") or {}
        put("----:com.apple.iTunes:PLAYLIST", MP4FreeForm(str(pa.get("name", "")).encode()))
        if playlist_index:
            put("----:com.apple.iTunes:PLAYLIST_INDEX", MP4FreeForm(str(playlist_index).encode()))

    def ff(name: str, value) -> None:
        if value:
            tags[f"----:com.apple.iTunes:{name}"] = [MP4FreeForm(str(value).encode("utf-8"))]

    ff("ISRC", a.get("isrc"))
    ff("LABEL", al.get("recordLabel"))
    ff("UPC", al.get("upc"))
    ff("APPLE_MUSIC_ID", song.get("id"))
    for k, v in (extra or {}).items():
        ff(k, v)

    if cover:
        fmt = MP4Cover.FORMAT_PNG if cover_format == "png" else MP4Cover.FORMAT_JPEG
        tags["covr"] = [MP4Cover(cover, imageformat=fmt)]
    mp4.save()
