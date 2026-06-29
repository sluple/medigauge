"""
상급종합병원 등급 변화 이력 관리 모듈

보건복지부 고시 기반 1~5기 지정 이력을 DB에 저장하고,
승격/탈락 병원을 추출합니다.

지정 주기:
    1기: 2011~2013  44개
    2기: 2014~2016  43개  ← 인천성모·양산부산대·울산대 신규 / 여의도성모·춘천성심·상계백·순천향서울 탈락
    3기: 2017~2019  42개  ← 칠곡경북대 신규 / 이화여대목동·울산대 탈락
    4기: 2020~2022  45개  ← 이화여대목동·울산대·강릉아산·삼성창원 신규 / 고신대복음 탈락
    5기: 2023~2025  47개  ← 성빈센트·건양대·고신대복음 신규 / 순천향천안 탈락
"""

import pandas as pd
import database as db
import features as ft


PERIODS = [
    ("1기", 2011, 2013),
    ("2기", 2014, 2016),
    ("3기", 2017, 2019),
    ("4기", 2020, 2022),
    ("5기", 2023, 2025),
]

# ────────────────────────────────────────────────────────────────────
#  병원별 상급종합 기수 정의
#  형식: hos_code → set of periods where 상급종합
# ────────────────────────────────────────────────────────────────────

_TOP = {
    # 1~5기 내내 상급종합 (35개)
    "11100338": {"1기","2기","3기","4기","5기"},  # 가톨릭서울성모
    "11100435": {"1기","2기","3기","4기","5기"},  # 건국대
    "11100168": {"1기","2기","3기","4기","5기"},  # 경희대
    "11100494": {"1기","2기","3기","4기","5기"},  # 고려대구로
    "11100117": {"1기","2기","3기","4기","5기"},  # 고려대안암
    "11100958": {"1기","2기","3기","4기","5기"},  # 삼성서울
    "11100095": {"1기","2기","3기","4기","5기"},  # 강북삼성
    "11100079": {"1기","2기","3기","4기","5기"},  # 서울대
    "11100800": {"1기","2기","3기","4기","5기"},  # 서울아산
    "11100206": {"1기","2기","3기","4기","5기"},  # 세브란스
    "11100443": {"1기","2기","3기","4기","5기"},  # 강남세브란스
    "11100052": {"1기","2기","3기","4기","5기"},  # 중앙대
    "11100184": {"1기","2기","3기","4기","5기"},  # 한양대
    "31100767": {"1기","2기","3기","4기","5기"},  # 순천향부천
    "31100309": {"1기","2기","3기","4기","5기"},  # 길병원
    "31100554": {"1기","2기","3기","4기","5기"},  # 인하대
    "31100627": {"1기","2기","3기","4기","5기"},  # 한림대성심(평촌)
    "31100252": {"1기","2기","3기","4기","5기"},  # 고려대안산
    "31100813": {"1기","2기","3기","4기","5기"},  # 분당서울대
    "31100473": {"1기","2기","3기","4기","5기"},  # 아주대
    "32100035": {"1기","2기","3기","4기","5기"},  # 원주세브란스기독
    "33100128": {"1기","2기","3기","4기","5기"},  # 충북대
    "34100199": {"1기","2기","3기","4기","5기"},  # 단국대
    "34100016": {"1기","2기","3기","4기","5기"},  # 충남대
    "35100061": {"1기","2기","3기","4기","5기"},  # 원광대
    "35100010": {"1기","2기","3기","4기","5기"},  # 전북대
    "36100013": {"1기","2기","3기","4기","5기"},  # 전남대
    "36100021": {"1기","2기","3기","4기","5기"},  # 조선대
    "36100498": {"1기","2기","3기","4기","5기"},  # 화순전남대
    "37100017": {"1기","2기","3기","4기","5기"},  # 경북대
    "37100025": {"1기","2기","3기","4기","5기"},  # 계명대동산
    "37100092": {"1기","2기","3기","4기","5기"},  # 대구가톨릭대
    "37100149": {"1기","2기","3기","4기","5기"},  # 영남대
    "38100215": {"1기","2기","3기","4기","5기"},  # 경상대(→경상국립대, 이름변경)
    "21100390": {"1기","2기","3기","4기","5기"},  # 동아대
    "21100021": {"1기","2기","3기","4기","5기"},  # 부산대
    "21100063": {"1기","2기","3기","4기","5기"},  # 인제대부산백

    # 1기만 상급종합 → 2기부터 탈락
    "11100028": {"1기"},                          # 여의도성모
    "32100124": {"1기"},                          # 춘천성심
    "11100818": {"1기"},                          # 상계백
    "11100222": {"1기"},                          # 순천향서울 (1기만, 이후 복귀 없음)

    # 1~2기·4~5기 상급종합 (3기 탈락)
    "11100915": {"1기","2기","4기","5기"},         # 이화여대목동

    # 2~5기 상급종합 (1기 없음)
    "31100031": {"2기","3기","4기","5기"},         # 가톨릭인천성모
    "38100509": {"2기","3기","4기","5기"},         # 양산부산대

    # 2기·4~5기 상급종합 (3기 탈락)
    "38100231": {"2기","4기","5기"},               # 울산대

    # 3~5기 상급종합
    "37100467": {"3기","4기","5기"},               # 칠곡경북대

    # 1~3기·5기 상급종합 (4기 탈락)
    "21100039": {"1기","2기","3기","5기"},         # 고신대복음

    # 1~4기 상급종합 (5기 탈락)
    "34100296": {"1기","2기","3기","4기"},         # 순천향천안

    # 4~5기 상급종합 (신규)
    "32100191": {"4기","5기"},                    # 강릉아산
    "38100525": {"4기","5기"},                    # 삼성창원

    # 5기만 상급종합 (신규)
    "31100058": {"5기"},                          # 가톨릭성빈센트
    "34100245": {"5기"},                          # 건양대
}


