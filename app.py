# 미니 앱: Streamlit 화면 하나에 Solar 호출을 이은 앱입니다.
# 실행: uv run streamlit run app.py
# "바꿀 자리" 주석 세 곳을 내 주제에 맞게 바꿉니다.
import os
from pathlib import Path

import pandas as pd
import requests
import streamlit as st
from dotenv import load_dotenv
from pydantic import ValidationError

from collectors import fetch_x_recent, fetch_youtube_comments
from intake import (
    BATCH_SIZE,
    CollectionMetadata,
    CommentRecord,
    build_records_from_text,
    extract_image_text,
    guess_column,
    read_comment_file,
    records_from_dataframe,
    split_batches,
)
from qoo10_page import render_qoo10_page
from solar import chat

load_dotenv(".env", override=False)

# 바꿀 자리: SYSTEM_PROMPT 와 생성 파라미터
SYSTEM_PROMPT = "일본 시장 댓글 분석은 다음 단계에서 연결합니다. 입력 단계에서는 댓글 원문을 보존합니다."
MODEL = os.getenv("SOLAR_MODEL", "solar-mini-4-5")
TEMPERATURE = 0.3
MAX_TOKENS = 2000

KEY_HELP = ".env 파일에 UPSTAGE_API_KEY=키 한 줄을 적고 저장합니다."
SOURCES = [
    "네이버웹툰",
    "Yahoo!リアルタイム検索 (X 게시물)",
    "Qoo10",
    "Rakuten 리뷰",
    "YouTube",
    "X",
    "기타",
]
INDUSTRIES = ["게임", "웹툰", "뷰티", "커머스", "기타"]
MENU = ["홈", "댓글 분석", "Qoo10 상품 분석", "분석 대시보드", "마케팅 인사이트", "보고서"]
TEXT_SEPARATORS = {
    "자동 구분": "auto",
    "빈 줄마다 댓글 하나": "blank_line",
    "한 줄마다 댓글 하나": "line",
    "--- 줄에서만 나누기": "marker",
}


