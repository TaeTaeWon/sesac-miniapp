import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import requests
from streamlit.testing.v1 import AppTest

from collectors import fetch_youtube_comments, fetch_x_recent
from intake import (
    CollectionMetadata,
    CommentRecord,
    build_records_from_text,
    extract_image_text,
    guess_column,
    records_from_dataframe,
    read_comment_file,
    split_batches,
)


class IntakeScreenTests(unittest.TestCase):
    def setUp(self):
        dotenv = patch("dotenv.load_dotenv")
        dotenv.start()
        self.addCleanup(dotenv.stop)
        self.app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
        self.app.query_params["view"] = "development"
        self.app.run()
        self.assertFalse(self.app.exception)

    def test_sample_preview_preserves_entered_comment_and_separator(self):
        self.app.text_area(key="comment_text").set_value("実際に使った感想です。")
        self.app.radio(key="paste_separator").set_value("빈 줄마다 댓글 하나").run()
        for button in self.app.button:
            if button.key == "load_demo_comments":
                button.click().run()
                break

        self.assertEqual(self.app.text_area(key="comment_text").value, "実際に使った感想です。")
        self.assertEqual(self.app.radio(key="paste_separator").value, "빈 줄마다 댓글 하나")
        preview = next(item for item in self.app.expander if "가상 데이터" in item.label)
        self.assertTrue(any(sample.value.strip() for sample in preview.text))
        self.app.button(key="queue_pasted").click().run()
        batches = self.app.session_state["collection_state"]["batches"]
        self.assertEqual([record.original_text for batch in batches for record in batch], ["実際に使った感想です。"])

    def test_blank_paste_skips_record_creation_and_prompts_for_text(self):
        for value in ("", "  \n\t "):
            with self.subTest(value=value), patch("intake.build_records_from_text") as build_records:
                self.app.text_area(key="comment_text").set_value(value)
                self.app.button(key="queue_pasted").click().run()
                self.assertFalse(self.app.exception)
                build_records.assert_not_called()
                self.assertTrue(any(item.value == "댓글 본문을 입력해 주세요." for item in self.app.warning))

    def test_malformed_upload_uses_korean_error_and_valid_file_recovers(self):
        uploader = self.app.file_uploader(key="comment_file")
        uploader.set_value(("comments.csv", b'text\nvalid\n"unclosed', "text/csv")).run()
        self.assertFalse(self.app.exception)
        self.assertTrue(any("파일 형식이나 내용을 확인해 주세요" in item.value for item in self.app.error))
        self.assertFalse(any(item.key == "file_text_column" for item in self.app.selectbox))

        self.app.file_uploader(key="comment_file").set_value(
            ("comments.csv", "text\n確認できました。\n".encode(), "text/csv")
        ).run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.error)
        self.assertEqual(self.app.selectbox(key="file_text_column").value, "text")


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.metadata = CollectionMetadata(
            source="Qoo10",
            source_url="https://example.com/product",
            industry="뷰티",
            product_name="테스트 세럼",
        )

    def test_pasted_comments_ignore_blank_lines_and_keep_equal_text(self):
        records = build_records_from_text("  良かったです。  \n\n良かったです。\n", self.metadata)

        self.assertEqual([record.original_text for record in records], ["良かったです。", "良かったです。"])

    def test_blank_paste_returns_no_records(self):
        self.assertEqual(build_records_from_text(" \n\t ", self.metadata), [])

    def test_qoo10_scroll_copy_keeps_multiline_reviews_separate(self):
        copied = (
            "★★★★★ 5/5 abc*** 2026.12.06\nオプション：10g\n"
            "使いやすいです。\nまた購入したいです。\n"
            "★★★★☆ 4/5 xyz*** 2026.12.05\n少し塗りにくいです。"
        )
        records = build_records_from_text(copied, self.metadata, separator="auto")
        self.assertEqual([record.original_text for record in records],
                         ["使いやすいです。\nまた購入したいです。", "少し塗りにくいです。"])
        self.assertEqual([(record.rating, record.posted_at) for record in records],
                         [(5, "2026.12.06"), (4, "2026.12.05")])

    def test_naver_scroll_copy_uses_standalone_timestamp(self):
        metadata = self.metadata.model_copy(update={"source": "네이버웹툰"})
        records = build_records_from_text(
            "첫 문장\n두 번째 문장\n2026. 12. 06. 15:20\n다른 댓글\n2026.12.07 09:10",
            metadata, separator="auto",
        )
        self.assertEqual([r.original_text for r in records], ["첫 문장\n두 번째 문장", "다른 댓글"])

    @patch("intake.requests.post")
    def test_pdf_ocr_pages_can_enter_review_batches(self, post):
        post.return_value.json.return_value = {
            "pages": [{"text": "\n---\n".join(f"原文{i}\n続き" for i in range(50))}, {"text": "原文50"}]
        }
        text = extract_image_text("reviews.pdf", b"%PDF-fixture", api_key="test-key")
        records = build_records_from_text(text.replace("\n\n", "\n---\n"), self.metadata, separator="marker")
        self.assertEqual([len(batch) for batch in split_batches(records)], [50, 1])
        self.assertEqual(records[0].original_text, "原文0\n続き")
        self.assertEqual(post.call_args.kwargs["files"]["document"][0], "reviews.pdf")

    def test_blank_line_separator_preserves_multiline_review_body(self):
        records = build_records_from_text(
            "一つ目のレビューです。\n続きの文章です。\n\n二つ目のレビューです。",
            self.metadata,
            separator="blank_line",
        )

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].original_text, "一つ目のレビューです。\n続きの文章です。")
        self.assertEqual(records[1].original_text, "二つ目のレビューです。")

    def test_missing_optional_column_is_not_guessed_from_first_column(self):
        self.assertIsNone(guess_column(["text", "misc"], ["review_id", "comment_id"]))

    def test_comment_body_column_is_not_mistaken_for_comment_id(self):
        columns = ["comment_id", "posted_at", "rating", "text"]

        self.assertEqual(
            guess_column(columns, ["text", "comment_body", "review_body", "comment", "본문", "내용", "댓글"]),
            "text",
        )

    @patch("collectors.requests.get")
    def test_x_official_api_maps_post_id_date_link_and_next_cursor(self, get):
        response = Mock()
        response.json.return_value = {
            "data": [{"id": "123", "text": "コメント本文", "created_at": "2026-12-06T10:00:00Z", "author_id": "45"}],
            "meta": {"next_token": "next-page"},
        }
        get.return_value = response

        page = fetch_x_recent("韓国", api_token="example-token")

        self.assertEqual(page.records[0].source_id, "123")
        self.assertEqual(page.records[0].posted_at, "2026-12-06T10:00:00Z")
        self.assertEqual(page.records[0].original_text, "コメント本文")
        self.assertEqual(page.records[0].record_url, "https://x.com/i/web/status/123")
        self.assertEqual(page.next_token, "next-page")
        kwargs = get.call_args.kwargs
        self.assertEqual(kwargs["params"]["max_results"], 50)
        self.assertEqual(kwargs["params"]["query"], "韓国")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer example-token")

    def test_x_official_api_requires_token(self):
        with self.assertRaisesRegex(ValueError, "X_API_BEARER_TOKEN"):
            fetch_x_recent("韓国", api_token="")

    def test_x_official_api_rejects_empty_query(self):
        with self.assertRaisesRegex(ValueError, "검색어"):
            fetch_x_recent(" ", api_token="example-token")

    @patch("collectors.requests.get")
    def test_youtube_api_maps_comment_metadata_and_next_page(self, get):
        response = Mock()
        response.json.return_value = {
            "items": [
                {
                    "id": "thread-1",
                    "snippet": {
                        "topLevelComment": {
                            "id": "comment-1",
                            "snippet": {
                                "authorDisplayName": "viewer",
                                "publishedAt": "2026-12-06T10:00:00Z",
                                "likeCount": 7,
                                "textDisplay": "動画についてのコメントです。",
                            },
                        }
                    },
                }
            ],
            "nextPageToken": "next-page",
        }
        get.return_value = response

        page = fetch_youtube_comments(
            "https://www.youtube.com/watch?v=abcdefghijk",
            api_key="example-key",
        )

        self.assertEqual(page.records[0].source_id, "comment-1")
        self.assertEqual(page.records[0].posted_at, "2026-12-06T10:00:00Z")
        self.assertEqual(page.records[0].rating, None)
        self.assertEqual(page.records[0].original_text, "動画についてのコメントです。")
        self.assertEqual(page.records[0].author_name, "viewer")
        self.assertEqual(page.records[0].record_url, "https://www.youtube.com/watch?v=abcdefghijk&lc=comment-1")
        self.assertEqual(page.next_token, "next-page")
        self.assertEqual(get.call_args.kwargs["params"]["maxResults"], 50)
        self.assertEqual(get.call_args.kwargs["params"]["videoId"], "abcdefghijk")

    def test_youtube_api_rejects_unrecognized_video_url(self):
        with self.assertRaisesRegex(ValueError, "영상 주소"):
            fetch_youtube_comments("https://example.com/abc", api_key="example-key")

    def test_file_import_maps_selected_text_and_deduplicates_only_same_source_id(self):
        frame = read_comment_file(
            "comments.csv",
            "comment_id,author,posted_at,rating,url,comment_body\n1,匿名,2026-12-01,5,https://example.com/1,使いやすい\n1,匿名,2026-12-01,5,https://example.com/1,使いやすい\n2,別の人,2026-12-02,4,https://example.com/2,使いやすい\n".encode(),
        )

        records = records_from_dataframe(
            frame,
            self.metadata,
            text_column="comment_body",
            id_column="comment_id",
            author_column="author",
            date_column="posted_at",
            rating_column="rating",
            url_column="url",
        )

        self.assertEqual(len(records.records), 2)
        self.assertEqual(records.duplicate_ids, 1)
        self.assertEqual([record.source_id for record in records.records], ["1", "2"])
        self.assertEqual([record.posted_at for record in records.records], ["2026-12-01", "2026-12-02"])
        self.assertEqual([record.rating for record in records.records], [5, 4])
        self.assertEqual([record.author_name for record in records.records], ["匿名", "別の人"])
        self.assertEqual([record.record_url for record in records.records], ["https://example.com/1", "https://example.com/2"])
        self.assertEqual([record.original_text for record in records.records], ["使いやすい", "使いやすい"])

    def test_xlsx_file_import_is_supported(self):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["本文", "별점"])
        sheet.append(["香りが好きです", 5])
        payload = io.BytesIO()
        workbook.save(payload)

        frame = read_comment_file("comments.xlsx", payload.getvalue())

        self.assertEqual(frame.iloc[0]["本文"], "香りが好きです")

    def test_more_than_fifty_records_are_split_in_order(self):
        records = [CommentRecord(source="기타", industry="기타", original_text=f"댓글 {index}") for index in range(51)]

        batches = split_batches(records)

        self.assertEqual([len(batch) for batch in batches], [50, 1])
        self.assertEqual(batches[0][0].original_text, "댓글 0")
        self.assertEqual(batches[1][0].original_text, "댓글 50")

    @patch("intake.requests.post")
    def test_ocr_uses_upstage_and_returns_extracted_text(self, post):
        response = Mock()
        response.json.return_value = {"text": "抽出したコメント"}
        post.return_value = response

        text = extract_image_text("screen.png", b"image-bytes", api_key="test-key")

        self.assertEqual(text, "抽出したコメント")
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.upstage.ai/v1/document-digitization")
        self.assertEqual(kwargs["data"], {"model": "ocr"})
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")

    def test_ocr_requires_api_key(self):
        with self.assertRaisesRegex(ValueError, "UPSTAGE_API_KEY"):
            extract_image_text("screen.png", b"image-bytes", api_key="")

    @patch("intake.requests.post")
    def test_ocr_credit_error_gives_korean_guidance(self, post):
        response = Mock(status_code=403)
        post.side_effect = requests.HTTPError(response=response)

        with self.assertRaisesRegex(ValueError, "크레딧"):
            extract_image_text("screen.png", b"image-bytes", api_key="test-key")

    @patch("intake.requests.post")
    def test_ocr_rejects_unexpected_response_shape(self, post):
        response = Mock()
        response.json.return_value = ["unexpected"]
        post.return_value = response

        with self.assertRaisesRegex(ValueError, "예상과 다른 형식"):
            extract_image_text("screen.png", b"image-bytes", api_key="test-key")


if __name__ == "__main__":
    unittest.main()
