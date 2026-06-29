import os
import threading
import time
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, jsonify, request, render_template, send_file
from flask_cors import CORS

import database as db
import haspa_client as haspa
import tier_history as th
import gap as gp
import ai_diagnosis as ai

app = Flask(__name__)
CORS(app)
db.init_db()

# tier_history가 비어있으면(예: 새 DB로 시작한 경우) 보건복지부 고시 이력을 시드.
# medigauge.db는 이미 채워져 있어 보통 바로 통과한다.
_conn = db.get_conn()
if _conn.execute("SELECT COUNT(*) FROM tier_history").fetchone()[0] == 0:
    th.seed_tier_data()
_conn.close()

_load_status = {"running": False, "done": 0, "total": 0, "error": ""}


# ════════════════════════════════════════════════════════════════════
#  페이지
# ════════════════════════════════════════════════════════════════════
@app.route("/")
def index():
    return render_template("index.html")


# ════════════════════════════════════════════════════════════════════
#  병원 검색 / 수집 (HASPA 실시간 연동)
# ════════════════════════════════════════════════════════════════════
@app.route("/api/hospitals/search")
def search_hospitals():
    """HASPA에서 병원 목록을 실시간으로 가져온다 (회계지식으로 정한 데이터를
    AI가 만든 수집 코드 haspa_client.py로 가져오는 부분 — 캐시가 아닌 실제 호출)."""
    year    = request.args.get("year", "2024")
    keyword = request.args.get("keyword", "")
    kind    = request.args.get("kind", "")
    page    = int(request.args.get("page", 1))

    try:
        if kind:
            # HASPA는 종별(kl) URL 파라미터를 지원하지 않으므로 서버에서 필터링
            matched = []
            scan_page = 1
            while len(matched) < 50:
                batch = haspa.get_hospital_page(year, scan_page, keyword=keyword)
                if not batch:
                    break
                matched += [h for h in batch if kind in h.get("kind", "")]
                if len(batch) < 10:
                    break
                scan_page += 1
            hospitals = matched
        else:
            hospitals = haspa.get_hospital_page(year, page, keyword=keyword)

        for h in hospitals:
            db.upsert_hospital(h)
        return jsonify({"hospitals": hospitals, "page": page})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/hospitals/downloaded")
def downloaded_hospitals():
    """이미 재무제표를 수집해 둔 병원 목록 (로컬 캐시)."""
    return jsonify({"hospitals": db.get_downloaded_hospitals()})


@app.route("/api/hospitals/stats")
def hospital_stats():
    """DB 수집 현황 요약 — 연도별·종별 건수"""
    conn = db.get_conn()
    try:
        by_year = conn.execute("""
            SELECT b.year, COUNT(DISTINCT b.hos_code) as cnt
            FROM balance_sheets b GROUP BY b.year ORDER BY b.year
        """).fetchall()
        by_kind = conn.execute("""
            SELECT h.kind, COUNT(DISTINCT h.hos_code) as cnt
            FROM hospitals h
            WHERE EXISTS (SELECT 1 FROM balance_sheets b WHERE b.hos_code=h.hos_code)
            GROUP BY h.kind ORDER BY cnt DESC
        """).fetchall()
        cross = conn.execute("""
            SELECT b.year, h.kind, COUNT(DISTINCT b.hos_code) as cnt
            FROM balance_sheets b
            JOIN hospitals h ON h.hos_code=b.hos_code
            GROUP BY b.year, h.kind ORDER BY b.year, h.kind
        """).fetchall()
        tier_counts = conn.execute("""
            SELECT tier, COUNT(DISTINCT hos_code) as cnt FROM tier_history GROUP BY tier
        """).fetchall()
    finally:
        conn.close()

    return jsonify({
        "by_year": [{"year": r["year"], "count": r["cnt"]} for r in by_year],
        "by_kind": [{"kind": r["kind"] or "미분류", "count": r["cnt"]} for r in by_kind],
        "cross":   [{"year": r["year"], "kind": r["kind"] or "미분류", "count": r["cnt"]} for r in cross],
        "tier_history": [{"tier": r["tier"], "count": r["cnt"]} for r in tier_counts],
    })