# 바꿀 자리: 기능 함수 두 자리. 기능 1 은 예시입니다. 기능 2 는 같은 모양으로 이 아래에 만듭니다
def feature_1(text):
    """기존 Solar 연결 예시입니다. 댓글 분석은 다음 단계에서 연결합니다."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]
    result = chat(messages, model=MODEL, temperature=TEMPERATURE, max_tokens=MAX_TOKENS)
    return result["choices"][0]["message"]["content"]


def error_text(error):
    if isinstance(error, requests.HTTPError):
        code = error.response.status_code
        if code == 401:
            return "Upstage 인증에 실패했습니다. UPSTAGE_API_KEY 설정을 확인해 주세요."
        if code == 429:
            return "요청 한도를 초과했습니다. 잠시 기다린 뒤 다시 시도해 주세요."
        return f"Upstage 요청이 실패했습니다(상태 코드 {code})."
    return "Upstage 에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요."


def run_feature(feature, *inputs, **options):
    if not os.getenv("UPSTAGE_API_KEY"):
        st.warning("API 키가 없어 호출하지 않았습니다. " + KEY_HELP)
        return None
    try:
        with st.spinner("Solar 가 답을 쓰고 있습니다"):
            return feature(*inputs, **options)
    except requests.RequestException as error:
        st.error(error_text(error))
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        st.error("Solar 가 예상과 다른 응답을 돌려줬습니다. 잠시 뒤 다시 시도해 주세요.")
    return None


def _collection_state():
    return st.session_state.setdefault(
        "collection_state",
        {"batches": [], "batch_index": 0, "accepted": [], "finished": False, "api": None},
    )


def _reset_collection():
    st.session_state["collection_state"] = {
        "batches": [],
        "batch_index": 0,
        "accepted": [],
        "finished": False,
        "api": None,
    }


def _current_metadata() -> CollectionMetadata | None:
    try:
        return CollectionMetadata(
            source=st.session_state.get("source", SOURCES[0]),
            source_url=st.session_state.get("source_url", ""),
            industry=st.session_state.get("industry", INDUSTRIES[0]),
            product_name=st.session_state.get("product_name", ""),
        )
    except ValidationError as error:
        st.error(f"입력 정보를 확인해 주세요: {error.errors()[0]['msg']}")
        return None


def _queue_records(records: list[CommentRecord], *, label: str, api_context: dict | None = None) -> None:
    if not records:
        st.info("분석할 댓글이 없습니다. 댓글 내용을 입력하거나 파일을 확인해 주세요.")
        return
    state = _collection_state()
    if state["batches"] and not state["finished"]:
        st.warning("먼저 현재 50건 묶음 검토를 마치거나 '새 입력 시작'을 눌러 주세요.")
        return
    if state["finished"] and state["accepted"]:
        st.warning("현재 입력이 완료되었습니다. 새 자료를 시작하려면 먼저 '새 입력 시작'을 눌러 주세요.")
        return
    state.update(
        {
            "batches": split_batches(records),
            "batch_index": 0,
            "accepted": [],
            "finished": False,
            "label": label,
            "api": api_context,
        }
    )
    st.rerun()


def _load_next_api_batch() -> None:
    """사용자가 다음 묶음을 요청했을 때만 공식 API를 한 번 더 호출합니다."""
    state = _collection_state()
    api = state.get("api") or {}
    metadata = CollectionMetadata.model_validate(api.get("metadata", {}))
    if api.get("provider") == "youtube":
        page = fetch_youtube_comments(
            api["video_url"],
            api_key=os.getenv("YOUTUBE_API_KEY", ""),
            metadata=metadata,
            page_token=api.get("next_token"),
            max_results=BATCH_SIZE,
        )
    else:
        page = fetch_x_recent(
            api["query"],
            api_token=os.getenv("X_API_BEARER_TOKEN", ""),
            metadata=metadata,
            next_token=api.get("next_token"),
            max_results=BATCH_SIZE,
        )
    if not page.records:
        state["api"]["next_token"] = None
        st.info("다음 페이지에 가져올 댓글이 없습니다.")
        return
    state.update(
        {
            "batches": split_batches(page.records),
            "batch_index": 0,
            "finished": False,
            "label": "YouTube 공식 API" if api.get("provider") == "youtube" else "X 공식 API",
        }
    )
    state["api"]["next_token"] = page.next_token
    st.rerun()


def _render_batch_review() -> None:
    state = _collection_state()
    batches = state["batches"]
    if not batches:
        if state["finished"]:
            st.success(f"입력 검토를 마쳤습니다. 확인한 댓글은 {len(state['accepted']):,}건입니다.")
            api = state.get("api")
            if api and api.get("next_token"):
                if st.button("다음 50건 API 묶음 가져오기", type="primary", key="next_api_batch"):
                    try:
                        _load_next_api_batch()
                    except ValueError as error:
                        st.error(str(error))
            if st.button("새 입력 시작", key="reset_finished_collection"):
                _reset_collection()
                st.rerun()
        return

    index = state["batch_index"]
    current = batches[index]
    st.subheader("댓글 묶음 검토")
    st.caption(f"{state.get('label', '입력 자료')} · {index + 1}/{len(batches)} 묶음 · 이번 묶음 {len(current)}건")
    st.info("원문과 별점, 날짜를 확인하고 수정한 뒤 다음 묶음을 진행하세요. 자동으로 다음 묶음을 불러오지 않습니다.")

    editor_key = f"comment_batch_editor_{current[0].record_id}"
    editor_rows = [
        {
            "출처 ID": record.source_id or "",
            "작성자": record.author_name or "",
            "작성일": record.posted_at or "",
            "별점": record.rating if record.rating is not None else pd.NA,
            "원문 링크": record.record_url or "",
            "댓글 원문": record.original_text,
        }
        for record in current
    ]
    edited = st.data_editor(
        pd.DataFrame(editor_rows).astype({"별점": "Float64"}),
        key=editor_key,
        hide_index=True,
        num_rows="fixed",
        width="stretch",
        disabled=["댓글 원문"],
        column_config={
            "출처 ID": st.column_config.TextColumn("출처 ID"),
            "작성자": st.column_config.TextColumn("작성자"),
            "작성일": st.column_config.TextColumn("작성일"),
            "별점": st.column_config.NumberColumn("별점", min_value=0, max_value=5, step=1),
            "원문 링크": st.column_config.LinkColumn("원문 링크"),
            "댓글 원문": st.column_config.TextColumn("댓글 원문", width="large"),
        },
    )

    # 긴 원문을 여러 줄로 편집하고 다른 댓글을 선택해도 수정 내용을 유지합니다.
    drafts = state.setdefault("drafts", {})
    selected = st.selectbox(
        "전체 원문을 확인할 댓글", range(len(current)),
        format_func=lambda row: f"{row + 1}번 · {current[row].original_text.splitlines()[0][:70]}",
        key=f"review_selection_{current[0].record_id}",
    )
    record = current[selected]
    draft_key = f"review_text_{record.record_id}"
    st.text_area(
        "댓글 원문 수정", value=drafts.get(record.record_id, record.original_text),
        height=150, key=draft_key,
        help="댓글이 아닌 행을 제외하려면 원문을 비운 뒤 묶음 검토를 완료하세요.",
    )
    drafts[record.record_id] = st.session_state[draft_key]

    left, right = st.columns([1, 1])
    with left:
        if st.button("이번 묶음 검토 완료", type="primary", key=f"confirm_batch_{index}"):
            confirmed: list[CommentRecord] = []
            for row_index, row in edited.iterrows():
                original = current[int(row_index)]
                text = drafts.get(original.record_id, original.original_text).strip()
                if not text:
                    continue
                source_id = str(row.get("출처 ID", "")).strip() or None
                author_name = str(row.get("작성자", "")).strip() or None
                posted_at = str(row.get("작성일", "")).strip() or None
                record_url = str(row.get("원문 링크", "")).strip() or None
                rating_value = row.get("별점")
                try:
                    rating = float(rating_value) if pd.notna(rating_value) else None
                except (TypeError, ValueError):
                    rating = None
                confirmed.append(
                    CommentRecord.model_validate(
                        {
                            **original.model_dump(),
                            "source_id": source_id,
                            "author_name": author_name,
                            "posted_at": posted_at,
                            "rating": rating,
                            "record_url": record_url,
                            "original_text": text,
                        }
                    )
                )
            state["accepted"].extend(confirmed)
            state["drafts"] = {}
            state["batch_index"] += 1
            if state["batch_index"] >= len(batches):
                state["batches"] = []
                state["finished"] = True
            st.rerun()
    with right:
        if st.button("새 입력 시작", key=f"reset_batch_{index}"):
            _reset_collection()
            st.rerun()


def _render_input_page() -> None:
    st.title("댓글 분석")
    st.write("공식 API, 스크린샷·PDF OCR, 복사·붙여넣기 또는 파일 업로드로 댓글을 입력합니다.")

    metadata_left, metadata_right = st.columns(2)
    with metadata_left:
        source = st.selectbox("수동 입력 출처", SOURCES, key="source")
        st.selectbox("분석 업종", INDUSTRIES, key="industry")
    with metadata_right:
        st.text_input("원본 페이지 URL (선택)", key="source_url", placeholder="https://",
                      help="복사하거나 업로드한 댓글의 출처를 기록하는 주소입니다.")
        st.text_input("상품명 또는 서비스명 (선택)", key="product_name")

    if source in {"Qoo10", "네이버웹툰", "Rakuten 리뷰", "Yahoo!リアルタイム検索 (X 게시물)"}:
        st.info(
            f"{source} 댓글은 URL로 자동 수집할 수 없습니다. 자동 수집에는 댓글 본문을 제공하는 공식 API 연동이 필요합니다. "
            "이 앱에서는 실제 댓글을 붙여넣거나 스크린샷·PDF를 올려 검토할 수 있습니다."
        )

    api_tab, image_tab, paste_tab, file_tab = st.tabs(
        ["공식 API 연결", "스크린샷·PDF OCR", "댓글 붙여넣기", "CSV / Excel 업로드"]
    )

    with api_tab:
        st.subheader("공식 API에서 댓글 가져오기")
        api_provider = st.selectbox("API 제공자", ["YouTube Data API", "X API"], key="api_provider")
        if api_provider == "YouTube Data API":
            video_url = st.text_input(
                "YouTube 영상 URL 또는 ID",
                key="youtube_video_url",
                placeholder="https://www.youtube.com/watch?v=...",
            )
            st.caption("최신순 최상위 댓글을 한 번에 최대 50건 가져옵니다. 답글은 별도 단계에서 지원합니다.")
            if not os.getenv("YOUTUBE_API_KEY"):
                st.info("YOUTUBE_API_KEY가 설정되면 연결할 수 있습니다. 이 키는 화면에 표시하지 않습니다.")
            if st.button("YouTube 댓글 50건 가져오기", type="primary", key="fetch_youtube"):
                api_key = os.getenv("YOUTUBE_API_KEY", "")
                if not api_key:
                    st.warning("YOUTUBE_API_KEY 설정이 필요합니다. 스크린샷, 붙여넣기 또는 파일 업로드를 이용할 수 있습니다.")
                elif not video_url.strip():
                    st.warning("먼저 YouTube 영상 URL 또는 ID를 입력해 주세요.")
                else:
                    metadata = CollectionMetadata(
                        source="YouTube Data API",
                        source_url=video_url.strip(),
                        industry=st.session_state.get("industry", INDUSTRIES[0]),
                        product_name=st.session_state.get("product_name", ""),
                    )
                    try:
                        with st.spinner("YouTube 공식 API에서 최대 50건을 가져옵니다"):
                            page = fetch_youtube_comments(video_url, api_key=api_key, metadata=metadata)
                        if page.records:
                            _queue_records(
                                page.records,
                                label="YouTube Data API",
                                api_context={
                                    "provider": "youtube",
                                    "video_url": video_url.strip(),
                                    "metadata": metadata.model_dump(),
                                    "next_token": page.next_token,
                                },
                            )
                        else:
                            st.info("공개된 댓글이 없거나 가져올 댓글이 없습니다.")
                    except ValueError as error:
                        st.error(str(error))
        else:
            query = st.text_input("검색어", key="x_query", placeholder="韓国")
            japanese_only = st.checkbox("일본어 게시물만 검색", value=True, key="x_japanese_only")
            st.caption("최근 7일의 X 게시물을 검색합니다. Yahoo!リアルタイム検索과 결과·순서는 다를 수 있습니다.")
            st.warning("X API는 게시물 읽기 사용량에 따라 과금됩니다. 실행 전에 X 개발자 콘솔의 현재 요금을 확인해 주세요.")
            if not os.getenv("X_API_BEARER_TOKEN"):
                st.info("X_API_BEARER_TOKEN이 설정되면 연결할 수 있습니다. 이 토큰은 화면에 표시하지 않습니다.")
            if st.button("X 게시물 50건 가져오기", type="primary", key="fetch_x"):
                api_token = os.getenv("X_API_BEARER_TOKEN", "")
                if not api_token:
                    st.warning("X_API_BEARER_TOKEN 설정이 필요합니다. 검색 결과를 직접 복사해 붙여넣을 수도 있습니다.")
                elif not query.strip():
                    st.warning("먼저 검색어를 입력해 주세요.")
                else:
                    api_query = query.strip()
                    if japanese_only and "lang:" not in api_query:
                        api_query += " lang:ja"
                    metadata = CollectionMetadata(
                        source="X 공식 API",
                        industry=st.session_state.get("industry", INDUSTRIES[0]),
                        product_name=st.session_state.get("product_name", ""),
                    )
                    try:
                        with st.spinner("X 공식 API에서 최대 50건을 가져옵니다"):
                            page = fetch_x_recent(api_query, api_token=api_token, metadata=metadata)
                        if page.records:
                            _queue_records(
                                page.records,
                                label="X 공식 API",
                                api_context={
                                    "provider": "x",
                                    "query": api_query,
                                    "metadata": metadata.model_dump(),
                                    "next_token": page.next_token,
                                },
                            )
                        else:
                            st.info("검색어에 해당하는 게시물이 없습니다.")
                    except ValueError as error:
                        st.error(str(error))
        with st.expander("다른 출처의 공식 API 상태"):
            st.markdown(
                "- **네이버웹툰:** 공식 승낙이나 허용된 API 경로가 확인되지 않아 자동 호출하지 않습니다.\n"
                "- **Qoo10:** 판매자용 QAPI 문서는 있으나, 현재 공개 문서에서 일반 상품 리뷰 본문을 가져오는 경로는 확인되지 않았습니다.\n"
                "- **Rakuten:** 공개 API는 상품의 리뷰 수와 평균 점수 중심입니다. 리뷰 본문은 파일·스크린샷·붙여넣기로 입력해 주세요."
            )
        st.caption("API 수집 결과도 먼저 화면에서 확인한 뒤 분석에 사용합니다.")

    with paste_tab:
        with st.expander("테스트용 가상 데이터 (실제 사이트에서 가져온 댓글이 아님)"):
            st.caption("가상 댓글 6건을 미리보기로 확인할 수 있습니다.")
            sample_path = Path(__file__).with_name("data") / "sample_comments.csv"
            try:
                sample = read_comment_file(sample_path.name, sample_path.read_bytes())
                st.text("\n".join(sample["text"].dropna().astype(str)))
            except (OSError, ValueError, KeyError):
                st.info("가상 댓글 미리보기를 불러오지 못했습니다.")
        paste_separator = st.radio(
            "댓글 구분 방식",
            list(TEXT_SEPARATORS),
            key="paste_separator",
            horizontal=True,
        )
        comment_text = st.text_area(
            "댓글 원문 붙여넣기",
            key="comment_text",
            height=260,
            placeholder="원본 페이지에서 복사한 댓글을 붙여넣으세요.",
            help="자동 구분이 원문과 다르면 댓글 사이에 ---를 한 줄씩 넣고 ‘--- 줄에서만 나누기’를 선택하세요.",
        )
        if st.button("댓글을 50건씩 나눠 검토", type="primary", key="queue_pasted"):
            if not comment_text.strip():
                st.warning("댓글 본문을 입력해 주세요.")
            else:
                metadata = _current_metadata()
                if metadata:
                    separator = TEXT_SEPARATORS[paste_separator]
                    records = build_records_from_text(comment_text, metadata, separator=separator)
                    duplicates = len(records) - len({record.original_text for record in records})
                    if duplicates:
                        st.warning(f"같은 문구가 {duplicates}번 반복됩니다. 작성자가 다를 수 있어 자동 제거하지 않았습니다.")
                    _queue_records(records, label="직접 붙여넣기")

    with file_tab:
        uploaded = st.file_uploader("댓글 파일 선택", type=["csv", "xlsx"], key="comment_file")
        if uploaded:
            try:
                frame = read_comment_file(uploaded.name, uploaded.getvalue())
                if frame.empty or len(frame.columns) == 0:
                    st.warning("파일에 읽을 수 있는 댓글 데이터가 없습니다.")
                else:
                    st.caption(f"{len(frame):,}행 · {len(frame.columns)}개 열을 읽었습니다. 열 이름은 파일마다 달라도 됩니다.")
                    columns = list(frame.columns)
                    text_default = guess_column(columns, ["text", "comment", "review", "본문", "내용", "댓글"]) or columns[0]
                    text_column = st.selectbox("댓글 본문 열 (필수)", columns, index=columns.index(text_default), key="file_text_column")
                    optional_columns = ["사용 안 함", *columns]
                    id_default = guess_column(columns, ["comment_id", "review_id", "댓글id", "commentid", "投稿ID"])
                    author_default = guess_column(columns, ["author", "username", "nickname", "작성자", "닉네임", "投稿者"])
                    date_default = guess_column(columns, ["date", "time", "posted", "작성일", "날짜", "投稿日"])
                    rating_default = guess_column(columns, ["rating", "score", "별점", "평점", "評価"])
                    url_default = guess_column(columns, ["record_url", "review_url", "url", "link", "원문링크"])
                    optional_columns_layout = st.columns(5)
                    with optional_columns_layout[0]:
                        id_column = st.selectbox("댓글 ID 열 (선택)", optional_columns, index=optional_columns.index(id_default) if id_default else 0, key="file_id_column")
                    with optional_columns_layout[1]:
                        author_column = st.selectbox("작성자 열 (선택)", optional_columns, index=optional_columns.index(author_default) if author_default else 0, key="file_author_column")
                    with optional_columns_layout[2]:
                        date_column = st.selectbox("작성일 열 (선택)", optional_columns, index=optional_columns.index(date_default) if date_default else 0, key="file_date_column")
                    with optional_columns_layout[3]:
                        rating_column = st.selectbox("별점 열 (선택)", optional_columns, index=optional_columns.index(rating_default) if rating_default else 0, key="file_rating_column")
                    with optional_columns_layout[4]:
                        url_column = st.selectbox("원문 링크 열 (선택)", optional_columns, index=optional_columns.index(url_default) if url_default else 0, key="file_url_column")
                    st.dataframe(frame.head(5), hide_index=True, use_container_width=True)
                    if st.button("파일 댓글을 50건씩 나눠 검토", type="primary", key="queue_file"):
                        metadata = _current_metadata()
                        if metadata:
                            result = records_from_dataframe(
                                frame,
                                metadata,
                                text_column=text_column,
                                id_column=None if id_column == "사용 안 함" else id_column,
                                author_column=None if author_column == "사용 안 함" else author_column,
                                date_column=None if date_column == "사용 안 함" else date_column,
                                rating_column=None if rating_column == "사용 안 함" else rating_column,
                                url_column=None if url_column == "사용 안 함" else url_column,
                            )
                            if result.blank_rows:
                                st.info(f"빈 댓글 {result.blank_rows}건은 제외했습니다.")
                            if result.duplicate_ids:
                                st.info(f"같은 댓글 ID {result.duplicate_ids}건은 중복 제거했습니다. ID가 다른 동일 문구는 보존합니다.")
                            if result.invalid_ratings:
                                st.warning(f"별점을 숫자로 읽지 못한 {result.invalid_ratings}건은 별점 없이 가져옵니다.")
                            _queue_records(result.records, label=uploaded.name)
            except ValueError as error:
                st.error(str(error))

    with image_tab:
        st.write("글자 추출 버튼을 누르면 선택한 파일이 Upstage OCR로 전송됩니다. 파일당 최대 20MB입니다.")
        documents = st.file_uploader(
            "댓글 스크린샷 또는 PDF 선택 (JPG, PNG, PDF)",
            type=["jpg", "jpeg", "png", "pdf"],
            accept_multiple_files=True,
            key="comment_images",
        )
        if st.button("선택한 파일에서 글자 추출", key="extract_ocr"):
            api_key = os.getenv("UPSTAGE_API_KEY", "")
            if not documents:
                st.info("먼저 댓글 스크린샷 또는 PDF를 선택해 주세요.")
            elif not api_key:
                st.warning("이미지와 PDF를 읽으려면 Upstage OCR 설정이 필요합니다. 댓글 붙여넣기는 바로 사용할 수 있습니다.")
            else:
                extracted_texts = []
                progress = st.progress(0, text="파일에서 글자를 읽고 있습니다")
                for file_index, document in enumerate(documents, start=1):
                    try:
                        extracted = extract_image_text(document.name, document.getvalue(), api_key=api_key)
                        if extracted:
                            extracted_texts.append(extracted)
                        else:
                            st.warning(f"{file_index}번 파일에서 글자를 찾지 못했습니다.")
                    except ValueError as error:
                        st.error(f"{file_index}번 파일: {error}")
                    progress.progress(file_index / len(documents), text=f"파일 {file_index}/{len(documents)} 처리")
                if extracted_texts:
                    st.session_state["ocr_text"] = "\n\n".join(extracted_texts)
        ocr_text = st.text_area(
            "추출된 댓글 원문 확인 및 수정",
            key="ocr_text",
            height=260,
            help="OCR이 읽은 문구를 원본과 대조하세요. 댓글 사이에 ---를 넣어 직접 나눌 수도 있습니다.",
        )
        ocr_separator = st.radio(
            "OCR 댓글 구분 방식",
            list(TEXT_SEPARATORS),
            key="ocr_separator",
            horizontal=True,
        )
        if st.button("확인한 OCR 결과를 50건 묶음으로 불러오기", type="primary", key="queue_ocr"):
            metadata = _current_metadata()
            if metadata:
                _queue_records(
                    build_records_from_text(ocr_text or "", metadata, separator=TEXT_SEPARATORS[ocr_separator]),
                    label="스크린샷·PDF OCR",
                )

    _render_batch_review()

    state = _collection_state()
    if state["accepted"]:
        st.divider()
        st.metric("이번 입력에서 확인한 댓글", f"{len(state['accepted']):,}건")
        st.caption("현재 단계에서는 입력 결과를 브라우저 세션에 보관합니다. 분석 이력의 로컬 저장은 다음 단계에서 연결합니다.")


def _render_placeholder_page(page: str) -> None:
    st.title(page)
    st.info("이 화면은 데이터 입력 단계 확인 후 다음 개발 단계에서 연결합니다.")


def _render_development_pages() -> None:
    with st.sidebar:
        st.title("JMIA")
        st.caption("일본 시장 댓글 분석")
        selected_page = st.radio("메뉴", MENU, index=1, label_visibility="collapsed")
        st.divider()
        st.caption("공식 API · OCR · 직접 입력")

    if selected_page == "댓글 분석":
        _render_input_page()
    elif selected_page == "Qoo10 상품 분석":
        render_qoo10_page(model=MODEL, run_feature=run_feature)
    elif selected_page == "홈":
        st.title("Japanese Market Intelligence Agent")
        st.write("일본 소비자 댓글을 입력하고, 반응을 분석해 마케팅 의사결정에 활용합니다.")
        st.info("먼저 '댓글 분석'에서 직접 입력·파일 업로드·스크린샷 OCR 입력을 확인해 주세요.")
    else:
        _render_placeholder_page(selected_page)


# 바꿀 자리: 화면 글(탭 제목, 제목, 설명, 입력 칸 이름, 버튼 글자, 안내 문장)
st.set_page_config(page_title="큐텐재팬 스킨케어 상품 찾기", page_icon="📊", layout="wide")
st.markdown(
    """
    <style>
    .stApp { background: linear-gradient(135deg, #f7f7ff 0%, #f5f7fc 55%, #f8faff 100%); color: #1e214d; }
    [data-testid="stSidebar"] { background: linear-gradient(180deg, #191743 0%, #242160 100%); }
    [data-testid="stSidebar"] * { color: #f4f8ff !important; }
    .block-container { max-width: 1200px; padding-top: 2rem; }
    [data-testid="stMetric"] { background: white; border: 1px solid #e4e4f5; padding: 1rem; border-radius: 14px; box-shadow: 0 4px 16px #2421600d; }
    [data-testid="stBaseButton-primary"], button[kind="primary"] { background: #6958f5 !important; background-image: linear-gradient(90deg, #635bfa, #7a43e8) !important; color: white !important; border: 0 !important; }
    [data-testid="stTabs"] button[aria-selected="true"], [role="tab"][aria-selected="true"] { color: #6049e8 !important; border-bottom-color: #6958f5 !important; }
    [data-testid="stAlert"] { border-radius: 12px; }
    div[data-testid="stFileUploader"] section { border-color: #bcb5ff; background: #ffffffb8; }
    </style>
    """,
    unsafe_allow_html=True,
)

if st.query_params.get("view") == "development":
    _render_development_pages()
else:
    render_qoo10_page(model=MODEL, run_feature=run_feature, assignment_only=True)
