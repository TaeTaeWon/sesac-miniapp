import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from streamlit.testing.v1 import AppTest

from qoo10 import (
    Listing,
    analyze_reviews,
    group_listings,
    persona_result,
    product_reviews,
    search_url,
    translate_query,
)


def _click_summary_buttons(ui, *keys):
    pending = set(keys)

    def click(_label, *, key, on_click=None, args=()):
        if key not in pending:
            return False
        pending.remove(key)
        if on_click is not None:
            on_click(*args)
        return True

    ui.button.side_effect = click


class Qoo10Tests(unittest.TestCase):
    def test_brand_and_product_search_show_catalog_matches_without_solar(self):
        from qoo10_page import _render_search

        for query, count in (("네이처 리퍼블릭", 3), ("비타페어C 세럼 45ml", 1), ("메디큐브 제로 모공 패드", 1)):
            with self.subTest(query=query), patch("qoo10_page.st") as ui:
                ui.session_state = {}
                ui.text_input.return_value = query
                ui.form_submit_button.return_value = True
                ui.button.return_value = False
                runner = Mock()
                _render_search("demo-model", runner, assignment_only=True)
                runner.assert_not_called()
                self.assertEqual(ui.button.call_count, count)
                self.assertTrue(any(f"확인한 스킨케어 상품 {count}개" in call.args[0] for call in ui.caption.call_args_list))
                if "메디큐브" in query:
                    self.assertTrue(any(call.args[0].startswith("9위 ·") for call in ui.link_button.call_args_list))
                else:
                    captions = [call.args[0] for call in ui.caption.call_args_list]
                    self.assertEqual(captions.count("공식 기초화장품 1~200위에 없음"), count)

    def test_nature_republic_search_shows_only_verified_skincare_and_saved_reviews(self):
        app = AppTest.from_file("../app.py").run()
        next(field for field in app.text_input if field.label == "한국어 상품 검색어").set_value("네이처리퍼블릭")
        next(button for button in app.button if button.label == "일본어로 검색").click().run()
        self.assertEqual(sum(caption.value == "공식 기초화장품 1~200위에 없음" for caption in app.caption), 3)
        self.assertTrue(any("2026-12-08 15:49" in caption.value for caption in app.caption))

        for item_id, counts, aspects in (
            ("1095043950", (41, 1, 8), [(17, 0, 0), (3, 0, 0), (18, 1, 4), (6, 0, 0), (8, 0, 0), (0, 0, 0)]),
            ("1095044043", (42, 2, 6), [(19, 0, 1), (3, 0, 0), (21, 0, 5), (4, 1, 0), (8, 0, 0), (1, 1, 0)]),
            ("1085150351", (34, 3, 13), [(10, 0, 1), (6, 0, 0), (9, 0, 3), (1, 0, 0), (8, 1, 1), (0, 4, 0)]),
        ):
            with self.subTest(item_id=item_id):
                button = app.button(key=f"qoo10_summary_{item_id}_open")
                button.click().run()
                self.assertTrue(any("리뷰 확인일 2026-12-08 · 분석 50건" in caption.value for caption in app.caption))
                for label, count in zip(("긍정", "부정", "중립"), counts):
                    self.assertTrue(any(entry.value.startswith(f"**{label} {count}건**") for entry in app.markdown))
                self.assertEqual(len(app.table), 1)
                table = app.table[0].value
                self.assertEqual(table["측면"].tolist(), ["제형·사용감", "보습감", "체감 효과", "자극·피부 적합성", "향", "용기·사용 편의"])
                self.assertEqual(list(table[["긍정", "부정", "중립"]].itertuples(index=False, name=None)), aspects)
                self.assertTrue(table["요약"].str.len().gt(0).all())
                app.button(key=f"qoo10_summary_{item_id}_open").click().run()
        self.assertFalse(app.exception)

    def test_url_opens_own_summary_independently_of_search_and_keeps_detail_link(self):
        app = AppTest.from_file("../app.py").run()
        item_id = "1106927169"
        url = f"https://www.qoo10.jp/g/{item_id}"
        next(field for field in app.text_input if field.label == "큐텐재팬 상품 상세 URL").set_value(url)
        next(button for button in app.button if button.label == "상품 주소 확인").click().run()
        self.assertFalse(app.get("file_uploader"))
        next(field for field in app.text_input if field.label == "한국어 상품 검색어").set_value("셀리맥스")
        next(button for button in app.button if button.label == "일본어로 검색").click().run()
        app.button(key=f"qoo10_url_summary_{item_id}_open").click().run()
        self.assertTrue(any("분석 50건" in caption.value for caption in app.caption))
        self.assertTrue(any(link.proto.url == url for link in app.get("link_button")))
        app.button(key="qoo10_summary_1106927169_open").click().run()
        self.assertEqual(len(app.get("file_uploader")), 2)
        self.assertFalse(app.exception)

    def test_url_without_saved_summary_offers_authorized_review_file(self):
        app = AppTest.from_file("../app.py").run()
        item_id = "1030985255"
        next(field for field in app.text_input if field.label == "큐텐재팬 상품 상세 URL").set_value(f"https://www.qoo10.jp/g/{item_id}")
        next(button for button in app.button if button.label == "상품 주소 확인").click().run()
        app.button(key=f"qoo10_url_summary_{item_id}_open").click().run()
        self.assertTrue(any("확인한 리뷰 요약이 없습니다" in message.value for message in app.info))
        self.assertEqual(len(app.get("file_uploader")), 1)
        self.assertFalse(app.exception)

    def test_summary_closes_on_second_click_and_stays_closed_on_repeat_search(self):
        app = AppTest.from_file("../app.py").run()
        next(field for field in app.text_input if field.label == "한국어 상품 검색어").set_value("스킨케어")
        next(button for button in app.button if button.label == "일본어로 검색").click().run()
        self.assertEqual(len(app.get("file_uploader")), 0)
        key = "qoo10_summary_1106927169_open"
        app.button(key=key).click().run()
        self.assertEqual(app.button(key=key).label, "상품·리뷰 요약 닫기")
        self.assertEqual(len(app.get("file_uploader")), 1)
        app.button(key=key).click().run()
        self.assertEqual(app.button(key=key).label, "상품·리뷰 요약 보기")
        self.assertEqual(len(app.get("file_uploader")), 0)
        app.button(key=key).click().run()
        next(button for button in app.button if button.label == "일본어로 검색").click().run()
        self.assertEqual(app.button(key=key).label, "상품·리뷰 요약 보기")
        self.assertEqual(len(app.get("file_uploader")), 0)
        self.assertFalse(app.exception)

    def test_ranked_summaries_show_aspects_from_the_same_sample_and_keep_overall_counts(self):
        app = AppTest.from_file("../app.py").run()
        next(field for field in app.text_input if field.label == "한국어 상품 검색어").set_value("스킨케어")
        next(button for button in app.button if button.label == "일본어로 검색").click().run()
        app.button(key="qoo10_summary_1106927169_open").click().run()

        for label, count in (("긍정", 26), ("부정", 1), ("중립", 23)):
            self.assertTrue(any(entry.value.startswith(f"**{label} {count}건**") for entry in app.markdown))
        self.assertEqual(len(app.table), 1)
        table = app.table[0].value
        self.assertEqual(list(table[["측면", "긍정", "부정", "중립"]].itertuples(index=False, name=None)), [
            ("제형·사용감", 1, 0, 0), ("보습감", 0, 0, 0), ("체감 효과", 11, 0, 15),
            ("자극·피부 적합성", 5, 3, 0), ("향", 1, 0, 0), ("용기·사용 편의", 1, 0, 0),
        ])
        self.assertTrue(table["요약"].str.len().gt(0).all())
        app.button(key="qoo10_summary_1106927169_open").click().run()
        for item_id, overall, aspects in (
            ("775669909", (38, 1, 11), [(9, 0, 1), (2, 0, 0), (20, 2, 4), (3, 0, 0), (1, 0, 1), (1, 0, 0)]),
            ("1114201571", (38, 0, 12), [(7, 0, 0), (12, 0, 0), (4, 0, 2), (3, 0, 0), (0, 0, 0), (0, 0, 0)]),
            ("1209956999", (28, 8, 14), [(7, 0, 0), (11, 1, 0), (8, 0, 16), (10, 1, 0), (0, 0, 1), (1, 11, 1)]),
            ("1079609281", (44, 1, 5), [(18, 0, 1), (21, 0, 0), (7, 0, 0), (6, 0, 0), (1, 1, 0), (0, 0, 0)]),
        ):
            with self.subTest(item_id=item_id):
                key = f"qoo10_summary_{item_id}_open"
                app.button(key=key).click().run()
                for label, count in zip(("긍정", "부정", "중립"), overall, strict=True):
                    self.assertTrue(any(entry.value.startswith(f"**{label} {count}건**") for entry in app.markdown))
                self.assertEqual(len(app.table), 1)
                result = app.table[0].value
                self.assertEqual(result["측면"].tolist(), table["측면"].tolist())
                self.assertEqual(list(result[["긍정", "부정", "중립"]].itertuples(index=False, name=None)), aspects)
                self.assertTrue(result["요약"].str.len().gt(0).all())
                app.button(key=key).click().run()
        self.assertFalse(app.exception)

    def test_ranked_summaries_show_only_the_selected_products_official_features(self):
        from qoo10_page import _render_search

        for item_id, brand, marker, counts in (
            ("775669909", "메디큐브", "AHA", (38, 1, 11)),
            ("1114201571", "아누아", "히알루론산", (38, 0, 12)),
            ("1209956999", "셀리맥스", "듀얼", (28, 8, 14)),
            ("1079609281", "에스트라", "세라마이드", (44, 1, 5)),
        ):
            with self.subTest(item_id=item_id), patch("qoo10_page.st") as ui:
                ui.session_state = {}
                ui.text_input.return_value = "스킨케어"
                ui.form_submit_button.return_value = True
                _click_summary_buttons(ui, f"qoo10_summary_{item_id}_open")
                ui.file_uploader.return_value = None
                runner = Mock()

                _render_search("demo-model", runner, assignment_only=True)

                self.assertEqual(ui.button.call_count, 5)
                ui.subheader.assert_any_call("제품 특징")
                self.assertIn(marker, str(ui.write.call_args_list))
                self.assertIn(f"{brand} 공식 상품 설명", str(ui.markdown.call_args_list))
                self.assertTrue(ui.file_uploader.call_args.kwargs["key"].endswith(item_id))
                ui.subheader.assert_any_call("구매자 반응 요약")
                self.assertEqual(
                    sum("분석 50건" in call.args[0] for call in ui.caption.call_args_list), 1,
                )
                self.assertIn("리뷰 확인일 2026-12-08", str(ui.caption.call_args_list))
                for sentiment, count in zip(("긍정", "부정", "중립"), counts, strict=True):
                    self.assertIn(f"**{sentiment} {count}건**", str(ui.markdown.call_args_list))
                self.assertIn(f"goodscode={item_id}", str(ui.markdown.call_args_list))
                runner.assert_not_called()

    def test_same_review_text_and_file_id_do_not_share_permission_or_results_between_products(self):
        from qoo10_page import _render_search

        with patch("qoo10_page.st") as ui:
            ui.session_state = {}
            ui.text_input.return_value = "스킨케어"
            ui.form_submit_button.return_value = True
            _click_summary_buttons(
                ui,
                "qoo10_summary_775669909_open", "qoo10_summary_1114201571_open", "qoo10_summary_775669909_analyze",
            )
            uploaded = ui.file_uploader.return_value
            uploaded.name = "mixed.csv"
            uploaded.file_id = "same-file"
            uploaded.getvalue.return_value = (
                "商品番号,レビュー内容\n775669909,使いやすいです。\n1114201571,使いやすいです。"
            ).encode()
            ui.selectbox.side_effect = ["レビュー内容", "商品番号"] * 2
            ui.checkbox.side_effect = [True, False]
            runner = Mock(return_value={"strengths": [("사용감", 1)], "drawbacks": [], "popularity_factors": []})

            _render_search("demo-model", runner, assignment_only=True)

            runner.assert_called_once()
            reviews = runner.call_args.args[1]
            self.assertEqual(len(reviews), 1)
            self.assertIn("775669909", reviews[0].source_url)
            keys = [call.kwargs["key"] for call in ui.checkbox.call_args_list]
            self.assertEqual(len(set(keys)), 2)
            self.assertEqual(sum("분석한 리뷰 1건" in call.args[0] for call in ui.caption.call_args_list), 1)

    def test_summary_does_not_accept_unfiltered_reviews_when_product_column_is_available(self):
        from qoo10_page import _render_ranked_product_summary

        with patch("qoo10_page.st") as ui:
            ui.session_state = {}
            ui.button.return_value = True
            uploaded = ui.file_uploader.return_value
            uploaded.name = "mixed.csv"
            uploaded.file_id = "mixed"
            uploaded.getvalue.return_value = "商品番号,レビュー内容\n1106927169,別の商品です。".encode()
            runner = Mock()

            for selected_column in (None, "商品番号"):
                ui.selectbox.side_effect = ["レビュー内容", selected_column]
                _render_ranked_product_summary("메디큐브", "제로 모공 패드", "775669909", "demo-model", runner)

            ui.checkbox.assert_not_called()
            runner.assert_not_called()
            self.assertIn("일치하는 리뷰 원문이 없습니다", ui.info.call_args.args[0])

    def test_first_place_summary_shows_official_features_without_reviews(self):
        from qoo10_page import _render_search

        with patch("qoo10_page.st") as ui:
            ui.session_state = {}
            ui.text_input.return_value = "스킨케어"
            ui.form_submit_button.return_value = True
            _click_summary_buttons(ui, "qoo10_summary_1106927169_open")
            ui.file_uploader.return_value = None
            runner = Mock()
            _render_search("demo-model", runner, assignment_only=True)

            self.assertEqual(ui.button.call_args.args[0], "상품·리뷰 요약 보기")
            ui.subheader.assert_any_call("제품 특징")
            self.assertIn("0.1%", str(ui.write.call_args_list))
            self.assertIn("goodscode=1106927169", str(ui.link_button.call_args_list))
            self.assertNotIn("인기 요인 추정", str(ui.subheader.call_args_list))
            ui.subheader.assert_any_call("구매자 반응 요약")
            self.assertIn("2026-12-08", str(ui.caption.call_args_list))
            self.assertIn("분석 50건", str(ui.caption.call_args_list))
            for label in ("긍정 26건", "부정 1건", "중립 23건"):
                self.assertIn(f"**{label}**", str(ui.markdown.call_args_list))
            runner.assert_not_called()

    def test_first_place_summary_requires_permission_and_counts_only_matching_reviews(self):
        from qoo10_page import _render_search

        item_id = "1106927169"
        with patch("qoo10_page.st") as ui:
            ui.session_state = {}
            ui.text_input.return_value = "스킨케어"
            ui.form_submit_button.return_value = True
            _click_summary_buttons(
                ui,
                f"qoo10_summary_{item_id}_open", f"qoo10_summary_{item_id}_analyze",
            )
            uploaded = ui.file_uploader.return_value
            uploaded.name = "reviews.csv"
            uploaded.file_id = "reviews"
            rows = ["商品番号,レビュー内容", "775669909,別の商品のレビュー", "1106927169,"]
            rows.extend(f"1106927169,使いやすかったです。{index}" for index in range(54))
            uploaded.getvalue.return_value = "\n".join(rows).encode()
            ui.selectbox.side_effect = ["レビュー内容", "商品番号"] * 2
            ui.checkbox.side_effect = [False, True]
            runner = Mock(return_value={"strengths": [("사용감", 2)], "drawbacks": [], "popularity_factors": []})

            _render_search("demo-model", runner, assignment_only=True)
            runner.assert_not_called()
            ui.form_submit_button.return_value = False
            _render_search("demo-model", runner, assignment_only=True)

            reviews = runner.call_args.args[1]
            self.assertEqual(len(reviews), 50)
            self.assertTrue(all("使いやすかった" in review.original_text for review in reviews))
            self.assertIn("분석한 리뷰 50건", str(ui.caption.call_args_list))
            ui.markdown.assert_any_call("**인기 요인 추정**")

    def test_ranked_review_summary_counts_unique_evidence_and_omits_single_popularity_mentions(self):
        from qoo10 import summarize_ranked_reviews

        reviews = product_reviews([
            Listing("상점", "브랜드", "세럼", "15mL", 1, "", "https://www.qoo10.jp/g/1106927169",
                    "使いやすかったです。\n刺激を感じました。")
        ])
        payload = {
            "strengths": [{"label": "사용감", "review_ids": [1, 1]}],
            "drawbacks": [{"label": "자극감", "review_ids": [2]}],
            "popularity_factors": [{"label": "추천", "review_ids": [1]}],
        }
        with patch("qoo10._solar_json", return_value=payload) as solar:
            result = summarize_ranked_reviews(reviews, model="demo-model")
            self.assertEqual(result, {
                "strengths": [("사용감", 1)], "drawbacks": [("자극감", 1)], "popularity_factors": [],
            })
            self.assertEqual([entry["id"] for entry in json.loads(solar.call_args.args[1])], [1, 2])
            payload["drawbacks"][0]["review_ids"] = [3]
            with self.assertRaises(ValueError):
                summarize_ranked_reviews(reviews, model="demo-model")

    def test_direct_product_link_does_not_require_listing_registration(self):
        from qoo10_page import _render_product_url

        for url in (
            "https://www.qoo10.jp/gmkt.inc/Goods/Goods.aspx?goodscode=1030985255",
            "https://www.qoo10.jp/g/1030985255",
        ):
            with self.subTest(url=url), patch("qoo10_page.st") as ui:
                ui.session_state = {}
                ui.text_input.return_value = url
                _render_product_url("demo-model", Mock())
                ui.form_submit_button.return_value = False
                _render_product_url("demo-model", Mock())
                self.assertEqual(ui.link_button.call_count, 2)
                ui.link_button.assert_called_with("상품 상세 열기", url)
        for invalid_url in ("", "https://www.qoo10.jp.example.com/item/1001", search_url("スキンケア")):
            with self.subTest(url=invalid_url), patch("qoo10_page.st") as ui:
                ui.session_state = {"qoo10_open_url": url}
                ui.text_input.return_value = invalid_url
                _render_product_url("demo-model", Mock())
                ui.link_button.assert_not_called()
                self.assertIn("상품 상세 URL", ui.warning.call_args.args[0])

    def test_search_uses_encoded_solar_keyword(self):
        response = {"choices": [{"message": {"content": '{"keyword":"保湿美容液 & 30mL"}'}}]}
        with patch("qoo10.chat", return_value=response) as solar:
            keyword = translate_query("수분 세럼 30mL", model="demo-model")
        self.assertEqual(solar.call_args.kwargs["model"], "demo-model")
        self.assertEqual(parse_qs(urlsplit(search_url(keyword)).query)["keyword"], ["保湿美容液 & 30mL"])

    def test_saved_search_results_keep_order_and_only_first_five_unique_products(self):
        from qoo10 import saved_search_products

        html = """
            <a href="/item/999">おすすめ</a>
            <table><caption>Goods Item List</caption>
            <tr><td><a href="/item/1001"><img alt="商品写真"></a>
            <a href="/item/美容液/1001"><strong>保湿</strong>美容液 &amp; 30mL</a>
            <a href="/gmkt.inc/Goods/Goods.aspx?goodscode=1001">同じ商品</a>
            <a href="//external.example/item/1002">別のサイト</a></td></tr></table>
            <table><thead><tr><th>商品名</th></tr></thead><tbody>
        """ + "".join(
            f'<tr><td><a href="/item/{item}">化粧品 {item}</a></td></tr>' for item in range(1002, 1007)
        ) + "</tbody></table>"
        products = saved_search_products(html)
        self.assertEqual(products[0], ("保湿美容液 & 30mL", "https://www.qoo10.jp/item/美容液/1001"))
        self.assertEqual([url.rsplit("/", 1)[-1] for _, url in products], [str(i) for i in range(1001, 1006)])
        self.assertEqual(saved_search_products("<title>アクセス制限に関するご案内</title>"), [])

    def test_search_shows_translated_keyword_and_official_search_link(self):
        from qoo10_page import _render_search

        for query, keyword in (("탄력 에센스", "ハリ美容液"), ("네오젠 레티놀 세럼 30mL", "ネオゼン レチノールセラム 30mL")):
            with self.subTest(query=query), patch("qoo10_page.st") as ui:
                ui.session_state = {}
                ui.text_input.return_value = query
                ui.form_submit_button.return_value = True
                ui.file_uploader.return_value = None
                with patch("qoo10_page.translate_query", return_value=keyword) as translate:
                    _render_search("demo-model", lambda feature, *args, **kwargs: feature(*args, **kwargs))
                translate.assert_called_once_with(query, model="demo-model")
                ui.link_button.assert_called_once_with("큐텐재팬에서 검색 열기", search_url(keyword))
                self.assertIn(keyword, ui.text.call_args.args[0])

    def test_hydrating_serum_search_shows_five_checked_links_before_official_search(self):
        from qoo10 import product_id
        from qoo10_page import _render_search

        for query, keyword in (("수분 세럼", "水分セラム"), ("수분세럼", "保湿美容液")):
            with self.subTest(query=query), patch("qoo10_page.st") as ui:
                ui.session_state = {}
                ui.text_input.return_value = query
                ui.form_submit_button.return_value = True
                runner = Mock(return_value=keyword)
                _render_search("demo-model", runner, assignment_only=True)

                runner.assert_called_once()
                self.assertIn(keyword, ui.text.call_args.args[0])
                self.assertIn("2026-12-10", ui.caption.call_args.args[0])
                links = [call.args for call in ui.link_button.call_args_list]
                self.assertEqual(len(links), 6)
                self.assertEqual(len({product_id(url) for _, url in links[:-1]}), 5)
                self.assertEqual(links[-1], ("큐텐재팬에서 검색 열기", search_url(keyword)))
                ui.file_uploader.assert_not_called()

    def test_general_search_previews_at_most_five_approved_products_before_official_link(self):
        from qoo10_page import _render_search

        keyword = "保湿美容液"
        approved_products = [
            {"name": "허가 목록 테스트 세럼", "url": f"https://www.qoo10.jp/g/{item_id}", "keywords": [keyword]}
            for item_id in range(1001, 1007)
        ]
        approved_products.insert(1, {"name": "중복", "url": "https://m.qoo10.jp/item/example/1001", "keywords": [keyword]})
        approved_products.insert(2, {"name": "다른 주소", "url": "https://example.com/g/1002", "keywords": [keyword]})
        approved_products.insert(3, {"name": "검색에 무관한 크림", "url": "https://www.qoo10.jp/g/1007", "keywords": ["크림"]})
        with patch("qoo10_page.st") as ui, patch("qoo10_page.APPROVED_SEARCH_CATALOG") as catalog:
            catalog.read_text.return_value = json.dumps(approved_products, ensure_ascii=False)
            ui.session_state = {}
            ui.text_input.return_value = "수분 세럼"
            ui.form_submit_button.return_value = True
            runner = Mock(return_value=keyword)
            _render_search("demo-model", runner, assignment_only=True)

            runner.assert_called_once()
            self.assertEqual(runner.call_args.args[1], "수분 세럼")
            self.assertIn(keyword, ui.text.call_args.args[0])
            self.assertEqual(
                [call.args for call in ui.link_button.call_args_list],
                [("허가 목록 테스트 세럼", f"https://www.qoo10.jp/g/{item_id}") for item_id in range(1001, 1006)]
                + [("큐텐재팬에서 검색 열기", search_url(keyword))],
            )
            ui.file_uploader.assert_not_called()

    def test_skincare_search_shows_dated_product_and_brand_rankings_without_upload(self):
        from qoo10_page import _render_search

        with patch("qoo10_page.st") as ui:
            ui.session_state = {}
            ui.text_input.return_value = " 스킨케어 "
            ui.form_submit_button.return_value = True
            ui.button.return_value = False
            ui.file_uploader.return_value = None
            ui.selectbox.return_value = None
            run_feature = Mock(return_value="スキンケア")
            _render_search("demo-model", run_feature)

            run_feature.assert_not_called()
            ui.file_uploader.assert_not_called()
            self.assertEqual(ui.container.call_count, 5)
            ui.container.assert_called_with(horizontal=True, gap="small", vertical_alignment="center")
            captions = " ".join(call.args[0] for call in ui.caption.call_args_list)
            self.assertIn("2026-12-08", captions)
            self.assertIn("판매 수량, 매출액, 서비스 포인트", captions)
            links = [(call.args[0], urlsplit(call.args[1])) for call in ui.link_button.call_args_list]
            for parameter, expected in (
                ("goodscode", ["1106927169", "775669909", "1114201571", "1209956999", "1079609281"]),
                ("brandno", ["66607", "105367", "55360", "57780", "100626"]),
            ):
                ranked = [(label, parse_qs(url.query)[parameter][0]) for label, url in links if parameter in parse_qs(url.query)]
                self.assertEqual([code for _, code in ranked], expected)
                self.assertEqual([label.split()[0] for label, _ in ranked], ["1위", "2위", "3위", "4위", "5위"])
                self.assertTrue(all("대한민국" in label for label, _ in ranked))
            self.assertTrue(any(parse_qs(url.query).get("category") == ["220000159"] for _, url in links))
            self.assertTrue(any(url.path.lower().endswith("/brandlist.aspx") for _, url in links))

    def test_assignment_search_only_shows_links_for_supported_category(self):
        from qoo10_page import _render_search

        for query, keyword, links in (("스킨 케어", "スキンケア", 12), ("샴푸", "シャンプー", 1)):
            with self.subTest(query=query), patch("qoo10_page.st") as ui:
                ui.session_state = {}
                ui.text_input.return_value = query
                ui.form_submit_button.return_value = True
                ui.button.return_value = False
                _render_search("demo-model", Mock(return_value=keyword), assignment_only=True)

                self.assertIn(keyword, ui.text.call_args.args[0])
                self.assertEqual(ui.link_button.call_count, links)
                ui.selectbox.assert_not_called()
                ui.file_uploader.assert_not_called()

    def test_ranked_review_file_only_displays_matching_nonblank_reviews_up_to_fifty(self):
        from qoo10_page import _render_ranked_product_reviews

        for total in (2, 54):
            with self.subTest(total=total), patch("qoo10_page.st") as ui:
                ui.selectbox.side_effect = [0, "レビュー内容", "商品番号"]
                upload = ui.file_uploader.return_value
                upload.name = "reviews.csv"
                upload.file_id = "reviews"
                rows = ["商品番号,レビュー内容", "775669909,別の商品のレビュー", "1106927169,"]
                rows.extend(f'1106927169,"日本語レビュー {index + 1}\n原文の2行目"' for index in range(total))
                upload.getvalue.return_value = "\n".join(rows).encode("utf-8")
                _render_ranked_product_reviews()

                count = min(total, 50)
                self.assertEqual(ui.caption.call_args_list[-1].args[0], f"리뷰 {count}건 표시")
                self.assertEqual(ui.text.call_count, count)
                self.assertEqual(ui.text.call_args_list[0].args[0], "1. 日本語レビュー 1\n原文の2行目")
                self.assertNotIn("別の商品のレビュー", str(ui.text.call_args_list))
                self.assertIn("goodscode=1106927169", ui.link_button.call_args.args[1])

    def test_ranked_review_file_without_product_column_needs_confirmation(self):
        from qoo10_page import _render_ranked_product_reviews

        with patch("qoo10_page.st") as ui:
            upload = ui.file_uploader.return_value
            upload.name = "reviews.csv"
            upload.file_id = "reviews"
            upload.getvalue.return_value = "レビュー内容\n使いやすかったです。".encode("utf-8")
            ui.selectbox.side_effect = [1, "レビュー内容", None, 1, "レビュー内容", None]
            ui.checkbox.side_effect = [False, True]
            _render_ranked_product_reviews()
            ui.text.assert_not_called()
            _render_ranked_product_reviews()
            ui.text.assert_called_once_with("1. 使いやすかったです。")

    def test_product_groups_keep_capacity_quantity_and_options_separate(self):
        listings = [
            Listing("상점 가", "샘플", "수분 세럼", "30 mL", 1, "무향", "https://www.qoo10.jp/item/1001"),
            Listing("상점 나", "샘플", "수분 세럼", "３０ｍＬ", 1, "무향", "https://www.qoo10.jp/item/1002"),
            Listing("상점 나", "샘플", "수분 세럼", "50mL", 1, "무향", "https://www.qoo10.jp/item/1003"),
            Listing("상점 다", "샘플", "수분 세럼", "30mL", 2, "무향", "https://www.qoo10.jp/item/1004"),
            Listing("상점 다", "샘플", "수분 세럼", "30mL", 1, "유향", "https://www.qoo10.jp/item/1005"),
        ]
        self.assertEqual([len(group) for group in group_listings(listings).values()], [2, 1, 1, 1])
        with self.assertRaises(ValueError):
            Listing("상점 가", "샘플", "수분 세럼", "30mL", 1, "무향", "https://www.qoo10.jp.example.com/item/1001")

    def test_review_counts_and_sources_use_selected_product_only(self):
        listings = [
            Listing("상점 가", "샘플", "수분 세럼", "30mL", 1, "기본", "https://www.qoo10.jp/item/1001", "香りが強いです。\n保湿力に期待して買いました。"),
            Listing("상점 나", "샘플", "수분 세럼", "30mL", 1, "기본", "https://www.qoo10.jp/item/1002", "香りが強いです。"),
            Listing("상점 나", "샘플", "수분 세럼", "50mL", 1, "기본", "https://www.qoo10.jp/item/1003", "軽いです。"),
        ]
        group = next(iter(group_listings(listings).values()))
        reviews = product_reviews(group)
        content = '''{"purchase_reasons":[{"label":"보습 기대","review_ids":[2],"evidence_id":2,"translation":"보습력을 기대하고 샀어요."}],"complaints":[{"label":"향이 강함","review_ids":[1,1,3],"evidence_id":3,"translation":"향이 강해요."},{"label":"배송 지연","review_ids":[1],"evidence_id":1,"translation":"배송이 늦어요."}]}'''
        response = {"choices": [{"message": {"content": content}}]}
        with patch("qoo10.chat", return_value=response) as solar:
            report = analyze_reviews(reviews, model="demo-model")
        self.assertNotIn("軽いです。", solar.call_args.args[0][1]["content"])
        self.assertEqual([(topic.label, topic.count) for topic in report.complaints], [("향이 강함", 2)])
        self.assertEqual(report.complaints[0].evidence.source_url, listings[1].url)
        self.assertEqual(report.purchase_reasons[0].evidence.original_text, "保湿力に期待して買いました。")
        personas = ("첫 구매를 고민하는 쇼퍼", "상품 개선 담당자", "리뷰 탐정")
        self.assertEqual(len({persona_result(report, persona) for persona in personas}), 3)

    def test_invalid_review_reference_is_rejected_and_empty_skips_solar(self):
        listing = Listing("상점 가", "샘플", "수분 세럼", "30mL", 1, "기본", "https://www.qoo10.jp/item/1001", "香りが強いです。")
        content = '{"purchase_reasons":[{"label":"보습","review_ids":[2],"evidence_id":2,"translation":"보습"}],"complaints":[]}'
        with patch("qoo10.chat", return_value={"choices": [{"message": {"content": content}}]}) as solar:
            with self.assertRaises(ValueError):
                analyze_reviews([], model="demo-model")
            solar.assert_not_called()
            with self.assertRaises(ValueError):
                analyze_reviews(product_reviews([listing]), model="demo-model")

    def test_copied_qoo10_review_blocks_keep_multiline_text_together(self):
        listing = Listing(
            "상점 가", "샘플", "수분 세럼", "30mL", 1, "기본", "https://www.qoo10.jp/item/1001",
            "5/5 2026.12.01\n香りが強いです。\n少し苦手です。\n5/5 2026.12.02\n保湿が良いです。",
            review_separator="auto",
        )
        reviews = product_reviews([listing])
        self.assertEqual(len(reviews), 2)
        self.assertEqual(reviews[0].original_text, "香りが強いです。\n少し苦手です。")