@app.route("/api/hospitals/<hos_code>")
def get_hospital(hos_code):
    h = db.get_hospital(hos_code)
    if not h:
        return jsonify({"error": "병원을 찾을 수 없습니다"}), 404
    return jsonify(h)


@app.route("/api/download", methods=["POST"])
def download_finance():
    """특정 병원의 특정 연도 재무제표를 HASPA에서 다운로드."""
    data     = request.get_json()
    hos_code = data.get("hos_code", "")
    year     = data.get("year", "")
    if not hos_code or not year:
        return jsonify({"error": "hos_code와 year가 필요합니다"}), 400

    try:
        hosp_info, bs_items = haspa.fetch_balance_sheet(hos_code, year)
        db.upsert_hospital(hosp_info)
        db.upsert_balance_sheet(hos_code, year, bs_items)

        _, is_items = haspa.fetch_income_statement(hos_code, year)
        db.upsert_income_statement(hos_code, year, is_items)

        return jsonify({
            "ok": True, "name": hosp_info.get("name", ""),
            "bs_count": len(bs_items), "is_count": len(is_items),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/download/bulk", methods=["POST"])
def download_bulk():
    """여러 병원을 한꺼번에 다운로드 (백그라운드)."""
    global _load_status
    if _load_status["running"]:
        return jsonify({"error": "이미 다운로드가 진행 중입니다"}), 409

    data     = request.get_json()
    hos_list = data.get("hospitals", [])
    year     = data.get("year", "2024")
    if not hos_list:
        return jsonify({"error": "병원 목록이 비어있습니다"}), 400

    _load_status = {"running": True, "done": 0, "total": len(hos_list), "error": ""}

    def worker():
        global _load_status
        for h in hos_list:
            if not _load_status["running"]:
                break
            try:
                hosp_info, bs_items = haspa.fetch_balance_sheet(h["hos_code"], year)
                db.upsert_hospital(hosp_info)
                db.upsert_balance_sheet(h["hos_code"], year, bs_items)
                _, is_items = haspa.fetch_income_statement(h["hos_code"], year)
                db.upsert_income_statement(h["hos_code"], year, is_items)
            except Exception as e:
                _load_status["error"] = str(e)
            finally:
                _load_status["done"] += 1
        _load_status["running"] = False

    threading.Thread(target=worker, daemon=True).start()
    return jsonify({"ok": True, "total": len(hos_list)})


@app.route("/api/download/status")
def download_status():
    return jsonify(_load_status)


@app.route("/api/download/stop", methods=["POST"])
def download_stop():
    _load_status["running"] = False
    return jsonify({"ok": True})


@app.route("/api/download/all-years", methods=["POST"])
def download_all_years():
    """전체 종별 병원의 2016~2024년 재무제표를 일괄 수집 (백그라운드)."""
    global _load_status
    if _load_status["running"]:
        return jsonify({"error": "이미 다운로드가 진행 중입니다"}), 409

    body  = request.get_json(silent=True) or {}
    years = body.get("years", ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023", "2024"])
    kinds = body.get("kinds", [])

    _load_status = {"running": True, "done": 0, "total": 0, "phase": "병원 목록 수집 중...", "error": ""}

    def worker():
        global _load_status
        try:
            all_pairs = []
            seen = set()
            for year in years:
                if not _load_status["running"]:
                    break
                _load_status["phase"] = f"{year}년 병원 목록 수집 중..."
                page = 1
                empty_streak = 0
                while _load_status["running"]:
                    try:
                        batch = haspa.get_hospital_page(year, page)
                    except Exception:
                        empty_streak += 1
                        if empty_streak >= 3:
                            break
                        page += 1
                        time.sleep(1)
                        continue
                    if not batch:
                        empty_streak += 1
                        if empty_streak >= 3:
                            break
                        page += 1
                        time.sleep(0.5)
                        continue
                    empty_streak = 0
                    for h in batch:
                        if not kinds or h.get("kind", "") in kinds:
                            key = (h["hos_code"], year)
                            if key not in seen:
                                seen.add(key)
                                all_pairs.append(key)
                                db.upsert_hospital(h)
                    if len(batch) < 10:
                        break
                    page += 1
                    time.sleep(0.2)

            conn_check = db.get_conn()
            existing = set(
                (r[0], r[1]) for r in conn_check.execute(
                    "SELECT DISTINCT hos_code, year FROM balance_sheets"
                ).fetchall()
            )
            conn_check.close()
            new_pairs = [(hc, yr) for hc, yr in all_pairs if (hc, yr) not in existing]
            _load_status["total"] = len(new_pairs)
            _load_status["phase"] = f"재무제표 다운로드 중... (신규 {len(new_pairs)}건 / 전체 {len(all_pairs)}건)"

            for hos_code, year in new_pairs:
                if not _load_status["running"]:
                    break
                try:
                    hosp_info, bs_items = haspa.fetch_balance_sheet(hos_code, year)
                    db.upsert_hospital(hosp_info)
                    db.upsert_balance_sheet(hos_code, year, bs_items)
                    _, is_items = haspa.fetch_income_statement(hos_code, year)
                    db.upsert_income_statement(hos_code, year, is_items)
                except Exception as e:
                    _load_status["error"] = str(e)
                finally:
                    _load_status["done"] += 1
        except Exception as e:
            _load_status["error"] = str(e)
        finally:
            _load_status["running"] = False
            _load_status["phase"] = "완료"

    threading.Thread(target=worker, daemon=True).start()
    return jsonify({"ok": True})


# ════════════════════════════════════════════════════════════════════
#  재무제표 조회
# ════════════════════════════════════════════════════════════════════
@app.route("/api/hospitals/<hos_code>/years")
def get_years(hos_code):
    bs_years = set(db.get_bs_years(hos_code))
    is_years = set(db.get_is_years(hos_code))
    years = sorted(bs_years & is_years, reverse=True)
    return jsonify({"years": years})


@app.route("/api/hospitals/<hos_code>/balance-sheet")
def get_balance_sheet(hos_code):
    year = request.args.get("year", "")
    if not year:
        return jsonify({"error": "year 파라미터가 필요합니다"}), 400
    return jsonify({"items": db.get_balance_sheet(hos_code, year), "year": year})


@app.route("/api/hospitals/<hos_code>/income-statement")
def get_income_statement(hos_code):
    year = request.args.get("year", "")
    if not year:
        return jsonify({"error": "year 파라미터가 필요합니다"}), 400
    return jsonify({"items": db.get_income_statement(hos_code, year), "year": year})


# ════════════════════════════════════════════════════════════════════
#  비교
# ════════════════════════════════════════════════════════════════════
@app.route("/api/compare/balance-sheet")
def compare_bs():
    hos_codes = request.args.getlist("hos_code")
    year      = request.args.get("year", "")
    if len(hos_codes) < 2:
        return jsonify({"error": "최소 2개 병원을 선택하세요"}), 400
    return jsonify({"rows": db.get_compare_bs(hos_codes, year)})


@app.route("/api/compare/income-statement")
def compare_is():
    hos_codes = request.args.getlist("hos_code")
    year      = request.args.get("year", "")
    if len(hos_codes) < 2:
        return jsonify({"error": "최소 2개 병원을 선택하세요"}), 400
    return jsonify({"rows": db.get_compare_is(hos_codes, year)})


@app.route("/api/compare/years/balance-sheet")
def compare_years_bs():
    hos_code = request.args.get("hos_code", "")
    years    = request.args.getlist("year")
    if not hos_code or len(years) < 2:
        return jsonify({"error": "hos_code와 최소 2개 연도가 필요합니다"}), 400
    return jsonify({"rows": db.get_hospital_bs_multi_year(hos_code, years), "years": sorted(years)})


@app.route("/api/compare/years/income-statement")
def compare_years_is():
    hos_code = request.args.get("hos_code", "")
    years    = request.args.getlist("year")
    if not hos_code or len(years) < 2:
        return jsonify({"error": "hos_code와 최소 2개 연도가 필요합니다"}), 400
    return jsonify({"rows": db.get_hospital_is_multi_year(hos_code, years), "years": sorted(years)})


# ════════════════════════════════════════════════════════════════════
#  등급 이력
# ════════════════════════════════════════════════════════════════════
@app.route("/api/tier-history/<hos_code>")
def get_tier(hos_code):
    return jsonify({"history": db.get_tier_history(hos_code)})


# ════════════════════════════════════════════════════════════════════
#  재무비율 + 3중 기준 Gap 분석
#  (회계 지식으로 설계한 13개 비율 + tier_history 기반 벤치마크.
#   ML 모델 없이 통계 비교만으로 산출되는 부분)
# ════════════════════════════════════════════════════════════════════
def _ensure_downloaded(hos_code: str, year: str) -> bool:
    """해당 (병원, 연도) 데이터가 없으면 HASPA에서 즉시 가져와 저장."""
    if db.get_balance_sheet(hos_code, year) and db.get_income_statement(hos_code, year):
        return True
    try:
        hosp_info, bs_items = haspa.fetch_balance_sheet(hos_code, year)
        db.upsert_hospital(hosp_info)
        db.upsert_balance_sheet(hos_code, year, bs_items)
        _, is_items = haspa.fetch_income_statement(hos_code, year)
        db.upsert_income_statement(hos_code, year, is_items)
        return True
    except Exception:
        return False


@app.route("/api/hospitals/<hos_code>/ratios")
def get_ratios(hos_code):
    year = request.args.get("year", "2023")
    hosp = db.get_hospital(hos_code)
    if not hosp:
        return jsonify({"error": "병원을 찾을 수 없습니다"}), 404

    if not _ensure_downloaded(hos_code, year):
        return jsonify({"error": "해당 연도의 재무 데이터를 가져올 수 없습니다"}), 404

    gap = gp.gap_analysis(hos_code, year, benchmark_year=year)
    if not any(v.get("current") is not None for v in gap.values()):
        return jsonify({"error": "재무비율을 계산할 수 없습니다"}), 404

    rows = [
        {"key": col, "label": ai.INDICATOR_NAMES.get(col, col),
         "better": "low" if col in ai.LOWER_IS_BETTER else "high", **info}
        for col, info in gap.items()
    ]
    return jsonify({
        "hospital": {"hos_code": hos_code, "name": hosp.get("name", ""), "kind": hosp.get("kind", "")},
        "year": year,
        "ratios": rows,
    })


# ════════════════════════════════════════════════════════════════════
#  AI 진단 (이 프로젝트만의 차별점 — ML 모델 대체)
# ════════════════════════════════════════════════════════════════════
@app.route("/api/diagnose/<hos_code>", methods=["POST"])
def diagnose(hos_code):
    year = request.args.get("year", "")
    hosp = db.get_hospital(hos_code)
    if not hosp:
        return jsonify({"error": "병원을 찾을 수 없습니다"}), 404

    if not _ensure_downloaded(hos_code, year):
        return jsonify({"error": "재무 데이터를 가져올 수 없습니다"}), 404

    gap = gp.gap_analysis(hos_code, year, benchmark_year=year)
    if not any(v.get("current") is not None for v in gap.values()):
        return jsonify({"error": "재무비율을 계산할 수 없습니다"}), 404

    try:
        report = ai.diagnose(hos_code, year, hosp.get("name", ""), gap)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({"report": report})


@app.route("/api/diagnose/<hos_code>/followup", methods=["POST"])
def diagnose_followup(hos_code):
    year = request.args.get("year", "")
    data = request.get_json(silent=True) or {}
    question = data.get("question", "").strip()
    if not question:
        return jsonify({"error": "질문을 입력해주세요"}), 400

    try:
        answer = ai.followup(hos_code, year, question)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({"answer": answer})


# ════════════════════════════════════════════════════════════════════
#  엑셀 내보내기
# ════════════════════════════════════════════════════════════════════
# ── item_code 기반 중복 item_name 고유화 매핑 (BS) ───────────────────────
_BS_CODE_RENAME = {
    "10101130": "이연법인세자산(유동)",
    "10201050": "이연법인세자산(비유동)",
    "20100140": "이연법인세부채(유동)",
    "20200070": "이연법인세부채(비유동)",
    "20100081": "(현재가치할인차금)",
    "20200051": "(현재가치할인차금).1",
    "10101011": "(국고보조금)",
    "10202012": "(국고보조금).1", "10202022": "(국고보조금).2", "10202032": "(국고보조금).3",
    "10202042": "(국고보조금).4", "10202052": "(국고보조금).5", "10202062": "(국고보조금).6",
    "10202072": "(국고보조금).7", "10202082": "(국고보조금).8", "10202092": "(국고보조금).9",
}

_PROF_BS_COLS = [
    "Ⅰ.유동자산", "1.당좌자산", "현금및현금성자산", "(국고보조금)", "단기금융상품",
    "단기매매증권", "의료미수금", "(의료미수금대손충당금)", "단기대여금",
    "(단기대여금대손충당금)", "미수금", "(미수금대손충당금)", "미수수익", "선급금",
    "선급비용", "선급제세", "본지점", "이연법인세자산(유동)", "기타당좌자산",
    "2.재고자산", "약품", "진료재료", "급식재료", "저장품", "의료부대물품", "기타재고자산",
    "3.기타유동자산",
    "Ⅱ.비유동자산", "1.투자자산", "장기금융상품", "투자유가증권", "장기대여금",
    "(장기대여금대손충당금)", "보증금", "이연법인세자산(비유동)", "기타투자자산",
    "2.유형자산",
    "토지", "(국고보조금).1",
    "건물", "(국고보조금).2", "(건물감가상각누계액)",
    "구축물", "(국고보조금).3", "(구축물감가상각누계액)",
    "기계장치", "(국고보조금).4", "(기계장치감가상각누계액)",
    "의료장비", "(국고보조금).5", "(의료장비감가상각누계액)",
    "차량운반구", "(국고보조금).6", "(차량운반구감가상각누계액)",
    "공기구비품", "(국고보조금).7", "(공기구비품감가상각누계액)",
    "기타유형자산", "(국고보조금).8", "(기타유형자산감가상각누계액)",
    "건설중인자산", "(국고보조금).9",
    "3.무형자산", "영업권", "산업재산권", "기타무형자산", "4.기타비유동자산",
    "자산총계",
    "Ⅰ.유동부채", "매입채무", "단기차입금", "미지급금", "선수금", "예수금",
    "미지급비용", "미지급제세", "유동성장기부채", "(현재가치할인차금)", "선수수익",
    "예수보증금", "단기부채성충당금", "임직원단기차입금", "이연법인세부채(유동)",
    "기타유동부채",
    "Ⅱ.비유동부채", "장기차입금", "외화장기차입금", "금융리스미지급금",
    "장기성매입채무", "장기성미지급금", "(현재가치할인차금).1", "퇴직급여충당금",
    "(국민연금퇴직전환금)", "(퇴직보험예치금)", "이연법인세부채(비유동)",
    "임대보증금", "기타비유동부채",
    "Ⅲ.고유목적사업준비금", "Ⅳ.의료발전준비금", "부채총계",
    "Ⅰ.기본금", "법인기본금", "기타기본금",
    "Ⅱ.자본잉여금", "자산재평가적립금", "기타자본잉여금",
    "Ⅲ.기타포괄손익누계액", "재평가잉여금", "해외사업환산손익",
    "Ⅳ.이익잉여금(결손금)", "전기이월이익잉여금(결손금)", "회계변경의누적효과¹",
    "당기순이익(순손실)", "자본총계", "부채와자본총계",
]

_PROF_IS_COLS = [
    "Ⅰ.의료수익", "1.입원수익", "2.외래수익", "3.기타의료수익",
    "건강진단수익", "수탁검사수익", "직원급식수익", "제증명료수익", "구급차운영수익",
    "기타수익",
    "Ⅱ.의료비용", "1.인건비", "급여", "제수당", "퇴직급여", "기타인건비",
    "2.재료비", "약품비", "진료재료비", "급식재료비", "저장품비", "기타재료비",
    "3.관리운영비", "복리후생비", "여비교통비", "통신비", "전기수도료", "세금과공과",
    "보험료", "환경관리비", "지급임차료", "지급수수료", "수선비", "차량유지비",
    "교육훈련비", "도서인쇄비", "접대비", "행사비", "연료비", "선교비",
    "의료사회사업비", "소모품비", "자체연구비", "감가상각비", "무형자산상각비",
    "임차자산개량상각비", "광고선전비", "대손상각비", "피복침구비", "외주용역비",
    "잡비", "의료분쟁비용", "기타관리비",
    "4.기타의료비용", "Ⅲ.의료이익(손실)",
    "Ⅳ.의료외수익", "1.의료부대수익", "장례식장수익", "주차장수익", "매점등수익",
    "기타의료부대수익", "2.이자수익", "3.배당금수익", "4.임대료수익",
    "5.단기매매증권처분이익", "6.단기매매증권평가이익",
    "7.연구수익", "연구중심병원연구수익", "수탁연구수익", "임상시험수익", "기타연구수익",
    "8.외환차익", "9.외화환산이익", "10.투자자산처분이익", "11.유형자산처분이익",
    "12.대손충당금환입", "13.기부금수익", "14.잡이익",
    "15.자산수증이익", "16.채무면제이익", "17.보험차익", "18.기타의료외수익",
    "Ⅴ.의료외비용", "1.의료부대비용", "장례식장비용", "주차장비용", "매점등비용",
    "기타의료부대비용", "2.이자비용", "3.기타대손상각비", "4.기부금",
    "5.단기매매증권처분손실", "6.단기매매증권평가손실",
    "7.연구비용", "연구중심병원연구비용", "수탁연구비", "임상시험비", "기타연구비",
    "8.외환차손", "9.외화환산손실", "10.투자자산처분손실", "11.유형자산처분손실",
    "12.고유목적사업비", "13.잡손실", "14.재해손실", "15.기타의료외비용",
    "Ⅵ.법인세차감전순이익(순손실)", "Ⅶ.법인세비용(소득세)",
    "Ⅷ.고유목적사업준비금설정전당기순이익",
    "Ⅸ.고유목적사업준비금전입액¹", "Ⅹ.고유목적사업준비금환입액¹",
    "당기순이익(순손실)",
]


def _sort_by_prof(cols: list, prof_order: list) -> list:
    """교수님 파일 기준 순서로 정렬. 목록에 없는 항목은 뒤에 원래 순서 유지."""
    pos = {c: i for i, c in enumerate(prof_order)}
    in_prof = sorted([c for c in cols if c in pos], key=lambda c: pos[c])
    not_in_prof = [c for c in cols if c not in pos]
    return in_prof + not_in_prof


@app.route("/api/export/excel")
def export_excel():
    """DB 전체 데이터를 시트별 Excel 파일로 내보내기 (병원목록·재무비율·재무제표·등급이력·승격탈락이벤트)"""
    import io
    import pandas as pd
    from datetime import datetime

    conn = db.get_conn()

    # ── Sheet 1: 병원 목록 ───────────────────────────────────────────
    hospitals_df = pd.read_sql_query(
        "SELECT hos_code, name, kind, sido, found, beds, fiscal_month, addr, tel FROM hospitals ORDER BY name",
        conn
    )
    hospitals_df.columns = ["병원코드", "병원명", "종별", "시도", "설립형태", "병상수", "결산월", "주소", "전화"]

    beds_year_df = pd.read_sql_query("SELECT hos_code, year, beds AS beds_yr FROM hospital_beds_year", conn)

    # ── Sheet 2: 재무비율 (벌크 SQL → pandas 계산) ────────────────────
    bs_all = pd.read_sql_query(
        "SELECT hos_code, year, item_name, item_code, amount FROM balance_sheets ORDER BY hos_code, year, item_code",
        conn
    )
    is_all = pd.read_sql_query(
        "SELECT hos_code, year, item_name, item_code, amount FROM income_statements ORDER BY hos_code, year, item_code",
        conn
    )

    bs_groups = {k: g for k, g in bs_all.groupby(["hos_code", "year"], sort=False)}
    is_groups = {k: g for k, g in is_all.groupby(["hos_code", "year"], sort=False)}

    def find_first(grp, keyword):
        matched = grp.loc[grp["item_name"].str.contains(keyword, na=False), "amount"]
        return float(matched.iloc[0]) if not matched.empty else None

    def sdiv_s(a, b):
        if a is None or b is None or b == 0:
            return None
        return a / b

    hosp_lookup = hospitals_df.set_index("병원코드")[["병원명", "종별", "병상수", "결산월"]].to_dict("index")
    beds_yr_lookup = {(r["hos_code"], r["year"]): r["beds_yr"] for _, r in beds_year_df.iterrows()}

    ratio_rows = []
    common_keys = set(bs_groups) & set(is_groups)
    for (hos_code, year) in common_keys:
        bs_g = bs_groups[(hos_code, year)]
        is_g = is_groups[(hos_code, year)]

        ca = find_first(bs_g, "유동자산")
        ta = find_first(bs_g, "자산총계")
        cl = find_first(bs_g, "유동부채")
        tl = find_first(bs_g, "부채총계")
        te = find_first(bs_g, "자본총계")
        mr = find_first(is_g, "의료수익")
        mp = find_first(is_g, "의료이익")
        lc = find_first(is_g, "인건비")
        ni = find_first(is_g, "당기순이익")

        info = hosp_lookup.get(hos_code, {})
        beds_str = beds_yr_lookup.get((hos_code, year)) or info.get("병상수", "")
        try:
            beds_v = float(str(beds_str).replace(",", "")) if beds_str else None
        except (ValueError, TypeError):
            beds_v = None
        revenue_per_bed = sdiv_s(sdiv_s(mr, beds_v), 1e8) if beds_v else None

        ratio_rows.append({
            "병원코드": hos_code, "병원명": info.get("병원명", ""), "종별": info.get("종별", ""),
            "연도": year, "병상수": beds_v,
            "유동비율": sdiv_s(ca, cl), "부채비율": sdiv_s(tl, te), "자기자본비율": sdiv_s(te, ta),
            "의료이익률": sdiv_s(mp, mr), "당기순이익률": sdiv_s(ni, mr), "인건비율": sdiv_s(lc, mr),
            "총자산회전율": sdiv_s(mr, ta), "병상당수익억원": revenue_per_bed,
            "자산총계억원": ta / 1e8 if ta else None,
        })

    ratios_df = pd.DataFrame(ratio_rows).sort_values(["병원명", "연도"]).reset_index(drop=True) if ratio_rows else pd.DataFrame()

    # ── Sheet 3: 재무제표 (교수님 포맷 기반) ─────────────────────────
    bs_all = bs_all.copy()
    bs_all["item_name"] = bs_all["item_code"].map(_BS_CODE_RENAME).fillna(bs_all["item_name"])

    _bs_by_code = bs_all.groupby("item_name")["item_code"].min().reset_index().sort_values("item_code")["item_name"].tolist()
    _is_by_code = is_all.groupby("item_name")["item_code"].min().reset_index().sort_values("item_code")["item_name"].tolist()
    bs_col_order = _sort_by_prof(_bs_by_code, _PROF_BS_COLS)
    is_col_order = _sort_by_prof(_is_by_code, _PROF_IS_COLS)

    bs_dedup = bs_all.sort_values("item_code").drop_duplicates(subset=["hos_code", "year", "item_name"], keep="first")
    is_dedup = is_all.sort_values("item_code").drop_duplicates(subset=["hos_code", "year", "item_name"], keep="first")

    bs_pv = bs_dedup.pivot_table(index=["hos_code", "year"], columns="item_name", values="amount", aggfunc="first").reset_index()
    bs_pv.columns.name = None
    is_pv = is_dedup.pivot_table(index=["hos_code", "year"], columns="item_name", values="amount", aggfunc="first").reset_index()
    is_pv.columns.name = None

    bs_cols_in = [c for c in bs_col_order if c in bs_pv.columns]
    is_cols_in = [c for c in is_col_order if c in is_pv.columns]

    overlap = set(bs_cols_in) & set(is_cols_in)
    if overlap:
        is_pv = is_pv.rename(columns={c: c + "(IS)" for c in overlap})
        is_cols_in = [c + "(IS)" if c in overlap else c for c in is_cols_in]

    finance_df = bs_pv[["hos_code", "year"] + bs_cols_in].merge(
        is_pv[["hos_code", "year"] + is_cols_in], on=["hos_code", "year"], how="outer"
    )
    finance_df = finance_df.merge(
        hospitals_df[["병원코드", "병원명", "종별", "시도", "설립형태", "병상수", "결산월"]]
            .rename(columns={"병원코드": "hos_code"}),
        on="hos_code", how="left"
    )
    finance_df = finance_df.merge(beds_year_df, on=["hos_code", "year"], how="left")
    finance_df["병상수"] = finance_df["beds_yr"].combine_first(finance_df["병상수"])
    finance_df = finance_df.drop(columns=["beds_yr"])

    finance_df = finance_df.rename(columns={"hos_code": "병원코드", "year": "연도"})
    _info_cols = ["병원명", "병원코드", "연도", "결산월", "병상수", "시도", "종별", "설립형태"]
    finance_df = finance_df[_info_cols + bs_cols_in + is_cols_in].sort_values(["병원명", "연도"]).reset_index(drop=True)

    # ── Sheet 4: 등급 이력 ──────────────────────────────────────────
    tier_df = pd.read_sql_query("""
        SELECT h.name AS 병원명, h.kind AS 현재종별,
               t.period AS 기수, t.year_from AS 시작연도, t.year_to AS 종료연도, t.tier AS 등급
        FROM tier_history t
        JOIN hospitals h ON h.hos_code=t.hos_code
        ORDER BY h.name, t.year_from
    """, conn)

    # ── Sheet 5: 승격·탈락 이벤트 ──────────────────────────────────
    promoted = db.get_promoted_hospitals()
    demoted  = db.get_demoted_hospitals()
    events_df = pd.DataFrame(
        [{"병원명": r["name"], "이벤트": "승격", "이전기수": r["prev_period"], "이후기수": r["curr_period"], "전환연도": r["event_year"]} for r in promoted]
        + [{"병원명": r["name"], "이벤트": "탈락", "이전기수": r["prev_period"], "이후기수": r["curr_period"], "전환연도": r["event_year"]} for r in demoted]
    ).sort_values("병원명") if (promoted or demoted) else pd.DataFrame()

    conn.close()

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as writer:
        hospitals_df.to_excel(writer, sheet_name="병원목록", index=False)
        if not ratios_df.empty:
            ratios_df.to_excel(writer, sheet_name="재무비율", index=False)
        if not finance_df.empty:
            finance_df.to_excel(writer, sheet_name="재무제표", index=False)
        if not tier_df.empty:
            tier_df.to_excel(writer, sheet_name="등급이력", index=False)
        if not events_df.empty:
            events_df.to_excel(writer, sheet_name="승격탈락이벤트", index=False)
    buf.seek(0)

    filename = f"medigauge_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(buf, as_attachment=True, download_name=filename,
                      mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


if __name__ == "__main__":
    print("=" * 55)
    print("  메디게이지 (MediGauge)")
    print("  AI 기반 병원 재무진단 서비스")
    print("  http://127.0.0.1:5002 에서 접속하세요")
    print("=" * 55)
    app.run(debug=False, host="0.0.0.0", port=int(os.environ.get("PORT", 5002)))
