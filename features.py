"""
재무비율(Feature) 계산 모듈

BASE_COLS   — 13개 현재값 지표 (기존 9 + 신규 4)
DELTA_COLS  — 13개 전년 대비 변화량 (1년 추세)
DELTA2_COLS — 13개 2년 전 대비 변화량 (중기 추세)
FEATURE_COLS = BASE_COLS + DELTA_COLS + DELTA2_COLS  (총 39개)
"""

import math
from collections import defaultdict
import pandas as pd
import database as db


# ── 피처 컬럼 정의 ────────────────────────────────────────────────────
BASE_COLS = [
    # 기존 9개
    "current_ratio",          # 유동비율
    "debt_ratio",             # 부채비율
    "equity_ratio",           # 자기자본비율
    "profit_margin",          # 의료이익률
    "net_profit_margin",      # 당기순이익률
    "labor_cost_ratio",       # 인건비율
    "asset_turnover",         # 총자산회전율
    "revenue_per_bed",        # 병상당 의료수익(억원)
    "total_assets_bil",       # 자산총계(억원) — 규모 지표
    # 신규 4개
    "research_ratio",         # 연구수익 / 의료수익 — 연구중심병원 역량
    "other_revenue_ratio",    # 의료외수익 / 의료수익 — 수익 다각화
    "noncurrent_asset_ratio", # 비유동자산 / 자산총계 — 설비 투자 수준
    "beds_log",               # log(병상수 + 1) — 규모 비선형 반영
]

DELTA_COLS  = [c + "_d1" for c in BASE_COLS]   # 전년 대비 변화량
DELTA2_COLS = [c + "_d2" for c in BASE_COLS]   # 2년 전 대비 변화량
FEATURE_COLS = BASE_COLS + DELTA_COLS + DELTA2_COLS


# ── HASPA 표준 계정코드 ────────────────────────────────────────────────
_BS = {
    "current_assets":       ("10100000", "유동자산"),
    "total_assets":         ("10000000", "자산총계"),
    "current_liabilities":  ("20100000", "유동부채"),
    "total_liabilities":    ("20000000", "부채총계"),
    "total_equity":         ("30000000", "자본총계"),
    "noncurrent_assets":    ("10200000", "비유동자산"),   # 신규
}

_IS = {
    "medical_revenue":       ("60100000", "의료수익"),
    "medical_profit":        ("60300000", "의료이익"),    # Ⅲ.의료이익(손실)
    "medical_expense":       ("60200000", "의료비용"),
    "labor_cost":            ("60201000", "인건비"),      # 1.인건비
    "net_income":            ("61100000", "당기순이익"),  # 당기순이익(순손실)
    "other_medical_revenue": ("60400000", "의료외수익"),  # 신규: Ⅳ.의료외수익
    "research_revenue":      ("60415000", "7.연구수익"),  # 신규: 7.연구수익 (Ⅳ 하위)
}


def _find(items: list[dict], code: str, keyword: str) -> float | None:
    """item_code 정확 매칭 우선, 없으면 item_name 키워드 폴백"""
    for item in items:
        if item.get("item_code") == code:
            return item.get("amount")
    for item in items:
        if keyword in item.get("item_name", ""):
            return item.get("amount")
    return None


