"""댓글 입력, 파일 읽기, 50건 묶음 및 이미지 OCR 기능."""

from __future__ import annotations

import io
import re
from uuid import uuid4

import pandas as pd
import requests
from pydantic import BaseModel, ConfigDict, Field, field_validator

OCR_URL = "https://api.upstage.ai/v1/document-digitization"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_COMMENT_ROWS = 10_000
BATCH_SIZE = 50


class CollectionMetadata(BaseModel):
    """이번에 입력하는 댓글 묶음의 공통 출처 정보."""

    model_config = ConfigDict(str_strip_whitespace=True)

    source: str = Field(min_length=1)
    source_url: str = ""
    industry: str = Field(min_length=1)
    product_name: str = ""

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("출처 URL은 http:// 또는 https:// 로 시작해야 합니다.")
        return value


class CommentRecord(BaseModel):
    """원문과 출처를 가진 댓글 한 건."""

    model_config = ConfigDict(str_strip_whitespace=True)

    record_id: str = Field(default_factory=lambda: uuid4().hex)
    source: str = Field(min_length=1)
    source_url: str = ""
    industry: str = Field(min_length=1)
    product_name: str = ""
    source_id: str | None = None
    author_name: str | None = None
    posted_at: str | None = None
    rating: float | None = None
    record_url: str | None = None
    original_text: str = Field(min_length=1)


class ImportResult(BaseModel):
    """파일에서 읽은 댓글과 제외 행의 개수."""

    records: list[CommentRecord]
    blank_rows: int = 0
    duplicate_ids: int = 0
    invalid_ratings: int = 0


def build_records_from_text(
    text: str,
    metadata: CollectionMetadata,
    *,
    separator: str = "line",
) -> list[CommentRecord]:
    """붙여 넣은 글을 선택한 구분 방식으로 댓글 목록으로 바꿉니다."""
    if separator == "line":
        comments = text.splitlines()
    elif separator == "blank_line":
        comments = re.split(r"\r?\n\s*\r?\n+", text.strip()) if text.strip() else []
    elif separator == "marker":
        comments = re.split(r"(?m)^[ \t]*---[ \t]*\r?$", text)
    elif separator == "auto":
        # 상품 리뷰의 별점·날짜나 웹툰 댓글의 날짜처럼 확인 가능한 경계만 사용합니다.
        if re.search(r"(?m)^[ \t]*---[ \t]*\r?$", text):
            return build_records_from_text(text, metadata, separator="marker")
        if metadata.source == "Qoo10":
            header = r"(?m)^[ \t★☆]*([1-5])\s*/\s*5[^\n]*?(\d{4}[./-]\d{1,2}[./-]\d{1,2})[ \t]*\r?$"
            matches = list(re.finditer(header, text))
            if matches:
                records = []
                for index, match in enumerate(matches):
                    end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
                    body = text[match.end():end]
                    body = "\n".join(
                        line for line in body.splitlines()
                        if not re.match(r"^\s*(?:オプション\s*[:：]|仕上がり\s+.*使いやすさ\s+.*コスパ)", line)
                    ).strip()
                    if body:
                        records.append(CommentRecord(
                            **metadata.model_dump(), original_text=body,
                            posted_at=match[2], rating=float(match[1]),
                        ))
                # 화면 상단에 헤더가 잘린 리뷰가 있으면 검토할 수 있게 남깁니다.
                prefix = text[:matches[0].start()].strip()
                if prefix:
                    records.insert(0, CommentRecord(**metadata.model_dump(), original_text=prefix))
                return records
        if metadata.source == "네이버웹툰":
            stamp = r"(?m)^[ \t]*(\d{4}[./-]\s*\d{1,2}[./-]\s*\d{1,2}[.]?[ \t]+\d{1,2}:\d{2}(?::\d{2})?)[ \t]*\r?$"
            start = 0
            records = []
            for match in re.finditer(stamp, text):
                body = text[start:match.start()].strip()
                if body:
                    records.append(CommentRecord(
                        **metadata.model_dump(), original_text=body, posted_at=match[1],
                    ))
                start = match.end()
            if records:
                tail = text[start:].strip()
                if tail:
                    records.append(CommentRecord(**metadata.model_dump(), original_text=tail))
                return records
        return build_records_from_text(text, metadata, separator="blank_line")
    else:
        raise ValueError("댓글 구분 방식은 line 또는 blank_line이어야 합니다.")

    records: list[CommentRecord] = []
    for comment_block in comments:
        comment = comment_block.strip()
        if comment:
            records.append(
                CommentRecord(
                    **metadata.model_dump(),
                    original_text=comment,
                )
            )
    return records


