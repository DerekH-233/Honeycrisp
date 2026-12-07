"""Apple Music 目录 API 与链接解析（两个下载引擎共用）。"""
from amdl.apple.api import (  # noqa: F401
    AppleApiError,
    AppleMusicClient,
    artist_summary,
    artwork_url,
    collection_summary,
    motion_cover_url,
    track_summary,
)
from amdl.apple.urls import AppleLink, looks_like_link, parse_link  # noqa: F401