def _calc_from_items(bs: list, is_: list, hosp: dict) -> dict:
    """
    재무항목 리스트 → BASE_COLS 재무비율 dict 반환.
    DELTA_COLS / DELTA2_COLS는 포함하지 않음 (호출자가 별도 계산).
    """
    # ── BS 항목 추출 ─────────────────────────────────────────────────
    current_assets      = _find(bs, *_BS["current_assets"])
    total_assets        = _find(bs, *_BS["total_assets"])
    current_liabilities = _find(bs, *_BS["current_liabilities"])
    total_liabilities   = _find(bs, *_BS["total_liabilities"])
    total_equity        = _find(bs, *_BS["total_equity"])
    noncurrent_assets   = _find(bs, *_BS["noncurrent_assets"])

    # ── IS 항목 추출 ─────────────────────────────────────────────────
    medical_revenue       = _find(is_, *_IS["medical_revenue"])
    medical_profit        = _find(is_, *_IS["medical_profit"])
    if medical_profit is None and medical_revenue is not None:
        medical_expense = _find(is_, *_IS["medical_expense"])
        if medical_expense is not None:
            medical_profit = medical_revenue - medical_expense
    labor_cost            = _find(is_, *_IS["labor_cost"])
    net_income            = _find(is_, *_IS["net_income"])
    other_medical_revenue = _find(is_, *_IS["other_medical_revenue"])
    research_revenue      = _find(is_, *_IS["research_revenue"])

    # ── 병상수 ───────────────────────────────────────────────────────
    beds = hosp.get("beds")
    try:
        beds = float(str(beds).replace(",", "")) if beds else None
    except (ValueError, TypeError):
        beds = None

    def safe_div(a, b):
        if a is None or b is None or b == 0:
            return None
        return a / b

    # 자본잠식(equity < 0) → 부채비율 위험 상한값으로 고정
    if total_equity is not None and total_equity < 0:
        debt_ratio = 10.0
    else:
        debt_ratio = safe_div(total_liabilities, total_equity)

    # 병상당 수익 (억원)
    revenue_per_bed = None
    if beds and medical_revenue:
        v = safe_div(medical_revenue, beds)
        if v is not None:
            revenue_per_bed = v / 1e8

    # 병상수 로그 변환
    beds_log_val = math.log1p(beds) if beds else None

    return {
        # 기존 9개
        "current_ratio":          safe_div(current_assets, current_liabilities),
        "debt_ratio":             debt_ratio,
        "equity_ratio":           safe_div(total_equity, total_assets),
        "profit_margin":          safe_div(medical_profit, medical_revenue),
        "net_profit_margin":      safe_div(net_income, medical_revenue),
        "labor_cost_ratio":       safe_div(labor_cost, medical_revenue),
        "asset_turnover":         safe_div(medical_revenue, total_assets),
        "revenue_per_bed":        revenue_per_bed,
        "total_assets_bil":       total_assets / 1e8 if total_assets else None,
        # 신규 4개
        "research_ratio":         safe_div(research_revenue, medical_revenue),
        "other_revenue_ratio":    safe_div(other_medical_revenue, medical_revenue),
        "noncurrent_asset_ratio": safe_div(noncurrent_assets, total_assets),
        "beds_log":               beds_log_val,
    }


def _add_deltas(ratios: dict, prev_ratios: dict | None, suffix: str = "_d1") -> None:
    """ratios dict에 전년/2년 전 대비 변화량 인플레이스 추가."""
    for col in BASE_COLS:
        if prev_ratios is not None:
            cur_v  = ratios.get(col)
            prev_v = prev_ratios.get(col)
            ratios[col + suffix] = (
                (cur_v - prev_v) if (cur_v is not None and prev_v is not None) else None
            )
        else:
            ratios[col + suffix] = None


def calc_ratios(hos_code: str, year: str) -> dict:
    """
    특정 병원·연도의 재무비율 + 전년·2년전 대비 변화(delta) 계산.
    단일 병원 진단(SHAP, Gap)에 사용합니다.
    """
    bs   = db.get_balance_sheet(hos_code, year)
    is_  = db.get_income_statement(hos_code, year)
    hosp = db.get_hospital(hos_code)

    if not bs or not is_:
        return {}

    ratios = _calc_from_items(bs, is_, hosp or {})

    # 전년도 delta_d1
    prev_year = str(int(year) - 1)
    bs_prev   = db.get_balance_sheet(hos_code, prev_year)
    is_prev   = db.get_income_statement(hos_code, prev_year)
    prev_ratios = (
        _calc_from_items(bs_prev, is_prev, hosp or {}) if (bs_prev and is_prev) else None
    )
    _add_deltas(ratios, prev_ratios, "_d1")

    # 2년 전 delta_d2
    prev2_year = str(int(year) - 2)
    bs_prev2   = db.get_balance_sheet(hos_code, prev2_year)
    is_prev2   = db.get_income_statement(hos_code, prev2_year)
    prev2_ratios = (
        _calc_from_items(bs_prev2, is_prev2, hosp or {}) if (bs_prev2 and is_prev2) else None
    )
    _add_deltas(ratios, prev2_ratios, "_d2")

    ratios["hos_code"] = hos_code
    ratios["year"]     = year
    return ratios