def guess_column(columns, candidates):
    """정확히 맞는 열을 먼저 찾고, ID 열을 본문 열로 잘못 고르지 않습니다."""
    normalized_columns = {
        column: str(column).strip().lower().replace(" ", "").replace("_", "").replace("-", "")
        for column in columns
    }
    normalized_candidates = [
        str(candidate).strip().lower().replace(" ", "").replace("_", "").replace("-", "")
        for candidate in candidates
    ]
    for candidate in normalized_candidates:
        for column, normalized in normalized_columns.items():
            if normalized == candidate:
                return column
    for candidate in normalized_candidates:
        if len(candidate) < 4:
            continue
        for column, normalized in normalized_columns.items():
            if candidate in normalized and not normalized.endswith(("id", "identifier")):
                return column
    return None


def read_comment_file(file_name: str, file_bytes: bytes) -> pd.DataFrame:
    """CSV 또는 XLSX를 읽고 지원하지 않는 형식과 손상된 파일을 안내합니다."""
    if not file_bytes:
        raise ValueError("파일이 비어 있습니다.")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("파일이 20MB를 넘습니다. 파일을 나누어 올려 주세요.")

    extension = file_name.lower().rsplit(".", 1)[-1] if "." in file_name else ""
    try:
        if extension == "csv":
            last_error: Exception | None = None
            for encoding in ("utf-8-sig", "cp932"):
                try:
                    return pd.read_csv(io.BytesIO(file_bytes), encoding=encoding)
                except UnicodeDecodeError as error:
                    last_error = error
            raise ValueError("CSV 인코딩을 읽을 수 없습니다. UTF-8 또는 일본어 CSV로 저장해 주세요.") from last_error
        if extension == "xlsx":
            return pd.read_excel(io.BytesIO(file_bytes), engine="openpyxl")
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("파일을 읽지 못했습니다. 파일이 손상되지 않았는지 확인해 주세요.") from error

    raise ValueError("지원하지 않는 파일 형식입니다. CSV 또는 XLSX 파일을 올려 주세요.")


def records_from_dataframe(
    frame: pd.DataFrame,
    metadata: CollectionMetadata,
    *,
    text_column: str,
    id_column: str | None = None,
    author_column: str | None = None,
    date_column: str | None = None,
    rating_column: str | None = None,
    url_column: str | None = None,
) -> ImportResult:
    """사용자가 고른 열에서 댓글을 만들고, 동일한 출처 ID만 중복 제거합니다."""
    if text_column not in frame.columns:
        raise ValueError("댓글 본문 열을 선택해 주세요.")
    for column in (id_column, author_column, date_column, rating_column, url_column):
        if column and column not in frame.columns:
            raise ValueError("선택한 열을 파일에서 찾을 수 없습니다.")
    if len(frame.index) > MAX_COMMENT_ROWS:
        raise ValueError(f"파일에 댓글이 {MAX_COMMENT_ROWS:,}건 넘게 있습니다. 파일을 나누어 올려 주세요.")

    records: list[CommentRecord] = []
    seen_ids: set[str] = set()
    blank_rows = 0
    duplicate_ids = 0
    invalid_ratings = 0

    for _, row in frame.iterrows():
        raw_text = row[text_column]
        if pd.isna(raw_text) or not str(raw_text).strip():
            blank_rows += 1
            continue

        source_id = _optional_text(row[id_column]) if id_column else None
        if source_id and source_id in seen_ids:
            duplicate_ids += 1
            continue
        if source_id:
            seen_ids.add(source_id)

        rating = None
        if rating_column:
            raw_rating = row[rating_column]
            if not pd.isna(raw_rating) and str(raw_rating).strip():
                try:
                    rating = float(raw_rating)
                except (TypeError, ValueError):
                    invalid_ratings += 1

        posted_at = _optional_text(row[date_column]) if date_column else None
        author_name = _optional_text(row[author_column]) if author_column else None
        record_url = _optional_text(row[url_column]) if url_column else None
        records.append(
            CommentRecord(
                **metadata.model_dump(),
                source_id=source_id,
                author_name=author_name,
                posted_at=posted_at,
                rating=rating,
                record_url=record_url,
                original_text=str(raw_text).strip(),
            )
        )

    return ImportResult(
        records=records,
        blank_rows=blank_rows,
        duplicate_ids=duplicate_ids,
        invalid_ratings=invalid_ratings,
    )