# ────────────────────────────────────────────────────────────────────
#  TIER_DATA 자동 생성
# ────────────────────────────────────────────────────────────────────

TIER_DATA = []
for code, top_periods in _TOP.items():
    for period, yf, yt in PERIODS:
        tier = "상급종합" if period in top_periods else "종합병원"
        TIER_DATA.append((code, period, yf, yt, tier))


# ────────────────────────────────────────────────────────────────────
#  DB 저장
# ────────────────────────────────────────────────────────────────────

def seed_tier_data():
    """TIER_DATA를 DB에 저장"""
    for row in TIER_DATA:
        hos_code, period, year_from, year_to, tier = row
        db.upsert_tier_history(hos_code, period, year_from, year_to, tier)
    print(f"등급 이력 {len(TIER_DATA)}건 저장 완료")


# ────────────────────────────────────────────────────────────────────
#  분석용 DataFrame
# ────────────────────────────────────────────────────────────────────

def get_promoted_df() -> pd.DataFrame:
    """승격 병원 목록 DataFrame"""
    rows = db.get_promoted_hospitals()
    return pd.DataFrame(rows)


def get_demoted_df() -> pd.DataFrame:
    """탈락 병원 목록 DataFrame"""
    rows = db.get_demoted_hospitals()
    return pd.DataFrame(rows)


