"""
전기차 충전기 상태 수집기 (한국환경공단 EvCharger API)

사용법
  python collector.py status   # 5분마다: 최근 10분 갱신분 수집 → 실제 상태 변경만 기록
  python collector.py info     # 1시간마다: 지역 전체(3페이지) 수집 → 기본정보 갱신 + 상태 보정

설정 (.env 파일, 같은 폴더)
  EV_SERVICE_KEY=발급받은_일반_인증키
  EV_ZCODE=27
  EV_DATA_DIR=./data

저장물
  data/raw/YYYYMMDD/*.xml.gz   원본 응답 (스키마가 바뀌어도 재적재 가능)
  data/ev.sqlite               charger / charger_current / status_event / collect_log
"""
import gzip
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
BASE = "https://apis.data.go.kr/B552584/EvCharger"
HERE = Path(__file__).resolve().parent


def load_env():
    env_file = HERE / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env()
SERVICE_KEY = os.environ.get("EV_SERVICE_KEY", "")
ZCODE = os.environ.get("EV_ZCODE", "27")
DATA_DIR = Path(os.environ.get("EV_DATA_DIR", HERE / "data"))
DB_PATH = DATA_DIR / "ev.sqlite"

# getChargerInfo 에서 정적 정보로 저장할 필드
INFO_FIELDS = [
    "statNm", "addr", "addrDetail", "location", "lat", "lng", "useTime",
    "busiId", "bnm", "busiNm", "busiCall", "chgerType", "output", "method",
    "powerType", "zcode", "zscode", "kind", "kindDetail", "parkingFree",
    "limitYn", "limitDetail", "delYn", "delDetail", "trafficYn", "year",
    "floorNum", "floorType", "maker", "note",
]
STATUS_FIELDS = ["stat", "statUpdDt", "lastTsdt", "lastTedt", "nowTsdt"]

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS charger (
    statId TEXT, chgerId TEXT,
    {", ".join(f"{f} TEXT" for f in INFO_FIELDS)},
    first_seen TEXT, last_seen TEXT,
    PRIMARY KEY (statId, chgerId)
);
CREATE TABLE IF NOT EXISTS charger_current (
    statId TEXT, chgerId TEXT,
    stat TEXT, statUpdDt TEXT, lastTsdt TEXT, lastTedt TEXT, nowTsdt TEXT,
    collected_at TEXT,
    PRIMARY KEY (statId, chgerId)
);
-- 실제로 stat 값이 바뀐 경우만 1행 (상태 전이 이력)
CREATE TABLE IF NOT EXISTS status_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    statId TEXT, chgerId TEXT,
    prev_stat TEXT, stat TEXT,
    statUpdDt TEXT, lastTsdt TEXT, lastTedt TEXT, nowTsdt TEXT,
    collected_at TEXT, source TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_charger ON status_event (statId, chgerId, statUpdDt);
