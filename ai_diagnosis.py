"""
AI 진단 리포트 모듈.

기술서 ②번에서 설명한 핵심 메커니즘:
별도 ML 모델(XGBoost/SHAP)을 학습시키지 않고, 회계 지식 기반의 통계
비교(gap.gap_analysis — 3중 기준: 상급종합 중앙값 / 승격그룹T-1 / 탈락그룹T-1)
결과를 그대로 생성형 AI(Gemini, OpenAI 호환 API)에 프롬프트로 전달해
AI가 직접 원인 해석과 처방을 생성하도록 한다.
"""

import os
from openai import OpenAI

# Gemini는 OpenAI 호환 엔드포인트를 제공하므로 openai 패키지를 그대로 사용한다.
# 키 발급: https://aistudio.google.com/apikey (무료, 신용카드 불필요)
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
MODEL = "gemini-2.5-flash"

SYSTEM_PROMPT = (
    "당신은 병원 재무 전문 컨설턴트입니다. "
    "회계·재무 지표를 근거로 구체적이고 실무적으로 답변하며, 근거 없는 추측은 하지 않습니다."
)

INDICATOR_NAMES = {
    "current_ratio":          "유동비율",
    "debt_ratio":             "부채비율",
    "equity_ratio":           "자기자본비율",
    "profit_margin":          "의료이익률",
    "net_profit_margin":      "당기순이익률",
    "labor_cost_ratio":       "인건비율",
    "asset_turnover":         "총자산회전율",
    "revenue_per_bed":        "1병상당 의료수익(억원)",
    "total_assets_bil":       "자산총계(억원)",
    "research_ratio":         "연구수익비율",
    "other_revenue_ratio":    "의료외수익비율",
    "noncurrent_asset_ratio": "비유동자산비율",
    "beds_log":               "병상수(log)",
}

# 퍼센트 표기가 적합한 비율 지표 (×100)
PCT_INDICATORS = {
    "current_ratio", "debt_ratio", "equity_ratio",
    "profit_margin", "net_profit_margin", "labor_cost_ratio",
}

LOWER_IS_BETTER = {"debt_ratio", "labor_cost_ratio"}

# 대화 맥락 저장: (hos_code, year) -> messages 리스트 (후속 질문용)
_conversations: dict = {}

# Gemini 2.5 계열은 기본적으로 내부 reasoning(thinking) 토큰을 먼저 소비한다.
# thinking_budget을 0으로 두지 않으면 max_tokens 한도 안에서 실제 답변이
# 끝까지 출력되지 못하고 중간에 잘리는 경우가 있어 항상 비활성화한다.
_NO_THINKING = {"extra_body": {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}}


def _get_client() -> OpenAI:
    return OpenAI(
        api_key=os.environ.get("GEMINI_API_KEY"),
        base_url=GEMINI_BASE_URL,
    )


def _fmt(col: str, v):
    if v is None:
        return "N/A"
    return f"{v * 100:.1f}%" if col in PCT_INDICATORS else f"{v:.2f}"


def _build_table(gap: dict) -> str:
    """지표별 현재값/상급종합 중앙값/승격T-1/탈락T-1/상태를 표로 정리."""
    STATUS_LABEL = {"safe": "안전", "warning": "주의", "danger": "위험", "info": "참고", "unknown": "—"}
    lines = []
    for col, info in gap.items():
        name      = INDICATOR_NAMES.get(col, col)
        direction = "낮을수록 좋음" if col in LOWER_IS_BETTER else "높을수록 좋음"
        lines.append(
            f"  - {name} ({direction})\n"
            f"      해당 병원: {_fmt(col, info.get('current'))} / "
            f"상급종합병원 중앙값: {_fmt(col, info.get('top_tier_median'))} / "
            f"과거 승격병원 승격 1년 전: {_fmt(col, info.get('promoted_t1'))} / "
            f"과거 탈락병원 탈락 1년 전: {_fmt(col, info.get('demoted_t1'))} "
            f"→ 상태: {STATUS_LABEL.get(info.get('status'), '—')}"
        )
    return "\n".join(lines)


def build_prompt(hospital_name: str, year: str, gap: dict) -> str:
    table = _build_table(gap)
    return f"""분석 대상: [{hospital_name}] ({year}년도 재무제표 기준)

아래는 이 병원의 핵심 재무비율을 3가지 기준과 비교한 표입니다.
① 현재 상급종합병원으로 지정된 병원들의 중앙값
② 과거 상급종합병원으로 '승격'한 병원들이 승격 1년 전 기록했던 수치
③ 과거 상급종합병원에서 '탈락'한 병원들이 탈락 1년 전 기록했던 수치
'상태'는 ②③ 기준선과 비교해 위험/주의/안전/참고로 미리 분류한 값입니다.

{table}

위 비교표를 바탕으로 회계·재무 관점에서 아래 형식대로 작성하세요. 전체 분량은 700자 내외로 간결하게 유지하세요.

(1) 종합 판정: 현재 재무 상태를 2~3문장으로 평가하고, 상급종합병원 전환 가능성을 '높음/보통/낮음' 중 하나로 판단하세요. '위험'으로 표시된 지표가 있다면 특히 강조하세요.
(2) 지표별 부족 원인: '위험' 또는 '주의' 상태인 지표를 우선순위대로 짚고, 각각 1~2줄로 회계적 원인을 설명하세요.
(3) 단기·중기 개선 과제: 1년 내 단기 과제 3개, 1~3년 중기 과제 2개로 나눠 핵심 액션만 제시하세요."""


def diagnose(hos_code: str, year: str, hospital_name: str, gap: dict) -> str:
    client = _get_client()
    user_prompt = build_prompt(hospital_name, year, gap)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    response = client.chat.completions.create(
        model=MODEL, messages=messages, max_tokens=2048, **_NO_THINKING
    )
    answer = response.choices[0].message.content

    messages.append({"role": "assistant", "content": answer})
    _conversations[(hos_code, year)] = messages

    return answer


def followup(hos_code: str, year: str, question: str) -> str:
    """진단 리포트에 대한 후속 질문 — 같은 대화 맥락(재무비율 데이터)을 유지한 채 추가 질문."""
    messages = _conversations.get((hos_code, year))
    if not messages:
        raise ValueError("먼저 AI 진단을 요청해야 후속 질문이 가능합니다.")

    messages.append({"role": "user", "content": question})
    client = _get_client()
    response = client.chat.completions.create(
        model=MODEL, messages=messages, max_tokens=1024, **_NO_THINKING
    )
    answer = response.choices[0].message.content

    messages.append({"role": "assistant", "content": answer})
    return answer