def build_features_df(years: list[str] = None) -> pd.DataFrame:
    """
    DB에서 벌크 SQL로 전체 병원 재무비율 DataFrame 생성.
    delta_d1/d2 계산을 위해 전년도·2년전 데이터도 함께 로드 (쿼리 수는 여전히 3회).
    """
    if years is None:
        years = ["2020", "2021", "2022", "2023", "2024"]

    years_set   = set(years)
    prev_years  = [str(int(y) - 1) for y in years]
    prev2_years = [str(int(y) - 2) for y in years]
    all_years   = sorted(years_set | set(prev_years) | set(prev2_years))

    ph = ",".join("?" * len(all_years))
    conn = db.get_conn()
    try:
        hosp_rows = conn.execute(
            "SELECT hos_code, name, kind, beds FROM hospitals"
        ).fetchall()
        bs_rows = conn.execute(
            f"SELECT hos_code, year, item_code, item_name, amount "
            f"FROM balance_sheets WHERE year IN ({ph}) ORDER BY hos_code, year, item_code",
            all_years,
        ).fetchall()
        is_rows = conn.execute(
            f"SELECT hos_code, year, item_code, item_name, amount "
            f"FROM income_statements WHERE year IN ({ph}) ORDER BY hos_code, year, item_code",
            all_years,
        ).fetchall()
    finally:
        conn.close()

    hosp_map = {r["hos_code"]: dict(r) for r in hosp_rows}

    bs_groups: dict = defaultdict(list)
    for r in bs_rows:
        bs_groups[(r["hos_code"], r["year"])].append(dict(r))

    is_groups: dict = defaultdict(list)
    for r in is_rows:
        is_groups[(r["hos_code"], r["year"])].append(dict(r))

    common = set(bs_groups.keys()) & set(is_groups.keys())
    target = {(hc, y) for hc, y in common if y in years_set}

    rows = []
    for hos_code, year in target:
        hosp   = hosp_map.get(hos_code, {})
        ratios = _calc_from_items(bs_groups[(hos_code, year)], is_groups[(hos_code, year)], hosp)

        # 전년도 delta_d1
        prev_year = str(int(year) - 1)
        if (hos_code, prev_year) in bs_groups and (hos_code, prev_year) in is_groups:
            prev_ratios = _calc_from_items(
                bs_groups[(hos_code, prev_year)],
                is_groups[(hos_code, prev_year)],
                hosp,
            )
        else:
            prev_ratios = None
        _add_deltas(ratios, prev_ratios, "_d1")

        # 2년 전 delta_d2
        prev2_year = str(int(year) - 2)
        if (hos_code, prev2_year) in bs_groups and (hos_code, prev2_year) in is_groups:
            prev2_ratios = _calc_from_items(
                bs_groups[(hos_code, prev2_year)],
                is_groups[(hos_code, prev2_year)],
                hosp,
            )
        else:
            prev2_ratios = None
        _add_deltas(ratios, prev2_ratios, "_d2")

        # BASE_COLS가 전부 None이면 학습에 사용할 수 없으므로 제외
        if not any(ratios.get(c) is not None for c in BASE_COLS):
            continue

        ratios["hos_code"] = hos_code
        ratios["year"]     = year
        ratios["name"]     = hosp.get("name", "")
        ratios["kind"]     = hosp.get("kind", "")
        ratios["beds"]     = hosp.get("beds", "")
        rows.append(ratios)

    return pd.DataFrame(rows)
