#!/usr/bin/env python3
"""Search and download auditable stock media for the video-agent B-roll stage.

The script intentionally uses only Python's standard library. Search results are
saved before an asset is downloaded so the Agent can inspect candidates and make
the semantic and people-free decision explicitly.

Examples:
  python3 scripts/stock_media.py search \
    --type video --query "close up machine" \
    --json-out tasks/<slug>/project/stock-search/broll-001.json

  python3 scripts/stock_media.py download \
    --search-file tasks/<slug>/project/stock-search/broll-001.json \
    --index 0 --out tasks/<slug>/assets/video/b-roll/broll-001.mp4 \
    --manifest tasks/<slug>/project/b-roll-manifest.json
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path.cwd()  # yyl-terrain-doc: ./.env 可选；Key 主要来自 ~/.config/yyl-terrain-doc/.env（keys.py）
PEXELS_API = "https://api.pexels.com/v1"
UNSPLASH_API = "https://api.unsplash.com"
PIXABAY_API = "https://pixabay.com/api"
PEXELS_LICENSE = "https://www.pexels.com/license/"
UNSPLASH_LICENSE = "https://unsplash.com/license"
PIXABAY_LICENSE = "https://pixabay.com/service/license-summary/"
USER_AGENT = "video-agent/1.0"
PROVIDERS = {"pexels", "unsplash", "pixabay"}
MEDIA_TYPES = {"video", "image"}
ORIENTATIONS = {"landscape", "portrait", "square"}
SEARCH_CACHE_SECONDS = 24 * 60 * 60
PER_PAGE_RANGES = {
    "pexels": (1, 80),
    "unsplash": (1, 30),
    "pixabay": (3, 200),
}
SOURCE_HOSTS = {
    "pexels": {"pexels.com", "www.pexels.com"},
    "unsplash": {"unsplash.com", "www.unsplash.com"},
    "pixabay": {"pixabay.com", "www.pixabay.com"},
}
MEDIA_HOSTS = {
    # Pexels video responses can return Vimeo progressive URLs as well as the
    # first-party videos.pexels.com CDN URLs.
    "pexels": {"images.pexels.com", "videos.pexels.com", "player.vimeo.com"},
    "unsplash": {"images.unsplash.com", "plus.unsplash.com"},
    "pixabay": {"pixabay.com", "www.pixabay.com", "cdn.pixabay.com"},
}
UNSPLASH_API_HOSTS = {"api.unsplash.com"}


class StockMediaError(RuntimeError):
    """An actionable stock-media configuration or provider error."""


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


def configured_key(provider: str) -> str:
    key_name = {
        "pexels": "PEXELS_API_KEY",
        "unsplash": "UNSPLASH_ACCESS_KEY",
        "pixabay": "PIXABAY_API_KEY",
    }[provider]
    key = os.getenv(key_name, "").strip()
    if provider == "pixabay" and not key:
        # Keep the old generic placeholder usable for existing local .env files.
        key = os.getenv("STOCK_API_KEY", "").strip()
    return key


def require_key(provider: str) -> str:
    key_name = {
        "pexels": "PEXELS_API_KEY",
        "unsplash": "UNSPLASH_ACCESS_KEY",
        "pixabay": "PIXABAY_API_KEY",
    }[provider]
    key = configured_key(provider)
    if not key:
        compatibility = "（旧版也可暂时填 STOCK_API_KEY）" if provider == "pixabay" else ""
        raise StockMediaError(
            f"缺少 {key_name}{compatibility}，请先运行 python3 scripts/setup.py --pexels 填写对应平台 API Key；"
            " 不会静默切换到其他素材源"
        )
    return key


def _requested_provider(requested: str) -> str:
    return (requested or os.getenv("STOCK_PROVIDER", "auto")).strip().lower() or "auto"


def _validate_orientation_support(provider: str, media_type: str, orientation: str | None) -> None:
    if provider != "pixabay" or not orientation:
        return
    if media_type == "video":
        raise StockMediaError("Pixabay 视频 API 不支持 orientation；请改用 Pexels，或省略方向筛选")
    if orientation == "square":
        raise StockMediaError("Pixabay 图片 API 不支持 square orientation；请改用 Pexels/Unsplash，或省略方向筛选")


def provider_candidates(requested: str, media_type: str, orientation: str | None = None) -> tuple[str, ...]:
    if media_type not in MEDIA_TYPES:
        raise StockMediaError(f"media type 必须是 video 或 image，收到 {media_type!r}")
    if orientation and orientation not in ORIENTATIONS:
        raise StockMediaError(f"orientation 必须是 {', '.join(sorted(ORIENTATIONS))} 之一")
    provider = _requested_provider(requested)
    if provider == "auto":
        # auto only tries explicitly configured official providers. Pixabay has
        # no orientation filter for videos and no square filter for images.
        candidates = ("pexels", "pixabay") if media_type == "video" else ("unsplash", "pexels", "pixabay")
        candidates = tuple(
            candidate
            for candidate in candidates
            if not (candidate == "pixabay" and (media_type == "video" and orientation or orientation == "square"))
        )
        configured = tuple(candidate for candidate in candidates if configured_key(candidate))
        return configured or candidates[:1]
    if provider not in PROVIDERS:
        allowed = ", ".join(sorted(PROVIDERS | {"auto"}))
        raise StockMediaError(f"STOCK_PROVIDER 必须是 {allowed} 之一，收到 {provider!r}")
    if provider == "unsplash" and media_type == "video":
        raise StockMediaError("Unsplash API 只搜索图片；视频 B-roll 请使用 Pexels 或 Pixabay")
    _validate_orientation_support(provider, media_type, orientation)
    return (provider,)


def choose_provider(requested: str, media_type: str, orientation: str | None = None) -> str:
    candidates = provider_candidates(requested, media_type, orientation)
    if not candidates:
        raise StockMediaError("没有已配置且支持当前媒体类型与方向筛选的素材平台")
    return candidates[0]


def request_json(url: str, *, headers: dict[str, str], params: dict[str, Any] | None = None) -> dict[str, Any]:
    if params:
        url = f"{url}?{urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:500] if error.fp else ""
        raise StockMediaError(f"素材平台请求失败 HTTP {error.code}: {detail}") from None
    except urllib.error.URLError as error:
        raise StockMediaError(f"素材平台网络请求失败: {error.reason}") from None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StockMediaError(f"素材平台返回的 JSON 无法解析: {error}") from None
    if not isinstance(payload, dict):
        raise StockMediaError("素材平台返回的 JSON 不是对象")
    return payload


def _creator(name: Any, url: Any = "") -> dict[str, str]:
    return {"name": str(name or "未知作者").strip(), "url": str(url or "").strip()}


def _pexels_video_file(files: list[dict[str, Any]]) -> dict[str, Any]:
    usable = [item for item in files if item.get("link") and item.get("file_type") == "video/mp4"]
    if not usable:
        usable = [item for item in files if item.get("link")]
    if not usable:
        raise StockMediaError("Pexels 结果没有可下载的视频文件")
    hd = [item for item in usable if item.get("quality") == "hd"] or usable
    return max(hd, key=lambda item: int(item.get("width") or 0) * int(item.get("height") or 0))


def search_pexels(query: str, media_type: str, page: int, per_page: int, orientation: str | None) -> dict[str, Any]:
    key = require_key("pexels")
    if media_type == "video":
        endpoint = f"{PEXELS_API}/videos/search"
        result_key = "videos"
    else:
        endpoint = f"{PEXELS_API}/search"
        result_key = "photos"
    raw = request_json(
        endpoint,
        headers={"Authorization": key},
        params={"query": query, "page": page, "per_page": per_page, "orientation": orientation},
    )
    results = []
    for item in raw.get(result_key, []):
        asset_id = str(item.get("id", "")).strip()
        if not asset_id:
            continue
        user = item.get("user") or {}
        if media_type == "video":
            selected_file = _pexels_video_file(item.get("video_files") or [])
            source_url = item.get("url") or f"https://www.pexels.com/video/{asset_id}/"
            results.append({
                "index": len(results),
                "provider": "pexels",
                "mediaType": "video",
                "assetId": asset_id,
                "sourceUrl": source_url,
                "previewUrl": item.get("image", ""),
                "downloadUrl": selected_file["link"],
                "width": selected_file.get("width") or item.get("width"),
                "height": selected_file.get("height") or item.get("height"),
                "duration": item.get("duration"),
                "creator": _creator(user.get("name"), user.get("url")),
                "licenseUrl": PEXELS_LICENSE,
            })
        else:
            src = item.get("src") or {}
            download_url = src.get("large2x") or src.get("large") or src.get("original")
            if not download_url:
                continue
            results.append({
                "index": len(results),
                "provider": "pexels",
                "mediaType": "image",
                "assetId": asset_id,
                "sourceUrl": item.get("url") or f"https://www.pexels.com/photo/{asset_id}/",
                "previewUrl": src.get("medium") or src.get("small") or download_url,
                "downloadUrl": download_url,
                "width": item.get("width"),
                "height": item.get("height"),
                "duration": None,
                "creator": _creator(item.get("photographer"), item.get("photographer_url")),
                "licenseUrl": PEXELS_LICENSE,
            })
    return {
        "schemaVersion": 1,
        "provider": "pexels",
        "mediaType": media_type,
        "query": query,
        "page": page,
        "perPage": per_page,
        "orientation": orientation,
        "results": results,
    }


def search_unsplash(query: str, page: int, per_page: int, orientation: str | None) -> dict[str, Any]:
    key = require_key("unsplash")
    unsplash_orientation = "squarish" if orientation == "square" else orientation
    raw = request_json(
        f"{UNSPLASH_API}/search/photos",
        headers={"Authorization": f"Client-ID {key}"},
        params={"query": query, "page": page, "per_page": per_page, "orientation": unsplash_orientation},
    )
    results = []
    for item in raw.get("results", []):
        asset_id = str(item.get("id", "")).strip()
        urls = item.get("urls") or {}
        if not asset_id or not urls.get("regular"):
            continue
        user = item.get("user") or {}
        links = item.get("links") or {}
        results.append({
            "index": len(results),
            "provider": "unsplash",
            "mediaType": "image",
            "assetId": asset_id,
            "sourceUrl": links.get("html") or f"https://unsplash.com/photos/{asset_id}",
            "previewUrl": urls.get("small") or urls.get("thumb") or urls["regular"],
            # This is a URL returned by Unsplash's API, as required by its API guidelines.
            "downloadUrl": urls["regular"],
            "downloadLocation": links.get("download_location", ""),
            "width": item.get("width"),
            "height": item.get("height"),
            "duration": None,
            "creator": _creator(user.get("name"), (user.get("links") or {}).get("html")),
            "licenseUrl": UNSPLASH_LICENSE,
        })
    return {
        "schemaVersion": 1,
        "provider": "unsplash",
        "mediaType": "image",
        "query": query,
        "page": page,
        "perPage": per_page,
        "orientation": orientation,
        "results": results,
    }


def _pixabay_video_file(videos: dict[str, Any]) -> dict[str, Any]:
    for quality in ("large", "medium", "small", "tiny"):
        item = videos.get(quality) or {}
        if item.get("url"):
            return item
    raise StockMediaError("Pixabay 结果没有可下载的视频文件")


def _pixabay_creator(item: dict[str, Any]) -> dict[str, str]:
    username = str(item.get("user") or "未知作者").strip()
    user_id = str(item.get("user_id") or "").strip()
    creator_url = ""
    if username != "未知作者" and user_id:
        creator_url = f"https://pixabay.com/users/{urllib.parse.quote(username, safe='')}-{user_id}/"
    return _creator(username, creator_url)


def search_pixabay(query: str, media_type: str, page: int, per_page: int, orientation: str | None) -> dict[str, Any]:
    validate_search_request(query, media_type, "pixabay", page, per_page, orientation)
    key = require_key("pixabay")
    endpoint = f"{PIXABAY_API}/videos/" if media_type == "video" else f"{PIXABAY_API}/"
    params: dict[str, Any] = {
        "key": key,
        "q": query,
        "page": page,
        "per_page": per_page,
        "safesearch": "true",
        "order": "popular",
    }
    if media_type == "image":
        if orientation == "landscape":
            params["orientation"] = "horizontal"
        elif orientation == "portrait":
            params["orientation"] = "vertical"
    else:
        # Pixabay's video endpoint does not expose the image endpoint's
        # orientation parameter; provider selection rejects such requests.
        _validate_orientation_support("pixabay", media_type, orientation)
    if media_type == "image":
        params["image_type"] = "photo"
    raw = request_json(endpoint, headers={}, params=params)
    results = []
    for item in raw.get("hits", []):
        asset_id = str(item.get("id", "")).strip()
        if not asset_id:
            continue
        creator = _pixabay_creator(item)
        fallback_path = "videos/search" if media_type == "video" else "images/search"
        source_url = item.get("pageURL") or f"https://pixabay.com/{fallback_path}/{urllib.parse.quote(query)}/"
        if media_type == "video":
            selected_file = _pixabay_video_file(item.get("videos") or {})
            results.append({
                "index": len(results),
                "provider": "pixabay",
                "mediaType": "video",
                "assetId": asset_id,
                "sourceUrl": source_url,
                "previewUrl": selected_file.get("thumbnail", ""),
                "downloadUrl": selected_file["url"],
                "width": selected_file.get("width"),
                "height": selected_file.get("height"),
                "duration": item.get("duration"),
                "creator": creator,
                "licenseUrl": PIXABAY_LICENSE,
            })
        else:
            download_url = (
                item.get("largeImageURL")
                or item.get("fullHDURL")
                or item.get("imageURL")
                or item.get("webformatURL")
            )
            if not download_url:
                continue
            results.append({
                "index": len(results),
                "provider": "pixabay",
                "mediaType": "image",
                "assetId": asset_id,
                "sourceUrl": source_url,
                "previewUrl": item.get("previewURL") or item.get("webformatURL") or download_url,
                "downloadUrl": download_url,
                "width": item.get("imageWidth") or item.get("webformatWidth"),
                "height": item.get("imageHeight") or item.get("webformatHeight"),
                "duration": None,
                "creator": creator,
                "licenseUrl": PIXABAY_LICENSE,
            })
    return {
        "schemaVersion": 1,
        "provider": "pixabay",
        "mediaType": media_type,
        "query": query,
        "page": page,
        "perPage": per_page,
        "orientation": orientation,
        "results": results,
    }


def validate_search_request(
    query: str,
    media_type: str,
    provider: str,
    page: int,
    per_page: int,
    orientation: str | None,
) -> None:
    if not query.strip():
        raise StockMediaError("搜索 query 不能为空")
    if page < 1:
        raise StockMediaError("page 必须 >= 1")
    minimum, maximum = PER_PAGE_RANGES[provider]
    if not minimum <= per_page <= maximum:
        raise StockMediaError(f"{provider} 的 per-page 必须在 {minimum} 到 {maximum} 之间")
    if orientation and orientation not in ORIENTATIONS:
        raise StockMediaError(f"orientation 必须是 {', '.join(sorted(ORIENTATIONS))} 之一")
    if provider == "pixabay" and len(query) > 100:
        raise StockMediaError("Pixabay 的 q 最多支持 100 个字符")
    _validate_orientation_support(provider, media_type, orientation)


def _search_one(
    query: str,
    media_type: str,
    provider: str,
    page: int,
    per_page: int,
    orientation: str | None,
) -> dict[str, Any]:
    validate_search_request(query, media_type, provider, page, per_page, orientation)
    if provider == "pexels":
        result = search_pexels(query, media_type, page, per_page, orientation)
    elif provider == "unsplash":
        result = search_unsplash(query, page, per_page, orientation)
    else:
        result = search_pixabay(query, media_type, page, per_page, orientation)
    result["searchedAt"] = datetime.now(timezone.utc).isoformat()
    return result


def search(
    query: str,
    media_type: str,
    provider: str,
    page: int,
    per_page: int,
    orientation: str | None,
) -> dict[str, Any]:
    """Search one explicit provider or fall through configured auto candidates."""

    candidates = provider_candidates(provider, media_type, orientation)
    auto_mode = _requested_provider(provider) == "auto"
    empty_result: dict[str, Any] | None = None
    errors: list[str] = []
    for candidate in candidates:
        try:
            result = _search_one(query, media_type, candidate, page, per_page, orientation)
        except StockMediaError as error:
            if not auto_mode:
                raise
            errors.append(f"{candidate}: {error}")
            continue
        if result.get("results"):
            return result
        empty_result = result
    if errors:
        detail = "；".join(errors)
        raise StockMediaError(f"auto 素材搜索没有可用结果，已尝试候选平台：{detail}")
    if empty_result is not None:
        return empty_result
    raise StockMediaError("没有可用的素材平台候选")


def validate_plan(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate the semantic B-roll decisions before any provider search/download."""

    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        raise StockMediaError("b-roll-plan.json 的 schemaVersion 必须是 1")
    project = str(payload.get("project", "")).strip()
    if not project:
        raise StockMediaError("b-roll-plan.json 缺少 project")
    decisions = payload.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        raise StockMediaError("b-roll-plan.json 的 decisions 必须是非空数组")
    seen_ids: set[str] = set()
    used = 0
    skipped = 0
    for index, decision in enumerate(decisions):
        if not isinstance(decision, dict):
            raise StockMediaError(f"decisions[{index}] 必须是对象")
        decision_id = str(decision.get("id", "")).strip()
        if not decision_id.startswith("broll-") or decision_id in seen_ids:
            raise StockMediaError(f"decisions[{index}].id 必须唯一且以 broll- 开头")
        seen_ids.add(decision_id)
        for field in ("scriptAnchor", "decision", "reason"):
            if not str(decision.get(field, "")).strip():
                raise StockMediaError(f"decisions[{index}].{field} 不能为空")
        choice = str(decision["decision"]).strip().lower()
        if choice == "skip":
            if str(decision.get("mediaType", "none")).strip() != "none":
                raise StockMediaError(f"decisions[{index}] 为 skip 时 mediaType 必须是 none")
            skipped += 1
            continue
        if choice != "use":
            raise StockMediaError(f"decisions[{index}].decision 必须是 use 或 skip")
        media_type = str(decision.get("mediaType", "")).strip().lower()
        if media_type not in MEDIA_TYPES:
            raise StockMediaError(f"decisions[{index}] 的 mediaType 必须是 video 或 image")
        if not str(decision.get("brief", "")).strip():
            raise StockMediaError(f"decisions[{index}].brief 在 use 时不能为空")
        queries = decision.get("searchQueries")
        if not isinstance(queries, list) or not queries or any(not str(query).strip() for query in queries):
            raise StockMediaError(f"decisions[{index}].searchQueries 在 use 时必须是非空字符串数组")
        negatives = decision.get("negativeConstraints")
        negative_text = " ".join(str(value).lower() for value in negatives) if isinstance(negatives, list) else ""
        if "people" not in negative_text and "person" not in negative_text:
            raise StockMediaError(f"decisions[{index}].negativeConstraints 必须明确排除 people/person")
        used += 1
    return {"ok": True, "project": project, "decisions": len(decisions), "use": used, "skip": skipped}


