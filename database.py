import sqlite3
import os

_DEFAULT_DB = os.path.join(os.path.dirname(__file__), "medigauge.db")
DB_PATH = os.environ.get("DB_PATH", _DEFAULT_DB)


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS hospitals (
                hos_code      TEXT PRIMARY KEY,
                name          TEXT NOT NULL,
                kind          TEXT,
                found         TEXT,
                addr          TEXT,
                tel           TEXT,
                sido          TEXT,
                beds          TEXT,
                fiscal_month  INTEGER DEFAULT 12,
                updated_at    TEXT DEFAULT (datetime('now','localtime'))
            );

            CREATE TABLE IF NOT EXISTS balance_sheets (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                hos_code     TEXT NOT NULL,
                year         TEXT NOT NULL,
                item_code    TEXT NOT NULL,
                item_name    TEXT NOT NULL,
                amount       REAL,
                prev_amount  REAL,
                UNIQUE(hos_code, year, item_code)
            );

            CREATE TABLE IF NOT EXISTS income_statements (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                hos_code     TEXT NOT NULL,
                year         TEXT NOT NULL,
                item_code    TEXT NOT NULL,
                item_name    TEXT NOT NULL,
                amount       REAL,
                prev_amount  REAL,
                UNIQUE(hos_code, year, item_code)
            );

            -- 상급종합병원 등급 변화 이력 (3년 주기 보건복지부 고시 기반)
            CREATE TABLE IF NOT EXISTS tier_history (
                hos_code   TEXT NOT NULL,
                period     TEXT NOT NULL,
                year_from  INTEGER NOT NULL,
                year_to    INTEGER NOT NULL,
                tier       TEXT NOT NULL,
                PRIMARY KEY (hos_code, period)
            );

            -- 연도별 병상수 (HASPA 목록 페이지에서 수집, 매년 달라질 수 있음)
            CREATE TABLE IF NOT EXISTS hospital_beds_year (
                hos_code  TEXT NOT NULL,
                year      TEXT NOT NULL,
                beds      TEXT,
                PRIMARY KEY (hos_code, year)
            );
        """)
        conn.commit()
        # 기존 DB에 fiscal_month 컬럼이 없으면 추가 (마이그레이션)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(hospitals)").fetchall()]
        if "fiscal_month" not in cols:
            conn.execute("ALTER TABLE hospitals ADD COLUMN fiscal_month INTEGER DEFAULT 12")
            conn.commit()
    finally:
        conn.close()


# ── 병원 ──────────────────────────────────────────────────────────────
def upsert_fiscal_month(hos_code: str, fiscal_month: int):
    """병원 결산월 업데이트 (교수님 파일 등 외부 데이터 반영 시 사용)"""
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE hospitals SET fiscal_month=? WHERE hos_code=?",
            (fiscal_month, hos_code)
        )
        conn.commit()
    finally:
        conn.close()


def upsert_hospital(h: dict):
    conn = get_conn()
    try:
        conn.execute("""
            INSERT INTO hospitals (hos_code, name, kind, found, addr, tel, sido, beds)
            VALUES (:hos_code, :name, :kind, :found, :addr, :tel, :sido, :beds)
            ON CONFLICT(hos_code) DO UPDATE SET
                name=excluded.name, kind=excluded.kind, found=excluded.found,
                addr=excluded.addr, tel=excluded.tel, sido=excluded.sido,
                beds=excluded.beds, updated_at=datetime('now','localtime')
        """, {
            "hos_code": h.get("hos_code", ""),
            "name":     h.get("name", ""),
            "kind":     h.get("kind", ""),
            "found":    h.get("found", ""),
            "addr":     h.get("addr", ""),
            "tel":      h.get("tel", ""),
            "sido":     h.get("sido", ""),
            "beds":     h.get("beds", ""),
        })
        conn.commit()
    finally:
        conn.close()


def get_hospital(hos_code: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM hospitals WHERE hos_code=?", (hos_code,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_downloaded_hospitals():
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT DISTINCT h.*
            FROM hospitals h
            WHERE EXISTS (SELECT 1 FROM balance_sheets b WHERE b.hos_code=h.hos_code)
               OR EXISTS (SELECT 1 FROM income_statements i WHERE i.hos_code=h.hos_code)
            ORDER BY h.name
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── 재무상태표 ────────────────────────────────────────────────────────
def upsert_balance_sheet(hos_code: str, year: str, items: list):
    conn = get_conn()
    try:
        conn.executemany("""
            INSERT INTO balance_sheets (hos_code, year, item_code, item_name, amount, prev_amount)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(hos_code, year, item_code) DO UPDATE SET
                item_name=excluded.item_name,
                amount=excluded.amount,
                prev_amount=excluded.prev_amount
        """, [(hos_code, year, item["item_code"], item["item_name"],
               item["amount"], item.get("prev_amount")) for item in items])
        conn.commit()
    finally:
        conn.close()


def get_balance_sheet(hos_code: str, year: str):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM balance_sheets WHERE hos_code=? AND year=? ORDER BY item_code",
            (hos_code, year)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_bs_years(hos_code: str):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT DISTINCT year FROM balance_sheets WHERE hos_code=? ORDER BY year DESC",
            (hos_code,)
        ).fetchall()
        return [r["year"] for r in rows]
    finally:
        conn.close()


# ── 손익계산서 ────────────────────────────────────────────────────────
def upsert_income_statement(hos_code: str, year: str, items: list):
    conn = get_conn()
    try:
        conn.executemany("""
            INSERT INTO income_statements (hos_code, year, item_code, item_name, amount, prev_amount)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(hos_code, year, item_code) DO UPDATE SET
                item_name=excluded.item_name,
                amount=excluded.amount,
                prev_amount=excluded.prev_amount
        """, [(hos_code, year, item["item_code"], item["item_name"],
               item["amount"], item.get("prev_amount")) for item in items])
        conn.commit()
    finally:
        conn.close()


def get_income_statement(hos_code: str, year: str):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM income_statements WHERE hos_code=? AND year=? ORDER BY item_code",
            (hos_code, year)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_is_years(hos_code: str):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT DISTINCT year FROM income_statements WHERE hos_code=? ORDER BY year DESC",
            (hos_code,)
        ).fetchall()
        return [r["year"] for r in rows]
    finally:
        conn.close()


# ── 비교 ──────────────────────────────────────────────────────────────
def get_compare_bs(hos_codes: list, year: str):
    conn = get_conn()
    try:
        ph = ",".join("?" * len(hos_codes))
        rows = conn.execute(f"""
            SELECT b.hos_code, h.name, b.item_code, b.item_name, b.amount
            FROM balance_sheets b
            JOIN hospitals h ON h.hos_code = b.hos_code
            WHERE b.hos_code IN ({ph}) AND b.year = ?
            ORDER BY b.item_code, b.hos_code
        """, hos_codes + [year]).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_compare_is(hos_codes: list, year: str):
    conn = get_conn()
    try:
        ph = ",".join("?" * len(hos_codes))
        rows = conn.execute(f"""
            SELECT i.hos_code, h.name, i.item_code, i.item_name, i.amount
            FROM income_statements i
            JOIN hospitals h ON h.hos_code = i.hos_code
            WHERE i.hos_code IN ({ph}) AND i.year = ?
            ORDER BY i.item_code, i.hos_code
        """, hos_codes + [year]).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_hospital_bs_multi_year(hos_code: str, years: list):
    conn = get_conn()
    try:
        ph = ",".join("?" * len(years))
        rows = conn.execute(f"""
            SELECT year, item_code, item_name, amount
            FROM balance_sheets
            WHERE hos_code = ? AND year IN ({ph})
            ORDER BY item_code, year
        """, [hos_code] + years).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_hospital_is_multi_year(hos_code: str, years: list):
    conn = get_conn()
    try:
        ph = ",".join("?" * len(years))
        rows = conn.execute(f"""
            SELECT year, item_code, item_name, amount
            FROM income_statements
            WHERE hos_code = ? AND year IN ({ph})
            ORDER BY item_code, year
        """, [hos_code] + years).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── 등급 이력 ────────────────────────────────────────────────────────
def upsert_tier_history(hos_code: str, period: str, year_from: int, year_to: int, tier: str):
    conn = get_conn()
    try:
        conn.execute("""
            INSERT INTO tier_history (hos_code, period, year_from, year_to, tier)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(hos_code, period) DO UPDATE SET
                year_from=excluded.year_from,
                year_to=excluded.year_to,
                tier=excluded.tier
        """, (hos_code, period, year_from, year_to, tier))
        conn.commit()
    finally:
        conn.close()


def get_tier_history(hos_code: str):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM tier_history WHERE hos_code=? ORDER BY year_from",
            (hos_code,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_promoted_hospitals():
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT a.hos_code, h.name,
                   a.period AS prev_period, a.tier AS prev_tier,
                   b.period AS curr_period, b.tier AS curr_tier,
                   b.year_from AS event_year
            FROM tier_history a
            JOIN tier_history b ON a.hos_code = b.hos_code
                               AND b.year_from > a.year_from
            JOIN hospitals h    ON h.hos_code = a.hos_code
            WHERE a.tier != '상급종합'
              AND b.tier  = '상급종합'
              AND NOT EXISTS (
                  SELECT 1 FROM tier_history c
                  WHERE c.hos_code = a.hos_code
                    AND c.year_from > a.year_from
                    AND c.year_from < b.year_from
              )
            ORDER BY h.name
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_demoted_hospitals():
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT a.hos_code, h.name,
                   a.period AS prev_period, a.tier AS prev_tier,
                   b.period AS curr_period, b.tier AS curr_tier,
                   b.year_from AS event_year
            FROM tier_history a
            JOIN tier_history b ON a.hos_code = b.hos_code
                               AND b.year_from > a.year_from
            JOIN hospitals h    ON h.hos_code = a.hos_code
            WHERE a.tier  = '상급종합'
              AND b.tier != '상급종합'
              AND NOT EXISTS (
                  SELECT 1 FROM tier_history c
                  WHERE c.hos_code = a.hos_code
                    AND c.year_from > a.year_from
                    AND c.year_from < b.year_from
              )
            ORDER BY h.name
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── 연도별 병상수 ────────────────────────────────────────────────────────
def upsert_hospital_beds_year(hos_code: str, year: str, beds):
    """HASPA 목록 페이지에서 수집한 연도별 병상수 저장"""
    if not beds:
        return
    conn = get_conn()
    try:
        conn.execute("""
            INSERT INTO hospital_beds_year (hos_code, year, beds)
            VALUES (?, ?, ?)
            ON CONFLICT(hos_code, year) DO UPDATE SET beds=excluded.beds
        """, (hos_code, year, str(beds)))
        conn.commit()
    finally:
        conn.close()


def get_beds_by_year_df():
    """전체 연도별 병상수를 반환"""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT hos_code, year, beds FROM hospital_beds_year"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
