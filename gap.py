"""
3중 기준 Gap 분석 모듈 (ai_analysis/models.py에서 ML 의존성 없이 분리).

현재값 vs ① 상급종합병원 중앙값 vs ② 과거 승격그룹 T-1(승격 1년 전) 중앙값
vs ③ 과거 탈락그룹 T-1(탈락 1년 전) 중앙값을 비교해 위험/주의/안전 등급을 매긴다.
별도의 머신러닝 모델 없이, tier_history(보건복지부 고시 이력)라는 실제 데이터만으로
계산 가능한 순수 통계 비교다.
"""

import math
import features as ft
import tier_history as th

LOWER_IS_BETTER = {"debt_ratio", "labor_cost_ratio"}
SIZE_ONLY       = {"total_assets_bil"}

_event_df_cache = None


def _get_event_df():
    global _event_df_cache
    if _event_df_cache is None:
        _event_df_cache = th.get_event_study_df(window=3)
    return _event_df_cache


def invalidate_cache():
    global _event_df_cache
    _event_df_cache = None


def _clean(v):
    if v is None:
        return None
    try:
        return None if (math.isnan(v) or math.isinf(v)) else v
    except (TypeError, ValueError):
        return v


def gap_analysis(hos_code: str, year: str, benchmark_year: str | None = None) -> dict:
    """3중 기준 비교: 현재값 vs 상급종합 중앙값 vs 승격그룹T-1 vs 탈락그룹T-1"""
    benchmark_year = benchmark_year or year
    ratios    = ft.calc_ratios(hos_code, year)
    benchmark = th.get_top_tier_benchmark(benchmark_year)

    event_df    = _get_event_df()
    promoted_t1 = {}
    demoted_t1  = {}

    if not event_df.empty:
        p_t1 = event_df[(event_df["group"] == "promoted") & (event_df["t"] == -1)]
        d_t1 = event_df[(event_df["group"] == "demoted") & (event_df["t"] == -1)]
        for col in ft.FEATURE_COLS:
            if col in p_t1.columns:
                promoted_t1[col] = p_t1[col].median()
            if col in d_t1.columns:
                demoted_t1[col] = d_t1[col].median()

    result = {}
    for col in ft.BASE_COLS:
        current    = ratios.get(col)
        top_median = benchmark.get(col, {}).get("median")
        top_q25    = benchmark.get(col, {}).get("q25")
        top_q75    = benchmark.get(col, {}).get("q75")
        prom_t1    = promoted_t1.get(col)
        dem_t1     = demoted_t1.get(col)

        inverted  = col in LOWER_IS_BETTER
        threshold = dem_t1
        if threshold is not None and top_median is not None:
            if not inverted and threshold > top_median:
                threshold = top_q25
            elif inverted and threshold < top_median:
                threshold = top_q75

        status = "unknown"
        ref    = top_median
        if col in SIZE_ONLY:
            status = "info"
        elif current is not None and ref is not None:
            if threshold is not None:
                if inverted:
                    status = "danger" if current > threshold else "warning" if current > ref else "safe"
                else:
                    status = "danger" if current < threshold else "warning" if current < ref else "safe"
            else:
                if inverted:
                    status = "danger" if current > ref else "safe"
                else:
                    status = "danger" if current < ref else "safe"

        result[col] = {
            "current":       current,
            "top_tier_median": top_median,
            "top_tier_q25":  top_q25,
            "top_tier_q75":  top_q75,
            "promoted_t1":   prom_t1,
            "demoted_t1":    dem_t1,
            "threshold":     threshold,
            "status":        status,
        }

    return {col: {k: _clean(v) for k, v in vals.items()} for col, vals in result.items()}
