"""
HASPA(의료기관 회계정보 공시시스템) 스크레이퍼
https://haspa.khidi.or.kr

로그인 없이 공개된 API를 사용합니다.

엔드포인트:
  병원 목록  : GET /total-public-inq?p={page}&sel_year={year}&{filters}
  재무상태표 : GET /api/total-sfp/{hosCode}?y={year}
  손익계산서 : GET /api/total-is/{hosCode}?y={year}
"""

import re
import time
import requests
from bs4 import BeautifulSoup

BASE = "https://haspa.khidi.or.kr"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": BASE + "/total-public-inq",
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


# ── 병원 목록 ──────────────────────────────────────────────────────────
def get_hospital_page(year: str, page: int = 1,
                      sido: str = "", kind: str = "", found: str = "",
                      keyword: str = "") -> list[dict]:
    """
    한 페이지의 병원 목록을 파싱합니다.
    Returns: list of {hos_code, name, year, beds, sido, kind, found}
    """
    params = {"p": page, "y": year}
    if sido:    params["a1"]  = sido
    if kind:    params["kl"]  = kind
    if found:   params["fl"]  = found
    if keyword: params["hn"]  = keyword

    try:
        resp = SESSION.get(BASE + "/total-public-inq", params=params, timeout=15)
        resp.raise_for_status()
    except Exception as e:
        raise RuntimeError(f"병원 목록 조회 실패 (페이지 {page}): {e}")

    html = resp.text
    hospitals = []

    # 각 병원 행: board_name 클래스 div → getSFP 코드
    # 패턴: 병원명 span, 이후 getSFP('year','code') 찾기
    row_pattern = re.compile(
        r'board_year[^>]*>(\d{4})<.*?'
        r'board_name[^>]*><span>([^<]+)</span>.*?'
        r'getSFP\(\'\d+\',\s*\'(\d+)\'\)',
        re.DOTALL
    )
    for m in row_pattern.finditer(html):
        yr, name, code = m.group(1), m.group(2).strip(), m.group(3)

        hospitals.append({
            "hos_code": code,
            "name":     name,
            "year":     yr,
        })

    # 추가 정보 (병상수, 시도, 종별, 설립형태) 파싱
    detail_pattern = re.compile(
        r'board_year[^>]*>\d{4}<.*?'
        r'board_name[^>]*><span>([^<]+)</span>.*?'
        r'hidden-xs text-center">(\d+)<.*?'       # 병상수
        r'hidden-xs text-center">([^<]+)<.*?'     # 시도
        r'hidden-xs text-center no-padding">([^<]+)<.*?'  # 종별
        r'hidden-xs text-center no-padding">([^<]+)<.*?'  # 설립형태
        r'getSFP\(\'\d+\',\s*\'(\d+)\'\)',
        re.DOTALL
    )
    detail_map = {}
    for m in detail_pattern.finditer(html):
        name_, beds, sido_, kind_, found_, code_ = (
            m.group(1).strip(), m.group(2), m.group(3).strip(),
            m.group(4).strip(), m.group(5).strip(), m.group(6)
        )
        detail_map[code_] = {
            "beds": beds, "sido": sido_, "kind": kind_, "found": found_
        }

    for h in hospitals:
        extra = detail_map.get(h["hos_code"], {})
        h.update(extra)

    return hospitals



def get_last_page(year: str, kind: str = "") -> int:
    """실제 마지막 페이지 번호를 반환합니다 (빈 페이지가 나올 때까지 순차 탐색)."""
    page = 1
    while True:
        try:
            batch = get_hospital_page(year, page, kind=kind)
        except Exception:
            break
        if not batch:
            break
        if len(batch) < 10:
            return page
        page += 1
    return max(1, page - 1)


# ── 재무상태표 ──────────────────────────────────────────────────────────
def fetch_balance_sheet(hos_code: str, year: str) -> tuple[dict, list[dict]]:
    """
    재무상태표를 가져옵니다.
    Returns: (hospital_info, items)
      items: [{item_code, item_name, amount, prev_amount}]
    """
    url = f"{BASE}/api/total-sfp/{hos_code}?y={year}"
    try:
        resp = SESSION.get(url, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise RuntimeError(f"재무상태표 조회 실패 ({hos_code}): {e}")

    if data.get("result") != "ok":
        raise RuntimeError(data.get("msg", "알 수 없는 오류"))

    info_raw = data["json"]["info"]
    hosp_info = {
        "hos_code": hos_code,
        "name":     info_raw.get("hosName", ""),
        "kind":     info_raw.get("kindName", ""),
        "found":    info_raw.get("foundName", ""),
        "addr":     info_raw.get("addressFull", ""),
        "tel":      info_raw.get("hosTel", ""),
    }

    items = []
    for row in data["json"].get("one", []):
        items.append({
            "item_code":    row.get("accCode", ""),
            "item_name":    row.get("accName2", "").replace("\xa0", " ").strip(),
            "amount":       _to_float(row.get("basAmt")),
            "prev_amount":  _to_float(row.get("basAmt1")),
        })

    return hosp_info, items


# ── 손익계산서 ──────────────────────────────────────────────────────────
def fetch_income_statement(hos_code: str, year: str) -> tuple[dict, list[dict]]:
    """
    손익계산서를 가져옵니다.
    Returns: (hospital_info, items)
      items: [{item_code, item_name, amount, prev_amount}]
    """
    url = f"{BASE}/api/total-is/{hos_code}?y={year}"
    try:
        resp = SESSION.get(url, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise RuntimeError(f"손익계산서 조회 실패 ({hos_code}): {e}")

    if data.get("result") != "ok":
        raise RuntimeError(data.get("msg", "알 수 없는 오류"))

    info_raw = data["json"]["info"]
    hosp_info = {
        "hos_code": hos_code,
        "name":     info_raw.get("hosName", ""),
        "kind":     info_raw.get("kindName", ""),
        "found":    info_raw.get("foundName", ""),
        "addr":     info_raw.get("addressFull", ""),
        "tel":      info_raw.get("hosTel", ""),
    }

    items = []
    for row in data["json"].get("one", []):
        items.append({
            "item_code":    row.get("accCode", ""),
            "item_name":    row.get("accName2", "").replace("\xa0", " ").strip(),
            "amount":       _to_float(row.get("profitAmt")),
            "prev_amount":  _to_float(row.get("profitAmt1")),
        })

    return hosp_info, items


def get_excel_url(hos_code: str, year: str, stmt_type: str = "SFP") -> str:
    """엑셀 다운로드 URL 반환 (SFP=재무상태표, IS=손익계산서)"""
    return f"{BASE}/file/totalpublic/excel?typ={stmt_type}&y={year}&hc={hos_code}"


def _to_float(val) -> float | None:
    if val is None:
        return None
    try:
        return float(str(val).replace(",", ""))
    except (ValueError, TypeError):
        return None
