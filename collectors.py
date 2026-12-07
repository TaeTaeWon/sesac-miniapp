"""공식 플랫폼 API에서 댓글을 가져오는 함수입니다."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import requests

from intake import CollectionMetadata, CommentRecord

X_RECENT_SEARCH_URL = "https://api.x.com/2/tweets/search/recent"
YOUTUBE_THREADS_URL = "https://youtube.googleapis.com/youtube/v3/commentThreads"


@dataclass
class APIPage:
    """플랫폼 API에서 가져온 한 묶음과 다음 페이지 표식입니다."""

    records: list[CommentRecord]
    next_token: str | None = None


def fetch_x_recent(
    query: str,
    *,
    api_token: str,
    metadata: CollectionMetadata | None = None,
    source_url: str = "",
    next_token: str | None = None,
    max_results: int = 50,
    timeout: int = 20,
) -> APIPage:
    """X 공식 API에서 최근 게시물을 최대 50건 가져옵니다."""
    if not api_token.strip():
        raise ValueError("X API 연결에는 X_API_BEARER_TOKEN 설정이 필요합니다.")
    if not query.strip():
        raise ValueError("검색어를 입력해 주세요.")
    if not 1 <= max_results <= 50:
        raise ValueError("한 번에 가져올 수 있는 X 게시물은 1~50건입니다.")

    params = {
        "query": query.strip(),
        "max_results": max_results,
        "tweet.fields": "id,text,created_at,author_id,public_metrics",
        "expansions": "author_id",
        "user.fields": "username,name",
    }
    if next_token:
        params["next_token"] = next_token

    payload = _get_json(
        X_RECENT_SEARCH_URL,
        headers={"Authorization": f"Bearer {api_token}"},
        params=params,
        timeout=timeout,
        platform="X",
    )
    metadata = metadata or CollectionMetadata(source="X 공식 API", industry="기타")
    usernames = {
        user.get("id"): user.get("username")
        for user in payload.get("includes", {}).get("users", [])
        if user.get("id")
    }
    records = []
    for post in payload.get("data", []):
        post_id = str(post.get("id", "")).strip()
        text = str(post.get("text", "")).strip()
        if not post_id or not text:
            continue
        author = usernames.get(post.get("author_id"))
        records.append(
            CommentRecord(
                **metadata.model_dump(),
                source_id=post_id,
                author_name=author,
                posted_at=post.get("created_at"),
                original_text=text,
                record_url=f"https://x.com/i/web/status/{post_id}",
            )
        )
    return APIPage(records=records, next_token=payload.get("meta", {}).get("next_token"))


def fetch_youtube_comments(
    video_url: str,
    *,
    api_key: str,
    metadata: CollectionMetadata | None = None,
    page_token: str | None = None,
    max_results: int = 50,
    timeout: int = 20,
) -> APIPage:
    """YouTube Data API에서 영상의 최상위 댓글을 최대 50건 가져옵니다."""
    if not api_key.strip():
        raise ValueError("YouTube API 연결에는 YOUTUBE_API_KEY 설정이 필요합니다.")
    video_id = extract_youtube_video_id(video_url)
    if not 1 <= max_results <= 50:
        raise ValueError("한 번에 가져올 수 있는 YouTube 댓글은 1~50건입니다.")

    params = {
        "part": "snippet",
        "videoId": video_id,
        "maxResults": max_results,
        "textFormat": "plainText",
        "order": "time",
        "key": api_key,
    }
    if page_token:
        params["pageToken"] = page_token

    payload = _get_json(YOUTUBE_THREADS_URL, params=params, timeout=timeout, platform="YouTube")
    metadata = metadata or CollectionMetadata(source="YouTube 공식 API", industry="기타")
    records = []
    for item in payload.get("items", []):
        thread = item.get("snippet", {}).get("topLevelComment", {})
        comment_id = str(thread.get("id", "")).strip()
        comment = thread.get("snippet", {})
        text = str(comment.get("textDisplay", "")).strip()
        if not comment_id or not text:
            continue
        records.append(
            CommentRecord(
                **metadata.model_dump(),
                source_id=comment_id,
                author_name=comment.get("authorDisplayName"),
                posted_at=comment.get("publishedAt"),
                original_text=text,
                record_url=f"https://www.youtube.com/watch?v={video_id}&lc={comment_id}",
            )
        )
    return APIPage(records=records, next_token=payload.get("nextPageToken"))


def extract_youtube_video_id(video_url: str) -> str:
    """일반 영상 URL 또는 11자리 영상 ID에서 영상 ID를 가져옵니다."""
    value = video_url.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value
    parsed = urlparse(value)
    host = parsed.netloc.lower().removeprefix("www.")
    video_id = ""
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/")[0]
    elif host.endswith("youtube.com"):
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        else:
            parts = parsed.path.strip("/").split("/")
            if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live"}:
                video_id = parts[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("YouTube 영상 주소를 확인해 주세요.")
    return video_id


def _get_json(url: str, *, params: dict, timeout: int, platform: str, headers: dict | None = None) -> dict:
    try:
        response = requests.get(url, params=params, headers=headers, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except requests.Timeout as error:
        raise ValueError(f"{platform} API 응답 시간이 초과되었습니다. 잠시 뒤 다시 시도해 주세요.") from error
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else 0
        if status == 401:
            message = f"{platform} API 인증에 실패했습니다. API 키 설정을 확인해 주세요."
        elif status == 403:
            message = f"{platform} API 접근이 거부되었습니다. 권한, 할당량, 댓글 공개 상태를 확인해 주세요."
        elif status == 429:
            message = f"{platform} API 요청 한도를 초과했습니다. 잠시 뒤 다시 시도해 주세요."
        else:
            message = f"{platform} API 요청이 실패했습니다(상태 코드 {status})."
        raise ValueError(message) from error
    except requests.RequestException as error:
        raise ValueError(f"{platform} API에 연결하지 못했습니다. 연결 상태를 확인해 주세요.") from error
    except ValueError as error:
        raise ValueError(f"{platform} API 응답을 JSON으로 읽지 못했습니다.") from error
    if not isinstance(payload, dict):
        raise ValueError(f"{platform} API 응답이 예상과 다른 형식입니다.")
    if isinstance(payload.get("error"), dict):
        message = payload["error"].get("message", "요청을 확인해 주세요.")
        raise ValueError(f"{platform} API 오류: {message}")
    return payload