CREATE TABLE IF NOT EXISTS collect_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    api TEXT, page INTEGER, started_at TEXT, finished_at TEXT,
    ok INTEGER, total_count INTEGER, n_items INTEGER, n_changed INTEGER, error TEXT
);
"""


def now_kst():
    return datetime.now(KST).strftime("%Y%m%d%H%M%S")


def fetch(op, params, retries=3):
    """API 호출 → (원본 bytes, header dict, item 리스트). 실패 시 예외."""
    q = {"serviceKey": SERVICE_KEY, "zcode": ZCODE, **params}
    url = f"{BASE}/{op}?{urllib.parse.urlencode(q, safe='%')}"
    last_err = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                raw = r.read()
            header, items = parse(raw)
            if header.get("resultCode") != "00":
                raise RuntimeError(f"resultCode={header.get('resultCode')} {header.get('resultMsg')}")
            return raw, header, items
        except Exception as e:  # 네트워크/파싱/결과코드 오류 → 재시도
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{op} 실패: {last_err}")


def parse(raw):
    root = ET.fromstring(raw)
    header = {c.tag: (c.text or "") for c in root.find("header") or []}
    items = []
    for it in root.iter("item"):
        items.append({c.tag: (c.text or "").strip() for c in it})
    return header, items


def save_raw(raw, op, page, ts):
    d = DATA_DIR / "raw" / ts[:8]
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / f"{op}_{ts}_p{page}.xml.gz", "wb") as f:
        f.write(raw)


def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    return con


def apply_status(con, items, ts, source):
    """현재 상태와 비교해 stat이 바뀐 것만 status_event에 기록. 변경 건수 반환."""
    changed = 0
    for it in items:
        key = (it.get("statId"), it.get("chgerId"))
        if not all(key):
            continue
        row = con.execute(
            "SELECT stat, statUpdDt FROM charger_current WHERE statId=? AND chgerId=?", key
        ).fetchone()
        prev_stat, prev_upd = row if row else (None, None)
        new_upd = it.get("statUpdDt", "")
        # 이미 반영한 것보다 오래된 응답이면 무시 (period 겹침/지연 응답 대비)
        if prev_upd and new_upd and new_upd < prev_upd:
            continue
        vals = [it.get(f, "") for f in STATUS_FIELDS]
        if prev_stat != it.get("stat"):
            con.execute(
                "INSERT INTO status_event (statId, chgerId, prev_stat, stat, statUpdDt, lastTsdt,"
                " lastTedt, nowTsdt, collected_at, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (*key, prev_stat, *vals, ts, source),
            )
            changed += 1
        con.execute(
            "INSERT INTO charger_current (statId, chgerId, stat, statUpdDt, lastTsdt, lastTedt,"
            " nowTsdt, collected_at) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(statId, chgerId) DO UPDATE SET stat=excluded.stat,"
            " statUpdDt=excluded.statUpdDt, lastTsdt=excluded.lastTsdt,"
            " lastTedt=excluded.lastTedt, nowTsdt=excluded.nowTsdt,"
            " collected_at=excluded.collected_at",
            (*key, *vals, ts),
        )
    return changed


def upsert_info(con, items, ts):
    cols = ["statId", "chgerId", *INFO_FIELDS]
    sets = ", ".join(f"{f}=excluded.{f}" for f in INFO_FIELDS)
    for it in items:
        if not (it.get("statId") and it.get("chgerId")):
            continue
        con.execute(
            f"INSERT INTO charger ({', '.join(cols)}, first_seen, last_seen)"
            f" VALUES ({', '.join('?' * (len(cols) + 2))})"
            f" ON CONFLICT(statId, chgerId) DO UPDATE SET {sets}, last_seen=excluded.last_seen",
            (*[it.get(c, "") for c in cols], ts, ts),
        )


def log(con, api, page, started, ok, total=None, n=None, changed=None, err=None):
    con.execute(
        "INSERT INTO collect_log (api, page, started_at, finished_at, ok, total_count,"
        " n_items, n_changed, error) VALUES (?,?,?,?,?,?,?,?,?)",
        (api, page, started, now_kst(), int(ok), total, n, changed, err),
    )
    con.commit()


def run_status():
    con = db()
    ts = now_kst()
    try:
        raw, header, items = fetch("getChargerStatus", {"pageNo": 1, "numOfRows": 9999, "period": 10})
        save_raw(raw, "status", 1, ts)
        changed = apply_status(con, items, ts, "status")
        log(con, "status", 1, ts, True, int(header.get("totalCount") or 0), len(items), changed)
        print(f"[{ts}] status ok: {len(items)}건 수신, {changed}건 상태변경")
    except Exception as e:
        log(con, "status", 1, ts, False, err=str(e)[:500])
        print(f"[{ts}] status 실패: {e}", file=sys.stderr)
        sys.exit(1)


def run_info():
    con = db()
    ts = now_kst()
    page, total, failed = 1, None, False
    while True:
        try:
            raw, header, items = fetch("getChargerInfo", {"pageNo": page, "numOfRows": 9999})
        except Exception as e:
            log(con, "info", page, ts, False, err=str(e)[:500])
            print(f"[{ts}] info p{page} 실패: {e}", file=sys.stderr)
            failed = True
            break
        total = int(header.get("totalCount") or 0)
        save_raw(raw, "info", page, ts)
        upsert_info(con, items, ts)
        changed = apply_status(con, items, ts, "info")
        log(con, "info", page, ts, True, total, len(items), changed)
        print(f"[{ts}] info p{page} ok: {len(items)}건, {changed}건 상태보정")
        if page * 9999 >= total or not items:
            break
        page += 1
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if not SERVICE_KEY:
        sys.exit(".env 에 EV_SERVICE_KEY 를 설정하세요")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "status":
        run_status()
    elif mode == "info":
        run_info()
    else:
        sys.exit("사용법: python collector.py [status|info]")
