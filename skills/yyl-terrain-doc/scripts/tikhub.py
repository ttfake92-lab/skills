#!/usr/bin/env python3
"""TikHub API client (yyl-terrain-doc 自带，源自 video-agent).

TikHub (https://api.tikhub.io) exposes one HTTP API over many social platforms.
This script wraps the endpoints this project uses — keyword search on X /
小红书 / 抖音 / TikTok / YouTube, single-item detail by URL, media download and
account status — behind one CLI with unified parameters and one normalized
result shape, so callers do not have to remember each platform's native
parameter names.

The script uses only Python's standard library. Raw provider payloads are always
kept next to the normalized output so the Agent can inspect fields this
normalizer does not cover.

Examples:
  python3 scripts/tikhub.py account
  python3 scripts/tikhub.py platforms

  python3 scripts/tikhub.py search \
    --platform douyin --query "AI 工具" --sort popular --period week --limit 20

  python3 scripts/tikhub.py search \
    --platform youtube --query "video agent" --sort latest \
    --json-out /tmp/yt.json

  python3 scripts/tikhub.py detail --url "https://v.douyin.com/L4FJNR3/"

  python3 scripts/tikhub.py download \
    --search-file /tmp/yt.json --index 0 --out /tmp/clip.mp4
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator


PROJECT_ROOT = Path.cwd()  # yyl-terrain-doc: ./.env 可选；Key 主要来自 ~/.config/yyl-terrain-doc/.env（keys.py）
DEFAULT_BASE_URL = "https://api.tikhub.io"
USER_AGENT = "video-agent/1.0"
REQUEST_TIMEOUT = 60
DOWNLOAD_TIMEOUT = 600
MAX_RETRIES = 2

PLATFORMS = ("x", "xiaohongshu", "douyin", "tiktok", "youtube")
PLATFORM_ALIASES = {
    "twitter": "x",
    "tweet": "x",
    "xhs": "xiaohongshu",
    "redbook": "xiaohongshu",
    "rednote": "xiaohongshu",
    "小红书": "xiaohongshu",
    "dy": "douyin",
    "抖音": "douyin",
    "tt": "tiktok",
    "yt": "youtube",
}

SORTS = ("relevance", "latest", "popular")
PERIODS = ("any", "hour", "day", "week", "month", "quarter", "half-year", "year")

# Endpoints verified against the TikHub OpenAPI schema (V5.3.2).
SEARCH_ENDPOINTS = {
    "x": ("GET", "/api/v1/twitter/web/fetch_search_timeline"),
    "xiaohongshu": ("GET", "/api/v1/xiaohongshu/app_v2/search_notes"),
    "douyin": ("POST", "/api/v1/douyin/search/fetch_video_search_v1"),
    "tiktok": ("GET", "/api/v1/tiktok/app/v3/fetch_video_search_result"),
    "youtube": ("GET", "/api/v1/youtube/web_v2/get_general_search_v2"),
}
DETAIL_ENDPOINTS = {
    "x": ("GET", "/api/v1/twitter/web/fetch_tweet_detail"),
    "xiaohongshu": ("GET", "/api/v1/xiaohongshu/web_v3/fetch_note_detail"),
    "douyin": ("GET", "/api/v1/hybrid/video_data"),
    "tiktok": ("GET", "/api/v1/hybrid/video_data"),
    "youtube": ("GET", "/api/v1/youtube/web_v2/get_video_info"),
}
ACCOUNT_ENDPOINT = "/api/v1/tikhub/user/get_user_info"
USAGE_ENDPOINT = "/api/v1/tikhub/user/get_user_daily_usage"

# Unified --sort / --period values mapped onto each platform's native parameter.
SORT_PARAMS: dict[str, dict[str, tuple[str, Any]]] = {
    "x": {"relevance": ("search_type", "Top"), "latest": ("search_type", "Latest")},
    "xiaohongshu": {
        "relevance": ("sort_type", "general"),
        "latest": ("sort_type", "time_descending"),
        "popular": ("sort_type", "popularity_descending"),
    },
    "douyin": {
        "relevance": ("sort_type", "0"),
        "popular": ("sort_type", "1"),
        "latest": ("sort_type", "2"),
    },
    "tiktok": {"relevance": ("sort_type", 0), "popular": ("sort_type", 1)},
    "youtube": {
        "relevance": ("sort_by", "relevance"),
        "latest": ("sort_by", "upload_date"),
        "popular": ("sort_by", "view_count"),
    },
}
PERIOD_PARAMS: dict[str, dict[str, tuple[str, Any] | None]] = {
    "x": {"any": None},
    "xiaohongshu": {
        "any": ("time_filter", "不限"),
        "day": ("time_filter", "一天内"),
        "week": ("time_filter", "一周内"),
        "half-year": ("time_filter", "半年内"),
    },
    "douyin": {
        "any": ("publish_time", "0"),
        "day": ("publish_time", "1"),
        "week": ("publish_time", "7"),
        "half-year": ("publish_time", "180"),
    },
    "tiktok": {
        "any": ("publish_time", 0),
        "day": ("publish_time", 1),
        "week": ("publish_time", 7),
        "month": ("publish_time", 30),
        "quarter": ("publish_time", 90),
        "half-year": ("publish_time", 180),
    },
    "youtube": {
        "any": None,
        "hour": ("upload_date", "last_hour"),
        "day": ("upload_date", "today"),
        "week": ("upload_date", "this_week"),
        "month": ("upload_date", "this_month"),
        "year": ("upload_date", "this_year"),
    },
}


class TikHubError(RuntimeError):
    """An actionable TikHub configuration, parameter or provider error."""


# ---------------------------------------------------------------- environment


def load_env(dotenv: Path = PROJECT_ROOT / ".env") -> None:
    """Load simple KEY=VALUE entries without overriding the process environment."""

    if not dotenv.exists():
        return
    for raw_line in dotenv.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value[:1] in {"'", '"'}:
            quote = value[0]
            closing = value.find(quote, 1)
            value = value[1:closing] if closing >= 0 else value[1:]
        else:
            # Support the inline comments already used by this project's .env.
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value


def base_url() -> str:
    return (os.getenv("TIKHUB_BASE_URL", "").strip() or DEFAULT_BASE_URL).rstrip("/")


def require_token() -> str:
    token = os.getenv("TIKHUB_API_KEY", "").strip()
    if not token:
        raise TikHubError(
            "缺少 TIKHUB_API_KEY，请先运行 python3 scripts/setup.py 填写 TikHub API Token"
            "（https://user.tikhub.io -> API Token）"
        )
    return token


def resolve_platform(value: str) -> str:
    platform = (value or "").strip().lower()
    platform = PLATFORM_ALIASES.get(platform, platform)
    if platform not in PLATFORMS:
        allowed = ", ".join(PLATFORMS)
        raise TikHubError(f"platform 必须是 {allowed} 之一，收到 {value!r}")
    return platform


# ------------------------------------------------------------------- requests


def _http_error_message(status: int, detail: str) -> str:
    known = {
        400: "请求参数不合法",
        401: "TIKHUB_API_KEY 无效或已过期，请到 TikHub 用户中心确认 Token",
        402: "TikHub 余额不足，请先充值",
        403: "无权限访问该端点（账户未开通或 Token 权限不足）",
        404: "端点不存在，TikHub 可能已调整路径，请核对 docs/tikhub.md",
        422: "参数校验失败，请检查平台专属参数",
        429: "触发 TikHub 限流，请降低频率后再试，不要立即重复请求",
    }
    prefix = known.get(status, "TikHub 请求失败")
    return f"{prefix}（HTTP {status}）: {detail}" if detail else f"{prefix}（HTTP {status}）"


def request_api(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call one TikHub endpoint and return the decoded JSON envelope."""

    token = require_token()
    url = f"{base_url()}{path}"
    if params:
        clean = {key: value for key, value in params.items() if value is not None and value != ""}
        if clean:
            url = f"{url}?{urllib.parse.urlencode(clean)}"
    data = None
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    attempt = 0
    while True:
        request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                raw = response.read()
            break
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:500] if error.fp else ""
            # Only rate limiting and server-side faults are worth retrying; a
            # bad parameter or an invalid token will fail identically forever.
            if error.code in {429, 500, 502, 503, 504} and attempt < MAX_RETRIES:
                attempt += 1
                time.sleep(2 ** attempt)
                continue
            raise TikHubError(_http_error_message(error.code, detail)) from None
        except urllib.error.URLError as error:
            if attempt < MAX_RETRIES:
                attempt += 1
                time.sleep(2 ** attempt)
                continue
            raise TikHubError(f"TikHub 网络请求失败: {error.reason}") from None

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TikHubError(f"TikHub 返回的 JSON 无法解析: {error}") from None
    if not isinstance(payload, dict):
        raise TikHubError("TikHub 返回的 JSON 不是对象")
    code = payload.get("code")
    if isinstance(code, int) and code >= 400:
        message = str(payload.get("message") or payload.get("detail") or "").strip()
        raise TikHubError(_http_error_message(code, message))
    return payload