def get_event_study_df(window: int = 3) -> pd.DataFrame:
    """
    이벤트 스터디용 DataFrame

    window: 이벤트 전후 몇 년 (기본 3년)
    Returns: DataFrame [hos_code, name, event_year, t, group, ...ratios]

    event_year는 get_promoted/demoted_hospitals() SQL 결과의 실제 전환 연도를 사용.
    (tier_history의 마지막 기수 year_from으로 재계산하던 버그 수정)
    """
    promoted_list = db.get_promoted_hospitals()
    demoted_list  = db.get_demoted_hospitals()

    rows = []

    def collect(event_list, group_label):
        for info in event_list:
            hos_code   = info["hos_code"]
            event_year = info["event_year"]  # SQL에서 직접 가져온 실제 전환 연도

            for t in range(-window, window + 1):
                year   = str(event_year + t)
                ratios = ft.calc_ratios(hos_code, year)
                if not ratios:
                    continue
                ratios["name"]       = info.get("name", "")
                ratios["event_year"] = event_year
                ratios["t"]          = t
                ratios["group"]      = group_label
                rows.append(ratios)

    collect(promoted_list, "promoted")
    collect(demoted_list,  "demoted")

    return pd.DataFrame(rows)


def get_group_averages(event_df: pd.DataFrame) -> pd.DataFrame:
    """승격/탈락 그룹별 시점(t)별 재무비율 평균"""
    numeric_cols = ft.BASE_COLS
    available = [c for c in numeric_cols if c in event_df.columns]
    agg = (
        event_df
        .groupby(["group", "t"])[available]
        .agg(["mean", lambda x: x.quantile(0.25), lambda x: x.quantile(0.75)])
    )
    agg.columns = ["_".join(map(str, c)) for c in agg.columns]
    return agg.reset_index()


def get_top_tier_benchmark(year: str = "2023") -> dict:
    """해당 연도의 실제 상급종합병원 재무비율 기술통계.

    tier_history 기반으로 해당 연도에 실제로 상급종합 지정을 받은 병원만
    벤치마크에 포함합니다. hospitals.kind는 최신 다운로드 기준이라
    과거 연도 분석 시 오염될 수 있어 사용하지 않습니다.
    """
    year_int = int(year)
    conn = db.get_conn()
    try:
        rows = conn.execute("""
            SELECT DISTINCT hos_code FROM tier_history
            WHERE tier = '상급종합' AND year_from <= ? AND year_to >= ?
        """, (year_int, year_int)).fetchall()
        tier_codes = {r["hos_code"] for r in rows}
    finally:
        conn.close()

    all_hosp = db.get_downloaded_hospitals()
    if tier_codes:
        top_tier = [h for h in all_hosp if h["hos_code"] in tier_codes]
    else:
        # tier_history가 비어있으면 현재 kind로 폴백
        top_tier = [h for h in all_hosp if h.get("kind") == "상급종합병원"]

    rows = []
    for h in top_tier:
        ratios = ft.calc_ratios(h["hos_code"], year)
        if ratios:
            rows.append(ratios)

    if not rows:
        return {}

    df = pd.DataFrame(rows)
    benchmark = {}
    for col in ft.BASE_COLS:
        if col not in df.columns:
            continue
        s = df[col].dropna()
        # IQR 기반 이상치 제거 (부채비율 음수 등 왜곡 방지)
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        iqr = q3 - q1
        if iqr == 0:
            # 값이 균일한 경우 std 기반으로 대체 (5σ 범위)
            std = s.std()
            if std == 0:
                s_clean = s
            else:
                mean = s.mean()
                s_clean = s[(s >= mean - 5 * std) & (s <= mean + 5 * std)]
        else:
            s_clean = s[(s >= q1 - 3 * iqr) & (s <= q3 + 3 * iqr)]
        if s_clean.empty:
            s_clean = s
        def _safe(v):
            """NaN / Inf → None (JSON 직렬화 오류 방지)"""
            import math
            try:
                return None if (math.isnan(v) or math.isinf(v)) else float(v)
            except (TypeError, ValueError):
                return None

        benchmark[col] = {
            "mean":   _safe(s_clean.mean()),
            "median": _safe(s_clean.median()),
            "q25":    _safe(s_clean.quantile(0.25)),
            "q75":    _safe(s_clean.quantile(0.75)),
        }
    return benchmark