def _validate_https_host(url: str, allowed_hosts: set[str], field: str) -> None:
    parsed = urllib.parse.urlparse(str(url))
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not hostname or hostname not in allowed_hosts:
        allowed = ", ".join(sorted(allowed_hosts))
        raise StockMediaError(f"{field} 必须是 HTTPS 且来自允许的官方域名（{allowed}）")


def validate_source_url(provider: str, source_url: str) -> None:
    _validate_https_host(source_url, SOURCE_HOSTS[provider], "sourceUrl")


def validate_download_url(provider: str, media_type: str, download_url: str) -> None:
    if media_type not in MEDIA_TYPES:
        raise StockMediaError(f"不支持的素材 mediaType: {media_type}")
    _validate_https_host(download_url, MEDIA_HOSTS[provider], "downloadUrl")


def download_bytes(url: str, out_path: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            with tempfile.NamedTemporaryFile(prefix=f".{out_path.name}.", suffix=".part", dir=out_path.parent, delete=False) as handle:
                temp_path = Path(handle.name)
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
        if temp_path.stat().st_size == 0:
            raise StockMediaError("素材下载结果为空")
        temp_path.replace(out_path)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300] if error.fp else ""
        raise StockMediaError(f"素材下载失败 HTTP {error.code}: {detail}") from None
    except urllib.error.URLError as error:
        raise StockMediaError(f"素材下载网络失败: {error.reason}") from None
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def track_unsplash_download(download_location: str, key: str) -> None:
    if not download_location:
        raise StockMediaError("Unsplash 结果缺少 download_location，不能完成下载记录")
    _validate_https_host(download_location, UNSPLASH_API_HOSTS, "download_location")
    request_json(download_location, headers={"Authorization": f"Client-ID {key}"})