def split_batches(records: list[CommentRecord], batch_size: int = BATCH_SIZE) -> list[list[CommentRecord]]:
    """댓글을 원래 순서대로 지정된 크기의 묶음으로 나눕니다."""
    if batch_size < 1:
        raise ValueError("묶음 크기는 1 이상이어야 합니다.")
    return [records[index : index + batch_size] for index in range(0, len(records), batch_size)]


def extract_image_text(
    file_name: str,
    file_bytes: bytes,
    *,
    api_key: str,
    timeout: int = 60,
) -> str:
    """Upstage OCR API로 스크린샷 또는 PDF의 글자를 읽습니다."""
    if not api_key.strip():
        raise ValueError("글자 추출에는 UPSTAGE_API_KEY 설정이 필요합니다.")
    if not file_bytes:
        raise ValueError("파일이 비어 있습니다.")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("파일이 20MB를 넘습니다. 크기를 줄여 다시 올려 주세요.")

    try:
        response = requests.post(
            OCR_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            files={"document": (file_name, file_bytes)},
            data={"model": "ocr"},
            timeout=timeout,
        )
        response.raise_for_status()
        result = response.json()
    except requests.Timeout as error:
        raise ValueError("OCR 응답 시간이 초과되었습니다. 잠시 뒤 다시 시도해 주세요.") from error
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else 0
        if status == 401:
            message = "Upstage 인증에 실패했습니다. UPSTAGE_API_KEY 설정을 확인해 주세요."
        elif status == 403:
            message = "Upstage OCR 접근이 거부되었습니다. 계정과 API 크레딧을 확인해 주세요."
        elif status == 429:
            message = "OCR 요청 한도를 초과했습니다. 잠시 기다린 뒤 다시 시도해 주세요."
        elif status == 413:
            message = "OCR 파일 크기 또는 페이지 수 한도를 넘었습니다. 파일을 나누어 다시 올려 주세요."
        else:
            message = f"Upstage OCR 요청이 실패했습니다(상태 코드 {status})."
        raise ValueError(message) from error
    except requests.RequestException as error:
        raise ValueError("Upstage OCR에 연결하지 못했습니다. 연결 상태를 확인해 주세요.") from error
    except ValueError:
        raise

    if not isinstance(result, dict):
        raise ValueError("Upstage OCR 응답이 예상과 다른 형식입니다. 다시 시도해 주세요.")
    extracted = result.get("text", "")
    if not extracted and isinstance(result.get("pages"), list):
        extracted = "\n\n".join(
            page["text"] for page in result["pages"]
            if isinstance(page, dict) and isinstance(page.get("text"), str)
        )
    if not isinstance(extracted, str):
        raise ValueError("Upstage OCR 응답이 예상과 다른 형식입니다. 다시 시도해 주세요.")
    return extracted.strip()


def _optional_text(value: object) -> str | None:
    """pandas의 빈 셀과 NaN을 None으로 정리합니다."""
    if pd.isna(value) or not str(value).strip():
        return None
    return str(value).strip()
