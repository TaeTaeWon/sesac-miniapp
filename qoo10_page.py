"""Streamlit Qoo10 상품 검색 및 리뷰 분석 데모."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unicodedata import normalize

import streamlit as st

from intake import BATCH_SIZE, CollectionMetadata, CommentRecord, guess_column, read_comment_file, records_from_dataframe
from qoo10 import (
    PERSONAS,
    REVIEW_SUMMARY_CHARACTER_LIMIT,
    Listing,
    analyze_reviews,
    group_listings,
    persona_result,
    product_id,
    product_reviews,
    report_from_payload,
    saved_search_products,
    search_url,
    summarize_ranked_reviews,
    translate_query,
)


REVIEW_SEPARATORS = {"line": "한 줄마다 리뷰 한 건", "auto": "Qoo10 별점·날짜 또는 빈 줄로 구분"}
APPROVED_SEARCH_CATALOG = Path(__file__).resolve().parent / "data" / "approved_search_products.json"
HYDRATING_SERUM_CHECKED_ON = "2026-12-10"
HYDRATING_SERUM_PRODUCTS = (
    ("어나더페이스 · 펩타테놀 아쿠아 배리어 세럼 40mL", "1119957898"),
    ("B.O.M · 히알루론산 수분 세럼 50mL", "1160325765"),
    ("이니스프리 · 그린티 씨드 히알루론산 세럼 80mL", "860610076"),
    ("오큐라 · 더마 하이드로 카밍 세럼 30mL", "1216928582"),
    ("VT · CICA 2X 밸런싱 세럼 30mL", "1215058277"),
)
SKINCARE_RANKING_URL = "https://www.qoo10.jp/gmkt.inc/Mobile/Bestsellers/Default.aspx?group_code=2&category=220000159"
SKINCARE_BRAND_RANKING_URL = "https://www.qoo10.jp/gmkt.inc/mobile/special/brandlist.aspx"
SKINCARE_RANKING_CHECKED_ON = "2026-12-08"
CATALOG_RANKING_CHECKED_AT = "2026-12-08 15:49"
CATALOG_RANKING_LIMIT = 200
QOO10_PRODUCT_DETAIL = "https://m.qoo10.jp/gmkt.inc/Mobile/Goods/goods.aspx?goodscode="
QOO10_BRAND_DETAIL = "https://www.qoo10.jp/gmkt.inc/Mobile/Search/Brand.aspx?brandno="
SKINCARE_RANKING_PRODUCTS = (
    ("셀리맥스", "더 비타 레티날샷 타이트닝 부스터 15mL", "1106927169"),
    ("메디큐브", "제로 모공 패드", "775669909"),
    ("아누아", "PDRN 히알루론산 캡슐 100 세럼 30mL·50mL", "1114201571"),
    ("셀리맥스", "더 비타 레티날샷 타이트닝 듀얼 크림 50mL", "1209956999"),
    ("에스트라", "아토베리어365 크림 80mL 세트", "1079609281"),
)
# 큐텐재팬 상품 상세 페이지에서 스킨케어로 분류된 상품만 등록합니다.
ADDITIONAL_SKINCARE_PRODUCTS = (
    ("네이처리퍼블릭", "비타페어C 세럼 45mL", "1095043950"),
    ("네이처리퍼블릭", "비타페어C 세럼 90mL", "1095044043"),
    ("네이처리퍼블릭", "콜라겐 드림 시리즈", "1085150351"),
)
SKINCARE_PRODUCTS = SKINCARE_RANKING_PRODUCTS + ADDITIONAL_SKINCARE_PRODUCTS
SKINCARE_PRODUCTS_BY_ID = {item_id: (brand, name) for brand, name, item_id in SKINCARE_PRODUCTS}
# 공식 기초화장품 랭킹과 상품 번호를 대조한 결과입니다. None은 공개 200위 안에 없음을 뜻합니다.
CATALOG_SKINCARE_RANKS = {
    "1106927169": 4,
    "775669909": 9,
    "1114201571": 7,
    "1209956999": 11,
    "1079609281": 8,
    "1095043950": None,
    "1095044043": None,
    "1085150351": None,
}
JAPANESE_BRAND_NAMES = {
    "셀리맥스": "セリマックス",
    "메디큐브": "メディキューブ",
    "아누아": "アヌア",
    "에스트라": "エストラ",
    "네이처리퍼블릭": "ネイチャーリパブリック",
}
NATURE_REPUBLIC_STORE_URL = "https://www.qoo10.jp/shop/nature_republic"
RANKED_PRODUCT_FEATURES = {
    "1106927169": (
        "https://celimax.com/products/celimax-the-vita-a-retinal-shot-tightening-booster-15ml",
        "셀리맥스 공식 설명에 따르면 15mL 부스터에 레티날 0.1%, 매트릭실 3%, 판테놀 1%가 들어 있습니다.",
        "브랜드는 잔주름, 모공이 도드라져 보이는 피부, 고르지 않은 피부결과 탄력 관리를 위한 제품으로 소개합니다.",
    ),
    "775669909": (
        "https://www.themedicube.co.kr/product/detail.html?cate_no=457&display_group=1&product_no=102",
        "메디큐브 공식 설명에 따르면 AHA와 BHA 성분을 담은 토너 패드입니다.",
        "브랜드는 각질과 피지 관리에 사용해 피부결을 정돈하는 제품으로 소개합니다.",
    ),
    "1114201571": (
        "https://anua.com/products/pdrn-hyaluronic-acid-capsule-100-serum",
        "아누아 공식 설명에 따르면 연어 유래 PDRN, 히알루론산, 콜라겐을 담은 캡슐 세럼입니다.",
        "브랜드는 가볍게 흡수되는 제형으로 수분과 윤기 관리를 돕는 제품으로 소개합니다.",
    ),
    "1209956999": (
        "https://celimax.com/products/celimax-the-vita-a-retinal-shot-tightening-dual-cream-50ml",
        "셀리맥스 공식 설명에 따르면 50mL 듀얼 크림에 레티날 0.1%와 구아이아줄렌 0.1%가 들어 있습니다.",
        "브랜드는 두 제형을 한 용기에 담아 잔주름·탄력 관리와 보습을 함께 돕는 제품으로 소개합니다.",
    ),
    "1079609281": (
        "https://jp.aestura.com/products/atobarrier365-cream",
        "에스트라 공식 설명에 따르면 아토베리어365 크림 80mL에는 세라마이드가 포함된 보습 캡슐이 들어 있습니다.",
        "브랜드는 건조하고 민감한 피부의 보습과 피부 장벽 관리를 위한 크림으로 소개합니다. 세트 구성은 상세 링크에서 확인할 수 있습니다.",
    ),
}
ADDITIONAL_PRODUCT_FEATURES = {
    "1095043950": ("브랜드 공식몰은 45mL 세럼을 피부결 관리용 제품으로 소개합니다.",),
    "1095044043": ("브랜드 공식몰은 90mL 세럼을 피부 톤 관리를 위한 제품으로 소개합니다.",),
    "1085150351": ("브랜드 공식몰은 수용성 콜라겐을 담은 시리즈로 소개합니다. 스킨 부스터, 에멀전, 에센스, 크림 등은 상세 페이지에서 선택할 수 있습니다.",),
}
PUBLIC_REVIEW_SUMMARIES = {
    "1106927169": (
        "2026-12-08",
        (
            ("긍정", 26, "탄력이 느껴지거나 잔주름과 모공이 덜 도드라져 보였다는 반응이 있었습니다. 할인 때 재구매하거나 증정품에 만족한 후기도 여러 건 있었습니다."),
            ("부정", 1, "사용 초기에 민감한 피부에는 자극이 강하게 느껴졌다는 의견이 한 건 있었습니다."),
            ("중립", 23, "막 받았거나 사용한 지 얼마 지나지 않아 효과는 아직 판단하기 어렵다는 후기가 많았습니다."),
        ),
    ),
    "775669909": (
        "2026-12-08",
        (
            ("긍정", 38, "패드로 닦은 뒤 피부결이 매끈하고 산뜻해졌거나 화장이 더 잘 받았다는 반응이 여러 건 있었습니다."),
            ("부정", 1, "기대한 각질 관리 효과를 체감하기 어려웠다는 의견이 한 건 있었습니다."),
            ("중립", 11, "추천을 받거나 할인할 때 처음 샀고, 앞으로 써 보며 모공이나 피부결의 변화를 판단하겠다는 후기가 있었습니다."),
        ),
    ),
    "1114201571": (
        "2026-12-08",
        (
            ("긍정", 38, "촉촉하면서 끈적임이 적고 화장 전에 쓰기 편하다는 후기가 있었습니다. 여러 차례 재구매했다는 반응도 보였습니다."),
            ("부정", 0, "이 표본에서 부정으로 분류할 만한 뚜렷한 불만은 확인되지 않았습니다."),
            ("중립", 12, "후기나 SNS를 보고 처음 구매해 아직 써 보지 않았거나, 촉촉함 외의 변화는 판단하기 이르다는 반응이 있었습니다."),
        ),
    ),
    "1209956999": (
        "2026-12-08",
        (
            ("긍정", 28, "바르기 쉽고 다음 날에도 피부가 촉촉했다는 반응이 있었습니다. 탄력이나 화장이 받는 느낌이 좋아졌다고 느낀 후기도 있었습니다."),
            ("부정", 8, "두 색의 크림이 고르게 나오지 않거나 한쪽만 나와 쓰기 어렵다는 불만이 반복됐습니다. 일부는 따끔거림도 느꼈습니다."),
            ("중립", 14, "막 받았거나 짧게 사용해 잔주름·모공의 변화는 더 지켜보겠다는 후기가 있었습니다."),
        ),
    ),
    "1079609281": (
        "2026-12-08",
        (
            ("긍정", 44, "겨울철 건조함이나 당김이 줄고 다음 날까지 촉촉했다는 반응이 많았습니다. 여러 번 재구매했다는 후기도 있었습니다."),
            ("부정", 1, "향이 약품처럼 느껴졌다는 의견이 한 건 있었습니다."),
            ("중립", 5, "본품을 아직 사용하지 않았거나, 예상보다 묵직한 제형 등 특징 위주로 적은 후기가 있었습니다."),
        ),
    ),
    "1095043950": (
        "2026-12-08",
        (
            ("긍정", 41, "가볍게 발리고 끈적임이 적어 아침에도 쓰기 편하다는 반응이 많았습니다. 피부가 촉촉하거나 밝아 보인다고 느낀 후기와 재구매 후기도 반복됐습니다."),
            ("부정", 1, "향은 좋지만 본인은 효과를 거의 느끼지 못했다는 의견이 한 건 있었습니다."),
            ("중립", 8, "효과를 더 지켜보겠다는 후기와 사용 시점, 배송, 감사 인사만 적은 후기가 있었습니다."),
        ),
    ),
    "1095044043": (
        "2026-12-08",
        (
            ("긍정", 42, "끈적임이 적고 피부에 잘 펴 발리며 향과 보습감이 좋았다는 의견이 이어졌습니다. 피부가 밝아 보였다는 후기와 90mL를 넉넉하게 쓸 수 있어 재구매했다는 후기도 있었습니다."),
            ("부정", 2, "큰 병이 화장대에 들어가지 않아 작은 용량을 원한다는 의견과 자극을 느껴 매일 사용하기 어렵다는 의견이 있었습니다."),
            ("중립", 6, "사용을 막 시작해 변화를 기다리거나, 사용 방법과 사은품 위주로 적은 후기가 있었습니다."),
        ),
    ),
    "1085150351": (
        "2026-12-08",
        (
            ("긍정", 34, "로션과 크림의 촉촉한 사용감, 향, 발림성을 좋게 평가했습니다. 시리즈를 오래 사용했거나 할인 때 재구매했다는 후기도 여럿 있었습니다."),
            ("부정", 3, "로션을 쓰기 불편하다는 의견이 있었고, 특히 내용물이 용기에서 잘 나오지 않는다는 지적이 반복됐습니다."),
            ("중립", 13, "처음 구매해 사용이나 효과를 기대하는 내용과 배송·사은품에 대한 언급이 있었습니다."),
        ),
    ),
}
# 2026-12-08 전체 반응 요약에 사용한 동일한 공개 후기 50건을 측면별로 재분류했습니다.
PUBLIC_REVIEW_ASPECTS = {
    "1106927169": (
        ("제형·사용감", 1, 0, 0, "끈적임이 적고 산뜻하게 발린다는 반응이 있었습니다."),
        ("보습감", 0, 0, 0, "제품의 보습감을 평가한 후기는 없었습니다."),
        ("체감 효과", 11, 0, 15, "탄력이 느껴지거나 잔주름·모공이 덜 도드라져 보였다는 반응이 있었습니다. 효과를 기대하거나 더 지켜보겠다는 의견도 있었습니다."),
        ("자극·피부 적합성", 5, 3, 0, "따가움이나 피부 트러블 없이 썼다는 반응과, 초기에 따끔했거나 민감한 피부에 자극이 강했다는 반응이 있었습니다."),
        ("향", 1, 0, 0, "거슬리는 향이 없었다는 반응이 있었습니다."),
        ("용기·사용 편의", 1, 0, 0, "튜브형이라 휴대하기 편하다는 반응이 있었습니다."),
    ),
    "775669909": (
        ("제형·사용감", 9, 0, 1, "패드가 피부에 닿는 느낌이 부드럽고, 시원하고 산뜻하게 닦인다는 반응이 있었습니다. 사용감을 아직 평가하기 어렵다는 후기도 있었습니다."),
        ("보습감", 2, 0, 0, "사용 후 보습감이 좋았다는 반응이 있었습니다."),
        ("체감 효과", 20, 2, 4, "코 주변이 매끈해지고 화장이 잘 받았다는 반응이 많았습니다. 각질 관리나 피부 변화가 뚜렷하지 않았다는 의견과 효과를 기대하는 후기도 있었습니다."),
        ("자극·피부 적합성", 3, 0, 0, "민감한 피부에도 따갑지 않았거나, 지성에 가까운 복합성 피부에 잘 맞았다는 반응이 있었습니다."),
        ("향", 1, 0, 1, "향이 좋았다는 의견과 시원한 느낌의 향이라고 묘사한 후기가 있었습니다."),
        ("용기·사용 편의", 1, 0, 0, "밀봉이 잘 되어 있어 안심됐다는 반응이 있었습니다."),
    ),
    "1114201571": (
        ("제형·사용감", 7, 0, 0, "끈적임이 적고 가볍게 흡수돼 쓰기 편했으며, 다른 스킨케어 제품과 함께 바르기 좋았다는 반응이 있었습니다."),
        ("보습감", 12, 0, 0, "건조함이 덜하고 가벼운 제형에 비해 촉촉함이 느껴졌다는 반응이 나왔습니다."),
        ("체감 효과", 4, 0, 2, "피부결이나 윤기가 좋아 보이고 화장이 덜 무너졌다는 반응이 있었습니다. 아직 사용 전이라 변화를 기대한다는 후기도 있었습니다."),
        ("자극·피부 적합성", 3, 0, 0, "피부 상태가 달라져도 쓰기 편하거나 건조하고 민감한 피부에 잘 맞았다는 반응이 있었습니다."),
        ("향", 0, 0, 0, "향을 언급한 후기는 없었습니다."),
        ("용기·사용 편의", 0, 0, 0, "용기나 내용물 배출을 평가한 후기는 없었습니다."),
    ),
    "1209956999": (
        ("제형·사용감", 7, 0, 0, "크림이 잘 펴 발리고 바른 뒤 사용감이 좋았다는 반응이 있었습니다."),
        ("보습감", 11, 1, 0, "건조함이 덜하거나 다음 날 아침에도 촉촉했다는 의견이 많았습니다. 보습감을 별로 느끼지 못한 후기도 있었습니다."),
        ("체감 효과", 8, 0, 16, "잔주름이나 모공이 덜 도드라져 보였다는 반응이 있었습니다. 사용 초기여서 탄력이나 피부 변화를 더 지켜보겠다는 의견도 있었습니다."),
        ("자극·피부 적합성", 10, 1, 0, "따가움이 없거나 약해서 쓰기 편했다는 반응이 있었습니다. 소량을 발라도 따끔함을 느꼈다는 의견도 있었습니다."),
        ("향", 0, 0, 1, "향이 없었다는 관찰이 한 건 있었습니다."),
        ("용기·사용 편의", 1, 11, 1, "설명대로 눌러 두 색이 잘 나왔다는 의견이 있었습니다. 한 색만 나오거나 두 색이 고르게 나오지 않는다는 지적이 반복됐습니다."),
    ),
    "1079609281": (
        ("제형·사용감", 18, 0, 1, "크림이 진하면서도 잘 스며들고 끈적임이 적다는 반응이 많았습니다. 예상보다 묵직했다고 묘사한 후기도 있었습니다."),
        ("보습감", 21, 0, 0, "겨울철 건조함과 당김이 덜하고 아침이나 하루 동안 촉촉함이 이어졌다는 반응이 많았습니다."),
        ("체감 효과", 7, 0, 0, "피부가 부드러워지거나 윤기가 나고 전반적인 피부 상태가 좋아졌다고 느낀 후기가 있었습니다."),
        ("자극·피부 적합성", 6, 0, 0, "건조하거나 예민한 피부에 잘 맞았고, 평소 여러 제품이 잘 맞지 않는 피부에도 사용할 수 있었다는 반응이 있었습니다."),
        ("향", 1, 1, 0, "향이 없어 좋았다는 반응과 약품 같은 냄새가 느껴졌다는 반응이 한 건씩 있었습니다."),
        ("용기·사용 편의", 0, 0, 0, "용기 사용성이나 내용물 배출을 평가한 후기는 없었습니다."),
    ),
    "1095043950": (
        ("제형·사용감", 17, 0, 0, "가볍게 펴 발리고 끈적임이 적어 아침이나 화장 전에 쓰기 편하다는 반응이 있었습니다."),
        ("보습감", 3, 0, 0, "볼의 건조함이 덜하거나 바른 뒤 촉촉했다고 느낀 후기가 있었습니다."),
        ("체감 효과", 18, 1, 4, "피부 톤이 밝아 보이거나 잡티·모공이 덜 도드라져 보였다는 반응이 있었습니다. 효과를 거의 느끼지 못하거나 더 지켜보겠다는 의견도 있었습니다."),
        ("자극·피부 적합성", 6, 0, 0, "따갑지 않았고 민감하거나 피부 상태가 좋지 않을 때도 쓸 수 있었다는 반응이 있었습니다."),
        ("향", 8, 0, 0, "산뜻한 향이나 시트러스 계열의 향을 좋게 평가했습니다."),
        ("용기·사용 편의", 0, 0, 0, "용기 사용성이나 내용물 배출을 평가한 후기는 없었습니다."),
    ),
    "1095044043": (
        ("제형·사용감", 19, 0, 1, "끈적임이 적고 피부에 잘 펴 발린다는 반응이 있었습니다. 비교적 진한 제형이라 밤에 쓴다는 후기도 있었습니다."),
        ("보습감", 3, 0, 0, "피부가 촉촉해져 계절에 관계없이 쓰기 좋았다는 반응이 있었습니다."),
        ("체감 효과", 21, 0, 5, "피부 톤이 밝아 보이거나 잡티·모공이 덜 도드라져 보였다는 반응이 있었습니다. 변화를 아직 판단하기 어렵다는 의견도 있었습니다."),
        ("자극·피부 적합성", 4, 1, 0, "민감한 피부에도 자극이 없었다는 후기가 있었고, 자극을 느껴 매일 쓰기 어렵다는 의견도 있었습니다."),
        ("향", 8, 0, 0, "향이 강하지 않고 상쾌해서 좋았다는 후기가 있었습니다."),
        ("용기·사용 편의", 1, 1, 0, "90mL라 넉넉하게 쓸 수 있다는 의견과 병이 커 화장대에 들어가지 않았다는 의견이 있었습니다."),
    ),
    "1085150351": (
        ("제형·사용감", 10, 0, 1, "로션과 크림이 잘 펴 발리고 피부에 잘 스며든다는 반응이 있었습니다. 크림 제형이 진하다고 묘사한 후기도 있었습니다."),
        ("보습감", 6, 0, 0, "적당히 촉촉하고 건조한 실내에서도 보습감이 이어졌다는 반응이 있었습니다."),
        ("체감 효과", 9, 0, 3, "피부가 탱탱해 보이거나 윤기가 돌아 피부 상태가 좋아졌다고 느낀 후기가 있었습니다. 효과는 더 지켜보겠다는 의견도 있었습니다."),
        ("자극·피부 적합성", 1, 0, 0, "장기간 사용하면서 피부 트러블이 없었다는 후기가 한 건 있었습니다."),
        ("향", 8, 1, 1, "향이 좋았다는 반응이 많았습니다. 향이 강해 선호하지 않거나 이전보다 강해졌다고 느낀 의견도 있었습니다."),
        ("용기·사용 편의", 0, 4, 0, "로션을 쓰기 불편했다는 반응이 있었습니다. 특히 내용물이 잘 나오지 않아 펌프식 용기를 원하거나 마개를 빼서 썼다는 후기도 있었습니다."),
    ),
}
SKINCARE_RANKING_BRANDS = (
    ("아누아", "66607"),
    ("에스트라", "105367"),
    ("코스알엑스", "55360"),
    ("메디큐브", "57780"),
    ("토리든", "100626"),
)
BRAND_COUNTRIES = {
    "셀리맥스": "대한민국",
    "메디큐브": "대한민국",
    "아누아": "대한민국",
    "에스트라": "대한민국",
    "코스알엑스": "대한민국",
    "토리든": "대한민국",
}
SAMPLE_LISTINGS = [
    Listing("데모 상점 가", "데모 뷰티", "수분 세럼", "30mL", 1, "기본", "https://www.qoo10.jp/item/1",
            "乾燥が気になり、保湿力に期待して買いました。\n香りが強いと感じました。\n軽い使い心地を期待して注文しました。"),
    Listing("데모 상점 나", "데모 뷰티", "수분 세럼", "30mL", 1, "기본", "https://www.qoo10.jp/item/2",
            "保湿できそうだったので購入しました。\n香りが強くて、毎日は使いにくいです。\n配送が予定より遅かったです。"),
    Listing("데모 상점 가", "데모 뷰티", "수분 세럼", "50mL", 1, "기본", "https://www.qoo10.jp/item/3",
            "たっぷり使いたくて50mLを選びました。"),
    Listing("데모 상점 나", "데모 뷰티", "수분 세럼", "30mL", 2, "기본", "https://www.qoo10.jp/item/4",
            "割引のある2本セットにしました。"),
]

SAMPLE_REPORTS = {
    (30, 1): {
        "purchase_reasons": [
            {"label": "보습 기대", "review_ids": [1, 4], "evidence_id": 1,
             "translation": "건조함이 신경 쓰여 보습력을 기대하고 샀어요."},
            {"label": "가벼운 사용감 기대", "review_ids": [3], "evidence_id": 3,
             "translation": "가볍게 발릴 것 같아서 주문했어요."},
        ],
        "complaints": [
            {"label": "향이 강함", "review_ids": [2, 5], "evidence_id": 2,
             "translation": "향이 강하다고 느꼈어요."},
        ],
    },
    (50, 1): {
        "purchase_reasons": [{"label": "넉넉한 용량", "review_ids": [1], "evidence_id": 1,
                              "translation": "넉넉하게 쓰고 싶어서 50mL를 골랐어요."}],
        "complaints": [],
    },
    (30, 2): {
        "purchase_reasons": [{"label": "묶음 할인", "review_ids": [1], "evidence_id": 1,
                              "translation": "할인이 적용된 두 병 세트로 골랐어요."}],
        "complaints": [],
    },
}


def _render_product_url(model, run_feature) -> None:
    st.subheader("상품 URL로 열기")
    with st.form("qoo10_open_product"):
        url = st.text_input("큐텐재팬 상품 상세 URL", max_chars=2000).strip()
        submitted = st.form_submit_button("상품 주소 확인")
    if submitted:
        previous = st.session_state.pop("qoo10_open_url", None)
        if isinstance(previous, tuple):
            _, previous_id = previous
            _close_summary(f"qoo10_url_summary_{previous_id}")
        try:
            item_id = product_id(url)
        except ValueError as error:
            st.warning(str(error))
        else:
            st.session_state["qoo10_open_url"] = (url, item_id)
    result = st.session_state.get("qoo10_open_url")
    if isinstance(result, tuple) and result[0] == url:
        _, item_id = result
        _render_product_row(item_id, "상품 상세 열기", url, model, run_feature, section="qoo10_url_summary")


def _render_ranked_product_reviews() -> None:
    product_labels = [f"{brand} {name}" for brand, name, _ in SKINCARE_RANKING_PRODUCTS]
    selected = st.selectbox(
        "리뷰를 볼 랭킹 상품",
        range(len(product_labels)),
        index=None,
        format_func=lambda index: f"{index + 1}위 {product_labels[index]}",
        placeholder="상품을 하나 선택해 주세요.",
        key="qoo10_ranked_review_product",
    )
    if selected is None:
        return

    _, _, item_id = SKINCARE_RANKING_PRODUCTS[selected]
    url = f"{QOO10_PRODUCT_DETAIL}{item_id}"
    st.link_button("선택한 상품 상세 열기", url)
    records = _load_ranked_product_reviews(item_id, product_labels[selected], key_prefix="qoo10_ranked_review")
    if records is None:
        return
    st.caption(f"리뷰 {len(records)}건 표시")
    if not records:
        st.info("선택한 상품과 일치하는 리뷰 원문이 없습니다. 상품 번호와 리뷰 원문 열을 확인해 주세요.")
    for index, record in enumerate(records, start=1):
        st.text(f"{index}. {record.original_text}")


def _load_ranked_product_reviews(
    item_id: str, product_name: str, *, key_prefix: str, for_summary: bool = False,
) -> list[CommentRecord] | None:
    uploaded = st.file_uploader(
        "일본어 리뷰 파일",
        type=["xlsx", "csv"],
        max_upload_size=20,
        help=(
            "사용 권한이 있는 XLSX·CSV 파일을 올려 주세요. 리뷰 본문에서 이름과 연락처 등 개인정보는 제거해 주세요."
            if for_summary else "QSM에서 받은 XLSX 또는 사용 권한이 있는 XLSX·CSV 파일을 올려 주세요."
        ),
        key=f"{key_prefix}_file_{item_id}",
    )
    if uploaded is None:
        if not for_summary:
            st.info("선택한 상품의 리뷰 파일을 올리면 일본어 원문을 최대 50건 표시합니다.")
        return None

    try:
        frame = read_comment_file(uploaded.name, uploaded.getvalue())
    except ValueError as error:
        st.warning(str(error))
        return None
    if frame.empty:
        st.info("파일에 읽을 수 있는 리뷰가 없습니다." if for_summary else "리뷰 0건 표시 · 파일에 읽을 수 있는 리뷰가 없습니다.")
        return None

    columns = list(frame.columns)
    widget_key = f"{item_id}_{uploaded.file_id}"
    text_default = guess_column(columns, ("レビュー内容", "レビュー本文", "レビュー", "리뷰 본문", "리뷰", "review_text", "review"))
    item_default = guess_column(columns, ("商品番号", "商品コード", "상품번호", "상품코드", "goodscode", "item_id", "product_id"))
    text_column = st.selectbox(
        "리뷰 원문 열", columns, index=columns.index(text_default) if text_default is not None else None,
        key=f"{key_prefix}_text_{widget_key}",
    )
    item_column = st.selectbox(
        "상품 번호 열", columns, index=columns.index(item_default) if item_default is not None else None,
        help=f"큐텐재팬 상품 번호 {item_id}에 해당하는 행만 표시합니다. 상품 번호가 없으면 아래에서 파일의 범위를 확인해 주세요.",
        key=f"{key_prefix}_item_{widget_key}",
    )
    if text_column is None:
        return None
    if item_column is None:
        if for_summary and item_default is not None:
            st.info("파일에 상품 번호 열이 있습니다. 해당 열을 선택해 이 상품의 리뷰만 분석해 주세요.")
            return None
        if not st.checkbox("파일의 리뷰가 모두 선택한 상품에 해당합니다.", key=f"{key_prefix}_scope_{widget_key}"):
            return None
    else:
        item_numbers = frame[item_column].astype("string").str.strip().str.replace(r"\.0+$", "", regex=True)
        frame = frame.loc[item_numbers.eq(item_id).fillna(False)]

    metadata = CollectionMetadata(
        source="Qoo10", source_url=f"{QOO10_PRODUCT_DETAIL}{item_id}", industry="뷰티", product_name=product_name,
    )
    try:
        return records_from_dataframe(frame, metadata, text_column=text_column).records[:BATCH_SIZE]
    except ValueError as error:
        st.warning(str(error))
        return None


def _render_ranked_product_summary(brand: str, name: str, item_id: str, model, run_feature, *, section="qoo10_summary") -> None:
    key_prefix = f"{section}_{item_id}"
    result_key = f"{key_prefix}_result"
    description = RANKED_PRODUCT_FEATURES.get(item_id)
    if description:
        source, *features = description
    else:
        source = f"{QOO10_PRODUCT_DETAIL}{item_id}"
        features = ADDITIONAL_PRODUCT_FEATURES.get(item_id, ())
    if features:
        st.subheader("제품 특징")
        for feature in features:
            st.write(feature)
        st.markdown(f"[{brand} 공식 상품 설명]({source})")
    else:
        st.caption(f"상품 번호 {item_id}의 제품 설명은 상세 페이지에서 확인할 수 있습니다.")
    if item_id in PUBLIC_REVIEW_SUMMARIES:
        checked_on, findings = PUBLIC_REVIEW_SUMMARIES[item_id]
        count = sum(sentiment_count for _, sentiment_count, _ in findings)
        st.subheader("구매자 반응 요약")
        st.caption(f"리뷰 확인일 {checked_on} · 분석 {count}건 · 큐텐재팬 공개 리뷰 최신순 표본")
        st.caption("별점 대신 본문의 주된 반응을 기준으로 후기당 한 범주에 분류했습니다. 사용 전 기대나 판단 유보가 중심이면 중립으로 분류했습니다.")
        for sentiment, sentiment_count, finding in findings:
            st.markdown(f"**{sentiment} {sentiment_count}건** · {finding}")
        aspects = PUBLIC_REVIEW_ASPECTS.get(item_id)
        if aspects:
            st.subheader("측면별 리뷰 반응")
            st.caption(f"위와 같은 리뷰 {count}건을 분류했습니다. 한 리뷰가 여러 측면에 포함될 수 있으며, 언급이 없는 측면은 집계하지 않습니다.")
            st.table([
                {"측면": aspect, "긍정": positive, "부정": negative, "중립": neutral, "요약": summary}
                for aspect, positive, negative, neutral, summary in aspects
            ])
        st.markdown(f"[큐텐재팬 상품 페이지에서 리뷰 확인]({QOO10_PRODUCT_DETAIL}{item_id})")
    else:
        st.info("이 상품에 대해 미리 확인한 리뷰 요약이 없습니다.")
    st.caption("사용 권한이 있는 일본어 리뷰 파일을 올리면 최대 50건을 분석할 수 있습니다.")
    records = _load_ranked_product_reviews(
        item_id, f"{brand} {name}".strip(), key_prefix=section, for_summary=True,
    )
    if records is None:
        st.session_state.pop(result_key, None)
        return
    if not records:
        st.session_state.pop(result_key, None)
        st.info("선택한 상품과 일치하는 리뷰 원문이 없습니다. 상품 번호와 리뷰 원문 열을 확인해 주세요.")
        return

    texts = [record.original_text for record in records]
    snapshot = sha256(json.dumps(texts, ensure_ascii=False).encode()).hexdigest()
    stored = st.session_state.get(result_key)
    if stored and stored[0] != snapshot:
        st.session_state.pop(result_key, None)
        stored = None
    permitted = st.checkbox(
        "이 리뷰의 분석 권한이 있으며, 리뷰 본문을 Upstage Solar에 보내는 데 동의합니다.",
        key=f"{key_prefix}_permission_{snapshot}",
    )
    if not permitted:
        st.session_state.pop(result_key, None)
        return
    if st.button("리뷰 분석하기", key=f"{key_prefix}_analyze"):
        st.session_state.pop(result_key, None)
        summary = run_feature(summarize_ranked_reviews, records, model=model)
        stored = (snapshot, summary) if summary is not None else None
        if stored is not None:
            st.session_state[result_key] = stored
    if stored is None:
        return

    st.caption(f"분석한 리뷰 {len(records)}건 · 업로드한 파일 기준")
    if any(len(text) > REVIEW_SUMMARY_CHARACTER_LIMIT // len(records) for text in texts):
        st.caption("긴 리뷰는 앞부분을 사용해 요약했습니다.")
    for key, heading, empty_message in (
        ("strengths", "장점", "리뷰에서 뚜렷한 장점을 찾지 못했습니다."),
        ("drawbacks", "단점", "리뷰에서 뚜렷한 단점을 찾지 못했습니다."),
        ("popularity_factors", "인기 요인 추정", "두 건 이상에서 공통으로 언급한 구매·재구매 이유가 없습니다."),
    ):
        st.markdown(f"**{heading}**")
        if not stored[1][key]:
            st.caption(empty_message)
        for label, count in stored[1][key]:
            st.text(f"• {label} · {count}건")
    st.caption("인기 요인은 업로드한 리뷰에서 추정한 내용입니다. 큐텐재팬의 순위 산정 근거와는 별개입니다.")


def _close_summary(key_prefix: str) -> None:
    st.session_state.pop(f"{key_prefix}_opened", None)
    st.session_state.pop(f"{key_prefix}_result", None)


def _toggle_ranked_summary(key_prefix: str) -> None:
    opened_key = f"{key_prefix}_opened"
    if st.session_state.get(opened_key):
        _close_summary(key_prefix)
    else:
        st.session_state[opened_key] = True


def _render_product_row(item_id, label, url, model, run_feature, *, section="qoo10_summary") -> None:
    key_prefix = f"{section}_{item_id}"
    opened_key = f"{key_prefix}_opened"
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        st.link_button(label, url)
        st.button(
            "상품·리뷰 요약 닫기" if st.session_state.get(opened_key) else "상품·리뷰 요약 보기",
            key=f"{key_prefix}_open", on_click=_toggle_ranked_summary, args=(key_prefix,),
        )
    if st.session_state.get(opened_key):
        brand, name = SKINCARE_PRODUCTS_BY_ID.get(item_id, ("", f"큐텐재팬 상품 {item_id}"))
        _render_ranked_product_summary(brand, name, item_id, model, run_feature, section=section)


def _render_skincare_rankings(model, run_feature) -> None:
    st.caption(f"순위 확인일 {SKINCARE_RANKING_CHECKED_ON} · 저장된 과제용 순위입니다. 최신 순위는 공식 페이지에서 확인할 수 있습니다.")
    st.subheader("기초화장품 상품 랭킹 1~5위")
    st.caption("큐텐재팬 상품 랭킹은 판매 수량, 매출액, 서비스 포인트 등을 종합해 정합니다.")
    for rank, (brand, name, item_id) in enumerate(SKINCARE_RANKING_PRODUCTS, start=1):
        label = f"{rank}위 {brand} · {name} · {BRAND_COUNTRIES[brand]}"
        url = f"{QOO10_PRODUCT_DETAIL}{item_id}"
        _render_product_row(item_id, label, url, model, run_feature)
    st.link_button("공식 기초화장품 상품 랭킹 열기", SKINCARE_RANKING_URL)

    st.subheader("스킨케어 브랜드 랭킹 1~5위")
    st.caption("큐텐재팬 공식 브랜드 랭킹의 스킨케어 탭 기준입니다. 국가는 브랜드 기준입니다.")
    for rank, (brand, brand_id) in enumerate(SKINCARE_RANKING_BRANDS, start=1):
        st.link_button(f"{rank}위 {brand} · {BRAND_COUNTRIES[brand]}", f"{QOO10_BRAND_DETAIL}{brand_id}")
    st.link_button("공식 브랜드 랭킹 열기", SKINCARE_BRAND_RANKING_URL)


def _search_token(value: str) -> str:
    return "".join(char for char in normalize("NFKC", value).casefold() if char.isalnum())


def _approved_search_matches(query: str, keyword: str) -> list[tuple[str, str]]:
    """공개 사용이 확인된 상품 목록의 name, url, keywords 필드에서 검색합니다."""
    try:
        catalog = json.loads(APPROVED_SEARCH_CATALOG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(catalog, list):
        return []

    terms = {_search_token(query), _search_token(keyword)} - {""}
    matches = []
    seen_items = set()
    for product in catalog:
        if not isinstance(product, dict):
            continue
        name, url, keywords = product.get("name"), product.get("url"), product.get("keywords", [])
        if not isinstance(name, str) or not name.strip() or not isinstance(url, str) or not isinstance(keywords, list):
            continue
        aliases = [_search_token(value) for value in [name, *keywords] if isinstance(value, str)]
        if not any(term in alias for term in terms for alias in aliases):
            continue
        try:
            item_id = product_id(url)
        except ValueError:
            continue
        if item_id in seen_items:
            continue
        seen_items.add(item_id)
        matches.append((name.strip(), url.strip()))
        if len(matches) == 5:
            break
    return matches


def _matching_skincare_products(query: str) -> list[tuple[str, str, str]]:
    term = _search_token(query)
    if not term:
        return []
    matches = []
    for brand, name, item_id in SKINCARE_PRODUCTS:
        names = [brand, JAPANESE_BRAND_NAMES[brand]]
        if brand == "네이처리퍼블릭":
            names.append("Nature Republic")
        brand_tokens = [_search_token(brand_name) for brand_name in names]
        product_token = _search_token(name)
        if term in product_token or any(
            term == brand_token or (term.startswith(brand_token) and term[len(brand_token):] in product_token)
            for brand_token in brand_tokens
        ):
            matches.append((brand, name, item_id))
    return matches


def _render_catalog_results(products, model, run_feature) -> None:
    st.subheader("스킨케어 상품 검색 결과")
    st.caption(f"앱에서 확인한 스킨케어 상품 {len(products)}개 · 큐텐재팬에서 스킨케어로 분류한 상품만 표시합니다.")
    if any(item_id in CATALOG_SKINCARE_RANKS for _, _, item_id in products):
        st.caption(f"공식 기초화장품 1~{CATALOG_RANKING_LIMIT}위 대조 · {CATALOG_RANKING_CHECKED_AT} 일본시간 확인")
    for brand, name, item_id in products:
        rank = CATALOG_SKINCARE_RANKS.get(item_id)
        label = f"{rank}위 · {brand} · {name}" if rank else f"{brand} · {name}"
        _render_product_row(item_id, label, f"{QOO10_PRODUCT_DETAIL}{item_id}", model, run_feature)
        if item_id not in CATALOG_SKINCARE_RANKS:
            st.caption("공식 순위 확인 자료 없음")
        elif rank is None:
            st.caption(f"공식 기초화장품 1~{CATALOG_RANKING_LIMIT}위에 없음")
    st.link_button("최신 공식 기초화장품 순위 열기", SKINCARE_RANKING_URL)
    if any(brand == "네이처리퍼블릭" for brand, _, _ in products):
        st.link_button("네이처리퍼블릭 공식몰에서 더 보기", NATURE_REPUBLIC_STORE_URL)


def _render_search(model, run_feature, *, assignment_only: bool = False) -> None:
    st.subheader("한국어로 브랜드·상품 검색")
    with st.form("qoo10_search"):
        query = st.text_input("한국어 상품 검색어", placeholder="예: 스킨케어, 네이처리퍼블릭, 비타페어C 세럼 45mL", max_chars=100).strip()
        submitted = st.form_submit_button("일본어로 검색")
    if submitted:
        st.session_state.pop("qoo10_search_result", None)
        for _, _, item_id in SKINCARE_PRODUCTS:
            _close_summary(f"qoo10_summary_{item_id}")
        if not query:
            st.warning("한국어 상품 검색어를 입력해 주세요.")
        elif "".join(query.split()) == "스킨케어":
            st.session_state["qoo10_search_result"] = (query, "スキンケア")
        else:
            products = _matching_skincare_products(query)
            keyword = None if products else run_feature(translate_query, query, model=model)
            st.session_state["qoo10_search_result"] = (query, keyword)

    result = st.session_state.get("qoo10_search_result")
    if result and result[0] == query:
        _, keyword = result
        products = _matching_skincare_products(query)
        if products:
            _render_catalog_results(products, model, run_feature)
            return
        if not keyword:
            st.info("앱에서 확인한 스킨케어 상품 중 검색어와 일치하는 상품이 없습니다.")
            return
        st.text(f"일본어 검색어  {keyword}")
        if keyword == "スキンケア":
            _render_skincare_rankings(model, run_feature)
            if not assignment_only:
                _render_ranked_product_reviews()
            return

        related_products = _approved_search_matches(query, keyword)
        if related_products:
            st.subheader("앱에 등록된 관련 상품")
            for name, url in related_products:
                st.link_button(name, url)
        elif _search_token(query) == "수분세럼":
            st.subheader("직접 확인한 수분 세럼")
            st.caption(f"큐텐재팬 검색에서 고른 관련 상품 · 확인일 {HYDRATING_SERUM_CHECKED_ON}")
            for name, item_id in HYDRATING_SERUM_PRODUCTS:
                st.link_button(name, f"https://www.qoo10.jp/g/{item_id}")
        elif assignment_only:
            st.info("공개 사용이 확인된 목록에서 일치하는 상품을 찾지 못했습니다.")
        st.link_button("큐텐재팬에서 검색 열기", search_url(keyword))
        if assignment_only:
            return

        st.caption("큐텐재팬 검색 페이지에서 Ctrl+S로 HTML 파일을 저장해 올리면, 저장된 순서대로 상품을 최대 5개 표시합니다.")
        saved_page = st.file_uploader(
            "저장한 큐텐재팬 검색 페이지",
            type=["html", "htm"],
            max_upload_size=10,
            key=f"qoo10_saved_search_{keyword}",
        )
        if saved_page is not None:
            try:
                products = saved_search_products(saved_page.getvalue().decode("utf-8-sig"))
            except UnicodeError:
                st.warning("검색 페이지를 UTF-8 HTML 파일로 저장해 주세요.")
                return
            if not products:
                st.info("저장한 페이지에서 상품 링크를 찾지 못했습니다. 큐텐재팬 검색 결과 페이지를 확인해 주세요.")
            for index, (name, url) in enumerate(products, start=1):
                st.text(f"{index}. {name}")
                st.link_button(f"{index}번 상품 상세 열기", url)


def _register_listing(listings: dict) -> None:
    with st.expander("판매글 등록", expanded=not listings):
        st.caption("Qoo10에서 찾은 판매글의 상세 URL을 등록하세요. 같은 상품은 판매점이 달라도 브랜드·표준 상품명·규격·수량·옵션을 같은 값으로 입력하세요.")
        with st.form("qoo10_listing"):
            url = st.text_input("Qoo10 일본 상품 상세 URL", max_chars=2000).strip()
            left, right = st.columns(2)
            with left:
                seller = st.text_input("판매점", max_chars=100).strip()
                name = st.text_input("표준 상품명", max_chars=100).strip()
                quantity = st.number_input("묶음 수량", min_value=1, value=1, step=1)
            with right:
                brand = st.text_input("브랜드", max_chars=100).strip()
                spec = st.text_input("용량·규격", placeholder="예: 30mL", max_chars=60).strip()
                option = st.text_input("옵션", placeholder="예: 무향 (옵션이 없으면 비워 두세요)", max_chars=60).strip()
            submitted = st.form_submit_button("판매글 저장")
        if submitted:
            try:
                listing = Listing(seller, brand, name, spec, quantity, option, url)
            except ValueError as error:
                st.warning(str(error))
            else:
                key = (listing.product_key, listing.item_id)
                previous = listings.get(key)
                if previous:
                    listing = replace(listing, review_text=previous.review_text, review_separator=previous.review_separator)
                listings[key] = listing
                st.success("판매글을 저장했습니다.")


def _render_listings(selected: list[Listing], registered: dict, sample_mode: bool) -> None:
    with st.expander(f"판매글 {len(selected)}개 · 리뷰 원문", expanded=not sample_mode):
        for listing in selected:
            st.write(listing.seller)
            if sample_mode:
                st.text(listing.review_text)
                continue
            st.link_button("Qoo10 상품 상세 열기", listing.url)
            key = (listing.product_key, listing.item_id)
            with st.form(f"qoo10_reviews_{key}"):
                separator = st.selectbox(
                    "리뷰 구분", list(REVIEW_SEPARATORS), format_func=REVIEW_SEPARATORS.__getitem__,
                    index=list(REVIEW_SEPARATORS).index(listing.review_separator),
                )
                review_text = st.text_area(
                    "일본어 리뷰 원문", listing.review_text, max_chars=15000,
                    help="여러 줄로 된 리뷰는 별점·날짜 또는 빈 줄로 구분해 붙여 넣으세요.",
                )
                if st.form_submit_button("이 판매글 리뷰 저장"):
                    registered[key] = replace(listing, review_text=review_text.strip(), review_separator=separator)
                    st.rerun()


def _render_topics(title, topics, review_count, sample_mode) -> None:
    st.markdown(f"#### {title}")
    if not topics:
        st.caption("해당하는 리뷰가 없습니다.")
    for topic in topics:
        st.text(f"{topic.label} · {topic.count}건")
        st.progress(topic.count / review_count)
        with st.expander("대표 리뷰 보기"):
            st.caption("일본어 원문")
            st.text(topic.evidence.original_text)
            st.caption("한국어 번역")
            st.text(topic.translation)
            if not sample_mode:
                st.link_button("출처 판매글 열기", topic.evidence.source_url)


def render_qoo10_page(*, model, run_feature, assignment_only: bool = False) -> None:
    st.title("큐텐재팬 스킨케어 상품 찾기" if assignment_only else "Qoo10 상품 분석")
    if assignment_only:
        st.caption("비공식 과제 데모")
    _render_product_url(model, run_feature)
    _render_search(model, run_feature, assignment_only=assignment_only)
    if assignment_only:
        return

    st.divider()
    mode = st.radio("사용할 데이터", ("가상 데모", "내 판매글"), horizontal=True, key="qoo10_mode")
    sample_mode = mode == "가상 데모"
    registered = st.session_state.setdefault("qoo10_listings", {})
    if sample_mode:
        st.caption("가상의 상품과 리뷰로 세 페르소나의 결과를 확인할 수 있습니다.")
        listings = SAMPLE_LISTINGS
    else:
        st.caption("등록한 판매글과 리뷰는 현재 브라우저 세션에 보관됩니다.")
        _register_listing(registered)
        listings = list(registered.values())

    groups = group_listings(listings)
    if not groups:
        st.info("상품을 고르려면 Qoo10 판매글을 먼저 등록해 주세요.")
        return

    st.subheader("상품 선택")
    selected_key = st.selectbox(
        "동일 상품 그룹", list(groups), key=f"qoo10_product_{mode}",
        format_func=lambda key: f"{groups[key][0].title} · 판매글 {len(groups[key])}개",
    )
    selected = groups[selected_key]
    _render_listings(selected, registered, sample_mode)
    reviews = product_reviews(selected)

    persona = st.radio("결과를 전할 페르소나", PERSONAS, horizontal=True, key="qoo10_persona")
    snapshot = (mode, tuple(selected))
    if st.button("이 상품 리뷰 분석", type="primary", disabled=not reviews):
        st.session_state.pop("qoo10_report", None)
        if sample_mode:
            listing = selected[0]
            capacity = int(listing.spec.removesuffix("mL"))
            report = report_from_payload(SAMPLE_REPORTS[(capacity, listing.quantity)], reviews)
        elif len(reviews) > BATCH_SIZE or sum(len(review.original_text) for review in reviews) > 15000:
            st.warning(f"상품별 리뷰는 {BATCH_SIZE}건, 원문 합계 15,000자까지 분석할 수 있습니다.")
            report = None
        else:
            report = run_feature(analyze_reviews, reviews, model=model)
        if report is not None:
            st.session_state["qoo10_report"] = (snapshot, report)

    if not reviews:
        st.info("분석하려면 선택한 상품의 판매글에 일본어 리뷰를 저장해 주세요.")
    saved = st.session_state.get("qoo10_report")
    if not saved or saved[0] != snapshot:
        return
    report = saved[1]
    st.divider()
    st.subheader(f"분석 결과 · 리뷰 {len(reviews)}건")
    with st.chat_message("assistant"):
        st.markdown(f"**{persona}**")
        st.text(persona_result(report, persona))
    st.caption("구매 동기가 직접 드러난 리뷰를 집계합니다. 한 리뷰는 여러 주제에 포함될 수 있으며, 반복 불만은 2건 이상일 때 표시합니다.")
    left, right = st.columns(2)
    with left:
        _render_topics("구매 이유", report.purchase_reasons, len(reviews), sample_mode)
    with right:
        _render_topics("반복 불만", report.complaints, len(reviews), sample_mode)