def update_manifest(manifest_path: Path, entry: dict[str, Any]) -> None:
    if manifest_path.exists():
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise StockMediaError(f"manifest 不是合法 JSON: {error}") from None
    else:
        payload = {"schemaVersion": 1, "assets": []}
    if not isinstance(payload, dict):
        raise StockMediaError("manifest 根节点必须是对象")
    assets = payload.setdefault("assets", [])
    if not isinstance(assets, list):
        raise StockMediaError("manifest.assets 必须是数组")
    if any(not isinstance(item, dict) for item in assets):
        raise StockMediaError("manifest.assets 的每一项必须是对象")
    assets[:] = [item for item in assets if item.get("assetId") != entry["assetId"]]
    assets.append(entry)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=manifest_path.parent, delete=False) as handle:
        temp_path = Path(handle.name)
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temp_path.replace(manifest_path)


def download(search_file: Path, index: int, out_path: Path, manifest_path: Path, people_check: str) -> dict[str, Any]:
    try:
        payload = json.loads(search_file.read_text(encoding="utf-8"))
        item = payload["results"][index]
    except (OSError, json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
        raise StockMediaError(f"无法读取 search 结果或 index 无效: {error}") from None
    if not isinstance(item, dict):
        raise StockMediaError("search 结果候选必须是对象")
    required = ("provider", "mediaType", "assetId", "sourceUrl", "downloadUrl", "creator", "licenseUrl")
    if any(not item.get(field) for field in required):
        raise StockMediaError("search 结果缺少下载所需的来源字段")
    provider = str(item["provider"]).strip().lower()
    media_type = str(item["mediaType"]).strip().lower()
    if provider not in PROVIDERS:
        raise StockMediaError(f"不支持的素材 provider: {provider}")
    if not isinstance(item["creator"], dict):
        raise StockMediaError("search 结果的 creator 必须是对象")
    if provider == "unsplash" and media_type != "image":
        raise StockMediaError("Unsplash 只能作为图片 B-roll 来源")
    if provider in {"pexels", "pixabay"} and media_type not in MEDIA_TYPES:
        raise StockMediaError(f"{provider} B-roll mediaType 无效")
    # yyl-terrain-doc：纪录片素材允许有人（远景为主），不强制无人物检查
    source_url = str(item["sourceUrl"])
    download_url = str(item["downloadUrl"])
    validate_source_url(provider, source_url)
    validate_download_url(provider, media_type, download_url)
    if provider == "unsplash":
        track_unsplash_download(str(item.get("downloadLocation", "")), require_key("unsplash"))
    download_bytes(download_url, out_path)
    downloaded_at = datetime.now(timezone.utc).isoformat()
    entry = {
        "provider": provider,
        "mediaType": media_type,
        "assetId": str(item["assetId"]),
        "sourceUrl": source_url,
        "downloadUrl": download_url,
        "creator": item["creator"].get("name", "未知作者"),
        "creatorUrl": item["creator"].get("url", ""),
        "licenseUrl": item["licenseUrl"],
        "query": payload.get("query", ""),
        "downloadedAt": downloaded_at,
        "peopleCheck": people_check,
        "localPath": str(out_path),
    }
    update_manifest(manifest_path, entry)
    return entry


def write_json(payload: dict[str, Any], out_path: Path) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")


def search_cache_path(
    out_path: Path,
    *,
    query: str,
    media_type: str,
    provider: str,
    page: int,
    per_page: int,
    orientation: str | None,
) -> Path:
    cache_key = json.dumps(
        [query, media_type, provider, page, per_page, orientation],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(cache_key).hexdigest()[:24]
    return out_path.parent / ".stock-cache" / f"{provider}-{digest}.json"


def read_search_cache(
    out_path: Path,
    *,
    query: str,
    media_type: str,
    provider: str,
    page: int,
    per_page: int,
    orientation: str | None,
) -> dict[str, Any] | None:
    """Reuse a matching search result within the provider's 24-hour cache window."""

    if not out_path.exists():
        return None
    try:
        if time.time() - out_path.stat().st_mtime > SEARCH_CACHE_SECONDS:
            return None
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return None
    if payload.get("query") != query or payload.get("mediaType") != media_type:
        return None
    if (
        payload.get("provider") != provider
        or payload.get("page") != page
        or payload.get("perPage") != per_page
        or payload.get("orientation") != orientation
    ):
        return None
    return payload


def search_with_cache(
    query: str,
    media_type: str,
    provider: str,
    page: int,
    per_page: int,
    orientation: str | None,
    out_path: Path,
) -> dict[str, Any]:
    """Search configured candidates while reusing both output and stable cache files."""

    candidates = provider_candidates(provider, media_type, orientation)
    auto_mode = _requested_provider(provider) == "auto"
    empty_result: dict[str, Any] | None = None
    errors: list[str] = []
    for candidate in candidates:
        cache_path = search_cache_path(
            out_path,
            query=query,
            media_type=media_type,
            provider=candidate,
            page=page,
            per_page=per_page,
            orientation=orientation,
        )
        payload = read_search_cache(
            out_path,
            query=query,
            media_type=media_type,
            provider=candidate,
            page=page,
            per_page=per_page,
            orientation=orientation,
        ) or read_search_cache(
            cache_path,
            query=query,
            media_type=media_type,
            provider=candidate,
            page=page,
            per_page=per_page,
            orientation=orientation,
        )
        if payload is not None:
            if payload.get("results"):
                write_json(payload, out_path)
                print(f"[stock] 使用24小时内的搜索缓存: {out_path}", file=sys.stderr)
                return payload
            empty_result = payload
            continue
        try:
            payload = _search_one(query, media_type, candidate, page, per_page, orientation)
        except StockMediaError as error:
            if not auto_mode:
                raise
            errors.append(f"{candidate}: {error}")
            continue
        write_json(payload, cache_path)
        if payload.get("results") or candidate == candidates[-1]:
            write_json(payload, out_path)
            return payload
        empty_result = payload
    if errors:
        detail = "；".join(errors)
        raise StockMediaError(f"auto 素材搜索没有可用结果，已尝试候选平台：{detail}")
    if empty_result is not None:
        write_json(empty_result, out_path)
        return empty_result
    raise StockMediaError("没有可用的素材平台候选")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="搜索并下载可审计的 Pexels / Unsplash / Pixabay B-roll 素材")
    ap.add_argument("--dotenv", type=Path, default=PROJECT_ROOT / ".env", help=".env 路径")
    sub = ap.add_subparsers(dest="command", required=True)

    search_parser = sub.add_parser("search", help="搜索候选，保存 JSON 后再人工/Agent 选择")
    search_parser.add_argument("--query", required=True)
    search_parser.add_argument("--type", dest="media_type", required=True, choices=sorted(MEDIA_TYPES))
    search_parser.add_argument("--provider", default="", choices=["", "auto", *sorted(PROVIDERS)])
    search_parser.add_argument("--page", type=int, default=1)
    search_parser.add_argument("--per-page", type=int, default=8)
    search_parser.add_argument("--orientation", choices=sorted(ORIENTATIONS))
    search_parser.add_argument("--json-out", type=Path, required=True)

    download_parser = sub.add_parser("download", help="下载已选候选并更新 B-roll manifest")
    download_parser.add_argument("--search-file", type=Path, required=True)
    download_parser.add_argument("--index", type=int, required=True)
    download_parser.add_argument("--out", type=Path, required=True)
    download_parser.add_argument("--manifest", type=Path, required=True)
    download_parser.add_argument("--people-check", choices=["passed"], required=False,
                                 help="（可选，兼容旧用法）")
    plan_parser = sub.add_parser("validate-plan", help="校验脚本语义 B-roll use/skip 计划")
    plan_parser.add_argument("--plan", type=Path, required=True)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    load_env(args.dotenv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import keys as _keys  # noqa: E402
    _keys.export_to_environ()
    try:
        if args.command == "validate-plan":
            try:
                payload = json.loads(args.plan.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise StockMediaError(f"无法读取 B-roll 计划: {error}") from None
            print(json.dumps(validate_plan(payload), ensure_ascii=False))
        elif args.command == "search":
            search_with_cache(
                args.query,
                args.media_type,
                args.provider,
                args.page,
                args.per_page,
                args.orientation,
                args.json_out,
            )
        else:
            entry = download(args.search_file, args.index, args.out, args.manifest, args.people_check)
            print(json.dumps({"ok": True, "asset": entry}, ensure_ascii=False))
        return 0
    except StockMediaError as error:
        print(f"[stock] {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