def unwrap(payload: dict[str, Any]) -> Any:
    """Strip TikHub's ResponseModel envelope and return the provider data."""

    data = payload.get("data")
    return data if isinstance(data, (dict, list)) else payload


# ------------------------------------------------------------ value utilities


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    return str(value).strip()


def _number(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if not cleaned:
            return None
        value = cleaned
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _first_url(value: Any) -> str:
    """Pull the first usable URL out of a string, a dict or a url_list array."""

    if isinstance(value, str):
        return value.strip() if value.strip().startswith("http") else ""
    if isinstance(value, dict):
        for key in ("url_list", "urlList", "url", "src", "link", "master_url", "url_default"):
            found = _first_url(value.get(key))
            if found:
                return found
        return ""
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _first_url(item)
            if found:
                return found
    return ""


def _walk_dicts(node: Any) -> Iterator[dict[str, Any]]:
    """Breadth-first walk over every dict in a decoded JSON tree."""

    queue: deque[Any] = deque([node])
    while queue:
        current = queue.popleft()
        if isinstance(current, dict):
            yield current
            queue.extend(current.values())
        elif isinstance(current, list):
            queue.extend(current)


def _find_item_list(node: Any, predicate: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
    """Find the shallowest list whose entries look like result items.

    TikHub forwards each platform's own response shape, so the container key
    differs per endpoint and can change. Searching by item shape keeps the
    normalizer working when the wrapper key moves, and preserves ranking order.
    """

    queue: deque[Any] = deque([node])
    while queue:
        current = queue.popleft()
        if isinstance(current, dict):
            queue.extend(current.values())
        elif isinstance(current, list):
            matched = [item for item in current if isinstance(item, dict) and predicate(item)]
            if matched:
                return matched
            queue.extend(current)
    return []


def _deep_url(node: Any, keys: tuple[str, ...]) -> str:
    for current in _walk_dicts(node):
        for key in keys:
            if key in current:
                found = _first_url(current[key])
                if found:
                    return found
    return ""


def _iso_time(value: Any) -> str:
    """Normalize epoch seconds / milliseconds into an ISO-8601 UTC string."""

    seconds = _number(value)
    if not seconds:
        return _text(value)
    if seconds > 100_000_000_000:  # milliseconds
        seconds = seconds // 1000
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return _text(value)


def _author(name: Any = "", author_id: Any = "", url: str = "", followers: Any = None) -> dict[str, Any]:
    return {
        "name": _text(name),
        "id": _text(author_id),
        "url": url,
        "followers": _number(followers),
    }


def _stats(**kwargs: Any) -> dict[str, Any]:
    return {key: _number(value) for key, value in kwargs.items()}


def _item(
    *,
    platform: str,
    content_type: str,
    item_id: str,
    title: str = "",
    source_url: str = "",
    cover_url: str = "",
    media_url: str = "",
    duration: float | None = None,
    published_at: str = "",
    author: dict[str, Any] | None = None,
    stats: dict[str, Any] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "index": 0,
        "platform": platform,
        "contentType": content_type,
        "itemId": item_id,
        "title": title,
        "sourceUrl": source_url,
        "coverUrl": cover_url,
        "mediaUrl": media_url,
        "durationSeconds": duration,
        "publishedAt": published_at,
        "author": author or _author(),
        "stats": stats or {},
        "tags": tags or [],
    }


# ----------------------------------------------------------------- normalizers


def _aweme_tags(info: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    for entry in info.get("text_extra") or []:
        if isinstance(entry, dict):
            name = _text(entry.get("hashtag_name"))
            if name and name not in tags:
                tags.append(name)
    for entry in info.get("cha_list") or []:
        if isinstance(entry, dict):
            name = _text(entry.get("cha_name"))
            if name and name not in tags:
                tags.append(name)
    return tags


def normalize_aweme(platform: str, raw_item: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize one Douyin/TikTok aweme object (both share this shape)."""

    info = raw_item.get("aweme_info") if isinstance(raw_item.get("aweme_info"), dict) else raw_item
    item_id = _text(info.get("aweme_id")) or _text(info.get("id"))
    if not item_id:
        return None
    author = info.get("author") if isinstance(info.get("author"), dict) else {}
    video = info.get("video") if isinstance(info.get("video"), dict) else {}
    stats = info.get("statistics") if isinstance(info.get("statistics"), dict) else {}
    unique_id = _text(author.get("unique_id")) or _text(author.get("short_id"))
    sec_uid = _text(author.get("sec_uid"))

    if platform == "douyin":
        source_url = f"https://www.douyin.com/video/{item_id}"
        author_url = f"https://www.douyin.com/user/{sec_uid}" if sec_uid else ""
    else:
        source_url = (
            f"https://www.tiktok.com/@{unique_id}/video/{item_id}"
            if unique_id
            else f"https://www.tiktok.com/video/{item_id}"
        )
        author_url = f"https://www.tiktok.com/@{unique_id}" if unique_id else ""

    duration_ms = _number(video.get("duration")) or _number(info.get("duration"))
    return _item(
        platform=platform,
        content_type="video",
        item_id=item_id,
        title=_text(info.get("desc")) or _text(info.get("item_title")),
        source_url=source_url,
        cover_url=_first_url(video.get("cover") or video.get("origin_cover") or video.get("dynamic_cover")),
        media_url=_first_url(video.get("play_addr")) or _first_url(video.get("download_addr")),
        duration=round(duration_ms / 1000, 2) if duration_ms else None,
        published_at=_iso_time(info.get("create_time")),
        author=_author(
            author.get("nickname"),
            sec_uid or author.get("uid"),
            author_url,
            author.get("follower_count"),
        ),
        stats=_stats(
            plays=stats.get("play_count"),
            likes=stats.get("digg_count"),
            comments=stats.get("comment_count"),
            shares=stats.get("share_count"),
            collects=stats.get("collect_count"),
        ),
        tags=_aweme_tags(info),
    )


def normalize_xiaohongshu(raw_item: dict[str, Any]) -> dict[str, Any] | None:
    card = raw_item.get("note_card") or raw_item.get("note") or raw_item
    if not isinstance(card, dict):
        card = raw_item
    item_id = (
        _text(raw_item.get("note_id"))
        or _text(card.get("note_id"))
        or _text(raw_item.get("id"))
        or _text(card.get("id"))
    )
    if not item_id:
        return None
    token = _text(raw_item.get("xsec_token")) or _text(card.get("xsec_token"))
    user = card.get("user") if isinstance(card.get("user"), dict) else raw_item.get("user") or {}
    interact = card.get("interact_info") if isinstance(card.get("interact_info"), dict) else {}
    note_type = _text(card.get("type")) or _text(raw_item.get("type"))
    user_id = _text(user.get("user_id")) or _text(user.get("userid")) or _text(user.get("id"))

    source_url = f"https://www.xiaohongshu.com/explore/{item_id}"
    if token:
        source_url += f"?xsec_token={urllib.parse.quote(token)}"
    is_video = "video" in note_type or "视频" in note_type or isinstance(card.get("video"), dict)
    return _item(
        platform="xiaohongshu",
        content_type="video" if is_video else "note",
        item_id=item_id,
        title=_text(card.get("display_title")) or _text(card.get("title")) or _text(card.get("desc")),
        source_url=source_url,
        cover_url=_first_url(card.get("cover") or card.get("image_list") or card.get("images_list")),
        media_url=_deep_url(card.get("video") or {}, ("master_url", "backup_urls", "url", "play_url")),
        duration=_number((card.get("video") or {}).get("duration")) if isinstance(card.get("video"), dict) else None,
        published_at=_iso_time(card.get("time") or raw_item.get("time") or card.get("create_time")),
        author=_author(
            user.get("nickname") or user.get("nick_name"),
            user_id,
            f"https://www.xiaohongshu.com/user/profile/{user_id}" if user_id else "",
            user.get("fans"),
        ),
        stats=_stats(
            likes=interact.get("liked_count"),
            comments=interact.get("comment_count"),
            collects=interact.get("collected_count"),
            shares=interact.get("share_count"),
        ),
    )


def _twitter_media_entries(raw_item: dict[str, Any], legacy: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect photo/video objects from GraphQL tweets and TikHub's flattened timeline."""

    entries: list[dict[str, Any]] = []
    media_block = raw_item.get("media")
    if isinstance(media_block, dict):
        for kind in ("video", "animated_gif", "photo"):
            value = media_block.get(kind)
            if not isinstance(value, list):
                continue
            for item in value:
                if not isinstance(item, dict):
                    continue
                tagged = dict(item)
                tagged.setdefault("type", "photo" if kind == "photo" else "video")
                entries.append(tagged)
    elif isinstance(media_block, list):
        entries.extend(item for item in media_block if isinstance(item, dict))

    entities = legacy.get("extended_entities") or legacy.get("entities") or {}
    if isinstance(entities, dict):
        for media in entities.get("media") or []:
            if isinstance(media, dict):
                entries.append(media)
    return entries


def _twitter_video_variants(media: dict[str, Any]) -> list[dict[str, Any]]:
    variants = media.get("variants")
    if not isinstance(variants, list):
        variants = ((media.get("video_info") or {}).get("variants")) or []
    return [variant for variant in variants if isinstance(variant, dict)]


def _twitter_media_url(raw_item: dict[str, Any], legacy: dict[str, Any]) -> tuple[str, str, float | None]:
    """Return (playable media URL, cover/thumbnail URL, duration seconds)."""

    best_url = ""
    best_bitrate = -1
    cover_url = ""
    duration: float | None = None
    for media in _twitter_media_entries(raw_item, legacy):
        cover_url = cover_url or _first_url(media.get("media_url_https"))
        duration_ms = _number(media.get("duration")) or _number(
            (media.get("video_info") or {}).get("duration_millis")
        )
        if duration is None and duration_ms:
            duration = round(duration_ms / 1000, 2)
        for variant in _twitter_video_variants(media):
            if variant.get("content_type") != "video/mp4":
                continue
            bitrate = _number(variant.get("bitrate")) or 0
            url = _first_url(variant.get("url"))
            if url and bitrate > best_bitrate:
                best_url, best_bitrate = url, bitrate
        if not best_url:
            best_url = _first_url(media.get("media_url_https"))
    return best_url, cover_url, duration


def _is_tweet_item(item: dict[str, Any]) -> bool:
    if _text(item.get("tweet_id")) and (_text(item.get("text")) or _text(item.get("full_text"))):
        return True
    legacy = item.get("legacy")
    if isinstance(legacy, dict) and (_text(legacy.get("full_text")) or _text(legacy.get("text"))):
        return True
    return False


def normalize_tweet(raw_item: dict[str, Any]) -> dict[str, Any] | None:
    legacy = raw_item.get("legacy") if isinstance(raw_item.get("legacy"), dict) else raw_item
    item_id = (
        _text(legacy.get("id_str"))
        or _text(raw_item.get("tweet_id"))
        or _text(raw_item.get("rest_id"))
        or _text(raw_item.get("id_str"))
    )
    text = _text(legacy.get("full_text")) or _text(legacy.get("text")) or _text(raw_item.get("text"))
    if not item_id or not text:
        return None
    user_info = raw_item.get("user_info") if isinstance(raw_item.get("user_info"), dict) else {}
    user_legacy: dict[str, Any] = dict(user_info)
    for node in _walk_dicts(raw_item.get("core") or raw_item.get("user_results") or {}):
        if _text(node.get("screen_name")):
            user_legacy = node
            break
    screen_name = (
        _text(raw_item.get("screen_name"))
        or _text(user_legacy.get("screen_name"))
        or _text(legacy.get("screen_name"))
    )
    media_url, cover_url, duration = _twitter_media_url(raw_item, legacy)
    views = raw_item.get("views")
    view_count = views.get("count") if isinstance(views, dict) else views
    return _item(
        platform="x",
        content_type="tweet",
        item_id=item_id,
        title=text,
        source_url=(
            f"https://x.com/{screen_name}/status/{item_id}"
            if screen_name
            else f"https://x.com/i/status/{item_id}"
        ),
        cover_url=cover_url,
        media_url=media_url,
        duration=duration,
        published_at=_text(legacy.get("created_at") or raw_item.get("created_at")),
        author=_author(
            user_legacy.get("name") or raw_item.get("name"),
            screen_name,
            f"https://x.com/{screen_name}" if screen_name else "",
            user_legacy.get("followers_count"),
        ),
        stats=_stats(
            likes=legacy.get("favorite_count") or raw_item.get("favorites"),
            comments=legacy.get("reply_count") or raw_item.get("replies"),
            shares=legacy.get("retweet_count") or raw_item.get("retweets"),
            quotes=legacy.get("quote_count") or raw_item.get("quotes"),
            plays=legacy.get("view_count") or view_count,
        ),
        tags=[
            _text(tag.get("text"))
            for tag in ((legacy.get("entities") or raw_item.get("entities") or {}).get("hashtags") or [])
            if isinstance(tag, dict) and _text(tag.get("text"))
        ],
    )


def _duration_seconds(value: Any) -> float | None:
    """Accept both a numeric duration and YouTube's mm:ss / hh:mm:ss label."""

    numeric = _number(value)
    if numeric is not None and not (isinstance(value, str) and ":" in value):
        return float(numeric)
    if isinstance(value, str) and ":" in value:
        parts = value.strip().split(":")
        try:
            numbers = [int(part) for part in parts]
        except ValueError:
            return None
        total = 0
        for number in numbers:
            total = total * 60 + number
        return float(total)
    return None


def normalize_youtube(raw_item: dict[str, Any]) -> dict[str, Any] | None:
    item_id = (
        _text(raw_item.get("videoId"))
        or _text(raw_item.get("video_id"))
        or _text(raw_item.get("id"))
    )
    if not item_id:
        return None
    channel = raw_item.get("channel") or raw_item.get("author") or raw_item.get("owner") or {}
    if not isinstance(channel, dict):
        channel = {"name": channel}
    channel_id = _text(channel.get("channelId") or channel.get("id") or raw_item.get("channelId"))
    return _item(
        platform="youtube",
        content_type="video",
        item_id=item_id,
        title=_text(raw_item.get("title")),
        source_url=f"https://www.youtube.com/watch?v={item_id}",
        cover_url=_first_url(raw_item.get("thumbnails") or raw_item.get("thumbnail")),
        # YouTube stream URLs are not part of the search response; use the
        # detail command, or TikHub's get_video_streams endpoint, for playback.
        media_url="",
        duration=_duration_seconds(raw_item.get("duration") or raw_item.get("lengthSeconds")),
        published_at=_text(raw_item.get("publishedTime") or raw_item.get("published_time") or raw_item.get("publishDate")),
        author=_author(
            channel.get("name") or channel.get("title") or raw_item.get("channelName"),
            channel_id,
            f"https://www.youtube.com/channel/{channel_id}" if channel_id else "",
            channel.get("subscribers") or channel.get("subscriberCount"),
        ),
        stats=_stats(
            plays=raw_item.get("viewCount") or raw_item.get("views") or raw_item.get("view_count"),
            likes=raw_item.get("likeCount") or raw_item.get("likes"),
            comments=raw_item.get("commentCount"),
        ),
    )


def normalize_results(platform: str, data: Any) -> list[dict[str, Any]]:
    """Turn one platform payload into this script's unified result items."""

    if platform in {"douyin", "tiktok"}:
        raw_items = _find_item_list(
            data, lambda item: bool(item.get("aweme_id") or isinstance(item.get("aweme_info"), dict))
        )
        normalized = [normalize_aweme(platform, item) for item in raw_items]
    elif platform == "xiaohongshu":
        raw_items = _find_item_list(
            data,
            lambda item: bool(
                isinstance(item.get("note_card"), dict)
                or isinstance(item.get("note"), dict)
                or (item.get("note_id") and not item.get("comment_id"))
            ),
        )
        normalized = [normalize_xiaohongshu(item) for item in raw_items]
    elif platform == "x":
        # Current TikHub X search returns a flat `timeline` list. Older GraphQL
        # envelopes nest `legacy.full_text`; keep both so either shape works.
        raw_items = _find_item_list(data, _is_tweet_item)
        if not raw_items:
            raw_items = [
                node
                for node in _walk_dicts(data)
                if isinstance(node.get("legacy"), dict)
                and _text(node["legacy"].get("full_text") or node["legacy"].get("text"))
            ]
        normalized = [normalize_tweet(item) for item in raw_items]
    else:
        raw_items = []
        if isinstance(data, dict):
            for key in ("videos", "shorts", "results", "items"):
                value = data.get(key)
                if isinstance(value, list):
                    raw_items.extend(entry for entry in value if isinstance(entry, dict))
        if not raw_items:
            raw_items = _find_item_list(
                data, lambda item: bool(item.get("videoId") or item.get("video_id"))
            )
        normalized = [normalize_youtube(item) for item in raw_items]

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in normalized:
        if entry is None or entry["itemId"] in seen:
            continue
        seen.add(entry["itemId"])
        entry["index"] = len(results)
        results.append(entry)
    return results


def extract_pagination(platform: str, data: Any, page: int) -> dict[str, Any]:
    """Return the values a caller must pass back to fetch the next page."""

    top = data if isinstance(data, dict) else {}
    nested = top.get("data") if isinstance(top.get("data"), dict) else {}

    def pick(*keys: str) -> Any:
        for source in (top, nested):
            for key in keys:
                if source.get(key) not in (None, "", 0):
                    return source[key]
        return None

    if platform == "x":
        cursor = pick("cursor", "next_cursor", "max_cursor")
        return {"nextCursor": _text(cursor)}
    if platform == "xiaohongshu":
        return {
            "nextCursor": str(page + 1),
            "searchId": _text(pick("search_id", "searchId")),
            "searchSessionId": _text(pick("search_session_id", "searchSessionId")),
        }
    if platform == "douyin":
        return {
            "nextCursor": _text(pick("cursor", "offset")),
            "searchId": _text(pick("search_id", "searchId", "log_pb")),
            "backtrace": _text(pick("backtrace")),
        }
    if platform == "tiktok":
        return {"nextCursor": _text(pick("cursor", "offset"))}
    return {"nextCursor": _text(pick("continuation_token", "continuationToken"))}


# --------------------------------------------------------------------- search


def _mapped_param(
    table: dict[str, dict[str, Any]],
    platform: str,
    value: str,
    label: str,
) -> tuple[str, Any] | None:
    supported = table[platform]
    if value not in supported:
        allowed = ", ".join(sorted(supported))
        raise TikHubError(f"{platform} 不支持 --{label} {value}；该平台可用值：{allowed}")
    return supported[value]


def parse_extra(pairs: list[str] | None) -> dict[str, Any]:
    """Parse --param key=value escape-hatch arguments."""

    extra: dict[str, Any] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise TikHubError(f"--param 必须是 key=value 形式，收到 {pair!r}")
        key, value = pair.split("=", 1)
        key = key.strip()
        if not key:
            raise TikHubError("--param 的 key 不能为空")
        extra[key] = value.strip()
    return extra


def build_search_request(
    platform: str,
    query: str,
    *,
    sort: str = "relevance",
    period: str = "any",
    limit: int = 20,
    cursor: str = "",
    region: str = "",
    extra: dict[str, Any] | None = None,
) -> tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]:
    """Build one platform's native search request from unified parameters.

    Returns (method, path, params, body).
    """

    if not query.strip():
        raise TikHubError("搜索 query 不能为空")
    if limit < 1 or limit > 100:
        raise TikHubError("--limit 必须在 1 到 100 之间")
    if sort not in SORTS:
        raise TikHubError(f"--sort 必须是 {', '.join(SORTS)} 之一")
    if period not in PERIODS:
        raise TikHubError(f"--period 必须是 {', '.join(PERIODS)} 之一")

    method, path = SEARCH_ENDPOINTS[platform]
    sort_param = _mapped_param(SORT_PARAMS, platform, sort, "sort")
    period_param = _mapped_param(PERIOD_PARAMS, platform, period, "period")
    fields: dict[str, Any] = {}
    if sort_param:
        fields[sort_param[0]] = sort_param[1]
    if period_param:
        fields[period_param[0]] = period_param[1]

    if platform == "x":
        fields.update({"keyword": query, "cursor": cursor or None})
    elif platform == "xiaohongshu":
        page = _number(cursor) or 1
        if page < 1:
            raise TikHubError("小红书的 --cursor 是页码，必须 >= 1")
        fields.update({"keyword": query, "page": page})
    elif platform == "douyin":
        fields.update({"keyword": query, "cursor": _number(cursor) or 0, "content_type": "1"})
    elif platform == "tiktok":
        fields.update(
            {
                "keyword": query,
                "offset": _number(cursor) or 0,
                "count": limit,
                "region": (region or os.getenv("TIKHUB_DEFAULT_REGION", "").strip() or "US").upper(),
            }
        )
    else:
        fields.update({"keyword": query, "continuation_token": cursor or None})

    fields.update(extra or {})
    if method == "POST":
        return method, path, None, fields
    return method, path, fields, None


def search(
    platform: str,
    query: str,
    *,
    sort: str = "relevance",
    period: str = "any",
    limit: int = 20,
    cursor: str = "",
    region: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Search one platform and return normalized results plus the raw payload."""

    method, path, params, body = build_search_request(
        platform,
        query,
        sort=sort,
        period=period,
        limit=limit,
        cursor=cursor,
        region=region,
        extra=extra,
    )
    envelope = request_api(method, path, params=params, body=body)
    data = unwrap(envelope)
    results = normalize_results(platform, data)[:limit]
    page = _number(cursor) or 1 if platform == "xiaohongshu" else 1
    return {
        "schemaVersion": 1,
        "source": "tikhub",
        "platform": platform,
        "query": query,
        "sort": sort,
        "period": period,
        "limit": limit,
        "endpoint": path,
        "requestParams": {key: value for key, value in (params or body or {}).items()},
        "searchedAt": datetime.now(timezone.utc).isoformat(),
        "pagination": extract_pagination(platform, data, page),
        "results": results,
        "raw": envelope,
    }


# --------------------------------------------------------------------- detail


def _host_matches(host: str, *domains: str) -> bool:
    """Exact host or true subdomain match; endswith() alone matches matrix.com for x.com."""

    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def parse_item_url(url: str) -> tuple[str, dict[str, str]]:
    """Map a shared post URL onto (platform, detail parameters)."""

    cleaned = _text(url)
    if not cleaned.startswith("http"):
        raise TikHubError("--url 必须是完整的 https 链接")
    parsed = urllib.parse.urlparse(cleaned)
    host = (parsed.hostname or "").lower().rstrip(".")
    path_parts = [part for part in parsed.path.split("/") if part]
    query = urllib.parse.parse_qs(parsed.query)

    if _host_matches(host, "douyin.com", "iesdouyin.com", "amemv.com"):
        return "douyin", {"url": cleaned}
    if _host_matches(host, "tiktok.com"):
        return "tiktok", {"url": cleaned}
    if _host_matches(host, "youtube.com", "youtu.be"):
        video_id = ""
        if _host_matches(host, "youtu.be"):
            video_id = path_parts[0] if path_parts else ""
        elif "shorts" in path_parts or "embed" in path_parts or "live" in path_parts:
            video_id = path_parts[-1]
        else:
            video_id = (query.get("v") or [""])[0]
        if not video_id:
            raise TikHubError("无法从 YouTube 链接中解析 video_id")
        return "youtube", {"video_id": video_id}
    if _host_matches(host, "x.com", "twitter.com"):
        if "status" in path_parts:
            tweet_id = path_parts[path_parts.index("status") + 1] if len(path_parts) > path_parts.index("status") + 1 else ""
        else:
            tweet_id = path_parts[-1] if path_parts else ""
        tweet_id = tweet_id.split("?")[0]
        if not tweet_id.isdigit():
            raise TikHubError("无法从 X 链接中解析 tweet_id")
        return "x", {"tweet_id": tweet_id}
    if _host_matches(host, "xiaohongshu.com", "xhslink.com"):
        if _host_matches(host, "xhslink.com"):
            raise TikHubError(
                "小红书短链需要先在浏览器打开取得完整 explore 链接（含 xsec_token）再传入"
            )
        note_id = path_parts[-1] if path_parts else ""
        token = (query.get("xsec_token") or [""])[0]
        if not note_id:
            raise TikHubError("无法从小红书链接中解析 note_id")
        if not token:
            raise TikHubError("小红书详情需要 xsec_token，请使用带 xsec_token 的分享链接")
        return "xiaohongshu", {"note_id": note_id, "xsec_token": token}
    raise TikHubError(f"暂不支持该站点的链接解析: {host or url}")


def detail(url: str, *, language: str = "", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    platform, params = parse_item_url(url)
    method, path = DETAIL_ENDPOINTS[platform]
    if platform == "youtube":
        params["language_code"] = language or os.getenv("TIKHUB_DEFAULT_LANGUAGE", "").strip() or "zh-CN"
        params["need_format"] = "true"
    params.update(extra or {})
    envelope = request_api(method, path, params=params)
    data = unwrap(envelope)
    results = normalize_results(platform, data)
    return {
        "schemaVersion": 1,
        "source": "tikhub",
        "platform": platform,
        "url": url,
        "endpoint": path,
        "requestParams": params,
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
        "item": results[0] if results else None,
        "raw": envelope,
    }


# -------------------------------------------------------------------- account


def account() -> dict[str, Any]:
    envelope = request_api("GET", ACCOUNT_ENDPOINT)
    nested = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
    info = {**nested, **{k: v for k, v in envelope.items() if k != "data"}}
    try:
        usage: Any = unwrap(request_api("GET", USAGE_ENDPOINT))
    except TikHubError as error:
        usage = {"error": str(error)}
    key_data = info.get("api_key_data") if isinstance(info.get("api_key_data"), dict) else {}
    return {
        "ok": True,
        "baseUrl": base_url(),
        "email": _text(info.get("email")),
        "balance": info.get("balance"),
        "accountStatus": _text(info.get("account_status") or info.get("status")),
        "apiKeyName": _text(key_data.get("api_key_name")),
        "apiKeyStatus": _text(key_data.get("api_key_status_name") or key_data.get("api_key_status")),
        "dailyUsage": usage,
    }


def capabilities() -> dict[str, Any]:
    return {
        "platforms": {
            platform: {
                "aliases": sorted(alias for alias, target in PLATFORM_ALIASES.items() if target == platform),
                "searchEndpoint": SEARCH_ENDPOINTS[platform][1],
                "detailEndpoint": DETAIL_ENDPOINTS[platform][1],
                "sort": sorted(SORT_PARAMS[platform]),
                "period": sorted(PERIOD_PARAMS[platform]),
                "cursorMeaning": {
                    "x": "cursor 字符串",
                    "xiaohongshu": "页码，从 1 开始",
                    "douyin": "cursor 偏移量",
                    "tiktok": "offset 偏移量",
                    "youtube": "continuation_token",
                }[platform],
                "mediaUrlInSearch": platform != "youtube",
            }
            for platform in PLATFORMS
        }
    }


# ------------------------------------------------------------------ downloads


def download_media(url: str, out_path: Path) -> dict[str, Any]:
    """Download one media URL returned by a TikHub result."""

    if not _text(url).startswith("https://"):
        raise TikHubError("媒体地址必须是 HTTPS")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0
    temp_path: Path | None = None
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            with tempfile.NamedTemporaryFile(
                prefix=f".{out_path.name}.", suffix=".part", dir=out_path.parent, delete=False
            ) as handle:
                temp_path = Path(handle.name)
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
        if written == 0:
            raise TikHubError("下载结果为空")
        temp_path.replace(out_path)
        temp_path = None
    except urllib.error.HTTPError as error:
        detail_text = error.read().decode("utf-8", errors="replace")[:300] if error.fp else ""
        raise TikHubError(f"媒体下载失败 HTTP {error.code}: {detail_text}") from None
    except urllib.error.URLError as error:
        raise TikHubError(f"媒体下载网络失败: {error.reason}") from None
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()
    return {
        "ok": True,
        "url": url,
        "localPath": str(out_path),
        "bytes": written,
        "sha256": digest.hexdigest(),
        "downloadedAt": datetime.now(timezone.utc).isoformat(),
    }


def media_url_from_search_file(search_file: Path, index: int) -> tuple[str, dict[str, Any]]:
    try:
        payload = json.loads(search_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise TikHubError(f"无法读取结果文件: {error}") from None
    if not isinstance(payload, dict):
        raise TikHubError("结果文件的根节点必须是对象")
    results = payload.get("results")
    if not isinstance(results, list):
        # detail output keeps its single normalized entry under "item".
        results = [payload["item"]] if isinstance(payload.get("item"), dict) else []
    try:
        item = results[index]
    except IndexError:
        raise TikHubError(f"index {index} 超出结果范围（共 {len(results)} 条）") from None
    if not isinstance(item, dict):
        raise TikHubError("search 结果候选必须是对象")
    url = _text(item.get("mediaUrl"))
    if not url:
        raise TikHubError(
            f"该候选没有 mediaUrl（platform={item.get('platform')}）；"
            " YouTube 搜索结果不含播放地址，请改用 detail 或 TikHub 的 get_video_streams 端点"
        )
    return url, item


# ------------------------------------------------------------------------ I/O


def write_json(payload: dict[str, Any], out_path: Path) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")


def emit(payload: dict[str, Any], out_path: Path | None, raw_out: Path | None) -> None:
    """Write the normalized payload, keeping the raw provider payload separate."""

    raw = payload.pop("raw", None)
    if out_path:
        raw_path = raw_out or out_path.with_suffix(".raw.json")
        if raw is not None:
            write_json(raw if isinstance(raw, dict) else {"raw": raw}, raw_path)
            payload["rawFile"] = str(raw_path)
        write_json(payload, out_path)
        print(json.dumps({k: v for k, v in payload.items() if k != "results"}, ensure_ascii=False))
    else:
        if raw_out is not None and raw is not None:
            write_json(raw if isinstance(raw, dict) else {"raw": raw}, raw_out)
            payload["rawFile"] = str(raw_out)
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="TikHub API 客户端：X / 小红书 / 抖音 / TikTok / YouTube 搜索、详情与媒体下载"
    )
    ap.add_argument("--dotenv", type=Path, default=PROJECT_ROOT / ".env", help=".env 路径")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("account", help="查看 TikHub 账户、余额与当日用量")
    sub.add_parser("platforms", help="打印各平台支持的排序、时间筛选与游标语义")

    search_parser = sub.add_parser("search", help="按关键词搜索单个平台")
    search_parser.add_argument("--platform", required=True, help=f"{', '.join(PLATFORMS)}（支持别名）")
    search_parser.add_argument("--query", required=True)
    search_parser.add_argument("--sort", default="relevance", choices=list(SORTS))
    search_parser.add_argument("--period", default="any", choices=list(PERIODS))
    search_parser.add_argument("--limit", type=int, default=20)
    search_parser.add_argument("--cursor", default="", help="翻页游标，语义见 platforms 子命令")
    search_parser.add_argument("--region", default="", help="仅 TikTok：ISO 3166-1 alpha-2 地区码")
    search_parser.add_argument("--param", action="append", help="透传平台原生参数，key=value，可重复")
    search_parser.add_argument("--json-out", type=Path, help="归一化结果落盘路径")
    search_parser.add_argument("--raw-out", type=Path, help="原始响应落盘路径（默认与 json-out 同名 .raw.json）")

    detail_parser = sub.add_parser("detail", help="按分享链接获取单条内容详情")
    detail_parser.add_argument("--url", required=True)
    detail_parser.add_argument("--language", default="", help="仅 YouTube：language_code")
    detail_parser.add_argument("--param", action="append", help="透传平台原生参数，key=value，可重复")
    detail_parser.add_argument("--json-out", type=Path)
    detail_parser.add_argument("--raw-out", type=Path)

    download_parser = sub.add_parser("download", help="下载结果中的媒体地址")
    source = download_parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="直接下载该媒体地址")
    source.add_argument("--search-file", type=Path, help="从 search/detail 结果文件中取 mediaUrl")
    download_parser.add_argument("--index", type=int, default=0, help="配合 --search-file 使用")
    download_parser.add_argument("--out", type=Path, required=True)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    load_env(args.dotenv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import keys as _keys  # noqa: E402
    _keys.export_to_environ()
    try:
        if args.command == "platforms":
            print(json.dumps(capabilities(), ensure_ascii=False, indent=2))
        elif args.command == "account":
            print(json.dumps(account(), ensure_ascii=False, indent=2))
        elif args.command == "search":
            payload = search(
                resolve_platform(args.platform),
                args.query,
                sort=args.sort,
                period=args.period,
                limit=args.limit,
                cursor=args.cursor,
                region=args.region,
                extra=parse_extra(args.param),
            )
            emit(payload, args.json_out, args.raw_out)
        elif args.command == "detail":
            payload = detail(args.url, language=args.language, extra=parse_extra(args.param))
            emit(payload, args.json_out, args.raw_out)
        else:
            if args.url:
                url = args.url
            else:
                url, _ = media_url_from_search_file(args.search_file, args.index)
            print(json.dumps(download_media(url, args.out), ensure_ascii=False))
        return 0
    except TikHubError as error:
        print(f"[tikhub] {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
