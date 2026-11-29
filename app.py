import os
import re
import sys
import json
import math
from urllib.parse import quote
import heapq
import sqlite3
import threading
import webbrowser
import zipfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))


def _stop(msg):
    """오류 메시지를 보여 주고, 더블클릭으로 실행했을 때 창이 바로 닫히지 않게 기다린다."""
    print("\n[실행 불가] " + msg + "\n")
    try:
        input("Enter 키를 누르면 창이 닫힙니다...")
    except Exception:
        pass
    sys.exit(1)


if sys.version_info < (3, 7):
    _stop(f"Python 3.7 이상이 필요합니다. 지금 실행된 Python: {sys.version.split()[0]} ({sys.executable})")
try:
    from flask import Flask, request, jsonify, Response, redirect, send_from_directory
except ImportError:
    _stop("Flask 가 설치되어 있지 않습니다. 명령 프롬프트에서 아래를 실행한 뒤 다시 시도하세요.\n"
          f'    "{sys.executable}" -m pip install flask')


def _find_db():
    """DB를 app.py 폴더와 현재 폴더에서 찾고, 없으면 같은 폴더의 zip을 자동으로 푼다."""
    env = os.environ.get("BIBLE_DB_PATH")
    if env:
        return env
    names = ("theographic_bible_merged.sqlite", "theographic_bible_slim.sqlite", "theographic_bible.sqlite")
    for d in dict.fromkeys([HERE, os.getcwd()]):  # 같은 폴더의 zip 이 sqlite 보다 새것이면 새 DB로 교체
        z, f = os.path.join(d, "theographic_bible_merged.zip"), os.path.join(d, names[0])
        if os.path.exists(z) and os.path.exists(f) and os.path.getmtime(z) > os.path.getmtime(f) + 2:
            print(f"새 DB 압축 파일이 있어 교체합니다: {z}")
            try:
                with zipfile.ZipFile(z) as zf:
                    zf.extract(names[0], d)
                os.utime(f, None)
            except Exception as e:
                print("  교체 실패(기존 DB 사용):", e)
    for d in dict.fromkeys([HERE, os.getcwd()]):
        for n in names:
            if os.path.exists(os.path.join(d, n)) and os.path.getsize(os.path.join(d, n)) > 0:
                return os.path.join(d, n)
    for d in dict.fromkeys([HERE, os.getcwd()]):
      for zn, inner in (("theographic_bible_merged.zip", "theographic_bible_merged.sqlite"),
                        ("theographic_bible_slim.zip", "theographic_bible_slim.sqlite")):
        z = os.path.join(d, zn)
        if os.path.exists(z):
            print(f"DB 압축 파일을 푸는 중: {z}")
            try:
                with zipfile.ZipFile(z) as zf:
                    zf.extract(inner, d)
                return os.path.join(d, inner)
            except Exception as e:
                _stop(f"압축을 풀지 못했습니다: {e}\n직접 압축을 풀어 app.py 와 같은 폴더에 두세요.")
    _stop("DB 파일을 찾지 못했습니다.\n"
          f"  app.py 위치: {HERE}\n"
          "  이 폴더에 theographic_bible_merged.sqlite (또는 theographic_bible_merged.zip) 을 넣어 주세요.")


DB_PATH = _find_db()
# 게임용 추정치 전용 DB (성경 기반 아님). 성경 DB와 분리해 두며, 없으면 화면의 🎲 게임 박스만 숨겨진다.
GAME_DB_PATH = os.environ.get("GAME_DB_PATH") or os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "game_data.sqlite")
app = Flask(__name__)

# ── 인명 스토리(성경인물_스토리_뷰어.html) 전용 폴더 ─────────────────────────────
# 이 화면은 아래 폴더만 읽는다. 성경 DB·게임 DB·기존 화면과는 연결하지 않는다.
# 뷰어와 인물 HTML 362편이 같은 폴더에 있어야 오른쪽 본문이 뜬다.
PERSON_STORY_FILE = "성경인물_스토리_뷰어.html"


def _find_person_story_dir():
    env = os.environ.get("PERSON_STORY_DIR")
    cands = []
    if env:
        cands.append(env)
    cands += [
        os.path.join(HERE, "PERSON STORY"),
        os.path.join(HERE, "@JSON", "PERSON STORY"),
        r"D:\@JSON\PERSON STORY",
    ]
    for d in cands:
        if d and os.path.exists(os.path.join(d, PERSON_STORY_FILE)):
            return d
    return cands[-1]


PERSON_STORY_DIR = _find_person_story_dir()

P_COLS = ["id", "displayTitle", "gender", "birthYear", "deathYear"]
PL_COLS = ["id", "displayTitle", "featureType", "latitude", "longitude"]
EV_COLS = ["id", "title", "startDate", "duration", "sortKey"]
V_COLS = ["id", "osisRef", "verseText"]


# ───────────────────────── 공통 헬퍼 ─────────────────────────
_KO_INIT = False


def get_db():
    global _KO_INIT
    uri = f"file:{os.path.abspath(DB_PATH)}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    if os.path.exists(GAME_DB_PATH):  # 게임 DB는 별칭 g 로 읽기 전용 연결 (g.game_people, g.game_relation)
        try:
            conn.execute("ATTACH DATABASE ? AS g", (f"file:{os.path.abspath(GAME_DB_PATH)}?mode=ro",))
        except sqlite3.Error:
            pass
    if not _KO_INIT:  # 한글 이름 컬럼이 있는 DB면 모든 인물·장소 목록에 함께 싣는다
        for t, lst in (("people", P_COLS), ("places", PL_COLS)):
            if "name_ko" in {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} and "name_ko" not in lst:
                lst.append("name_ko")
        vcols = {r[1] for r in conn.execute("PRAGMA table_info(verses)")}
        for c in ("text_krv", "text_openkr", "text_web", "text_cpdv"):  # 판본 본문(개역한글·OpenKr·WEB·CPDV)이 있는 DB면 함께 싣는다
            if c in vcols and c not in V_COLS:
                V_COLS.append(c)
        _KO_INIT = True
    return conn


def aff_sel(cur):
    out = ", tribe_ko, faction_ko, role_ko" if has_col(cur, "people", "role_ko") else ""
    out += ", region_ko" if has_col(cur, "people", "region_ko") else ""
    return out + (", era_ko" if has_col(cur, "people", "era_ko") else "")


def ko_sel(cur, table):
    return ", name_ko" if has_col(cur, table, "name_ko") else ""


_TABLES = None


def has_table(cur, name):
    global _TABLES
    if _TABLES is None:
        _TABLES = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return name in _TABLES


def has_col(cur, table, col):
    return col in {r[1] for r in cur.execute(f"PRAGMA table_info({table})")}


REL_KO = {
    "father": "아버지", "mother": "어머니", "son": "아들", "daughter": "딸", "brother": "형제", "sister": "자매",
    "half-brother": "이복/이부 형제", "half-sister": "이복/이부 자매", "husband": "남편", "wife": "아내",
    "concubine": "첩", "concubinator": "남편(첩 관계)", "ancestor": "조상", "descendant": "후손",
    "grandfather": "할아버지", "grandson": "손자", "grandmother": "할머니", "granddaughter": "손녀",
    "killer": "살해자", "killed by": "살해당함", "victim": "피해자", "master": "주인", "servant": "종",
    "rabbi": "스승(랍비)", "disciple": "제자", "apostle": "사도", "king": "왕", "subject": "신하/백성",
    "ally": "동맹", "brother-in-law": "처남/시숙", "sister-in-law": "처제/시누이", "father-in-law": "장인/시아버지",
    "mother-in-law": "장모/시어머니", "son-in-law": "사위", "daughter-in-law": "며느리", "cousin": "사촌",
    "nephew": "조카", "niece": "조카딸", "uncle": "삼촌", "aunt": "고모/이모", "lady": "여주인", "army commander": "군대 장관",
    "raper": "가해자", "Creator": "창조주", "creation": "피조물",
    "same verse": "같은 구절에 등장(동일인 아님)",
}
# person_id_1 입장의 관계 → 상대방(person_id_2)의 역할
PARTNER_ROLE = {"husband": "아내", "wife": "남편", "concubinator": "첩", "concubine": "남편(첩 관계)"}
CAT_KO = {"explicit": "본문 명시", "implicit": "문맥상 명백", "inferred": "추론", "same_verse": "수동 검토"}


def by_year_key(p, idx=0):
    y = num(p.get("birthYear"))
    return (0 if y is not None else 1, y if y is not None else 0, idx)


def ids(val):
    if not val:
        return []
    if isinstance(val, list):
        return val
    try:
        v = json.loads(val)
        return v if isinstance(v, list) else []
    except Exception:
        return []


def num(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def by_ids(cur, table, id_list, cols=None):
    """ID 순서를 유지하며 행 조회 (중복 제거)."""
    seen, uniq = set(), []
    for i in id_list:
        if i and i not in seen:
            seen.add(i)
            uniq.append(i)
    if not uniq:
        return []
    cols = cols or ["*"]
    out = {}
    for k in range(0, len(uniq), 500):
        chunk = uniq[k:k + 500]
        q = f"SELECT {', '.join(cols)} FROM {table} WHERE id IN ({','.join('?' * len(chunk))})"
        for r in cur.execute(q, chunk):
            out[r["id"]] = dict(r)
    if table == "events" and out:
        ei = ev_index(cur)
        for k_, v_ in out.items():
            if ei.get(k_, {}).get("title_ko"):
                v_["title_ko"] = ei[k_]["title_ko"]
    if table == "people_groups":
        for v_ in out.values():
            if v_.get("groupName") and group_ko(v_["groupName"]):
                v_["name_ko"] = group_ko(v_["groupName"])
    return [out[i] for i in uniq if i in out]


# ───────────────────────── 한글 검색 보조 (사건·집단) ─────────────────────────
GROUP_KO = {
    "Apostles": "사도 (열두 제자)", "Apostles (Post-Ascension)": "사도 (승천 이후)", "Apostles (The Eleven)": "열한 사도",
    "Chief Priests": "대제사장들", "Disciples of John": "요한의 제자들", "Genealogy of Jesus": "예수의 족보",
    "Hebrews": "히브리인", "Nation of Israel": "이스라엘 민족", "Pharisees": "바리새인", "Sadducees": "사두개인",
    "Scribes": "서기관", "Line of Cain": "가인의 계보", "Ammonite": "암몬 족속", "Amorite": "아모리 족속",
    "Edomite": "에돔 족속", "Hittite": "헷 족속", "Hivite": "히위 족속", "Jebusite": "여부스 족속",
    "Moabite": "모압 족속", "Midianite": "미디안 족속", "Kenite": "겐 족속", "Perizzites": "브리스 족속",
    "Girgashite": "기르가스 족속", "Nephilim": "네피림", "Ephraim": "에브라임 지파", "Manasseh": "므낫세 지파",
    "Ishmael": "이스마엘 족속", "Kedar": "게달 족속", "Nebaioth": "느바욧 족속", "Parthians": "바대인",
    "Scythians": "스구디아인", "Cherethite": "그렛 사람", "Pelethites": "블렛 사람", "Kenizzites": "그니스 족속",
    "Kadmonites": "갓몬 족속", "Emim": "엠 사람", "Zuzim": "수스 족속", "Avvim": "아위 사람",
    "Jerusalem wives": "예루살렘에서 얻은 아내들", "Buzites": "부스 사람", "Shuhites": "수아 사람",
    "Naamathites": "나아마 사람", "Arkite": "알가 족속", "Hararites": "하랄 사람", "Pelonites": "블론 사람",
    "Meunites": "마온 사람", "Tema": "데마 족속", "Dumah": "두마 족속", "Massa": "맛사 족속", "Jetur": "여둘 족속",
    "Naphish": "나비스 족속", "Kedemah": "게드마 족속", "Mibsam": "밉삼 족속", "Mishma": "미스마 족속", "Adbeel": "앗브엘 족속",
}
TRIBE_KO = {"Asher": "아셀", "Benjamin": "베냐민", "Dan": "단", "Gad": "갓", "Issachar": "잇사갈", "Joseph": "요셉",
            "Judah": "유다", "Levi": "레위", "Naphtali": "납달리", "Reuben": "르우벤", "Simeon": "시므온", "Zebulun": "스불론"}


def group_ko(name):
    name = name or ""
    if name.startswith("Tribe of "):
        t = name[9:]
        return TRIBE_KO.get(t, t) + " 지파"
    return GROUP_KO.get(name, "")


EV_KO_WORDS = {  # 한글 검색어 → 사건 제목의 영어 낱말
    "출생": ["birth", "born"], "탄생": ["birth", "born"], "죽음": ["death", "dies", "died"], "사망": ["death", "dies", "died"],
    "생애": ["lifetime"], "통치": ["reign"], "즉위": ["reign", "becomes king", "anointed"], "왕": ["king", "reign"],
    "결혼": ["marri", "wife"], "전쟁": ["battle", "war", "fight", "attack"], "전투": ["battle", "fight"],
    "홍수": ["flood"], "방주": ["ark"], "출애굽": ["exodus", "passover", "red sea", "leaves egypt", "out of egypt"], "애굽": ["egypt"], "창조": ["creation", "creat"],
    "타락": ["fall"], "바벨": ["babel"], "십자가": ["crucif", "bearing cross"], "부활": ["resurrect", "risen", "rises"],
    "세례": ["baptis"], "승천": ["ascen"], "기적": ["miracle", "heals", "healing"], "치유": ["heal"], "비유": ["parable"],
    "설교": ["sermon", "preach"], "포로": ["exile", "captiv"], "귀환": ["return"], "성전": ["temple"], "언약": ["covenant"],
    "율법": ["law", "commandment"], "제사": ["sacrifice", "offering"], "광야": ["wilderness"], "정복": ["conquest", "conquer"],
    "건축": ["build", "built"], "꿈": ["dream"], "예언": ["prophe"], "회심": ["conversion", "converted"], "선교": ["mission", "journey"],
}
_EV_IDX = None


def ev_index(cur):
    """사건마다 한글 제목(가능한 경우)과 검색용 글(제목·참여 인물·장소의 한글/영어 이름)을 만들어 둔다."""
    global _EV_IDX
    if _EV_IDX is not None:
        return _EV_IDX
    hk = has_col(cur, "people", "name_ko")
    pn = {r[0]: (r[1] or "", (r[2] if hk else "") or "") for r in cur.execute(
        f"SELECT id, displayTitle{', name_ko' if hk else ', NULL'} FROM people")}
    lk = has_col(cur, "places", "name_ko")
    ln = {r[0]: (r[1] or "", (r[2] if lk else "") or "") for r in cur.execute(
        f"SELECT id, displayTitle{', name_ko' if lk else ', NULL'} FROM places")}
    idx = {}
    for e in cur.execute("SELECT id, title, participants, locations FROM events"):
        title = e[1] or ""
        parts, locs = ids(e[2]), ids(e[3])
        ko = ""
        m = re.match(r"^(Birth|Death|Lifetime|Reign|Call|Burial) of (.+)$", title)
        if m:
            who = m.group(2).strip()
            cand = [pn[x][1] for x in parts if x in pn and pn[x][1] and (pn[x][0] == who or pn[x][0].startswith(who))]
            if not cand:
                cand = [pn[x][1] for x in parts if x in pn and pn[x][1]][:1]
            if cand:
                ko = cand[0] + {"Birth": " 출생", "Death": " 사망", "Lifetime": "의 생애", "Reign": "의 통치",
                                "Call": "의 부르심", "Burial": " 장사"}[m.group(1)]
        txt = " ".join([title, ko] + [" ".join(pn[x]) for x in parts if x in pn] + [" ".join(ln[x]) for x in locs if x in ln])
        idx[e[0]] = {"title_ko": ko, "txt": txt.lower()}
    _EV_IDX = idx
    return idx


def ev_match(text, tok):
    t = tok.lower()
    return t in text or any(w in text for w in EV_KO_WORDS.get(tok, []))


def sort_people(lst):
    return sorted(lst, key=lambda p: num(p.get("birthYear"), 99999))


def sort_events(lst):
    return sorted(lst, key=lambda e: num(e.get("sortKey"), 999999))


def rel_sources(cur, table, field, target_id):
    return [r[0] for r in cur.execute(
        "SELECT source_id FROM relations WHERE source_table=? AND field_name=? AND target_id=?",
        (table, field, target_id))]


def tokens(q):
    return [t for t in re.split(r"\s+", q.strip()) if t][:6]


def like_all(expr, toks):
    return " AND ".join([f"{expr} LIKE ?"] * len(toks)), [f"%{t}%" for t in toks]


def co_mentions(cur, verse_ids, col, table, cols, exclude=None, top=25):
    """같은 구절에서 함께 언급된 인물/장소 (빈도순)."""
    cnt = Counter()
    vids = verse_ids[:1500]
    for k in range(0, len(vids), 500):
        chunk = vids[k:k + 500]
        for r in cur.execute(
                f"SELECT {col} FROM verses WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            for x in ids(r[0]):
                cnt[x] += 1
    if exclude:
        cnt.pop(exclude, None)
    common = cnt.most_common(top)
    rows = by_ids(cur, table, [c[0] for c in common], cols)
    cmap = dict(common)
    for r in rows:
        r["count"] = cmap[r["id"]]
    return rows


def haversine(a_lat, a_lon, b_lat, b_lon):
    r = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def has_table(cur, name):
    return bool(cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def items_for_person(cur, pid):
    """이 인물이 만들었거나 소유·사용·이동에 관련된 아이템 (key_items 표가 있는 DB만)"""
    if not has_table(cur, "key_items"):
        return []
    out = {}
    for r in cur.execute("SELECT k.item_id, k.name_ko, k.category, k.subcategory, m.role FROM item_makers m JOIN key_items k ON k.item_id=m.item_id "
                         "WHERE m.person_id=?", (pid,)):
        out.setdefault(r["item_id"], dict(id=r["item_id"], name_ko=r["name_ko"], category=r["category"], sub=r["subcategory"], roles=[]))["roles"].append(r["role"])
    for r in cur.execute("SELECT k.item_id, k.name_ko, k.category, k.subcategory, o.how FROM item_ownership o JOIN key_items k ON k.item_id=o.item_id "
                         "WHERE o.person_id=?", (pid,)):
        out.setdefault(r["item_id"], dict(id=r["item_id"], name_ko=r["name_ko"], category=r["category"], sub=r["subcategory"], roles=[]))["roles"].append(r["how"])
    for x in out.values():
        x["roles"] = list(dict.fromkeys(x["roles"]))
    return sorted(out.values(), key=lambda x: (x["category"] or "", x["name_ko"]))


CONF_RANK = {"확실": 0, "유력": 1, "학설": 2}


def pharaoh_ids(cur, pid):
    """성경 인물(바로 등) ↔ 이집트 역사 속 왕 동일시 (pharaoh_identification 표가 있는 DB만)"""
    if not has_table(cur, "pharaoh_identification"):
        return []
    out = []
    for r in cur.execute("SELECT i.ruler_qid, i.confidence, i.note, i.contemporaries, s.name_ko, s.name_en, s.dynasty_ko, s.reign_start, s.reign_end "
                         "FROM pharaoh_identification i LEFT JOIN egypt_succession s ON s.qid=i.ruler_qid WHERE i.person_id=?", (pid,)):
        out.append(dict(r))
    return sorted(out, key=lambda x: CONF_RANK.get(x["confidence"], 9))


DICT_SRC = {"SMI": "Smith's Bible Dictionary (1863)", "HAS": "Hastings Dictionary of the Bible (1898)",
            "SCH": "Schaff's Dictionary of the Bible", "JE": "Jewish Encyclopedia (1906)"}


def je_meaning_of(cur, typ, eid):
    """Jewish Encyclopedia 본문에 적힌 이름 뜻 (je_name_meaning 표가 있는 DB만)"""
    if not cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='je_name_meaning'").fetchone():
        return None
    r = cur.execute("SELECT entry_name, meaning, url FROM je_name_meaning WHERE entity_type=? AND entity_id=?", (typ, eid)).fetchone()
    return dict(r) if r else None


def dict_supp(cur, typ, eid):
    """보강 사전: dict_supplement(SMI·HAS·SCH·JE) + UBS 새 표(ubs_name 인명·지명 / ubs_ffr 동식물·물품). 표가 없는 DB는 건너뜀"""
    out = []
    if has_table(cur, "dict_supplement"):
        out = [{"source": DICT_SRC.get(r["source"], r["source"]), "entry": r["entry_name"], "text": r["text"], "match": r["match_method"]}
               for r in cur.execute("SELECT source, entry_name, text, match_method FROM dict_supplement WHERE entity_type=? AND entity_id=? "
                                    "ORDER BY CASE source WHEN 'SMI' THEN 0 WHEN 'HAS' THEN 1 ELSE 2 END", (typ, eid))]
    if typ in ("person", "place") and has_table(cur, "ubs_name"):
        by = {}
        for r in cur.execute("SELECT lang, lemma, strongs, glosses, definition, definition_long, ref_count FROM ubs_name "
                             "WHERE entity_type=? AND entity_id=? ORDER BY lang DESC, ref_count DESC", (typ, eid)):
            t = f"{r['lemma']}  ({r['strongs']}) — {r['glosses']}\n{r['definition']}" + (f"\n{r['definition_long']}" if r["definition_long"] else "") \
                + f"\n(성경 등장 {r['ref_count']}곳)"
            by.setdefault(r["lang"], []).append(t)
        for lang, ts in by.items():
            out.append({"source": UBS_SRC[lang], "entry": "", "text": "\n\n".join(ts), "match": "ubs", "ubs": 1})
    if typ == "item" and has_table(cur, "ubs_ffr"):
        for r in cur.execute("SELECT f.kind, f.title, f.lemmas, f.text FROM ubs_ffr_item i JOIN ubs_ffr f ON f.ffr_id=i.ffr_id WHERE i.item_id=?", (eid,)):
            lem = " · ".join(f"{x['lemma']} ({x['tr']})" if x.get("tr") else x["lemma"] for x in json.loads(r["lemmas"] or "[]"))
            out.append({"source": UBS_SRC[r["kind"]], "entry": r["title"], "text": f"{r['title']}\n{lem}\n\n{r['text']}", "match": "ubs", "ubs": 1})
    return out


def josephus_for(cur, typ, eid, limit=400):
    """📜 요세푸스 보조자료(josephus_person / josephus_place) — 성경 본문이 아님. kind: parallel(성경 평행 서술) / extra(성경 밖 — 요세푸스의 서술)"""
    tbl, col = ("josephus_person", "person_id") if typ == "person" else ("josephus_place", "place_id")
    if not has_table(cur, tbl):
        return None
    rows = cur.execute(f"SELECT j.ref, j.hits, j.names, j.method, j.confidence, j.kind, s.work, s.work_ko, s.book, s.chapter, s.section, "
                       f"s.chapter_title, s.bible_scope, s.extra_note, s.text FROM {tbl} j JOIN josephus_section s ON s.ref=j.ref "
                       f"WHERE j.{col}=? ORDER BY s.seq", (eid,)).fetchall()
    if not rows:
        return None
    out = []
    for r in rows[:limit]:
        t, pos = r["text"], -1
        for n in (r["names"] or "").split(","):
            m = re.search(r"\b" + re.escape(n) + r"\b", t) if n else None
            if m and (pos < 0 or m.start() < pos):
                pos = m.start()
        a = max(0, pos - 110) if pos >= 0 else 0
        snip = ("…" if a else "") + t[a:a + 260].strip() + ("…" if a + 260 < len(t) else "")
        out.append({"ref": r["ref"], "work": r["work"], "workKo": r["work_ko"], "loc": f"{r['book']}.{r['chapter']}.{r['section']}" if r["book"] else f"서문 {r['section']}",
                    "title": r["chapter_title"], "scope": r["bible_scope"], "extra": r["extra_note"], "kind": r["kind"], "names": r["names"],
                    "method": r["method"], "conf": r["confidence"], "hits": r["hits"], "snip": snip})
    return {"total": len(rows), "items": out}


UBS_SRC = {"heb": "UBS Dictionary of Biblical Hebrew", "grk": "UBS Dictionary of the Greek New Testament",
           "fauna": "UBS Fauna (성경 동물)", "flora": "UBS Flora (성경 식물)", "realia": "UBS Realia (성경 물품·생활)"}


def ubs_routes(cur, pid):
    """UBS MARBLE 성경 이동 경로(GeoJSON, Leen Ritmeyer) — ubs_route 표가 있는 DB만"""
    if not has_table(cur, "ubs_route_person"):
        return []
    return [{"id": r["route_id"], "no": r["route_no"], "title": r["title"], "geojson": json.loads(r["geojson"])}
            for r in cur.execute("SELECT r.route_id, r.route_no, r.title, r.geojson FROM ubs_route_person p JOIN ubs_route r ON r.route_id=p.route_id "
                                 "WHERE p.person_id=? ORDER BY r.route_id", (pid,))]


# ───── ORBIS 로마 도로·항로망 (orbis_sites / orbis_routes 표가 있는 DB만) ─────
_ORBIS = None
ORBIS_SNAP_KM = 40  # 장소에서 이 거리 안의 ORBIS 거점에 붙여 경로를 찾는다


def orbis_graph(cur):
    """ORBIS 거점·경로를 한 번만 읽어 그래프로 캐시. 표가 없으면 False."""
    global _ORBIS
    if _ORBIS is None:
        if not cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='orbis_routes'").fetchone():
            _ORBIS = False
            return _ORBIS
        sites = {r["site_id"]: {"lat": r["lat"], "lon": r["lon"], "place": r["place_id"], "label": r["label"]}
                 for r in cur.execute("SELECT site_id, lat, lon, place_id, label FROM orbis_sites")}
        g = {}
        for r in cur.execute("SELECT sid, tid, type, km, days, coords FROM orbis_routes"):
            pts = [pt for line in json.loads(r["coords"]) for pt in line]  # [lon, lat]
            g.setdefault(r["sid"], []).append((r["tid"], r["type"], r["km"], r["days"], pts))
            g.setdefault(r["tid"], []).append((r["sid"], r["type"], r["km"], r["days"], pts))
        _ORBIS = {"sites": sites, "g": g, "by_place": {v["place"]: k for k, v in sites.items() if v["place"]}}
    return _ORBIS


def orbis_site_for(o, place):
    if place.get("id") in o["by_place"]:
        return o["by_place"][place["id"]]
    lat, lon = num(place.get("latitude")), num(place.get("longitude"))
    if lat is None or lon is None:
        return None
    best = min(((haversine(lat, lon, s["lat"], s["lon"]), k) for k, s in o["sites"].items() if k in o["g"]), default=None)
    return best[1] if best and best[0] <= ORBIS_SNAP_KM else None


def orbis_leg(o, pa, pb):
    """두 장소 사이 ORBIS 최단(일수) 경로. 도로는 도보 30km/일, 바다·강은 ORBIS 모델 속도.
    ORBIS 거점은 큰 도시 위주라 짧은 이동·지역(Region) 단위 이동은 왜곡되므로 경로를 내지 않는다."""
    if pa.get("featureType") in ("Region", "Water") or pb.get("featureType") in ("Region", "Water"):
        return None
    sa, sb = orbis_site_for(o, pa), orbis_site_for(o, pb)
    if sa is None or sb is None or sa == sb:
        return None
    S0 = o["sites"]
    a_lat, a_lon, b_lat, b_lon = num(pa.get("latitude")), num(pa.get("longitude")), num(pb.get("latitude")), num(pb.get("longitude"))
    if None in (a_lat, a_lon, b_lat, b_lon):
        return None
    d0 = haversine(a_lat, a_lon, b_lat, b_lon)
    snap = max(10.0, 0.25 * d0)  # 거점까지 거리가 직선거리의 25%(최소 10km)를 넘으면 엉뚱한 경로가 됨
    if d0 < 60 or haversine(a_lat, a_lon, S0[sa]["lat"], S0[sa]["lon"]) > snap or haversine(b_lat, b_lon, S0[sb]["lat"], S0[sb]["lon"]) > snap:
        return None
    dist, prev, pq = {sa: 0.0}, {}, [(0.0, sa)]
    while pq:
        d, u = heapq.heappop(pq)
        if u == sb:
            break
        if d > dist.get(u, 1e18):
            continue
        for v, t, km, days, pts in o["g"].get(u, []):
            nd = d + (days or 0)
            if nd < dist.get(v, 1e18):
                dist[v], prev[v] = nd, (u, t, km, pts)
                heapq.heappush(pq, (nd, v))
    if sb not in dist:
        return None
    edges, n = [], sb
    while n != sa:
        u, t, km, pts = prev[n]
        edges.append((u, n, t, km, pts))
        n = u
    edges.reverse()
    segs, by_type, total_km = [], {}, 0.0
    S = o["sites"]
    a_lat, a_lon, b_lat, b_lon = num(pa.get("latitude")), num(pa.get("longitude")), num(pb.get("latitude")), num(pb.get("longitude"))
    if a_lat is not None:
        segs.append({"t": "link", "c": [[a_lat, a_lon], [S[sa]["lat"], S[sa]["lon"]]]})
    for u, v, t, km, pts in edges:
        su = S[u]
        if pts and haversine(su["lat"], su["lon"], pts[0][1], pts[0][0]) > haversine(su["lat"], su["lon"], pts[-1][1], pts[-1][0]):
            pts = pts[::-1]
        segs.append({"t": t, "c": [[round(p[1], 4), round(p[0], 4)] for p in pts]})
        by_type[t] = round(by_type.get(t, 0) + (km or 0), 1)
        total_km += km or 0
    if b_lat is not None:
        segs.append({"t": "link", "c": [[S[sb]["lat"], S[sb]["lon"]], [b_lat, b_lon]]})
    if total_km > 2.5 * d0 + 50:  # 지나친 우회(망이 성긴 곳)는 내지 않음
        return None
    return {"days": round(dist[sb], 1), "km": round(total_km), "byType": by_type, "segs": segs,
            "via": [S[sa]["label"]] + [S[v]["label"] for _, v, _, _, _ in edges]}


def event_places(cur, ev_id, ev_row=None):
    row = ev_row or cur.execute("SELECT locations FROM events WHERE id=?", (ev_id,)).fetchone()
    return by_ids(cur, "places", ids(row["locations"]) if row else [], PL_COLS)


# ───────────────────────── 검색 ─────────────────────────
# 검색어의 현대 한국어 표기 → 개역 표기 (검색만 바꿈, DB는 그대로)
SEARCH_ALIAS = {"베텔": "벧엘", "예리코": "여리고", "갈릴래아": "갈릴리", "나자렛": "나사렛", "다마스쿠스": "다메섹",
                "이집트": "애굽", "바빌론": "바벨론", "바빌로니아": "바벨론", "시나이": "시내", "요르단": "요단", "필리스티아": "블레셋",
                "페르시아": "바사", "아시리아": "앗수르", "에티오피아": "구스", "그리스": "헬라", "카나안": "가나안", "베들레햄": "베들레헴",
                "실로아": "실로암", "모리야": "모리아", "가르멜": "갈멜", "헤르몬산": "헤르몬", "느보산": "느보"}


@app.route("/api/search")
def api_search():
    conn = None
    try:
        q = (request.args.get("q") or "").strip()
        kind = (request.args.get("type") or "all").strip()
        gender = (request.args.get("gender") or "").strip()
        deep = request.args.get("deep") == "1"
        res = {"people": [], "places": [], "events": [], "groups": [], "verses": [], "topics": [], "items": [], "tribes": []}
        star = q == "*"  # '*' = 고른 종류의 전체 목록
        toks = [] if star else [SEARCH_ALIAS.get(t, t) for t in tokens(q)]  # 현대 표기 → 개역 표기
        if not toks and not gender and not star:
            return jsonify(res)
        conn = get_db()
        cur = conn.cursor()
        lim = (100000 if kind != "all" else 300) if star else (40 if kind != "all" else 20)
        res["star"] = star
        LA = lambda e_, t_: like_all(e_, t_) if t_ else ("1=1", [])
        first = toks[0] if toks else ""

        if kind in ("all", "people") or gender:
            expr = "(COALESCE(displayTitle,'')||' '||COALESCE(name,'')||' '||COALESCE(alsoCalled,'')||' '||COALESCE(slug,'')"
            if has_col(cur, "people", "bd_unique_attribute"):
                expr += "||' '||COALESCE(bd_unique_attribute,'')"
            if has_col(cur, "people", "name_ko_wikidata"):
                expr += "||' '||COALESCE(name_ko_wikidata,'')||' '||COALESCE(wikidata_qid,'')"
            for c_ in ("name_ko_catholic", "name_ko_protestant", "name_cpdv", "surname"):  # 가톨릭·개신교식 표기, CPDV 영문, 성
                if has_col(cur, "people", c_):
                    expr += f"||' '||COALESCE({c_},'')"
            if has_col(cur, "people", "name_ko"):
                expr += "||' '||COALESCE(name_ko,'')"
            for c_ in ("tribe_ko", "faction_ko", "role_ko", "founder_ko"):
                if has_col(cur, "people", c_):
                    expr += f"||' '||COALESCE({c_},'')"
            if deep:
                expr += "||' '||COALESCE(dictionaryText,'')"
            expr += ")"
            where, params = LA(expr, toks)
            if gender in ("Male", "Female"):
                where += " AND gender=?"
                params.append(gender)
            rows = cur.execute(
                f"""SELECT id, displayTitle, name, gender, birthYear, deathYear, alsoCalled, verseCount{ko_sel(cur, "people")}{aff_sel(cur)},
                    CASE WHEN lower(displayTitle)=lower(?) THEN 0
                         WHEN lower(displayTitle) LIKE lower(?) OR lower(alsoCalled) LIKE lower(?) THEN 1 ELSE 2 END AS rk
                    FROM people WHERE {where}
                    ORDER BY rk, CAST(COALESCE(verseCount,0) AS INTEGER) DESC, displayTitle LIMIT ?""",
                [first, first + "%", first + "%"] + params + [lim]).fetchall()
            res["people"] = [dict(r) for r in rows]

        if kind in ("all", "places") and (toks or star) and not gender:
            expr = ("(COALESCE(displayTitle,'')||' '||COALESCE(kjvName,'')||' '||COALESCE(esvName,'')||' '"
                    "||COALESCE(otherNames,'')||' '||COALESCE(aliases,'')")
            if has_col(cur, "places", "name_ko"):
                expr += "||' '||COALESCE(name_ko,'')"
            if deep:
                expr += "||' '||COALESCE(dictionaryText,'')||' '||COALESCE(comment,'')"
            expr += ")"
            where, params = LA(expr, toks)
            rows = cur.execute(
                f"""SELECT id, displayTitle, featureType, featureSubType, latitude, longitude, verseCount{ko_sel(cur, "places")},
                    CASE WHEN lower(displayTitle)=lower(?) THEN 0 WHEN lower(displayTitle) LIKE lower(?) THEN 1 ELSE 2 END AS rk
                    FROM places WHERE {where}
                    ORDER BY rk, CAST(COALESCE(verseCount,0) AS INTEGER) DESC, displayTitle LIMIT ?""",
                [first, first + "%"] + params + [lim]).fetchall()
            res["places"] = [dict(r) for r in rows]

        if kind in ("all", "events") and (toks or star) and not gender:
            ei = ev_index(cur)
            notes = {r[0]: (r[1] or "").lower() for r in cur.execute("SELECT id, notes FROM events")} if deep else {}
            hit = [k_ for k_, v_ in ei.items() if all(ev_match(v_["txt"] + " " + notes.get(k_, ""), t) for t in toks)]
            rows = sort_events(by_ids(cur, "events", hit, ["id", "title", "startDate", "duration", "sortKey"]))
            res["events"] = rows[:lim]

        if kind in ("all", "groups") and (toks or star) and not gender:
            gs = []
            for r in cur.execute("SELECT id, groupName FROM people_groups"):
                txt = ((r[1] or "") + " " + group_ko(r[1])).lower()
                if all(t.lower() in txt for t in toks):
                    d_ = dict(r)
                    if group_ko(r[1]):
                        d_["name_ko"] = group_ko(r[1])
                    gs.append(d_)
            res["groups"] = gs if star else gs[:20]
            for k_, e_ in tribe_catalog(cur).items():
                if all(t.lower() in k_.lower() for t in toks):
                    res["tribes"].append({"key": k_, "kind": e_["kind"]})

        # 성경 아이템 (key_items 표가 있는 DB만)
        if kind in ("all", "items") and (toks or star) and not gender and has_table(cur, "key_items"):
            where, params = LA("(name_ko||' '||name_en||' '||COALESCE(subcategory,''))", toks)
            res["items"] = [dict(r) for r in cur.execute(
                f"SELECT item_id id, name_ko, name_en, category, subcategory FROM key_items WHERE {where} ORDER BY name_ko LIMIT {lim if star else 30}", params)]

        # 🏛 명소: 인공 고정 구조물 아이템(item_landmark — 지역·명소 장소·메모까지) + 명소(Landmark) 장소
        if kind in ("all", "landmarks", "places", "items") and (toks or star) and not gender and has_table(cur, "item_landmark"):
            expr = ("(k.name_ko||' '||COALESCE(k.name_en,'')||' '||COALESCE(l.kind,'')||' '||COALESCE(k.subcategory,'')||' '||COALESCE(rp.name_ko,'')||' '"
                    "||COALESCE(rp.displayTitle,'')||' '||COALESCE(lp.name_ko,'')||' '||COALESCE(lp.displayTitle,'')||' '||COALESCE(l.note,'')||' '"
                    "||COALESCE(k.description,'')||' '||COALESCE(k.origin_note,'')||' 명소')")
            where, params = LA(expr, toks)
            res["landmarks"] = [dict(r) for r in cur.execute(
                f"SELECT l.item_id, l.kind, l.movable, l.note, l.ref, l.conf, k.name_ko, l.place_id, rp.name_ko rg_ko, l.landmark_place_id, lp.name_ko lm_ko "
                f"FROM item_landmark l JOIN key_items k ON k.item_id=l.item_id LEFT JOIN places rp ON rp.id=l.place_id "
                f"LEFT JOIN places lp ON lp.id=l.landmark_place_id WHERE {where} ORDER BY k.name_ko, l.seq LIMIT {lim if star else 40}", params)]
            where, params = LA("(COALESCE(name_ko,'')||' '||COALESCE(displayTitle,'')||' 명소')", toks)
            res["landmarkPlaces"] = [dict(r) for r in cur.execute(
                f"SELECT id, name_ko, displayTitle FROM places WHERE featureType='Landmark' AND {where} ORDER BY name_ko LIMIT {lim if star else 30}", params)]

        # 🎖 직급 · 📅 절기·히브리력 달 · 👑 이집트 왕
        if kind in ("all", "ranks") and (toks or star) and not gender and has_table(cur, "rank_title"):
            where, params = LA("(title_ko||' '||title_en||' '||COALESCE(description,'')||' '||culture||' '||era||' '||domain||' '||COALESCE(source_detail,'')||' 직급')", toks)
            res["ranks"] = [dict(r) for r in cur.execute(f"SELECT id, era, culture, title_ko, title_en, source FROM rank_title WHERE {where} "
                                                           f"ORDER BY era_order, id LIMIT {lim if star else 40}", params)]
        if kind in ("all", "feasts") and (toks or star) and not gender and has_table(cur, "feast"):
            where, params = LA("(name_ko||' '||name_en||' '||name_heb||' '||kind||' '||COALESCE(meaning,'')||' '||COALESCE(practice,'')||' '||COALESCE(nt,'')||' 절기')", toks)
            res["feasts"] = [dict(r) for r in cur.execute(f"SELECT seq, name_ko, name_en, kind, month, day FROM feast WHERE {where} ORDER BY seq", params)]
            where, params = LA("(name_ko||' '||name_en||' '||COALESCE(note,'')||' 달 월')", toks)
            res["months"] = [dict(r) for r in cur.execute(f"SELECT num, name_ko, name_en, modern, note FROM hebrew_month WHERE {where} ORDER BY num", params)]
        if kind in ("all", "egypt") and (toks or star) and not gender and has_table(cur, "egypt_rulers"):
            where, params = LA("(COALESCE(name_ko,'')||' '||COALESCE(name_en,'')||' '||COALESCE(dynasty_ko,'')||' 바로 파라오 애굽 이집트')", toks)
            res["egypt"] = [dict(r) for r in cur.execute(f"SELECT qid, name_ko, name_en, dynasty_ko, reign_start, reign_end FROM egypt_rulers WHERE {where} "
                                                           f"ORDER BY reign_start LIMIT {lim if star else 30}", params)]

        # 📜 율법·계명 (613 계명 · 십계명) — 한글·영문·분류
        if kind in ("all", "law") and (toks or star) and not gender and has_table(cur, "law_mitzvot"):
            where, params = LA("(COALESCE(text_ko,'')||' '||COALESCE(text_en,'')||' '||category||' '||kind_ko||' '||great||' 계명 율법 613')", toks)
            res["law"] = [dict(r) for r in cur.execute(f"SELECT id, kind, num_label, text_ko, text_en, category FROM law_mitzvot WHERE {where} "
                                                         f"ORDER BY kind DESC, num_from LIMIT {lim if star else 40}", params)]
            where, params = LA("(title_ko||' '||title_en||' '||text_ko||' 십계명 계명')", toks)
            res["ten"] = [dict(r) for r in cur.execute(f"SELECT num, title_ko, title_en FROM ten_commandments WHERE {where} ORDER BY num", params)]

        # Nave's 주제 (topics 표가 있는 DB만)
        if kind in ("all", "topics") and (toks or star) and not gender and \
                cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='topics'").fetchone():
            where, params = LA("(subject||' '||COALESCE(subject_ko,''))", toks)
            res["topics"] = [dict(r) for r in cur.execute(
                f"SELECT topic_id, subject, subject_ko, verse_count FROM topics WHERE {where} "
                f"ORDER BY verse_count DESC LIMIT {lim if star else 20}", params)]

        # 📜 전승(JE) 인물 · 전승 이름 · 신·우상 설명
        if kind in ("all", "people") and (toks or star) and not gender:
            gt = game_tables(cur)
            if "game_je_people" in gt:
                where, params = LA("(COALESCE(game_name_ko,'')||' '||COALESCE(game_name_en,'')||' '||COALESCE(game_story,''))", toks)
                res["jePeople"] = [dict(r) for r in cur.execute(
                    f"SELECT person_id id, game_name_ko name_ko, game_name_en name_en, game_gender gender, game_src src FROM g.game_je_people "
                    f"WHERE {where} ORDER BY game_name_ko LIMIT 20", params)]
            if "game_people" in gt and "game_je_alias" in {r[1] for r in cur.execute("PRAGMA g.table_info(game_people)")}:
                where, params = LA("COALESCE(gp.game_je_alias,'')", toks)
                res["jeAlias"] = [dict(r) for r in cur.execute(
                    f"SELECT p.id, p.displayTitle, p.name_ko, p.gender, gp.game_je_alias alias FROM g.game_people gp JOIN people p ON p.id=gp.person_id "
                    f"WHERE {where} LIMIT 20", params)]
        if kind == "all" and (toks or star) and not gender and has_table(cur, "dict_supplement"):
            where, params = LA("(entity_id||' '||entry_name)", toks)
            res["deities"] = [dict(r) for r in cur.execute(
                f"SELECT entity_id ko, entry_name title FROM dict_supplement WHERE entity_type='deity' AND {where} LIMIT 20", params)]

        # 📖 성경 책 (가톨릭 이름·영문·OSIS 약어) — 제2경전 포함
        if kind in ("all", "verses") and toks and not gender and has_col(cur, "books", "name_ko_catholic"):
            bexpr = "(COALESCE(name_ko_catholic,'')||' '||bookName||' '||osisName||' '||COALESCE(shortName,'')||' '||COALESCE(canon,''))"
            where, params = LA(bexpr, toks)
            res["books"] = [dict(r) for r in cur.execute(
                f"SELECT osisName osis, bookName, name_ko_catholic name_ko, canon, chapterCount, verseCount FROM books WHERE {where} "
                f"ORDER BY CAST(catholic_order AS INTEGER) LIMIT 20", params)]

        if kind in ("all", "verses") and (toks or star) and not gender:
            txt = "COALESCE(verseText,'')" + "".join(f"||' '||COALESCE({c},'')" for c in V_COLS if c.startswith("text_"))
            where, params = LA(txt, toks)
            rows = cur.execute(
                f"SELECT {', '.join(V_COLS)} FROM verses WHERE {where} LIMIT ?",
                params + [(2000 if kind == "verses" else 50) if star else (30 if kind == "verses" else 8)]).fetchall()
            res["verses"] = [dict(r) for r in rows]

        return jsonify(res)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 인물 ─────────────────────────
def game_tables(cur):
    try:
        return {r[0] for r in cur.execute("SELECT name FROM g.sqlite_master WHERE type='table'")}
    except sqlite3.Error:  # 게임 DB가 연결되지 않음
        return set()


def game_for_person(cur, pid):
    """게임용 추정치 (game_data.sqlite 의 game_people + game_relation). 성경 기반 데이터가 아님 — 화면에서 따로 구분해 표시."""
    gt = game_tables(cur)
    if "game_people" not in gt:
        return None
    row = cur.execute("SELECT * FROM g.game_people WHERE person_id=?", (pid,)).fetchone()
    if not row:
        return None
    game = {k: row[k] for k in row.keys() if k != "person_id"}
    rels = []
    if "game_relation" in gt:
        by_other = {}
        for r in cur.execute("SELECT person_id_1, person_id_2, game_rel_type, game_intimacy, game_hostility, game_rel_basis, "
                             "game_rel_src FROM g.game_relation WHERE person_id_1=? OR person_id_2=?", (pid, pid)):
            r = dict(r)
            out = r["person_id_1"] == pid
            o = by_other.setdefault(r["person_id_2"] if out else r["person_id_1"], {})
            o["out" if out else "in"] = {"type": r["game_rel_type"], "i": r["game_intimacy"], "h": r["game_hostility"],
                                         "basis": r["game_rel_basis"], "src": r["game_rel_src"]}
        om = {x["id"]: x for x in by_ids(cur, "people", list(by_other), P_COLS)}
        je_ids = [o for o in by_other if o.startswith("je_")]
        if je_ids and "game_je_people" in gt:  # 성경 DB에 없는 전승(JE) 인물
            for r in cur.execute(f"SELECT * FROM g.game_je_people WHERE person_id IN ({','.join('?' * len(je_ids))})", je_ids):
                om[r["person_id"]] = {"id": r["person_id"], "name_ko": r["game_name_ko"], "displayTitle": r["game_name_en"],
                                      "gender": r["game_gender"], "je": True, "story": r["game_story"], "src": r["game_src"],
                                      "url": r["game_je_url"], "birthYear": r["game_birth_year"], "birthMargin": r["game_birth_margin"]}
        for oid, v in by_other.items():
            if oid not in om:
                continue
            sides = [s for s in (v.get("out"), v.get("in")) if s]
            rels.append({"other": om[oid], "out": v.get("out"), "in": v.get("in"),
                         "curated": any(s["src"] in ("curated", "je") for s in sides),
                         "je": any(s["src"] == "je" for s in sides),
                         "_k": max(max(s["i"] or 0, s["h"] or 0) for s in sides)})
        rels.sort(key=lambda x: (not x["curated"], -x["_k"]))
        for x in rels:
            x.pop("_k", None)
    game["relations"] = rels
    if "game_person_stat" in gt and "game_stat_def" in gt:  # 능력치 24종 (능력·성격·영성 → 속성 → 특성 → 세부)
        game["stats"] = [dict(r) for r in cur.execute(
            "SELECT d.stat_key, d.name_ko, d.grp, d.attr, d.trait, d.low, d.high, d.kind, s.value, s.src, s.basis "
            "FROM g.game_stat_def d JOIN g.game_person_stat s ON s.stat_key=d.stat_key WHERE s.person_id=? ORDER BY d.sort", (pid,))]
    game["deities"] = deity_notes(cur, game.get("game_faith_god"))
    return game


def deity_notes(cur, text):
    """game_faith_god 문자열에 나오는 신·우상 이름 → 성경 DB dict_supplement(entity_type='deity') 설명 (긴 이름부터 찾음)"""
    if not text or not has_table(cur, "dict_supplement"):
        return []
    rows = {r["entity_id"]: r for r in cur.execute(
        "SELECT entity_id, entry_name, text, match_method FROM dict_supplement WHERE entity_type='deity' AND source='JE'")}
    out, rest, seen = [], text, set()
    for ko in sorted(rows, key=len, reverse=True):
        if ko in rest:
            rest = rest.replace(ko, " ")
            r = rows[ko]
            if r["entry_name"] in seen:
                continue
            seen.add(r["entry_name"])
            m = re.search(r"https://www\.jewishencyclopedia\.com/articles/\d+", r["match_method"] or "")
            out.append({"ko": ko, "title": r["entry_name"], "text": r["text"], "url": m.group(0) if m else ""})
    return out


@app.route("/api/person/<pid>")
def api_person(pid):
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        p = dict(row)

        def P(lst):
            return sort_people(by_ids(cur, "people", lst, P_COLS))

        father_ids, mother_ids = ids(p.get("father")), ids(p.get("mother"))
        kids = list(dict.fromkeys(ids(p.get("children")) + rel_sources(cur, "people", "father", pid)
                                  + rel_sources(cur, "people", "mother", pid)))
        full = ids(p.get("siblings"))
        half_f, half_m = ids(p.get("halfSiblingsSameFather")), ids(p.get("halfSiblingsSameMother"))
        derived = set()
        for par in father_ids + mother_ids:
            derived.update(rel_sources(cur, "people", "father", par))
            derived.update(rel_sources(cur, "people", "mother", par))
            derived.update(ids((cur.execute("SELECT children FROM people WHERE id=?", (par,)).fetchone() or [None])[0]))
        derived.discard(pid)
        extra = [x for x in derived if x not in set(full + half_f + half_m)]

        grandparents, grandchildren, gp_via = [], [], []
        for par in father_ids + mother_ids:
            r = cur.execute("SELECT father, mother FROM people WHERE id=?", (par,)).fetchone()
            if r:
                grandparents += ids(r["father"]) + ids(r["mother"])
                for g_ in by_ids(cur, "people", ids(r["father"]) + ids(r["mother"]), P_COLS):
                    gp_via.append({"via": par, "person": g_})
        for k in kids:
            grandchildren += rel_sources(cur, "people", "father", k) + rel_sources(cur, "people", "mother", k)
            r = cur.execute("SELECT children FROM people WHERE id=?", (k,)).fetchone()
            if r:
                grandchildren += ids(r["children"])

        # 손주: 자녀별로 (자녀 출생순 → 손주 출생순)
        gc_via, seen_gc = [], set()
        for kr in sort_people(by_ids(cur, "people", kids, P_COLS)):
            k = kr["id"]
            g_ = rel_sources(cur, "people", "father", k) + rel_sources(cur, "people", "mother", k)
            r = cur.execute("SELECT children FROM people WHERE id=?", (k,)).fetchone()
            if r:
                g_ += ids(r["children"])
            g_ = [x for x in dict.fromkeys(g_) if x not in seen_gc]
            seen_gc.update(g_)
            rows_ = by_ids(cur, "people", g_, P_COLS)
            for i, x in enumerate(rows_):
                x["_i"] = i
            rows_.sort(key=lambda x: by_year_key(x, x["_i"]))
            for x in rows_:
                x.pop("_i", None)
                gc_via.append({"via": kr, "person": x})

        ext_ok = has_table(cur, "person_relation_ext")
        # 배우자: 아내/첩/남편 역할과 근거 구절
        partners = P(ids(p.get("partners")))
        roles = {}
        if ext_ok:
            for r in cur.execute("SELECT rel_type, person_id_2, category, reference FROM person_relation_ext "
                                 "WHERE person_id_1=? AND rel_type IN ('husband','wife','concubinator','concubine')", (pid,)):
                roles.setdefault(r["person_id_2"], []).append(
                    {"role": PARTNER_ROLE.get(r["rel_type"], r["rel_type"]), "ref": r["reference"], "cat": r["category"]})
        for x in partners:
            rl = roles.get(x["id"], [])
            x["role"] = "/".join(dict.fromkeys(z["role"] for z in rl)) or ("아내" if x.get("gender") == "Female" else "남편")
            x["refs"] = ", ".join(dict.fromkeys(z["ref"] for z in rl if z["ref"]))
        partner_ids = [x["id"] for x in partners]
        prole = {x["id"]: x["role"] for x in partners}

        # 자녀: 상대 부모(엄마 또는 아빠)별로 묶고, 그룹·자녀 모두 출생년도순
        kid_rows = by_ids(cur, "people", kids, P_COLS + ["father", "mother"])
        other_col = "mother" if p.get("gender") != "Female" else "father"
        groups_map = {}
        for idx, k in enumerate(kid_rows):
            op = [x for x in ids(k.get(other_col)) if x != pid]
            key = op[0] if op else None
            k["_i"] = idx
            groups_map.setdefault(key, []).append(k)
        op_rows = {x["id"]: x for x in by_ids(cur, "people", [k for k in groups_map if k], P_COLS)}
        child_groups = []
        for key, lst in groups_map.items():
            lst.sort(key=lambda k: by_year_key(k, k["_i"]))
            first = by_year_key(lst[0], lst[0]["_i"]) if lst else (1, 0, 0)
            for k in lst:
                k.pop("_i", None); k.pop("father", None); k.pop("mother", None)
            par = op_rows.get(key)
            if par:
                par["role"] = prole.get(key) or "/".join(dict.fromkeys(z["role"] for z in roles.get(key, [])))
            child_groups.append({"parent": par, "parentType": "어머니" if other_col == "mother" else "아버지",
                                 "children": lst, "_k": first})
        child_groups.sort(key=lambda g: (g["parent"] is None, g["_k"]))
        for g in child_groups:
            g.pop("_k", None)
        kids_sorted = [c for g in child_groups for c in g["children"]]

        # 형제자매: 출생년도순 + 공유 부모 표시
        def sib_list(lst):
            rows_ = by_ids(cur, "people", lst, P_COLS + ["father", "mother"])
            for i, r_ in enumerate(rows_):
                r_["_i"] = i
            rows_.sort(key=lambda x: by_year_key(x, x["_i"]))
            def nm_(x):
                q = cur.execute(f"SELECT {'name_ko, ' if has_col(cur, 'people', 'name_ko') else ''}displayTitle FROM people WHERE id=?", (x,)).fetchone()
                return ((q[0] or q[-1]) if q else "") or ""
            for r_ in rows_:
                fl, ml = ids(r_.get("father")), ids(r_.get("mother"))
                r_["dad"] = ", ".join(nm_(x) for x in fl)
                r_["mom"] = ", ".join(nm_(x) for x in ml)
                sf = set(ids(r_.pop("father", None))) & set(father_ids)
                sm = set(ids(r_.pop("mother", None))) & set(mother_ids)
                r_["share"] = "부모 모두" if sf and sm else "아버지" if sf else "어머니" if sm else ""
                r_.pop("_i", None)
            return rows_

        # 형제자매끼리(또는 본인과 형제자매) 부부인 쌍 — 예: 아브라함–사라
        grp = list(dict.fromkeys([pid] + full + half_f + half_m + extra))
        gset, pairs = set(grp), []
        for x in grp:
            r_ = cur.execute("SELECT partners FROM people WHERE id=?", (x,)).fetchone()
            for y in ids(r_[0] if r_ else None):
                if y in gset and y != x and [y, x] not in pairs and [x, y] not in pairs:
                    pairs.append([x, y])
        # 전통상 같은 인물로 보는 기록 (예: 알패오의 아들 야고보 = 예수의 형제 야고보)
        same_list = []
        if has_col(cur, "people", "same_as"):
            if p.get("same_as"):
                for x in P([p["same_as"]]):
                    x["note"] = p.get("same_as_note") or ""
                    same_list.append(x)
            for r_ in cur.execute("SELECT id, same_as_note FROM people WHERE same_as=?", (pid,)).fetchall():
                for x in P([r_[0]]):
                    x["note"] = r_[1] or ""
                    same_list.append(x)
        kinship = {
            "sameAs": same_list,
            "pairs": pairs,
            "father": P(father_ids), "mother": P(mother_ids), "partners": partners,
            "children": kids_sorted, "childGroups": child_groups,
            "siblings": sib_list(full), "halfFather": sib_list(half_f), "halfMother": sib_list(half_m),
            "siblingsInferred": sib_list(extra), "grandparents": P(list(dict.fromkeys(grandparents))),
            "grandchildren": P(list(dict.fromkeys(grandchildren))),
            "grandchildrenVia": gc_via,
            "grandparentsVia": gp_via,
        }
        groups = by_ids(cur, "people_groups", ids(p.get("memberOf")), ["id", "groupName"])

        ev_ids = list(dict.fromkeys(ids(p.get("timeline")) + rel_sources(cur, "events", "participants", pid)))
        events = sort_events(by_ids(cur, "events", ev_ids, EV_COLS + ["locations"]))

        # 이동 경로: 출생 → 사건(시간순) → 사망
        journey = []

        def add(kind, year, label, place, event_id=None):
            if journey and journey[-1]["place"]["id"] == place["id"] and kind != "death":
                journey[-1]["labels"].append(label)
                return
            journey.append({"kind": kind, "year": year, "labels": [label], "place": place, "eventId": event_id})

        for bp in by_ids(cur, "places", ids(p.get("birthPlace")), PL_COLS):
            add("birth", p.get("birthYear"), "출생", bp)
        for ev in events:
            pls = by_ids(cur, "places", ids(ev.get("locations")), PL_COLS)
            # 한 사건 안의 장소 순서는 DB에 없으므로, 직전 위치에서 가까운 순으로 배열(추정)
            last = journey[-1]["place"] if journey else None
            ordered = []
            while pls:
                if last and num(last.get("latitude")) is not None:
                    pls.sort(key=lambda x: haversine(num(last["latitude"]), num(last["longitude"]),
                                                     num(x.get("latitude"), 0), num(x.get("longitude"), 0))
                             if num(x.get("latitude")) is not None else 1e9)
                last = pls.pop(0)
                ordered.append(last)
            for pl in ordered:
                add("event", ev.get("startDate"), ev["title"], pl, ev["id"])
        for dp in by_ids(cur, "places", ids(p.get("deathPlace")), PL_COLS):
            add("death", p.get("deathYear"), "사망", dp)
        # 여정 구간별 ORBIS 로마 도로·항로 경로 (routes[i] = journey[i] → journey[i+1])
        routes = []
        og = orbis_graph(cur)
        if og:
            routes = [orbis_leg(og, journey[i]["place"], journey[i + 1]["place"]) for i in range(len(journey) - 1)]
        for ev in events:
            ev.pop("locations", None)
        ev_places = []
        for ev in events:
            ev_places.append(event_places(cur, ev["id"]))
        for ev, pls in zip(events, ev_places):
            ev["places"] = [{"id": x["id"], "displayTitle": x["displayTitle"], "name_ko": x.get("name_ko")} for x in pls]

        # BibleData 확장 관계 (본문명시/추론, 역방향 표시) — 가족 외 관계 포함
        ext = []
        if ext_ok:
            other_ids = []
            for r in cur.execute("SELECT * FROM person_relation_ext WHERE person_id_1=? AND person_id_2 IS NOT NULL", (pid,)):
                ext.append(dict(r))
                other_ids.append(r["person_id_2"])
            om = {x["id"]: x for x in by_ids(cur, "people", other_ids, P_COLS)}
            for x in ext:
                x["other"] = om.get(x["person_id_2"])
                x["relKo"] = REL_KO.get(x["rel_type"], x["rel_type"])
                x["catKo"] = CAT_KO.get(x["category"], x["category"])
                x["josa"] = {"killed by": "에게", "same verse": "와"}.get(x["rel_type"], "의")  # "이 인물은 [상대]의 [관계]"
            ext = [x for x in ext if x["other"]]
            ext.sort(key=lambda x: (x["confidence"] != "high", x["rel_type"], by_year_key(x["other"])))
        labels, meaning, epochs, je_meaning = [], None, [], None
        if has_table(cur, "bd_person_label"):
            labels = [dict(r) for r in cur.execute(
                "SELECT english_label, hebrew_label, hebrew_label_transliterated, hebrew_label_meaning, hebrew_strongs_number,"
                " greek_label, greek_label_transliterated, greek_label_meaning, greek_strongs_number, label_reference_id, label_type"
                " FROM bd_person_label WHERE person_id_t=?", (pid,))]
        if has_table(cur, "name_meaning"):
            key = re.sub(r"[^a-z0-9]", "", re.sub(r"\s*\(.*?\)", "", p.get("name") or "").lower())
            r = cur.execute("SELECT name, meaning FROM name_meaning WHERE name_key=?", (key,)).fetchone()
            meaning = dict(r) if r else None
        if has_table(cur, "je_name_meaning"):
            r = cur.execute("SELECT entry_name, meaning, url FROM je_name_meaning WHERE entity_type='person' AND entity_id=?", (pid,)).fetchone()
            je_meaning = dict(r) if r else None
        if has_table(cur, "bd_epoch"):
            epochs = [dict(r) for r in cur.execute(
                "SELECT epoch_name, epoch_type, start_year, end_year, period_length, epoch_description FROM bd_epoch "
                "WHERE person_id_t=? ORDER BY start_year", (pid,))]
        meta = {k: p.get(k) for k in ("source", "match_confidence", "bd_person_id", "bd_unique_attribute", "year_source",
                                      "wikidata_qid", "name_ko_wikidata", "name_ko_catholic", "name_ko_protestant",
                                      "name_cpdv", "surname", "name") if k in p}
        if has_table(cur, "person_wikidata"):
            r = cur.execute("SELECT qid, wd_label_en, wd_desc, evidence, status, enwiki, kowiki FROM person_wikidata "
                            "WHERE person_id=?", (pid,)).fetchone()
            meta["wikidata"] = dict(r) if r else None

        vids = ids(p.get("verses"))
        co_places = co_mentions(cur, vids, "places", "places", PL_COLS)
        co_people = co_mentions(cur, vids, "people", "people", P_COLS, exclude=pid, top=20)
        verses = by_ids(cur, "verses", vids[:15], V_COLS)
        game = game_for_person(cur, pid)
        person_places, game_places = [], []
        if has_table(cur, "person_place"):  # 성경 구절 근거 인물-지명 (개역+WEB 교차검증)
            person_places = [dict(r) for r in cur.execute(
                "SELECT place_id, place_ko, place_en, kind, level, osis, refs, " + ("COALESCE(quote_krv, quote_cpdv) quote_krv" if has_col(cur, "person_place", "quote_cpdv") else "quote_krv") + ", method FROM person_place WHERE person_id=? "
                "ORDER BY CASE kind WHEN '출생' THEN 0 WHEN '출신' THEN 1 WHEN '거주' THEN 2 WHEN '통치' THEN 3 WHEN '사망' THEN 4 ELSE 5 END, place_ko", (pid,))]
        if "game_person_place" in game_tables(cur):  # 게임용 추정
            game_places = [dict(r) for r in cur.execute("SELECT place_id, place_ko, kind, level, basis, src FROM g.game_person_place WHERE person_id=?", (pid,))]
        if "game_person_attr" in game_tables(cur):  # 외부 자료(Wikidata·Easton·JE) 지파·세력·지역 — 게임용
            game_places += [{"attr": r["attr"], "place_id": r["place_id"], "place_ko": r["value_ko"], "kind": r["attr"], "basis": f'{r["ref"]} — {r["note"] or ""}', "src": r["src"]}
                            for r in cur.execute("SELECT * FROM g.game_person_attr WHERE person_id=?", (pid,))]

        return jsonify({
            "personPlaces": person_places, "gamePlaces": game_places,
            "person": {k: p.get(k) for k in ["id", "displayTitle", "name", "name_ko", "name_ko_source", "tribe_ko", "tribe_basis",
                                             "faction_ko", "faction_basis", "region_ko", "region_basis", "role_ko", "role_basis", "era_ko", "era_en", "tipnr_id",
                                             "bd_person_id", "wikidata_qid", "personID", "source",
                                             "tipnr_brief", "tipnr_desc", "heb_names", "strongs", "gender", "birthYear", "deathYear",
                                             "alsoCalled", "verseCount", "dictionaryText", "minYear", "maxYear", "name_ko_note"]},
            "josephus": josephus_for(cur, "person", pid),
            "dictSupp": dict_supp(cur, "person", pid), "items": items_for_person(cur, pid), "pharaohIds": pharaoh_ids(cur, pid),
            "kinship": kinship, "groups": groups, "events": events, "journey": journey, "routes": routes,
            "ext": ext, "labels": labels, "meaning": meaning, "jeMeaning": je_meaning, "epochs": epochs, "meta": meta,
            "ubsRoutes": ubs_routes(cur, pid),
            "coPlaces": co_places, "coPeople": co_people, "verses": verses, "verseTotal": len(vids),
            "game": game,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 장소 ─────────────────────────
@app.route("/api/place/<plid>")
def api_place(plid):
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM places WHERE id=?", (plid,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        pl = dict(row)
        events_here = sort_events(by_ids(cur, "events", list(dict.fromkeys(
            ids(pl.get("eventsHere")) + rel_sources(cur, "events", "locations", plid))), EV_COLS))
        born = sort_people(by_ids(cur, "people", ids(pl.get("peopleBorn")), P_COLS))
        died = sort_people(by_ids(cur, "people", ids(pl.get("peopleDied")), P_COLS))

        # 이 장소의 사건에 참여한 인물 (방문 인물)
        vis_ids = []
        for ev in events_here:
            r = cur.execute("SELECT participants FROM events WHERE id=?", (ev["id"],)).fetchone()
            vis_ids += ids(r["participants"]) if r else []
        visitors = sort_people(by_ids(cur, "people", list(dict.fromkeys(vis_ids)), P_COLS))

        vids = ids(pl.get("verses"))
        co_people = co_mentions(cur, vids, "people", "people", P_COLS, top=30)
        verses = by_ids(cur, "verses", vids[:15], V_COLS)

        parent = by_ids(cur, "places", ids(pl.get("partOf")), PL_COLS)
        parts = by_ids(cur, "places", ids(pl.get("parts")), PL_COLS)
        listed = by_ids(cur, "places", ids(pl.get("nearby")) or ids(pl.get("near")), PL_COLS)

        lat, lon = num(pl.get("latitude")), num(pl.get("longitude"))
        nearest = []
        if lat is not None and lon is not None:
            for r in cur.execute("SELECT id, displayTitle, featureType, latitude, longitude FROM places "
                                 "WHERE latitude IS NOT NULL AND latitude!='' AND id!=?", (plid,)):
                a, b = num(r["latitude"]), num(r["longitude"])
                if a is None or b is None:
                    continue
                d = haversine(lat, lon, a, b)
                nearest.append((d, dict(r)))
            nearest.sort(key=lambda x: x[0])
            nearest = [dict(x[1], km=round(x[0], 1)) for x in nearest[:10]]

        # OpenBible 위치 비정 후보 (place_identifications 표가 있는 DB만)
        candidates = []
        if cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='place_identifications'").fetchone():
            candidates = [dict(r) for r in cur.execute(
                "SELECT rank, description, class, types, lon, lat, lonlat_type, time_total, vote_count "
                "FROM place_identifications WHERE place_id=? ORDER BY rank", (plid,))]
        # Pleiades 고대어 이름 (place_ancient_names 표가 있는 DB만)
        ancient_names = []
        if cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='place_ancient_names'").fetchone():
            ancient_names = [dict(r) for r in cur.execute(
                "SELECT language, attested_form, romanized, certainty, year_after, year_before FROM place_ancient_names "
                "WHERE place_id=? ORDER BY CASE WHEN attested_form<>'' THEN 0 ELSE 1 END, language", (plid,))]

        # 🏛 명소: 이 지역(또는 이 명소 장소)에 있는 인공 고정 구조물 아이템 (item_landmark)
        landmarks = []
        if has_table(cur, "item_landmark"):
            landmarks = [dict(r) for r in cur.execute(
                "SELECT l.item_id, l.kind, l.movable, l.ref, l.verse_id, l.note, l.conf, l.place_id, l.landmark_place_id, k.name_ko, k.fate, "
                "lp.name_ko lm_ko, rp.name_ko rg_ko FROM item_landmark l JOIN key_items k ON k.item_id=l.item_id "
                "LEFT JOIN places lp ON lp.id=l.landmark_place_id LEFT JOIN places rp ON rp.id=l.place_id "
                "WHERE l.place_id=? OR l.landmark_place_id=? ORDER BY l.kind, k.name_ko", (plid, plid))]
        return jsonify({
            "landmarks": landmarks, "levite": levite_cities(cur, plid),
            "place": {k: pl.get(k) for k in ["id", "displayTitle", "name_ko", "name_ko_source", "featureType", "featureSubType", "latitude",
                                              "longitude", "comment", "otherNames", "aliases", "kjvName", "esvName",
                                              "dictionaryText", "verseCount", "ob_id", "ob_types", "wikidata_qid",
                                              "loc_confidence", "loc_confidence_ko", "is_location_certain",
                                              "ob_thumb_credit", "ob_thumb_credit_url", "pleiadesUri",
                                              "pleiades_title", "pleiades_desc", "pleiades_types", "attested_from", "attested_to",
                                              "pleiades_precision"]},
            "candidates": candidates, "ancientNames": ancient_names, "dictSupp": dict_supp(cur, "place", plid),
            "josephus": josephus_for(cur, "place", plid),
            "jeMeaning": je_meaning_of(cur, "place", plid),
            "eventsHere": events_here, "peopleBorn": born, "peopleDied": died, "visitors": visitors,
            "coPeople": co_people, "partOf": parent, "parts": parts, "nearby": listed, "nearest": nearest,
            "verses": verses, "verseTotal": len(vids),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 사건 ─────────────────────────
@app.route("/api/event/<eid>")
def api_event(eid):
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        ev = dict(row)
        participants = sort_people(by_ids(cur, "people", ids(ev.get("participants")), P_COLS))
        part_ids = {x["id"] for x in participants}
        v_people = [x for x in sort_people(by_ids(cur, "people", ids(ev.get("people__from_verses_")), P_COLS))
                    if x["id"] not in part_ids]
        locs = by_ids(cur, "places", ids(ev.get("locations")), PL_COLS)
        loc_ids = {x["id"] for x in locs}
        v_places = [x for x in by_ids(cur, "places", ids(ev.get("places__from_verses_")), PL_COLS)
                    if x["id"] not in loc_ids]
        pred = by_ids(cur, "events", ids(ev.get("predecessor")), EV_COLS)
        succ = sort_events(by_ids(cur, "events", rel_sources(cur, "events", "predecessor", eid), EV_COLS))
        parent = by_ids(cur, "events", ids(ev.get("partOf")), EV_COLS)
        children = sort_events(by_ids(cur, "events", rel_sources(cur, "events", "partOf", eid), EV_COLS))
        groups = by_ids(cur, "people_groups", ids(ev.get("groups")), ["id", "groupName"])
        vids = ids(ev.get("verses"))
        verses = by_ids(cur, "verses", vids[:20], V_COLS)
        return jsonify({
            "event": dict({k: ev.get(k) for k in ["id", "title", "startDate", "duration", "notes", "lag", "lagType"]},
                          title_ko=ev_index(cur).get(ev.get("id"), {}).get("title_ko", "")),
            "participants": participants, "versePeople": v_people, "locations": locs, "versePlaces": v_places,
            "predecessor": pred, "successors": succ, "partOf": parent, "subEvents": children, "groups": groups,
            "verses": verses, "verseTotal": len(vids),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 집단(지파 등) ─────────────────────────
@app.route("/api/group/<gid>")
def api_group(gid):
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM people_groups WHERE id=?", (gid,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        g = dict(row)
        member_ids = list(dict.fromkeys(ids(g.get("members")) + rel_sources(cur, "people", "memberOf", gid)))
        members = sort_people(by_ids(cur, "people", member_ids, P_COLS))
        ev_ids = list(dict.fromkeys(ids(g.get("events")) + rel_sources(cur, "events", "groups", gid)))
        events = sort_events(by_ids(cur, "events", ev_ids, EV_COLS))
        parent = by_ids(cur, "people_groups", ids(g.get("partOf")), ["id", "groupName"])
        return jsonify({"group": {"id": gid, "groupName": g.get("groupName"), "name_ko": group_ko(g.get("groupName"))}, "members": members,
                        "events": events, "partOf": parent})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 족속·지파 (기존 DB 자료를 모아 설명) ─────────────────────────
_TRIBES = None
TRIBE_EXTRA = ["에브라임", "므낫세"]  # 요셉 지파의 두 갈래


def _strip_par(s):
    return re.sub(r"\(.*?\)", "", s or "").strip()


def tribe_catalog(cur):
    """족속·지파 목록: 지파(tribe_ko) · 세력(faction_ko) · 시조(founder_ko) · 집단(people_groups) 이름을 모아 한 이름으로 묶는다."""
    global _TRIBES
    if _TRIBES is not None:
        return _TRIBES
    cat = {}

    def add(key, kind):
        key = _strip_par(key)
        if not key or any(w in key for w in ("왕국", "왕가", "왕조", "왕족")):
            return
        e = cat.setdefault(key, {"key": key, "kind": kind})
        if kind == "지파":
            e["kind"] = "지파"

    for v in list(TRIBE_KO.values()) + TRIBE_EXTRA:
        add(v, "지파")
    for (t,) in cur.execute("SELECT DISTINCT tribe_ko FROM people WHERE tribe_ko IS NOT NULL"):
        m = re.match(r"^(.+?)\s*(지파|족속)", t)
        if m:
            add(m.group(1), "지파" if m.group(2) == "지파" else "족속")
        elif t in ("아브라함족",):
            add(t, "족속")
    for (f,) in cur.execute("SELECT DISTINCT faction_ko FROM people WHERE faction_ko IS NOT NULL"):
        for part in re.split(r"[·→]", f):
            add(part, "족속")
    for (f,) in cur.execute("SELECT DISTINCT founder_ko FROM people WHERE founder_ko IS NOT NULL"):
        m = re.match(r"^(.+?)\s*(족속|지파)", _strip_par(f))
        if m:
            add(m.group(1), "지파" if m.group(2) == "지파" else "족속")
    for (g,) in cur.execute("SELECT groupName FROM people_groups"):
        ko = group_ko(g)
        m = re.match(r"^(.+?)\s*(족속|지파)$", ko or "")
        if m:
            add(m.group(1), "지파" if m.group(2) == "지파" else "족속")
    _TRIBES = cat
    return cat


def tribe_members(cur, key):
    """족속 이름으로 인물 모으기: 지파·족속 칸, 세력 칸(· → 로 나뉜 낱말), 시조, people_groups 구성원"""
    out, why = {}, {}

    def put(pid, w):
        out.setdefault(pid, None)
        why.setdefault(pid, set()).add(w)

    for pid, t, f, fd in cur.execute("SELECT id, tribe_ko, faction_ko, founder_ko FROM people "
                                     "WHERE tribe_ko LIKE ? OR faction_ko LIKE ? OR founder_ko LIKE ?",
                                     (f"%{key}%", f"%{key}%", f"%{key}%")):
        if t and re.match(rf"^{re.escape(key)}\s*(지파|족속)", _strip_par(t)) or t == key:
            put(pid, "지파·족속")
        if f and any(_strip_par(p) == key for p in re.split(r"[·→]", f)):
            put(pid, "세력")
        if fd and re.match(rf"^{re.escape(key)}\s*(족속|지파)", _strip_par(fd)):
            put(pid, "시조")
    gids = [r[0] for r in cur.execute("SELECT id, groupName FROM people_groups") if re.match(rf"^{re.escape(key)}\s*(족속|지파)$", group_ko(r[1]) or "")]
    for gid in gids:
        g = cur.execute("SELECT members FROM people_groups WHERE id=?", (gid,)).fetchone()
        for pid in ids(g[0]) + rel_sources(cur, "people", "memberOf", gid):
            put(pid, "집단")
    return why, gids


OB_GEO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "@geo", "ob")  # OpenBible.info 기하 파일 (CC BY 4.0)


@app.route("/api/geo/<fname>")
def api_geo(fname):
    """OpenBible.info 장소 기하(GeoJSON) — @geo/ob 에 내려받아 둔 파일만"""
    if not re.fullmatch(r"[a-f0-9]{7}\.geojson", fname):
        return jsonify({"error": "bad name"}), 400
    p = os.path.join(OB_GEO_DIR, fname)
    if not os.path.exists(p):
        return jsonify({"error": "Not found"}), 404
    with open(p, encoding="utf-8") as f:
        return Response(f.read(), mimetype="application/geo+json")


def game_territory(cur, key=None):
    """🎲 게임 DB 12지파 추정 영역 (수 13–19 지명 좌표의 볼록 껍질 — 성경 본문 경계 아님). key 없으면 전체"""
    if "game_tribe_territory" not in game_tables(cur):
        return None if key else []
    q = "SELECT game_tribe, game_geojson, game_n_points, game_place_ids, game_excluded, game_refs, game_note, game_method FROM g.game_tribe_territory"
    rows = cur.execute(q + (" WHERE game_tribe=?" if key else ""), ((key,) if key else ())).fetchall()
    out = [{"tribe": r[0], "geojson": json.loads(r[1]), "n": r[2], "used": json.loads(r[3] or "[]"), "excluded": json.loads(r[4] or "[]"),
            "refs": r[5], "note": r[6], "method": r[7]} for r in rows]
    return (out[0] if out else None) if key else out


def levite_cities(cur, place_id=None):
    """레위 성읍 48 · 도피성 6 (levite_city — 수 21장, 수 20:7–8)"""
    if not has_table(cur, "levite_city"):
        return []
    q = ("SELECT l.*, p.latitude, p.longitude, p.displayTitle FROM levite_city l LEFT JOIN places p ON p.id=l.place_id"
         + (" WHERE l.place_id=?" if place_id else "") + " ORDER BY l.seq")
    return [dict(r) for r in cur.execute(q, (place_id,) if place_id else ()).fetchall()]


def group_relations(cur, key=None):
    """지파·민족·족속 사이 세력 관계 (group_relation — 근거 절 포함)"""
    if not has_table(cur, "group_relation"):
        return []
    q = "SELECT g.*, COALESCE(v.text_krv, v.text_cpdv) quote FROM group_relation g LEFT JOIN verses v ON v.id=g.verse_id" + (" WHERE g.a=? OR g.b=?" if key else "") + " ORDER BY g.id"
    return [dict(r) for r in cur.execute(q, (key, key) if key else ()).fetchall()]


@app.route("/api/group_relations")
def api_group_relations():
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        lv = tribe_levels(cur)
        rel = group_relations(cur)
        nodes = sorted({x for r in rel for x in (r["a"], r["b"])})
        return jsonify({"relations": rel, "nodes": [{"key": k, "level": (lv.get(k) or {}).get("level")} for k in nodes]})
    finally:
        if conn:
            conn.close()


@app.route("/api/ranks")
def api_ranks():
    """시대별·문화별 직급 체계 (rank_title) + 인물 직책(role_ko)이 같은 인물"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "rank_title"):
            return jsonify({"error": "직급 표가 없습니다 (ref/culture/build_culture.py 실행 필요)"}), 404
        idx = {}
        for pid, nk, dt, rk, vc in cur.execute("SELECT id, name_ko, displayTitle, role_ko, verseCount FROM people WHERE role_ko IS NOT NULL"):
            for t in {x.strip() for x in re.split(r"[,·/]", rk) if x.strip()}:
                idx.setdefault(t, []).append((int(vc or 0), pid, nk or dt))
        rows = [dict(r) for r in cur.execute("SELECT * FROM rank_title ORDER BY era_order, id")]
        for r in rows:
            ppl = {p[1]: p for t in json.loads(r["role_match"] or "[]") for p in idx.get(t, [])}
            top = sorted(ppl.values(), reverse=True)
            r["n_people"], r["people"] = len(top), [{"id": p[1], "name": p[2]} for p in top[:8]]
        return jsonify(rows)
    finally:
        if conn:
            conn.close()


@app.route("/api/feasts")
def api_feasts():
    """절기(feast) · 히브리력 달(hebrew_month) · 관련 613 계명"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "feast"):
            return jsonify({"error": "절기 표가 없습니다 (ref/culture/build_culture.py 실행 필요)"}), 404
        F = [dict(r) for r in cur.execute("SELECT * FROM feast ORDER BY seq")]
        mids = sorted({m for f in F for m in json.loads(f["mitzvot"] or "[]")})
        mz = {r[0]: dict(r) for r in cur.execute(f"SELECT id, kind, num_label, text_ko, text_en FROM law_mitzvot WHERE id IN ({','.join('?' * len(mids))})", mids)} if mids else {}
        osis = sorted({re.sub(r"-\d+$", "", r) for f in F for r in json.loads(f["refs"] or "[]")})
        vid = {r[0]: r[1] for r in cur.execute(f"SELECT osisRef, id FROM verses WHERE osisRef IN ({','.join('?' * len(osis))})", osis)} if osis else {}
        return jsonify({"feasts": F, "months": [dict(r) for r in cur.execute("SELECT * FROM hebrew_month ORDER BY num")], "mitzvot": mz, "vid": vid})
    finally:
        if conn:
            conn.close()


@app.route("/api/itemgroups")
def api_itemgroups():
    """아이템 묶음 목록: 제단(item_group) + 명소 종류(item_landmark.kind)별 개수"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        out = []
        if has_table(cur, "item_group"):
            out += [{"grp": r[0], "n": r[1], "type": "명소"} for r in cur.execute("SELECT grp, COUNT(*) FROM item_group GROUP BY grp")]
        if has_table(cur, "item_landmark"):
            out += [{"grp": r[0], "n": r[1], "type": "명소"} for r in cur.execute("SELECT kind, COUNT(DISTINCT item_id) FROM item_landmark WHERE kind!='제단' GROUP BY kind ORDER BY 2 DESC")]
        if has_table(cur, "key_items"):  # DB의 모든 아이템 — 분류(category)별
            out += [{"grp": "분류:" + r[0], "n": r[1], "type": "분류"} for r in cur.execute("SELECT category, COUNT(*) FROM key_items GROUP BY category ORDER BY 2 DESC")]
        return jsonify(out)
    finally:
        if conn:
            conn.close()


@app.route("/api/itemgroup/<path:grp>")
def api_itemgroup(grp):
    """한 묶음의 아이템 — 하위 갈래·섬긴 대상·위치(좌표)·근거 절"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if grp.startswith("분류:") or grp == "아이템 전체":  # DB의 모든 아이템 — 분류·세부분류별
            cat = grp[3:]
            items = [dict(r) for r in cur.execute(
                "SELECT k.item_id, " + ("k.category||' › '||COALESCE(k.subcategory,'')" if grp == "아이템 전체" else "COALESCE(k.subcategory,'기타')") +
                " sub, g.deity, g.side, g.note, k.name_ko, k.name_en, k.description, k.fate, k.first_ref, k.place_id "
                "FROM key_items k LEFT JOIN item_group g ON g.item_id=k.item_id " + ("" if grp == "아이템 전체" else "WHERE k.category=? ") +
                "ORDER BY sub, k.name_ko", () if grp == "아이템 전체" else (cat,))]
        elif grp == "전체":  # 명소 전체 — 종류(kind)별로 묶음
            items = [dict(r) for r in cur.execute(
                "SELECT l.item_id, MIN(l.kind) sub, g.deity, g.side, g.note, k.name_ko, k.name_en, k.description, k.fate, k.first_ref "
                "FROM item_landmark l JOIN key_items k ON k.item_id=l.item_id LEFT JOIN item_group g ON g.item_id=l.item_id "
                "GROUP BY l.item_id ORDER BY sub, k.name_ko")] if has_table(cur, "item_landmark") else []
        elif has_table(cur, "item_group") and cur.execute("SELECT 1 FROM item_group WHERE grp=?", (grp,)).fetchone():
            items = [dict(r) for r in cur.execute(
                "SELECT g.item_id, g.sub, g.deity, g.side, g.note, k.name_ko, k.name_en, k.description, k.fate, k.first_ref "
                "FROM item_group g JOIN key_items k ON k.item_id=g.item_id WHERE g.grp=? ORDER BY g.sort", (grp,))]
        else:
            items = [dict(r) for r in cur.execute(
                "SELECT DISTINCT l.item_id, k.subcategory sub, NULL deity, NULL side, NULL note, k.name_ko, k.name_en, k.description, k.fate, k.first_ref "
                "FROM item_landmark l JOIN key_items k ON k.item_id=l.item_id WHERE l.kind=? ORDER BY k.subcategory, k.name_ko", (grp,))]
        for it in items:
            it["places"] = [dict(r) for r in cur.execute(
                "SELECT l.place_id, p.name_ko, p.displayTitle, p.latitude, p.longitude, l.landmark_place_id, lp.name_ko lm_ko, l.ref, l.verse_id, l.note, l.conf, l.movable "
                "FROM item_landmark l LEFT JOIN places p ON p.id=l.place_id LEFT JOIN places lp ON lp.id=l.landmark_place_id WHERE l.item_id=? ORDER BY l.seq",
                (it["item_id"],))] if has_table(cur, "item_landmark") else []
            if not it["places"]:  # 명소가 아닌 아이템 — 아이템의 장소 + 주인·이동 기록의 장소
                pids = list(dict.fromkeys([p for p in [it.get("place_id")] if p] +
                                          [r[0] for r in cur.execute("SELECT place_id FROM item_ownership WHERE item_id=? AND place_id IS NOT NULL ORDER BY seq", (it["item_id"],))]))
                it["places"] = [dict(r, place_id=r["id"]) for r in (cur.execute(
                    f"SELECT id, name_ko, displayTitle, latitude, longitude FROM places WHERE id IN ({','.join('?' * len(pids))})", pids).fetchall() if pids else [])]
            fr = re.sub(r"-\d+$", "", it["first_ref"] or "")
            r = cur.execute("SELECT id FROM verses WHERE osisRef=?", (fr,)).fetchone()
            it["verse_id"] = r[0] if r else None
        return jsonify({"grp": grp, "items": items})
    finally:
        if conn:
            conn.close()


@app.route("/api/law")
def api_law():
    """율법·계명: 율법 요약(law_summary) · 십계명(ten_commandments) · 613 계명(law_mitzvot) — 영문·한글"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "law_mitzvot"):
            return jsonify({"error": "율법 표가 없습니다 (ref/law/build_law.py 실행 필요)"}), 404
        mz = [dict(r) for r in cur.execute("SELECT * FROM law_mitzvot ORDER BY kind DESC, num_from")]
        osis = sorted({o for m in mz for o in json.loads(m["refs"] or "[]")})
        vid = {}
        for i in range(0, len(osis), 500):
            part = osis[i:i + 500]
            vid.update({r[0]: r[1] for r in cur.execute(f"SELECT osisRef, id FROM verses WHERE osisRef IN ({','.join('?' * len(part))})", part)})
        return jsonify({"summary": [dict(r) for r in cur.execute("SELECT * FROM law_summary ORDER BY seq")],
                        "ten": [dict(r) for r in cur.execute("SELECT * FROM ten_commandments ORDER BY num")], "mitzvot": mz, "vid": vid})
    finally:
        if conn:
            conn.close()


@app.route("/api/levite_cities")
def api_levite_cities():
    conn = None
    try:
        conn = get_db()
        return jsonify(levite_cities(conn.cursor()))
    finally:
        if conn:
            conn.close()


@app.route("/api/tribe_territories")
def api_tribe_territories():
    conn = None
    try:
        conn = get_db()
        return jsonify(game_territory(conn.cursor()))
    finally:
        if conn:
            conn.close()


def tribe_levels(cur):
    """tribe_level 표 (민족 › 지파 › 족속 단계 · 상위 집단 · 근거 절) — 표가 없으면 빈 dict"""
    if not has_table(cur, "tribe_level"):
        return {}
    return {r["key"]: dict(r) for r in cur.execute("SELECT * FROM tribe_level")}


@app.route("/api/tribes")
def api_tribes():
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        cat = tribe_catalog(cur)
        lv = tribe_levels(cur)
        rows = []
        for k, e in cat.items():
            why, gids = tribe_members(cur, k)
            x = lv.get(k, {})
            rows.append({"key": k, "kind": e["kind"], "n": len(why), "groups": len(gids),
                         "level": x.get("level"), "parent": x.get("parent"), "lineage": x.get("lineage")})
        rows.sort(key=lambda x: (x["kind"] != "지파", -x["n"], x["key"]))
        return jsonify(rows)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/tribe/<path:key>")
def api_tribe(key):
    """족속·지파 1개 설명: 시조 · 이름 뜻 · Nave 주제 · Easton 사전 · TIPNR 설명 · 땅 · 구성원(왕·선지자 표시) · 사는 곳 · 본문 구절"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        cat = tribe_catalog(cur)
        if key not in cat:
            return jsonify({"error": "Not found"}), 404
        kind = cat[key]["kind"]
        why, gids = tribe_members(cur, key)
        mem = by_ids(cur, "people", list(why), P_COLS + ["role_ko", "founder_ko", "tribe_ko", "faction_ko", "region_ko"])
        kings = {r[0] for r in cur.execute("SELECT person_id FROM israel_kings")} if has_table(cur, "israel_kings") else set()
        for m in mem:
            m["why"] = sorted(why.get(m["id"], []))
            toks = [t.strip() for t in re.split(r"[,·/]", m.get("role_ko") or "") if t.strip()]
            m["kp"] = ("K" if m["id"] in kings or any(t == "왕" or t.endswith(" 왕") or t == "여왕" or t.startswith("분봉왕") for t in toks) else "") + \
                      ("P" if any(t in ("선지자", "여선지자", "선견자") for t in toks) else "")
        mem = sort_people(mem)
        founders = [m for m in mem if "시조" in m["why"]]
        # 시조 이름 뜻
        meanings = []
        for f in founders:
            nm_ = cur.execute("SELECT name FROM people WHERE id=?", (f["id"],)).fetchone()[0]
            r = cur.execute("SELECT meaning FROM name_meaning WHERE name=? OR name_key=?", (nm_, (nm_ or "").lower())).fetchone()
            if r:
                meanings.append({"name": f.get("name_ko") or nm_, "meaning": r[0]})
        # 집단(people_groups) · TIPNR 설명
        groups = [dict(r) for r in cur.execute(f"SELECT id, groupName, tipnr_desc FROM people_groups WHERE id IN ({','.join('?' * len(gids))})", gids)] if gids else []
        for g in groups:
            g["name_ko"] = group_ko(g["groupName"])
        # 땅 (같은 한글 이름의 장소)
        lands = [dict(r) for r in cur.execute("SELECT id, displayTitle, name_ko, featureType FROM places WHERE name_ko=? OR name_ko=?",
                                              (key, key + " 땅"))]
        # Nave's 주제
        subj = [key, key + " 족속", key + " 사람", key + " 자손", key + " 지파", key + "인", key + " 땅", key + " 사람들"]
        topics = [dict(r) for r in cur.execute(f"SELECT topic_id, subject, subject_ko, verse_count FROM topics WHERE subject_ko IN ({','.join('?' * len(subj))}) "
                                               "ORDER BY verse_count DESC", subj)] if has_table(cur, "topics") else []
        for t in topics:
            t["entries"] = [dict(r) for r in cur.execute("SELECT text, refs, depth FROM topic_entries WHERE topic_id=? AND depth<=1 "
                                                         "ORDER BY entry_id LIMIT 40", (t["topic_id"],))]
        # Easton 사전: 집단 영문명·장소 영문명·Nave 주제 영문명으로 찾음
        cand = set()
        for g in groups:
            n = g["groupName"].replace("Tribe of ", "")
            cand |= {n, n + "s", n + "ites"}
        for l in lands:
            cand.add(l["displayTitle"])
        for t in topics:
            cand.add(t["subject"].title())
        for f in founders:
            cand.add(f["displayTitle"])
        easton = []
        if cand:
            lc = [c_.lower() for c_ in cand if c_]
            seen = set()
            for r in cur.execute(f"SELECT termLabel, dictText FROM easton WHERE lower(termLabel) IN ({','.join('?' * len(lc))})", lc):
                if r[1] and r[1] not in seen and len(easton) < 6:
                    seen.add(r[1])
                    easton.append({"term": r[0], "text": re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", r[1])})
        # 사는 곳 (구성원의 출신·거주·통치·출생 지명)
        places = []
        if why and has_table(cur, "person_place"):
            ph = ",".join("?" * len(why))
            places = [dict(r) for r in cur.execute(
                f"SELECT place_id id, place_ko name_ko, place_en displayTitle, kind, COUNT(*) n FROM person_place WHERE person_id IN ({ph}) "
                f"AND kind IN ('출신','거주','통치','출생') GROUP BY place_id, kind ORDER BY n DESC LIMIT 20", list(why))]
        # 본문 구절: 'OO 족속/사람/자손/지파/백성' 이 나오는 절 (개역)
        pats = [f"%{key} {w}%" for w in ("족속", "사람", "자손", "지파", "백성", "왕")]
        vw = " OR ".join(["text_krv LIKE ?"] * len(pats))
        vcount = cur.execute(f"SELECT COUNT(*) FROM verses WHERE {vw}", pats).fetchone()[0]
        verses = [dict(r) for r in cur.execute(f"SELECT id, osisRef, text_krv FROM verses WHERE {vw} LIMIT 15", pats)]
        # 단계(민족›지파›족속) · 상위 사슬 · 하위 집단 · 중심 도시 (tribe_level / tribe_center — 본문 근거 절 포함)
        lv = tribe_levels(cur)
        vtxt = lambda r: cur.execute("SELECT id, text_krv FROM verses WHERE osisRef=?", (r,)).fetchone() if r else None
        level = dict(lv[key]) if key in lv else None
        if level and level.get("ref"):
            v = vtxt(level["ref"])
            level["vid"], level["quote"] = (v[0], v[1]) if v else (None, None)
        chain, p = [], (lv.get(key) or {}).get("parent")
        while p and p not in chain:
            chain.insert(0, {"key": p, "level": (lv.get(p) or {}).get("level")})
            p = (lv.get(p) or {}).get("parent")
        children = sorted([{"key": k, "level": x["level"]} for k, x in lv.items() if x["parent"] == key], key=lambda x: x["key"])
        centers = []
        if has_table(cur, "tribe_center"):
            for r in cur.execute("SELECT c.*, p.latitude, p.longitude, p.displayTitle FROM tribe_center c LEFT JOIN places p ON p.id=c.place_id WHERE c.key=?", (key,)).fetchall():
                d_ = dict(r)
                v = vtxt(d_["ref"])
                d_["vid"], d_["quote"] = (v[0], v[1]) if v else (None, None)
                centers.append(d_)
        # 지도용 좌표: 같은 이름의 땅 · 구성원이 살던 곳
        geo = {}
        ids_ = [l["id"] for l in lands] + [p_["id"] for p_ in places]
        if ids_:
            geo = {r[0]: (r[1], r[2]) for r in cur.execute(f"SELECT id, latitude, longitude FROM places WHERE id IN ({','.join('?' * len(ids_))})", ids_)}
        for x in lands + places:
            x["latitude"], x["longitude"] = geo.get(x["id"], (None, None))
        # 영역 다각형: 같은 이름의 땅 + 중심 도시의 OpenBible 기하 파일 (내려받아 둔 것만)
        shapes = []
        for pid in dict.fromkeys([l["id"] for l in lands] + [c_["place_id"] for c_ in centers]):
            r = cur.execute("SELECT ob_geojson_file, name_ko, displayTitle FROM places WHERE id=?", (pid,)).fetchone()
            if r and r[0] and os.path.exists(os.path.join(OB_GEO_DIR, r[0])) and r[0] not in [s["file"] for s in shapes]:
                shapes.append({"file": r[0], "place_id": pid, "name_ko": r[1], "displayTitle": r[2]})
        return jsonify({"key": key, "kind": kind, "founders": founders, "meanings": meanings, "groups": groups, "lands": lands,
                        "topics": topics, "easton": easton, "members": mem, "places": places, "vcount": vcount, "verses": verses,
                        "level": level, "chain": chain, "children": children, "centers": centers, "shapes": shapes,
                        "territory": game_territory(cur, key), "levite": levite_cities(cur) if key == "레위" else [], "relations": group_relations(cur, key)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 구절 ─────────────────────────
@app.route("/api/verse/<vid>")
def api_verse(vid):
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM verses WHERE id=?", (vid,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        v = dict(row)
        evs = sort_events(by_ids(cur, "events", ids(v.get("event")), EV_COLS))
        topics = []
        if cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='topics'").fetchone():
            tmap = {}
            for r in cur.execute("SELECT t.topic_id, t.subject, t.subject_ko, e.text FROM topic_verses tv "
                                 "JOIN topics t ON t.topic_id=tv.topic_id JOIN topic_entries e ON e.entry_id=tv.entry_id "
                                 "WHERE tv.verse_id=? ORDER BY t.subject", (vid,)):
                x = tmap.setdefault(r["topic_id"], {"topic_id": r["topic_id"], "subject": r["subject"], "subject_ko": r["subject_ko"], "notes": []})
                if r["text"] and r["text"] not in x["notes"]:
                    x["notes"].append(r["text"])
            topics = list(tmap.values())
        items = []
        if has_table(cur, "key_items"):
            items = [dict(r) for r in cur.execute("SELECT k.item_id id, k.name_ko, k.category FROM item_verses iv JOIN key_items k "
                                                  "ON k.item_id=iv.item_id WHERE iv.verse_id=? ORDER BY k.category, k.name_ko", (vid,))]
        return jsonify({
            "topics": topics, "items": items,
            "verse": {k: v.get(k) for k in ["id", "osisRef", "verseText", "yearNum", "text_krv", "text_openkr", "text_web", "text_cpdv", "ref_cpdv"]},
            "people": sort_people(by_ids(cur, "people", ids(v.get("people")), P_COLS)),
            "places": by_ids(cur, "places", ids(v.get("places")), PL_COLS),
            "events": evs,
            "groups": by_ids(cur, "people_groups", ids(v.get("peopleGroups")), ["id", "groupName"]),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/egyptlist")
def api_egyptlist():
    """이집트 왕조 전체 목록(정리된 왕위 순서) + 성경 인물 동일시"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "egypt_succession"):
            return jsonify([])
        ident = {}
        for r in cur.execute("SELECT i.ruler_qid, i.person_id, i.confidence, p.name_ko FROM pharaoh_identification i LEFT JOIN people p ON p.id=i.person_id"):
            ident.setdefault(r["ruler_qid"], []).append(dict(person_id=r["person_id"], name_ko=r["name_ko"], confidence=r["confidence"]))
        sim = {}
        for r in cur.execute("SELECT * FROM egypt_simultaneous"):
            sim[r["qid_a"]] = sim.get(r["qid_a"], 0) + 1
            sim[r["qid_b"]] = sim.get(r["qid_b"], 0) + 1
        out = {}
        for r in cur.execute("SELECT * FROM egypt_succession ORDER BY dynasty, seq"):
            b = out.setdefault(r["dynasty"], dict(dynasty=r["dynasty"], dynasty_ko=r["dynasty_ko"], rulers=[]))
            b["rulers"].append(dict(r, ids=ident.get(r["qid"], []), sim=sim.get(r["qid"], 0)))
        return jsonify(list(out.values()))
    finally:
        if conn:
            conn.close()


@app.route("/api/egypt/<path:qid>")
def api_egypt(qid):
    """이집트 왕 1명 기준: 가족(Wikidata), 해당 왕조와 앞뒤 왕조의 왕위 순서(관례 연대), 동시 재위, 성경 인물 동일시"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "egypt_succession"):
            return jsonify({"error": "Not found"}), 404
        me = cur.execute("SELECT * FROM egypt_succession WHERE qid=?", (qid,)).fetchone()
        info = cur.execute("SELECT * FROM egypt_rulers WHERE qid=?", (qid,)).fetchone()
        if not me and not info:
            return jsonify({"error": "Not found"}), 404
        dyns = [r[0] for r in cur.execute("SELECT DISTINCT dynasty FROM egypt_succession ORDER BY dynasty")]
        d0 = me["dynasty"] if me else (info["dynasty"] if info else None)
        show = [d for d in dyns if d0 is not None and abs(dyns.index(d) - dyns.index(d0)) <= 1] if d0 in dyns else dyns
        ident = {}
        for r in cur.execute("SELECT i.*, p.name_ko p_ko FROM pharaoh_identification i LEFT JOIN people p ON p.id=i.person_id"):
            ident.setdefault(r["ruler_qid"], []).append(dict(person_id=r["person_id"], name_ko=r["p_ko"], confidence=r["confidence"],
                                                             note=r["note"], contemporaries=r["contemporaries"]))
        sim = {}
        for r in cur.execute("SELECT * FROM egypt_simultaneous"):
            sim.setdefault(r["qid_a"], []).append(dict(qid=r["qid_b"], note=r["note"]))
            sim.setdefault(r["qid_b"], []).append(dict(qid=r["qid_a"], note=r["note"]))
        blocks = []
        for d in show:
            rulers = [dict(r) for r in cur.execute("SELECT * FROM egypt_succession WHERE dynasty=? ORDER BY seq", (d,))]
            for x in rulers:
                x["ids"] = ident.get(x["qid"], [])
                x["sim"] = sim.get(x["qid"], [])
            blocks.append(dict(dynasty=d, dynasty_ko=rulers[0]["dynasty_ko"] if rulers else "", rulers=rulers))
        names = {r["qid"]: r["name_ko"] for r in cur.execute("SELECT qid, name_ko FROM egypt_succession")}
        fam = [dict(r, is_ruler=r["other_qid"] in names, name=names.get(r["other_qid"]) or r["other_ko"] or r["other_en"])
               for r in cur.execute("SELECT * FROM egypt_ruler_links WHERE qid=? AND rel IN ('father','mother','spouse','child','sibling')", (qid,))]
        myids = ident.get(qid, [])
        return jsonify({"ruler": dict(info) if info else {}, "succ": dict(me) if me else {}, "ids": myids,
                        "certain": any(x["confidence"] == "확실" for x in myids), "family": fam, "blocks": blocks, "names": names})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/items")
def api_items():
    """아이템 전체 목록(검토용): 제작자·주인 이동 요약·구절 수"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "key_items"):
            return jsonify([])
        mk, ch, vc = {}, {}, {}
        for r in cur.execute("SELECT m.item_id, COALESCE(p.name_ko, m.name_ko) n, m.role FROM item_makers m LEFT JOIN people p ON p.id=m.person_id ORDER BY m.item_id, m.seq"):
            mk.setdefault(r["item_id"], []).append(f'{r["n"]}({r["role"]})' if r["role"] else r["n"])
        for r in cur.execute("SELECT item_id, how, holder_ko, ref FROM item_ownership ORDER BY item_id, seq"):
            ch.setdefault(r["item_id"], []).append(f'{r["how"]}: {r["holder_ko"]}' + (f' [{r["ref"]}]' if r["ref"] else ''))
        for r in cur.execute("SELECT item_id, COUNT(*) n FROM item_verses GROUP BY item_id"):
            vc[r["item_id"]] = r["n"]
        wd = {}
        if has_table(cur, "item_wikidata"):
            wd = {r["item_id"]: dict(qid=r["qid"], status=r["status"], label=r["label_en"]) for r in cur.execute("SELECT * FROM item_wikidata")}
        out = []
        for r in cur.execute("SELECT item_id, name_ko, name_en, category, subcategory, origin_type, origin_note, fate, strong, first_ref, confidence, batch "
                             "FROM key_items ORDER BY category, subcategory, name_ko"):
            d = dict(r)
            d.update(makers=mk.get(r["item_id"], []), chain=ch.get(r["item_id"], []), verses=vc.get(r["item_id"], 0), wd=wd.get(r["item_id"]))
            out.append(d)
        return jsonify(out)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/item/<path:iid>")
def api_item(iid):
    """성경 아이템: 제작자, 주인·이동(양도) 기록, 등장 구절"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "key_items"):
            return jsonify({"error": "Not found"}), 404
        it = cur.execute("SELECT k.*, p.displayTitle place_title, p.name_ko place_ko FROM key_items k LEFT JOIN places p ON p.id=k.place_id "
                         "WHERE k.item_id=?", (iid,)).fetchone()
        if not it:
            return jsonify({"error": "Not found"}), 404
        makers = [dict(r) for r in cur.execute(
            "SELECT m.seq, m.name_ko, m.role, m.ref, m.verse_id, m.person_id, p.name_ko p_ko, p.displayTitle p_en FROM item_makers m "
            "LEFT JOIN people p ON p.id=m.person_id WHERE m.item_id=? ORDER BY m.seq", (iid,))]
        chain = [dict(r) for r in cur.execute(
            "SELECT o.seq, o.holder_ko, o.how, o.ref, o.verse_id, o.person_id, p.name_ko p_ko, o.place_id, pl.name_ko pl_ko, pl.displayTitle pl_en "
            "FROM item_ownership o LEFT JOIN people p ON p.id=o.person_id LEFT JOIN places pl ON pl.id=o.place_id WHERE o.item_id=? ORDER BY o.seq", (iid,))]
        verses = [dict(r) for r in cur.execute(
            "SELECT v.id, v.osisRef FROM item_verses iv JOIN verses v ON v.id=iv.verse_id WHERE iv.item_id=? ORDER BY v.rowid", (iid,))]
        wd = None
        if has_table(cur, "item_wikidata"):
            r = cur.execute("SELECT qid, label_en, label_ko, description, status FROM item_wikidata WHERE item_id=?", (iid,)).fetchone()
            wd = dict(r) if r else None
        landmarks = [dict(r) for r in cur.execute(
            "SELECT l.seq, l.kind, l.movable, l.ref, l.verse_id, l.note, l.conf, l.place_id, rp.name_ko rg_ko, rp.displayTitle rg_en, "
            "l.landmark_place_id, lp.name_ko lm_ko, lp.displayTitle lm_en FROM item_landmark l LEFT JOIN places rp ON rp.id=l.place_id "
            "LEFT JOIN places lp ON lp.id=l.landmark_place_id WHERE l.item_id=? ORDER BY l.seq", (iid,))] if has_table(cur, "item_landmark") else []
        return jsonify({"item": dict(it), "makers": makers, "chain": chain, "verses": verses, "wikidata": wd,
                        "dictSupp": dict_supp(cur, "item", iid), "landmarks": landmarks,
                        "group": (lambda r: dict(r) if r else None)(cur.execute("SELECT grp, sub, deity, side FROM item_group WHERE item_id=?", (iid,)).fetchone())
                        if has_table(cur, "item_group") else None})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/je/<pid>")
def api_je_person(pid):
    """📜 전승(JE) 인물 — 성경 DB에 없는 인물 (game_data.sqlite / game_je_people). 성경 기록 아님."""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if "game_je_people" not in game_tables(cur):
            return jsonify({"error": "게임 DB(game_je_people)가 없습니다"}), 404
        r = cur.execute("SELECT * FROM g.game_je_people WHERE person_id=?", (pid,)).fetchone()
        if not r:
            return jsonify({"error": "Not found"}), 404
        rels = []
        for x in cur.execute("SELECT person_id_1, person_id_2, game_rel_type, game_intimacy, game_hostility, game_rel_basis FROM g.game_relation "
                             "WHERE person_id_2=? AND game_rel_src='je'", (pid,)).fetchall():
            oid = x["person_id_1"]
            if oid.startswith("je_"):
                o = cur.execute("SELECT person_id id, game_name_ko name_ko, game_name_en displayTitle, game_gender gender FROM g.game_je_people "
                                "WHERE person_id=?", (oid,)).fetchone()
                o = dict(o, je=True) if o else None
            else:
                o = (by_ids(cur, "people", [oid], P_COLS) or [None])[0]
            if o:
                back = cur.execute("SELECT game_rel_type, game_intimacy, game_hostility FROM g.game_relation WHERE person_id_1=? AND person_id_2=?",
                                   (pid, oid)).fetchone()
                rels.append({"other": o, "type": x["game_rel_type"], "i": x["game_intimacy"], "h": x["game_hostility"], "basis": x["game_rel_basis"],
                             "back": dict(back) if back else None})
        return jsonify({"person": dict(r), "relations": rels})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/josephus/<path:ref>")
def api_josephus(ref):
    """📜 요세푸스 원문 한 절 + 그 절에 연결된 인물·지명 (보조자료 — 성경 본문 아님)"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "josephus_section"):
            return jsonify({"error": "josephus_section 표가 없습니다"}), 404
        r = cur.execute("SELECT * FROM josephus_section WHERE ref=?", (ref,)).fetchone()
        if not r:
            return jsonify({"error": "Not found"}), 404
        sec_ = dict(r)
        sec_["footnotes"] = json.loads(sec_["footnotes"] or "[]")
        ppl = [dict(x) for x in cur.execute(
            "SELECT p.id, p.displayTitle, p.name_ko, p.gender, p.source, j.method, j.confidence FROM josephus_person j JOIN people p ON p.id=j.person_id "
            "WHERE j.ref=? ORDER BY j.hits DESC", (ref,))]
        pls = [dict(x) for x in cur.execute(
            "SELECT p.id, p.displayTitle, p.name_ko, j.method, j.confidence FROM josephus_place j JOIN places p ON p.id=j.place_id "
            "WHERE j.ref=? ORDER BY j.hits DESC", (ref,))]
        nb = [x[0] for x in cur.execute("SELECT ref FROM josephus_section WHERE seq IN (?,?) ORDER BY seq", (sec_["seq"] - 1, sec_["seq"] + 1))]
        return jsonify({"section": sec_, "people": ppl, "places": pls, "neighbors": nb})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/deity/<path:name>")
def api_deity(name):
    """신·우상 설명(성경 DB dict_supplement, JE) + 그 신을 섬긴 것으로 적힌 인물(🎲 게임 DB game_faith_god)"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        r = cur.execute("SELECT entity_id, entry_name, text, refs, match_method FROM dict_supplement WHERE entity_type='deity' AND entity_id=?",
                        (name,)).fetchone() if has_table(cur, "dict_supplement") else None
        if not r:
            return jsonify({"error": "Not found"}), 404
        m = re.search(r"https://www\.jewishencyclopedia\.com/articles/\d+", r["match_method"] or "")
        people = []
        if "game_people" in game_tables(cur):
            for x in cur.execute("SELECT p.id, p.displayTitle, p.name_ko, p.gender, gp.game_faith_god, gp.game_faith_other FROM g.game_people gp "
                                 "JOIN people p ON p.id=gp.person_id WHERE gp.game_faith_god LIKE ? ORDER BY gp.game_faith_other DESC LIMIT 300",
                                 ("%" + name + "%",)):
                people.append(dict(x))
        return jsonify({"name": r["entity_id"], "title": r["entry_name"], "text": r["text"], "refs": json.loads(r["refs"] or "[]"),
                        "url": m.group(0) if m else "", "people": people})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/topic/<int:tid>")
def api_topic(tid):
    """Nave's 주제: 항목(들여쓰기 단계)과 항목별 구절"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        t = cur.execute("SELECT * FROM topics WHERE topic_id=?", (tid,)).fetchone()
        if not t:
            return jsonify({"error": "Not found"}), 404
        vref = {}
        for r in cur.execute("SELECT tv.entry_id, v.id, v.osisRef FROM topic_verses tv JOIN verses v ON v.id=tv.verse_id "
                             "WHERE tv.topic_id=? ORDER BY tv.entry_id, v.rowid", (tid,)):
            vref.setdefault(r["entry_id"], []).append({"id": r["id"], "osisRef": r["osisRef"]})
        entries = [dict(r, verses=vref.get(r["entry_id"], [])) for r in cur.execute(
            "SELECT entry_id, parent_entry_id, depth, text, refs FROM topic_entries WHERE topic_id=? ORDER BY entry_id", (tid,))]
        return jsonify({"topic": dict(t), "entries": entries})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


# ───────────────────────── 화면 ─────────────────────────
HTML_PAGE = r"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>성경 인물 탐색기</title>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>
:root{--bg:#0f172a;--card:#1e293b;--bd:#334155;--tx:#f1f5f9;--mu:#94a3b8;--ac:#38bdf8;--m:#38bdf8;--f:#f472b6}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"Segoe UI","Malgun Gothic",sans-serif;background:var(--bg);color:var(--tx)}
header{padding:12px 16px;border-bottom:1px solid var(--bd);background:#0b1220;position:sticky;top:0;z-index:1000}
.bar{display:flex;gap:8px;max-width:1400px;margin:0 auto;flex-wrap:wrap;align-items:center}
input,select,button{padding:9px 11px;border-radius:8px;border:1px solid var(--bd);background:var(--card);color:var(--tx);font-size:14px}
input[type=text]{flex:1;min-width:220px}button{background:#0284c7;border-color:#0284c7;cursor:pointer;font-weight:600}
label.dp{font-size:13px;color:var(--mu);display:flex;gap:4px;align-items:center}
.quick{max-width:1400px;margin:6px auto 0;font-size:12px;color:var(--mu)}.quick span{cursor:pointer;color:var(--ac);margin-right:10px;text-decoration:underline}
.wrap{display:grid;grid-template-columns:320px minmax(0,1fr);gap:14px;max-width:none;margin:14px 0;padding:0 14px 0 8px}
@media(max-width:860px){.wrap{grid-template-columns:1fr}}
.panel{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px}
#results{max-height:calc(100vh - 150px);overflow:auto;position:sticky;top:96px;align-self:start}
.st{font-size:12px;color:var(--mu);text-transform:uppercase;letter-spacing:.05em;margin:16px 0 8px;border-bottom:1px solid var(--bd);padding-bottom:4px}
.item{padding:7px 9px;border-radius:8px;cursor:pointer;margin-bottom:3px;border:1px solid transparent;font-size:14px}.item:hover{background:#273549;border-color:var(--bd)}
.badge{display:inline-block;font-size:11px;padding:1px 7px;border-radius:99px;background:#0c4a6e;color:#7dd3fc;margin-right:5px}
.g{font-size:12px;padding:1px 8px;border-radius:99px;font-weight:700}.g.m{background:#0c4a6e;color:var(--m)}.g.f{background:#831843;color:var(--f)}
.chip{display:inline-block;padding:4px 9px;margin:3px;border-radius:8px;background:#0f172a;border:1px solid var(--bd);cursor:pointer;font-size:13px}
.chip:hover{border-color:var(--ac)}.chip.m{border-left:3px solid var(--m)}.chip.f{border-left:3px solid var(--f)}.chip.pl{border-left:3px solid #4ade80}.chip.ev{border-left:3px solid #fbbf24}
.chip small{color:var(--mu)}.mu{color:var(--mu);font-size:13px}.err{color:#f87171}
.tl{border-left:2px solid var(--ac);padding:4px 0 4px 12px;margin:6px 0;cursor:pointer;border-radius:0 8px 8px 0}.tl:hover,.tl.on{background:#273549}
.tl.birth{border-color:#4ade80}.tl.death{border-color:#f87171}
.num{display:inline-block;min-width:22px;text-align:center;border-radius:99px;background:var(--ac);color:#0f172a;font-weight:700;font-size:12px;margin-right:6px}
.verse{background:#0f172a;padding:8px 10px;border-radius:8px;margin:6px 0;font-size:13px;line-height:1.5}.verse b{cursor:pointer;color:var(--ac)}
#map{height:380px;border-radius:10px;border:1px solid var(--bd);margin:10px 0;background:#0b1220}
.pin{width:24px;height:24px;border-radius:50%;color:#fff;font-weight:700;font-size:12px;display:flex;align-items:center;justify-content:center;border:2px solid #fff;box-shadow:0 1px 4px #0008}
.legend{font-size:12px;color:var(--mu)}.legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin:0 4px 0 10px}
.dict{font-size:13px;line-height:1.6;color:#cbd5e1;max-height:220px;overflow:auto;background:#0f172a;padding:10px;border-radius:8px;white-space:pre-wrap}
.en{color:var(--mu);font-weight:400}
.tree{overflow:auto;max-height:640px;border:1px solid var(--bd);border-radius:10px;background:#0b1220;margin:6px 0 10px}
.tree .ln{fill:none;stroke:#64748b;stroke-width:1.5}.tree .ln.mar{stroke:#f472b6;stroke-dasharray:5 4}
.tree .tn{cursor:pointer}.tree .tn rect{fill:#1e293b;stroke:#334155}.tree .tn:hover rect{stroke:#e2e8f0}
.tree .tn.m .bar{fill:#38bdf8;stroke:none}.tree .tn.f .bar{fill:#f472b6;stroke:none}
.tree .tn.m rect:first-of-type{fill:#172a40;stroke:#2b5c86}.tree .tn.f rect:first-of-type{fill:#35192c;stroke:#8a3a68}.tree .tn.u .bar{fill:#64748b}
.tree .sm{fill:#38bdf8}.tree .sf{fill:#f472b6}.tree .tn.sib rect:first-of-type{stroke-dasharray:4 3}.tree .tn.me.me rect:first-of-type{fill:#422006;stroke:#fbbf24;stroke-width:2.5}

.tree .tn.unk rect{fill:none;stroke-dasharray:4 3}.tree .tn.unk .bar{fill:#64748b}.tree .tn.unk{cursor:default}
.tree .k{fill:#f1f5f9;font-size:13px;font-weight:600;text-anchor:middle}.tree .e{fill:#94a3b8;font-size:10px;text-anchor:middle}
.tree .tg{fill:#f472b6;font-size:10px;text-anchor:end}.tree .rl{fill:#64748b;font-size:11px}
.fold>summary{cursor:pointer;margin:8px 0;color:var(--tx);font-weight:600}.fold>summary::marker{color:var(--ac)}
.dtab{background:#1e293b;color:var(--tx);border:1px solid var(--bd);border-radius:6px;padding:2px 10px;margin:0 4px 4px 0;cursor:pointer;font-size:12px}.dtab.on{background:var(--ac);color:#0b1220;border-color:var(--ac);font-weight:700}
.dict.clamp{max-height:10em;overflow:hidden;-webkit-mask-image:linear-gradient(#000 70%,transparent);mask-image:linear-gradient(#000 70%,transparent)}.more{color:var(--ac);cursor:pointer;font-size:12px}
.line1{display:flex;flex-wrap:wrap;gap:4px 14px;margin:6px 0;padding:6px 10px;border:1px solid var(--bd);border-radius:8px;font-size:13px}.kv1{white-space:nowrap;cursor:help}.kv1 b{color:var(--mu);font-weight:600;margin-right:2px}
.fam{border-collapse:collapse;width:100%}.fam th{text-align:left;white-space:nowrap;vertical-align:top;padding:6px 12px 6px 0;color:var(--mu);font-weight:600;width:110px}.fam td{padding:3px 0;border-bottom:1px solid #1e293b}.pref{font-size:12px;color:var(--mu);margin:0 1px 0 6px}
.aff{display:inline-block;font-size:12px;padding:1px 8px;border-radius:99px;margin:1px 2px;cursor:help}.aff.er{background:#4c1d95;color:#ddd6fe}.aff.tr{background:#1e3a8a;color:#bfdbfe}.aff.fa{background:#7c2d12;color:#fed7aa}.aff.ro{background:#14532d;color:#bbf7d0}
.crumbs{font-size:12px;color:var(--mu);margin-bottom:6px}.crumbs span{cursor:pointer;color:var(--ac)}
/* 🎲 게임 데이터 = 추정치 (성경 기반 아님): 호박색 점선 테두리 + 빗금 배경으로 성경 데이터와 구분 */
.gamebox{margin:18px 0;padding:12px 14px;border:2px dashed #d97706;border-radius:12px;background:repeating-linear-gradient(135deg,#1c1917 0 14px,#231b10 14px 28px);color:#fde68a}
.gamebox .gt{font-size:15px;font-weight:700;color:#fbbf24;margin-bottom:8px}
.gwarn{display:inline-block;font-size:11px;font-weight:700;padding:2px 8px;border-radius:99px;background:#d97706;color:#1c1917;margin-left:6px;vertical-align:middle}
.gamebox table{border-collapse:collapse;width:100%;font-size:13px}.gamebox th{text-align:left;color:#fcd34d;font-weight:600;padding:4px 10px 4px 0;white-space:nowrap;vertical-align:top;width:120px}
.gamebox td{padding:4px 0;border-bottom:1px solid #3f2d12}.gamebox .mu{color:#d6b77a}
.gbar{display:inline-block;width:90px;height:8px;border-radius:99px;background:#3f2d12;margin-right:6px;vertical-align:middle;overflow:hidden}.gbar i{display:block;height:100%}
.gmbti{display:inline-block;font-family:Consolas,monospace;font-size:15px;font-weight:700;letter-spacing:.08em;padding:1px 10px;border:1px dashed #fbbf24;border-radius:6px;color:#fbbf24}
.gamebox .chip{background:#1c1917;border-color:#78350f}
.trtip{background:rgba(15,23,42,.9);color:#fff;border:1px solid #fff;font-size:12px;font-weight:800;padding:1px 6px;box-shadow:0 1px 3px #000a}
.t12 .tp{cursor:pointer;stroke:#0b1220;stroke-width:2.5}.t12 .tp:hover{filter:brightness(1.25);stroke:#fff}
/* 🪨 십계명 돌판 */
.tablets{padding:10px 4px}
.tpair{display:flex;gap:18px;flex-wrap:wrap;justify-content:center}
.tablet,.tprolog{color:#2b2721;background:
  radial-gradient(circle at 20% 15%,rgba(255,255,255,.35),transparent 40%),
  radial-gradient(circle at 80% 70%,rgba(0,0,0,.12),transparent 45%),
  repeating-linear-gradient(115deg,rgba(0,0,0,.035) 0 2px,transparent 2px 7px),
  linear-gradient(160deg,#d9d3c5,#b9b19f 55%,#9f9786);
  border:3px solid #7d7566;box-shadow:inset 0 0 0 4px #cfc8b8,inset 0 0 22px rgba(0,0,0,.35),0 6px 14px rgba(0,0,0,.55)}
.tablet{flex:1;min-width:280px;max-width:470px;border-radius:200px 200px 14px 14px;padding:34px 18px 16px}
.tprolog{max-width:620px;margin:0 auto 14px;border-radius:14px;padding:6px 14px}
.thead{text-align:center;font-weight:900;font-size:19px;letter-spacing:.12em;color:#3a342b;text-shadow:0 1px 0 rgba(255,255,255,.55),0 -1px 0 rgba(0,0,0,.25);margin-bottom:8px}
.thead small{display:block;font-size:12px;letter-spacing:.02em;font-weight:700;color:#5b5346}
.tcmd{display:flex;gap:10px;align-items:flex-start;padding:7px 4px;border-bottom:1px solid rgba(60,52,40,.28)}
.tcmd:last-child{border-bottom:none}
.tnum{flex:0 0 34px;height:34px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:17px;color:#3a342b;
  background:rgba(0,0,0,.09);box-shadow:inset 0 2px 3px rgba(0,0,0,.35),0 1px 0 rgba(255,255,255,.5)}
.tko{font-weight:800;font-size:15.5px;color:#2b2721;text-shadow:0 1px 0 rgba(255,255,255,.55),0 -1px 0 rgba(0,0,0,.2)}
.ten{font-size:12px;font-style:italic;color:#4d463b}
.tsub{font-size:11px;color:#5b5346}
.tcmd details summary{cursor:pointer;font-size:12px;color:#3f3a33;font-weight:700}
.ttx{font-size:13px;line-height:1.55;color:#2b2721;margin:2px 0}
.schip{display:inline-block;font-size:11px;padding:1px 7px;margin:2px 3px 0 0;border-radius:99px;cursor:pointer;color:#2b2721;background:rgba(255,255,255,.35);border:1px solid rgba(60,52,40,.45)}
.schip:hover{background:rgba(255,255,255,.6)}
.t12 text{pointer-events:none;font-family:inherit}.t12 .tn{font-size:17px;font-weight:800;fill:#0b1220}.t12 .tr{font-size:10.5px;fill:#0b1220;font-weight:600}
/* 📜 전승(JE) — 성경 기록 아님, 게임 데이터와 같은 🎲 구역 색 계열 + 보라 테두리 */
.jed{display:inline-block;vertical-align:top;margin:2px 4px 2px 0}.jed>summary{list-style:none;cursor:pointer}.jed>summary::-webkit-details-marker{display:none}
.jec{display:inline-block;padding:3px 9px;border:1px dashed #c084fc;border-radius:99px;background:#2e1065;color:#e9d5ff;font-size:13px}
.josbox{margin:18px 0;padding:10px 14px;border:2px solid #0f766e;border-radius:12px;background:#0b1f1d}
.josbox .jh{font-size:12px;color:#99f6e4;margin-bottom:6px}.josbox .mu{color:#7fb8b0}
.josit{margin:4px 0;padding:6px 8px;border-left:3px solid #14b8a6;background:#0f2a27;border-radius:6px}
.josit.extra{border-left-color:#f59e0b;background:#221a0c}
.josref{cursor:pointer;font-weight:700;color:#5eead4;text-decoration:underline}.josit.extra .josref{color:#fbbf24}
.jostag{display:inline-block;font-size:10px;font-weight:700;padding:1px 6px;border-radius:99px;margin-left:4px;vertical-align:middle;background:#0f766e;color:#f0fdfa}
.jostag.extra{background:#b45309;color:#fffbeb}.josfull{white-space:pre-wrap;font-size:13px;margin-top:6px;padding:8px;border:1px dashed #2dd4bf;border-radius:6px}
.jec small{color:#d8b4fe;margin-left:4px}.jetag{display:inline-block;font-size:10px;font-weight:700;padding:1px 6px;border-radius:99px;background:#7c3aed;color:#f5f3ff;margin-left:4px;vertical-align:middle}
.jest{max-width:560px;margin:4px 0 6px;padding:8px 10px;border:1px dashed #a855f7;border-radius:8px;background:#1e1033;color:#ede9fe;font-size:12.5px;line-height:1.55}
.jefam{margin-top:8px;padding:8px 10px;border:2px dashed #a855f7;border-radius:10px;background:#160b26}
.jefam .jh{font-size:12px;color:#d8b4fe;margin-bottom:4px}
</style></head><body>
<header><div class="bar">
<select id="type"><option value="all">전체</option><option value="people">인물</option><option value="places">장소</option>
<option value="events">사건</option><option value="groups">지파·집단</option><option value="verses">성경 구절</option><option value="items">아이템</option><option value="landmarks">명소</option><option value="law">율법·계명</option><option value="ranks">직급</option><option value="feasts">절기·달</option><option value="egypt">이집트 왕</option><option value="topics">주제</option></select>
<select id="gender"><option value="">성별 전체</option><option value="Male">♂ 남성</option><option value="Female">♀ 여성</option></select>
<input id="q" type="text" placeholder="영문·한국어(Wikidata) 이름, 별칭, 지명, 사건, 구절, Q코드 (공백=AND 검색 · * = 전체 목록)">
<label class="dp"><input type="checkbox" id="deep">본문까지</label><button id="go">검색</button>
<button onclick="location.hash='#items/all'" style="margin-left:6px" title="성물·건축물·동물·소유물 전체 목록 — 검토용">🗝 아이템 목록</button>
<button onclick="location.hash='#itemgroup/%EC%A0%84%EC%B2%B4'" style="margin-left:6px" title="명소 — 제단·무덤·성·우물·성문 등 인공 고정 구조물 (묶음별 요약·위치 지도)">🏛 명소</button>
<button onclick="location.hash='#law/all'" style="margin-left:6px" title="예수님의 율법 요약(하나님 사랑·이웃 사랑) · 십계명 · 613 계명 (영문·한글)">📜 율법·계명</button>
<button onclick="location.hash='#ranks/all'" style="margin-left:6px" title="시대별·문화별 직급 체계 (이스라엘·애굽·앗수르·바벨론·바사·로마·초대 교회 + 외부 사료)">🎖 직급</button>
<button onclick="location.hash='#feasts/all'" style="margin-left:6px" title="안식일·유월절·칠칠절·초막절 등 절기와 히브리력">📅 절기</button>
<button onclick="location.hash='#egyptlist/all'" style="margin-left:6px" title="성경과 관련된 이집트 왕조 — 왕위 순서·성경 바로 동일시">👑 이집트 왕조</button>
<button onclick="location.hash='#tribes/all'" style="margin-left:6px" title="족속·지파별 설명 — 시조·이름 뜻·Nave 주제·Easton 사전·땅·구성원·본문">👥 족속·지파</button>
<button onclick="window.open('/kings','_blank')" style="margin-left:6px" title="사울부터 시드기야·호세아까지 — 남유다·북이스라엘 왕을 같은 시대끼리 나란히, 기름부은 선지자·연관 선지자·대립">👑 이스라엘·유다 왕</button>
<button onclick="window.open('/person-story','_blank')" style="margin-left:6px" title="성경인물_스토리_뷰어 — 왼쪽 이름 목록·검색, 오른쪽 인물 이야기 (새 창)">📖 인명 스토리</button>
<select id="ver" title="성경 구절 인용 판본" style="margin-left:6px"><option value="krv">개역한글</option><option value="openkr">OpenKr</option><option value="kjv">KJV</option><option value="web">WEB</option></select></div>
<div class="srcline" style="font-size:11px;color:#94a3b8;margin:2px 0 4px">📚 <span id="srcl"></span> · <a href="#sources/all" style="color:var(--ac)">전체 출처·라이선스 보기</a></div>
<div class="quick">예시: <span data-q="Abraham">Abraham</span><span data-q="Sarah">Sarah</span><span data-q="Rachel">Rachel</span>
<span data-q="Jerusalem">Jerusalem</span><span data-q="Exodus">Exodus</span><span data-q="Tribe">Tribe</span><span data-q="love one another">love one another</span></div></header>
<div class="wrap"><div class="panel" id="results"><div class="mu">검색어를 입력하세요. 성별 필터만 선택해도 목록이 나옵니다.</div></div>
<div class="panel" id="detail"><div class="mu">왼쪽 결과나 아래 모든 칩(인물·장소·사건·구절)을 클릭하면 서로 연결되어 이동합니다.</div></div></div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const yr=y=>{if(y===null||y===undefined||y==='')return '?';const n=parseInt(y);return isNaN(n)?esc(y):(n<0?'BC '+(-n):'AD '+n)};
const gs=g=>g==='Female'?'<span class="g f">♀ 여</span>':g==='Male'?'<span class="g m">♂ 남</span>':'';
const go=(t,id)=>`data-go="${t}/${id}"`;
/* 이름 표시: 한글; 영어 (한글 없으면 영어만) */
const nm=o=>o&&o.name_ko?`${esc(o.name_ko)}<span class="en">; ${esc(o.displayTitle)}</span>`:esc(o&&o.displayTitle);
/* 지파·세력·직책 표시 (근거는 마우스를 올리면 보임) */
const affLine=(p,short)=>{const t=[];
  if(p.era_ko)t.push(`<span class="aff er" title="${esc(p.era_en||'')} (STEPBible)">⏳ ${esc(p.era_ko)}</span>`);
  if(p.tribe_ko)t.push(`<span class="aff tr" title="${esc(p.tribe_basis||'')}" ${short?'':go('tribe',encodeURIComponent(trKey(p.tribe_ko)))+' style="cursor:pointer"'}>🏕 ${esc(p.tribe_ko)}${p.tribe_basis&&p.tribe_basis.startsWith('부계')?' <small>(추정)</small>':''}</span>`);
  if(p.faction_ko)t.push(`<span class="aff fa" title="${esc(p.faction_basis||'')}">🛡 ${short?esc(p.faction_ko):p.faction_ko.split(/(\s*[·→]\s*)/).map(x=>/^\s*[·→]\s*$/.test(x)||!x.trim()||/왕국|왕가|왕조|왕족/.test(x)?esc(x):`<span ${go('tribe',encodeURIComponent(trKey(x)))} style="cursor:pointer;text-decoration:underline dotted">${esc(x)}</span>`).join('')}</span>`);
  if(p.region_ko)t.push(`<span class="aff fa" title="사는·다스리는 지역 (민족·지파 아님) — ${esc(p.region_basis||'')}">📍 ${esc(p.region_ko)}</span>`);
  if(p.role_ko)t.push(`<span class="aff ro" title="${esc(p.role_basis||'')}">👑 ${esc(p.role_ko)}</span>`);
  return t.length?(short?' ':'<div style="margin:6px 0">')+t.join(' ')+(short?'':'</div>'):'';};
/* 인명 정보: 시대 / 족·지파 / 세력(민족) / 지역 / 직책 — 값이 없으면 공란 (근거는 마우스를 올리면 보임) */
const affTable=(p,pp,gp)=>{pp=pp||[];gp=gp||[];
  const r=(k,v,b,raw)=>`<tr><th>${k}</th><td${b?` title="${esc(b)}" style="cursor:help"`:''}>${raw!=null?raw:(v?esc(v):'')}${v&&b&&raw==null?' <span class="mu" style="font-size:11px">ⓘ</span>':''}</td></tr>`;
  const tr=p.tribe_ko?p.tribe_ko+(p.tribe_basis&&p.tribe_basis.startsWith('부계')?' (추정)':''):'';
  const chip=x=>`<span class="chip pl" ${go('place',x.place_id)} title="${esc((x.osis||'')+' '+(x.quote_krv||''))}">📍 ${esc(x.place_ko)} <small>${esc(x.level||'')} · ${esc(x.kind)}</small></span>`;
  const exp=pp.filter(x=>x.kind!=='언급(같은 절)'), men=pp.filter(x=>x.kind==='언급(같은 절)');
  /* 지역: 수작업 region_ko 가 있으면 그것, 아니면 성경 구절에서 뽑은 출생·출신·거주·통치·사망 */
  const manual=p.region_ko&&!(p.region_basis||'').startsWith('자동:');
  const regRaw=manual?`${esc(p.region_ko)} <span class="mu" style="font-size:11px">ⓘ</span>${exp.length?' '+exp.map(chip).join(' '):''}`:(exp.length?exp.map(chip).join(' '):'');
  const menRaw=men.length?`<details><summary style="cursor:pointer" class="mu">본문에 함께 나온 지명 ${men.length}곳 (같은 절 — 거주 여부는 본문 판단)</summary>${men.map(x=>`<span class="chip pl" ${go('place',x.place_id)} title="${esc(x.refs||x.osis||'')}">${esc(x.place_ko)} <small>${esc(x.level||'')} · ${(x.refs||'').split(',').length}절</small></span>`).join(' ')}</details>`:'';
  const SRCN={wikidata:'Wikidata',easton:'Easton',je:'JE',je_tradition:'📜 JE 전승',theographic:'Theographic'};
  const gChip=x=>`<span class="chip pl" ${x.place_id?go('place',x.place_id):''} title="${esc(x.basis||'')}" style="border-style:dashed">🎲 ${x.attr&&x.attr!=='지역'?'<b>'+esc(x.attr)+'</b> ':''}${esc(x.place_ko)} <small>${esc(x.attr?SRCN[x.src]||x.src:x.kind)}</small></span>`;
  const gRaw=gp.length?gp.map(gChip).join(' ')+' <span class="mu" style="font-size:11px">게임 추정치 · 성경 기반 아님 (출처는 마우스를 올리면 보임)</span>':'';
  /* 한 줄: 시대 · 족·지파 · 세력(민족) · 지역 · 직책 (없으면 공란) */
  const cell=(k,v,b,raw)=>`<span class="kv1"${b?` title="${esc(b)}"`:''}><b>${k}</b> ${raw!=null?raw:(v?esc(v):'<span class="mu">—</span>')}</span>`;
  return `<div class="line1">`+
    cell('⏳ 시대',p.era_ko,p.era_en?p.era_en+' (STEPBible)':'')+
    cell('🏕 족·지파',tr,p.tribe_basis,tr?`<span ${go('tribe',encodeURIComponent(trKey(p.tribe_ko)))} style="cursor:pointer;text-decoration:underline dotted" title="족속·지파 설명 보기">${esc(tr)}</span>`:null)+
    cell('🛡 세력',p.faction_ko,p.faction_basis,p.faction_ko?p.faction_ko.split(/(\s*[·→]\s*)/).map(x=>/^\s*[·→]\s*$/.test(x)||!x.trim()||/왕국|왕가|왕조|왕족/.test(x)?esc(x):`<span ${go('tribe',encodeURIComponent(trKey(x)))} style="cursor:pointer;text-decoration:underline dotted" title="족속 설명 보기">${esc(x)}</span>`).join(''):null)+
    cell('📍 지역','',manual?'사는·다스리는 지역 (민족·지파 아님) — '+(p.region_basis||''):'',regRaw||'<span class="mu">—</span>')+
    cell('👑 직책',p.role_ko,p.role_basis)+`</div>`+
    (menRaw||gRaw?`<div style="margin:2px 0 6px">${menRaw}${gRaw?`<details><summary style="cursor:pointer" class="mu">🎲 추정 지파·세력·지역 ${gp.length}건 (게임 추정치 · 성경 기반 아님)</summary>${gRaw}</details>`:''}</div>`:'');};
/* 🎲 능력치: 특성 12개 레이더(원형) 그래프 + 분류 3개 요약 + 세부 24개 막대 */
const GRPC={'능력':'#38bdf8','성격':'#f472b6','영성':'#facc15'};
function statH(S){
  if(!S.length)return '';
  const gbar=(v,c)=>v==null?'<span class="mu">-</span>':`<span class="gbar"><i style="width:${Math.max(0,Math.min(100,v))}%;background:${c}"></i></span><b>${v}</b>`;
  const avg=a=>a.length?Math.round(a.reduce((x,y)=>x+y,0)/a.length):0;
  const traits=[];const tm={};
  S.forEach(s=>{if(!tm[s.trait]){tm[s.trait]={name:s.trait,grp:s.grp,attr:s.attr,v:[]};traits.push(tm[s.trait])}tm[s.trait].v.push(s.value)});
  traits.forEach(t=>t.val=avg(t.v));
  const N=traits.length,R=92,cx=130,cy=120,pt=(i,r)=>{const a=-Math.PI/2+2*Math.PI*i/N;return[cx+r*Math.cos(a),cy+r*Math.sin(a)]};
  let svg=`<svg viewBox="0 0 260 245" width="260" height="245" role="img" aria-label="능력치 원형 그래프">`;
  [25,50,75,100].forEach(q=>{svg+=`<polygon points="${traits.map((_,i)=>pt(i,R*q/100).join(',')).join(' ')}" fill="none" stroke="#57534e" stroke-width="${q===100?1.2:.6}"/>`});
  traits.forEach((t,i)=>{const[x,y]=pt(i,R);svg+=`<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="#44403c" stroke-width=".6"/>`});
  svg+=`<polygon points="${traits.map((t,i)=>pt(i,R*t.val/100).join(',')).join(' ')}" fill="rgba(251,191,36,.28)" stroke="#fbbf24" stroke-width="1.8"/>`;
  traits.forEach((t,i)=>{const[x,y]=pt(i,R*t.val/100);svg+=`<circle cx="${x}" cy="${y}" r="2.6" fill="${GRPC[t.grp]}"><title>${t.name} ${t.val}</title></circle>`;
    const[lx,ly]=pt(i,R+16);svg+=`<text x="${lx}" y="${ly}" font-size="10" text-anchor="middle" dominant-baseline="middle" fill="${GRPC[t.grp]}">${t.name} ${t.val}</text>`});
  svg+='</svg>';
  const abil=S.filter(s=>s.grp==='능력');const by=k=>S.find(s=>s.stat_key===k)||{value:0};
  const ovr=avg(['지도','지략','무용'].map(a=>avg(abil.filter(s=>s.attr===a).map(s=>s.value))));
  const spirit=Math.max(0,Math.min(100,Math.round((by('faith').value+by('obedience').value+by('worship').value)/3-(by('divination').value+by('otherfaith').value)/4)));
  const attrs=['지도','지략','무용'].map(a=>`<span class="kv1"><b style="color:${GRPC['능력']}">${a}</b> ${avg(abil.filter(s=>s.attr===a).map(s=>s.value))}</span>`).join('');
  const SRCK={curated:'수작업',role:'직분',derived:'본문·관계',game_faith:'신앙점수',default:'기본값'};
  const bars=['능력','성격','영성'].map(gname=>`<div style="margin:6px 0"><b style="color:${GRPC[gname]}">${gname}</b>`+
    S.filter(s=>s.grp===gname).map(s=>`<div style="display:flex;align-items:center;gap:6px;font-size:12px;margin:1px 0" title="${esc(s.low)} ↔ ${esc(s.high)} · ${esc(s.basis||'')}">
      <span style="width:120px;white-space:nowrap">${esc(s.name_ko)}${s.kind==='tendency'?' <small class="mu">(성향)</small>':''}</span>${gbar(s.value,GRPC[gname])}
      <span class="mu" style="font-size:11px">${esc(SRCK[s.src]||s.src)}</span></div>`).join('')+'</div>').join('');
  return `<div style="display:flex;flex-wrap:wrap;gap:12px;align-items:flex-start;margin:6px 0 10px">${svg}
    <div style="flex:1;min-width:220px"><div style="font-size:15px;margin-bottom:4px"><b>능력 종합 ${ovr}</b> · <b style="color:${GRPC['영성']}">영성 지수 ${spirit}</b></div>
    <div class="line1" style="margin:4px 0">${attrs}</div>
    <div class="mu" style="font-size:11px">원형 그래프: 특성 12개(세부 2개 평균) · <span style="color:${GRPC['능력']}">●능력</span> <span style="color:${GRPC['성격']}">●성격</span> <span style="color:${GRPC['영성']}">●영성</span> · 성격·성향 항목은 좋고 나쁨이 아닌 성향</div>
    <details style="margin-top:6px"><summary style="cursor:pointer" class="mu">세부 24개 수치·근거 보기</summary>${bars}</details></div></div>`;
}
const koName=o=>o?(o.name_ko||o.displayTitle||''):'';
const nmt=o=>o&&o.name_ko?`${o.name_ko}; ${o.displayTitle}`:(o&&o.displayTitle||'');
const pc=p=>`<span class="chip ${p.gender==='Female'?'f':'m'}" ${go('person',p.id)}>${p.gender==='Female'?'♀':'♂'} ${nm(p)} <small>${p.birthYear?yr(p.birthYear):''}${p.count?' ·'+p.count+'회':''}</small></span>`;
const plc=p=>`<span class="chip pl" ${go('place',p.id)}>📍 ${nm(p)} <small>${esc(p.featureType||'')}${p.count?' ·'+p.count+'회':''}${p.km!==undefined?' ·'+p.km+'km':''}</small></span>`;
const evc=e=>`<span class="chip ev" ${go('event',e.id)}>⚑ ${e.title_ko?esc(e.title_ko)+'<span class="en">; '+esc(e.title)+'</span>':esc(e.title)} <small>${yr(e.startDate)}</small></span>`;
const grc=g=>`<span class="chip" ${go('group',g.id)}>👥 ${g.name_ko?esc(g.name_ko)+'<span class="en">; '+esc(g.groupName)+'</span>':esc(g.groupName)}</span>`;
const L_=(a,f)=>a&&a.length?a.map(f).join(''):'<span class="mu">없음</span>';
const VERCOL={kjv:'verseText',krv:'text_krv',openkr:'text_openkr',web:'text_web',cpdv:'text_cpdv'},VERNAME={kjv:'KJV',krv:'개역한글',openkr:'OpenKr',web:'WEB',cpdv:'CPDV'};
let VER='krv';try{VER=localStorage.getItem('bibleVer')||'krv'}catch(e){}
const vt=v=>v?(v[VERCOL[VER]]||v.verseText||v.text_krv||v.text_cpdv||''):'';  // 제2경전 절은 CPDV 본문만 있음
const verses=(vs,total)=>(vs||[]).map(v=>`<div class="verse"><b ${go('verse',v.id)}>${esc(v.osisRef)}</b> ${esc(vt(v))}</div>`).join('')+(total>(vs||[]).length?`<div class="mu">… 외 ${total-vs.length}구절</div>`:'');
const sec=(t,b)=>`<div class="st">${t}</div>${b}`;
const secF=(t,b)=>`<details class="fold"><summary class="st" style="cursor:pointer">${t} <span class="mu" style="font-weight:400">— 눌러서 펼치기</span></summary>${b}</details>`;
const FOLD_N=20;  // 인원·항목이 이보다 많으면 접어서 보여줌
const secMap=(t,b)=>`<details class="fold" ontoggle="if(this.open)mapReopen()"><summary class="st" style="cursor:pointer">${t} <span class="mu" style="font-weight:400">— 눌러서 펼치기</span></summary>${b}</details>`;
let CUR_PTS=null;function mapReopen(){setTimeout(()=>{try{if(window.LM)LM.invalidateSize();if(CUR_PTS){drawMap(CUR_PTS,true);drawRoutes(CUR_ROUTES,!!(document.getElementById('rtog')||{}).checked);drawUbs(ubsOn());}}catch(e){console.log(e)}},60)}
const secA=(t,b,n)=>n>FOLD_N?secF(t,b):sec(t,b);
const mapLink=p=>p.latitude&&p.longitude?` <a style="color:var(--ac)" target="_blank" href="https://www.openstreetmap.org/?mlat=${p.latitude}&mlon=${p.longitude}#map=9/${p.latitude}/${p.longitude}">[OSM]</a>`:'';

document.addEventListener('click',e=>{
  const t=e.target.closest('[data-go]');if(t){location.hash='#'+t.dataset.go;return}
  const q=e.target.closest('[data-q]');if(q){$('#q').value=q.dataset.q;search()}
});
$('#go').onclick=search;$('#q').addEventListener('keydown',e=>{if(e.key==='Enter')search()});
$('#gender').onchange=()=>{if($('#gender').value||$('#q').value.trim())search()};

async function api(u){const r=await fetch(u);const t=await r.text();let d;try{d=JSON.parse(t)}catch{throw new Error(t.slice(0,120))}if(!r.ok)throw new Error(d.error||r.status);return d}

async function search(){
  const q=$('#q').value.trim(),type=$('#type').value,g=$('#gender').value,deep=$('#deep').checked?1:0,el=$('#results');
  if(!q&&!g)return;el.innerHTML='<div class="mu">검색 중...</div>';
  try{
    const d=await api(`/api/search?q=${encodeURIComponent(q)}&type=${type}&gender=${g}&deep=${deep}`);
    let h='';
    if(d.people.length)h+=sec(`인물 (${d.people.length})`,d.people.map(p=>`<div class="item" ${go('person',p.id)}>${gs(p.gender)} <b>${nm(p)}</b>${affLine(p,true)} <span class="mu">${p.alsoCalled?'('+esc(p.alsoCalled)+') ':''}${p.birthYear?yr(p.birthYear):'?'} ~ ${p.deathYear?yr(p.deathYear):'?'}</span></div>`).join(''));
    if((d.jeAlias||[]).length)h+=sec(`📜 전승 이름으로 찾은 인물 (${d.jeAlias.length})`,d.jeAlias.map(p=>`<div class="item" ${go('person',p.id)}>${gs(p.gender)} <b>${nm(p)}</b> <span class="jetag">전승(JE)</span> <span class="mu">${esc(p.alias||'')}</span></div>`).join(''));
    if((d.jePeople||[]).length)h+=sec(`📜 전승(JE) 인물 (${d.jePeople.length}) <span class="mu" style="font-weight:400;font-size:12px">— 성경 DB에 없는 후대 전승 인물 · 🎲 게임 DB</span>`,d.jePeople.map(p=>`<div class="item" ${go('je',p.id)}>${gs(p.gender)} <b>${esc(p.name_ko||'')}</b> <span class="jetag">전승(JE)</span> <span class="mu">${esc(p.name_en||'')} · ${esc(p.src||'')}</span></div>`).join(''));
    if((d.deities||[]).length)h+=sec(`신·우상 (${d.deities.length})`,d.deities.map(x=>`<div class="item" ${go('deity',x.ko)}><span class="badge">신·우상</span><b>${esc(x.ko)}</b> <span class="mu">${esc(x.title||'')} · Jewish Encyclopedia</span></div>`).join(''));
    if(d.places.length)h+=sec(`장소 (${d.places.length})`,d.places.map(p=>`<div class="item" ${go('place',p.id)}><span class="badge">장소</span><b>${nm(p)}</b> <span class="mu">${esc(p.featureType||'')}${p.latitude?' 📌':''}</span></div>`).join(''));
    if(d.events.length)h+=sec(`사건 (${d.events.length})`,d.events.map(e=>`<div class="item" ${go('event',e.id)}><span class="badge">사건</span><b>${e.title_ko?esc(e.title_ko)+'; ':''}${esc(e.title)}</b> <span class="mu">${yr(e.startDate)}</span></div>`).join(''));
    if((d.landmarks||[]).length||(d.landmarkPlaces||[]).length)h+=sec(`🏛 명소 (${(d.landmarks||[]).length+(d.landmarkPlaces||[]).length})`,
      (d.landmarks||[]).map(l=>`<div class="item" ${go('item',l.item_id)}><span class="badge">${esc(l.kind)}</span><b>${esc(l.name_ko)}</b> <span class="mu">📍 ${esc(l.rg_ko||'')}${l.lm_ko?' › '+esc(l.lm_ko):''}${l.movable?' (이동식)':''}${l.conf==='문맥'?' · 자리는 문맥':''}${l.note?' · '+esc(l.note.slice(0,50)):''}</span></div>`).join('')+
      (d.landmarkPlaces||[]).map(p=>`<div class="item" ${go('place',p.id)}><span class="badge">명소 장소</span><b>${esc(p.name_ko||p.displayTitle)}</b> <span class="mu">${esc(p.displayTitle||'')}</span></div>`).join(''));
    if((d.ranks||[]).length)h+=sec(`🎖 직급 (${d.ranks.length})`,d.ranks.map(r=>`<div class="item" data-go="ranks/r${r.id}"><span class="badge" style="background:${r.source==='외부 사료'?'#78350f':'#334155'}">${esc(r.culture)}</span><b>${esc(r.title_ko)}</b> <span class="mu">${esc(r.title_en)} · ${esc(r.era)}${r.source==='외부 사료'?' · 📚 외부 사료':''}</span></div>`).join(''));
    if((d.feasts||[]).length||(d.months||[]).length)h+=sec(`📅 절기·달 (${(d.feasts||[]).length+(d.months||[]).length})`,
      (d.feasts||[]).map(f=>`<div class="item" data-go="feasts/${f.seq}"><span class="badge" style="background:#15803d">${esc(f.kind)}</span><b>${esc(f.name_ko)}</b> <span class="mu">${esc(f.name_en)} · ${f.month?f.month+'월 ':''}${esc(f.day)}</span></div>`).join('')+
      (d.months||[]).map(m=>`<div class="item" data-go="feasts/all"><span class="badge" style="background:#0d9488">${m.num}월</span><b>${esc(m.name_ko)}</b> <span class="mu">${esc(m.name_en)} · 지금 ${esc(m.modern)}</span></div>`).join(''));
    if((d.egypt||[]).length)h+=sec(`👑 이집트 왕 (${d.egypt.length})`,d.egypt.map(x=>`<div class="item" ${go('egypt',x.qid)}><span class="badge" style="background:#ca8a04">${esc(x.dynasty_ko||'')}</span><b>${esc(x.name_ko||x.name_en)}</b> <span class="mu">${esc(x.name_en||'')} · ${egY(x.reign_start)}~${egY(x.reign_end)}</span></div>`).join(''));
    if((d.ten||[]).length||(d.law||[]).length)h+=sec(`📜 율법·계명 (${(d.ten||[]).length+(d.law||[]).length})`,
      (d.ten||[]).map(t=>`<div class="item" data-go="law/ten"><span class="badge" style="background:#b45309">십계명 ${t.num||'서문'}</span><b>${esc(t.title_ko)}</b> <span class="mu">${esc(t.title_en)}</span></div>`).join('')+
      (d.law||[]).map(m=>`<div class="item" data-go="law/${m.id}"><span class="badge" style="background:${m.kind==='P'?'#15803d':'#b91c1c'}">${m.kind==='P'?'해야':'금지'} ${esc(m.num_label)}</span><b>${esc(m.text_ko)}</b> <span class="mu">${esc(m.category)} · ${esc(m.text_en.slice(0,60))}</span></div>`).join(''));
    if((d.tribes||[]).length)h+=sec(`족속·지파 (${d.tribes.length})`,d.tribes.map(x=>`<div class="item" ${go('tribe',encodeURIComponent(x.key))}><span class="badge">${x.kind}</span><b>${esc(x.key)}</b></div>`).join(''));
    if(d.groups.length)h+=sec(`지파·집단 (${d.groups.length})`,d.groups.map(g=>`<div class="item" ${go('group',g.id)}><span class="badge">집단</span><b>${g.name_ko?esc(g.name_ko)+'; ':''}${esc(g.groupName)}</b></div>`).join(''));
    if((d.items||[]).length)h+=sec(`아이템 (${d.items.length})`,d.items.map(t=>`<div class="item" ${go('item',t.id)}><span class="badge">${esc(t.category||'아이템')}</span><b>${esc(t.name_ko)}</b> <span class="mu">${esc(t.name_en||'')}${t.subcategory?' · '+esc(t.subcategory):''}</span></div>`).join(''));
    if((d.topics||[]).length)h+=sec(`주제 (Nave's) (${d.topics.length})`,d.topics.map(t=>`<div class="item" ${go('topic',t.topic_id)}><span class="badge">주제</span><b>${t.subject_ko?esc(t.subject_ko)+'; ':''}${esc(t.subject)}</b> <span class="mu">구절 ${t.verse_count}</span></div>`).join(''));
    if((d.books||[]).length)h+=sec(`📖 성경 책 (${d.books.length})`,d.books.map(b=>`<div class="item" data-go="book/${esc(b.osis)}"><span class="badge" style="background:${b.canon==='deuterocanon'?'#7c3aed':'#334155'}">${b.canon==='deuterocanon'?'제2경전':'책'}</span><b>${esc(b.name_ko||b.bookName)}</b> <span class="mu">${esc(b.bookName)} · ${b.chapterCount}장 ${b.verseCount}절</span></div>`).join(''));
    if(d.verses.length)h+=sec(`구절 (${d.verses.length})`,d.verses.map(v=>`<div class="item" ${go('verse',v.id)}><b>${esc(v.osisRef)}</b> <span class="mu">${esc(vt(v).slice(0,90))}…</span></div>`).join(''));
    if(d.star&&h)h=`<div class="mu" style="font-size:12px;margin-bottom:4px">✱ 전체 목록${type==='all'?' (종류마다 최대 300개 · 종류를 고르면 전부)':''}${type==='verses'||type==='all'?' · 구절은 최대 '+(type==='verses'?2000:50)+'절':''}</div>`+h;
    el.innerHTML=h||'<div class="mu">검색 결과가 없습니다.</div>';
  }catch(err){el.innerHTML=`<div class="err">검색 오류: ${esc(err.message)}</div>`}
}

/* ───── 지도 (Leaflet, 불러오기 실패 시 간이 SVG) ───── */
let LM=null,MK={};
const COL={birth:'#22c55e',event:'#0ea5e9',death:'#ef4444',cur:'#a855f7',co:'#94a3b8',near:'#f59e0b',cand:'#ec4899',center:'#fbbf24',land:'#a855f7',mem:'#0ea5e9',lev:'#22c55e',refuge:'#ef4444','g_여호와':'#3b82f6','g_금송아지':'#f59e0b','g_다른 신':'#ef4444','g_증거':'#14b8a6','g_이방인':'#a855f7'};
function drawMap(pts,route){
  const el=$('#map');if(!el)return;MK={};
  pts=pts.filter(p=>p.latitude&&p.longitude&&!isNaN(+p.latitude));
  if(!pts.length){el.outerHTML='<div class="mu" id="map" style="height:auto">좌표가 있는 장소가 없습니다.</div>';return}
  if(window.L){
    if(LM){LM.remove();LM=null}
    LM=L.map('map');L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:17,attribution:'© OpenStreetMap'}).addTo(LM);
    const ll=[];
    pts.forEach(p=>{
      const c=[+p.latitude,+p.longitude];let m;
      if(p.n){m=L.marker(c,{icon:L.divIcon({className:'',html:`<div class="pin" style="background:${COL[p.kind]||COL.event}">${p.n}</div>`,iconSize:[24,24],iconAnchor:[12,12]})})}
      else m=L.circleMarker(c,{radius:p.kind==='cur'||p.kind==='center'||p.kind==='refuge'?9:6,color:'#fff',weight:1,fillColor:COL[p.kind]||COL.co,fillOpacity:.9});
      m.bindPopup(`<b>${nm(p)}</b><br>${esc(p.label||'')}<br><a href="#place/${p.id}">장소 상세 →</a>`).addTo(LM);
      m.on('click',()=>hl(p.n));MK[p.n||p.id]=m;ll.push(c)});
    if(route){const line=pts.filter(p=>p.n).map(p=>[+p.latitude,+p.longitude]);if(line.length>1)L.polyline(line,{color:'#38bdf8',weight:3,dashArray:'6 6'}).addTo(LM)}
    LM.fitBounds(ll,{padding:[30,30],maxZoom:9});
  }else{ // 간이 지도 (인터넷 불필요)
    const W=800,H=400,la=pts.map(p=>+p.latitude),lo=pts.map(p=>+p.longitude);
    const a=Math.min(...la),b=Math.max(...la),c=Math.min(...lo),d=Math.max(...lo);
    const X=v=>40+(d===c?360:(v-c)/(d-c)*(W-80)),Y=v=>H-30-(b===a?170:(v-a)/(b-a)*(H-60));
    let s=`<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:100%"><rect width="${W}" height="${H}" fill="#0b1220"/>`;
    const rp=pts.filter(p=>p.n);if(route&&rp.length>1)s+=`<polyline fill="none" stroke="#38bdf8" stroke-width="2" stroke-dasharray="6 5" points="${rp.map(p=>X(+p.longitude)+','+Y(+p.latitude)).join(' ')}"/>`;
    pts.forEach(p=>{s+=`<g style="cursor:pointer" onclick="location.hash='#place/${p.id}'"><circle cx="${X(+p.longitude)}" cy="${Y(+p.latitude)}" r="${p.n?11:6}" fill="${COL[p.kind]||COL.co}" stroke="#fff"/>${p.n?`<text x="${X(+p.longitude)}" y="${Y(+p.latitude)+4}" font-size="11" text-anchor="middle" fill="#fff" font-weight="700">${p.n}</text>`:''}<text x="${X(+p.longitude)+9}" y="${Y(+p.latitude)-8}" font-size="11" fill="#cbd5e1">${esc(nmt(p))}</text></g>`});
    el.innerHTML=s+'</svg>';
  }
}
function hl(n){document.querySelectorAll('.tl.on').forEach(x=>x.classList.remove('on'));const r=n&&document.getElementById('tl'+n);if(r){const dt=r.closest('details');if(dt)dt.open=true;r.classList.add('on');r.scrollIntoView({block:'nearest',behavior:'smooth'})}}
/* ───── ORBIS 로마 도로·항로 경로 (여정 구간) ───── */
let RL=null,CUR_ROUTES=null;
const RT={road:['#f97316','도로'],coastal:['#38bdf8','연안 항로'],overseas:['#2563eb','원양 항로'],upstream:['#22d3ee','강 거슬러'],downstream:['#22d3ee','강 따라'],ferry:['#38bdf8','나룻배'],link:['#94a3b8','거점 연결']};
function legTxt(r){return `로마 도로·항로 ${r.km}km · 약 ${r.days}일 (${Object.entries(r.byType).map(([t,k])=>(RT[t]?RT[t][1]:t)+' '+Math.round(k)+'km').join(', ')})`}
function legH(routes,i){const r=routes&&routes[i];if(!r)return '';const v=r.via.length>8?r.via.slice(0,4).concat(['…'],r.via.slice(-3)):r.via;
  return `<div class="mu" style="font-size:12px;color:#fb923c">↓ 다음 장소까지 ${legTxt(r)}<br><span style="color:var(--mu)">경유: ${v.map(esc).join(' → ')}</span></div>`}
function drawRoutes(routes,on){
  if(!window.L||!LM)return;
  if(RL){LM.removeLayer(RL);RL=null}
  if(!on||!routes)return;
  RL=L.layerGroup();
  routes.forEach((r,i)=>{if(!r)return;r.segs.forEach(s=>{const c=RT[s.t]||RT.road;
    L.polyline(s.c,{color:c[0],weight:s.t==='link'?2:4,opacity:.85,dashArray:s.t==='link'?'3 5':null}).bindPopup(`<b>${i+1} → ${i+2}</b><br>${esc(legTxt(r))}`).addTo(RL)})});
  RL.addTo(LM);
}
/* ───── 🧭 UBS 성경 이동 경로 (MARBLE · Leen Ritmeyer, CC BY-SA 4.0) ───── */
let UL=null,UBSR=[];
const UCOL=['#fbbf24','#f472b6','#34d399','#60a5fa','#f87171','#a78bfa','#fb923c','#2dd4bf','#e879f9','#facc15'];
function ubsOn(){try{return localStorage.getItem('ubsRoute')==='1'}catch(e){return false}}
function ubsToggle(on){try{localStorage.setItem('ubsRoute',on?'1':'0')}catch(e){}drawUbs(on,true)}
function drawUbs(on,fit){
  const lg=document.getElementById('ubsleg');if(lg)lg.style.display=on&&UBSR.length?'':'none';
  if(!window.L||!LM)return;
  if(UL){LM.removeLayer(UL);UL=null}
  if(!on||!UBSR.length)return;
  UL=L.featureGroup();
  UBSR.forEach((r,i)=>{const c=UCOL[i%UCOL.length];
    L.geoJSON(r.geojson,{style:{color:c,weight:4,opacity:.9},pointToLayer:(f,ll)=>L.circleMarker(ll,{radius:4,color:c})})
      .bindPopup(`<b>🧭 ${esc(r.title)}</b><br><span style="font-size:11px">UBS 성경 이동 경로 (Leen Ritmeyer)</span>`).addTo(UL)});
  UL.addTo(LM);
  if(fit){try{const bb=UL.getBounds();if(bb.isValid())LM.fitBounds(bb.extend(LM.getBounds()),{padding:[20,20]})}catch(e){}}
}
function ubsLegend(){return UBSR.length?`<div id="ubsleg" class="mu" style="font-size:12px;margin-top:4px;${ubsOn()?'':'display:none'}">🧭 <b style="color:#fbbf24">성경 이동 경로 (UBS)</b>: ${UBSR.map((r,i)=>`<span style="white-space:nowrap"><i style="display:inline-block;width:14px;height:4px;background:${UCOL[i%UCOL.length]};vertical-align:middle;margin-right:3px"></i>${esc(r.title)}</span>`).join(' · ')}<br><span style="font-size:11px">경로 © United Bible Societies 2023, Leen Ritmeyer 작성 — CC BY-SA 4.0 · 학자의 재구성 경로이며 성경에 좌표가 적힌 것은 아님</span></div>`:''}
function focusPin(n){const m=MK[n];if(!m)return;hl(n);if(window.L&&LM){LM.setView(m.getLatLng(),Math.max(LM.getZoom(),8));m.openPopup()}}
const MAPBOX='<div id="map"></div><div class="legend"><i style="background:#22c55e"></i>출생<i style="background:#0ea5e9"></i>사건/이동<i style="background:#ef4444"></i>사망<i style="background:#94a3b8"></i>구절 동시언급<i style="background:#a855f7"></i>현재 장소<i style="background:#f59e0b"></i>가까운 장소</div>';

/* ───── 상세 화면 ───── */

/* ===== 인물 중심 가계도 (SVG) ===== */
function famTree(p,k){
  const W=108,H=44,GX=14,GY=58,U=W+GX;
  const nodes=[],lines=[];
  const role={};(k.partners||[]).forEach(x=>role[x.id]=x.role);
  const gcOf=id=>(k.grandchildrenVia||[]).filter(o=>o.via.id===id).map(o=>o.person);
  const add=(o,x,r,cls,tag)=>{const n={o,x,r,cls,tag};nodes.push(n);return n};
  // 배우자별 자녀 묶음: 상대가 기록되지 않은 자녀 묶음을 맨 앞(본인 바로 아래)에
  let groups=(k.childGroups||[]).map(g=>({par:g.parent,kids:g.children.map(c=>({c,gc:gcOf(c.id)}))}));
  const inG=new Set(groups.filter(g=>g.par).map(g=>g.par.id));
  (k.partners||[]).forEach(x=>{if(!inG.has(x.id))groups.push({par:x,kids:[]})});
  groups=[...groups.filter(g=>!g.par),...groups.filter(g=>g.par)];
  groups.forEach(g=>{g.kids.forEach(o=>o.w=Math.max(1,o.gc.length));g.w=Math.max(1,g.kids.reduce((a,o)=>a+o.w,0))});
  // 1행 자녀, 2행 손주 / 0행 배우자 위치 = 그 배우자 자녀들의 가운데
  let cur=0;const spN=[];let meX=null,meKids=[];
  groups.forEach(g=>{
    let kx=cur;const kn=[];
    g.kids.forEach(o=>{
      const c=add(o.c,kx+(o.w-1)*U/2,1,'');
      const gn=o.gc.map((q,j)=>add(q,kx+j*U,2,''));
      if(gn.length)lines.push({t:'down',fromX:c.x,r:1,to:gn.map(n=>n.x)});
      kn.push(c);kx+=o.w*U;
    });
    const cx=cur+(g.w-1)*U/2;
    if(!g.par){meX=cx;meKids=kn}
    else{const sp=add(g.par,cx,0,'sp',role[g.par.id]||'');spN.push(sp);if(kn.length)lines.push({t:'down',fromX:cx,r:0,to:kn.map(n=>n.x)})}
    cur+=g.w*U;
  });
  // 0행: 본인 (배우자들 왼쪽), 배우자는 오른쪽으로 점선 연결
  if(meX===null)meX=spN.length?spN[0].x-U:0;
  const me=add(p,meX,0,'me');
  if(meKids.length)lines.push({t:'down',fromX:me.x,r:0,to:meKids.map(n=>n.x)});
  let prev=me;spN.forEach(sn=>{lines.push({t:'mar',x1:prev.x,x2:sn.x,r:0});prev=sn});
  // 형제자매 (배우자이기도 한 형제는 배우자 칸 하나로)
  const spIds=new Set(spN.map(n=>n.o.id));
  const _sd=new Set([p.id]);const allSib=(k.siblings||[]).concat(k.halfFather||[],k.halfMother||[],k.siblingsInferred||[]).filter(x=>!_sd.has(x.id)&&_sd.add(x.id));
  const sibs=allSib.filter(x=>!spIds.has(x.id)),sibSp=spN.filter(n=>allSib.some(x=>x.id===n.o.id));
  const minL=Math.min(me.x,...nodes.filter(n=>n.r>=1).map(n=>n.x));
  const sibN=sibs.map((s,i)=>add(s,Math.min(me.x,minL)-(sibs.length-i)*U,0,'sib',s.share==='아버지'?'엄마 '+(s.mom||'미상'):s.share==='어머니'?'아빠 '+(s.dad||'미상'):''));
  const kin=[...sibN,me,...sibSp];
  const rowC=(Math.min(...kin.map(n=>n.x))+Math.max(...[...sibN,me].map(n=>n.x)))/2;
  // -1행: 부모
  const par=[...k.father,...k.mother];
  const parN=par.map((x,i)=>add(x,rowC+(i-(par.length-1)/2)*U,-1,''));
  if(parN.length){
    if(parN.length===2)lines.push({t:'mar',x1:parN[0].x,x2:parN[1].x,r:-1});
    lines.push({t:'down',fromX:parN.length===2?(parN[0].x+parN[1].x)/2:parN[0].x,r:-1,to:kin.map(n=>n.x)});
  }
  // -2행: 조부모
  parN.forEach((pn,i)=>{
    const gps=(k.grandparentsVia||[]).filter(o=>o.via===par[i].id).map(o=>o.person);
    const shift=parN.length===2?(i===0?-1:1)*U*(gps.length>1?1:0.5):0;
    const gn=gps.map((g,j)=>add(g,pn.x+shift+(j-(gps.length-1)/2)*U,-2,''));
    if(gn.length===2)lines.push({t:'mar',x1:gn[0].x,x2:gn[1].x,r:-2});
    if(gn.length)lines.push({t:'down',fromX:gn.length===2?(gn[0].x+gn[1].x)/2:gn[0].x,r:-2,to:[pn.x]});
  });
  // 형제끼리 부부 (본인과 무관한 쌍)
  const idx={};sibs.forEach((s,i)=>idx[s.id]=sibN[i]);idx[p.id]=me;spN.forEach(n=>idx[n.o.id]=n);
  (k.pairs||[]).forEach(([a,b])=>{if(a===p.id&&spIds.has(b)||b===p.id&&spIds.has(a))return;const A=idx[a],B=idx[b];if(A&&B)lines.push({t:'arc',a:A.x,b:B.x,r:0})});
  if(nodes.length<2)return '';
  // 좌표 정리
  const rows=[...new Set(nodes.map(n=>n.r))].sort((a,b)=>a-b),r0=rows[0];
  const minX=Math.min(...nodes.map(n=>n.x))-W/2-16,maxX=Math.max(...nodes.map(n=>n.x))+W/2+16;
  const Y=r=>24+(r-r0)*(H+GY), X=x=>x-minX;
  const Wd=maxX-minX,Hd=Y(Math.max(...rows))+H+24;
  let g='';
  lines.forEach(l=>{
    if(l.t==='arc'){const [a,b]=[Math.min(l.a,l.b),Math.max(l.a,l.b)];
      if(b-a<U*1.01){g+=`<line x1="${X(a)+W/2}" x2="${X(b)-W/2}" y1="${Y(l.r)+H/2}" y2="${Y(l.r)+H/2}" class="ln mar"/>`}
      else{const y=Y(l.r),d=y-GY*0.3;g+=`<path d="M${X(a)},${y}C${X(a)},${d} ${X(b)},${d} ${X(b)},${y}" class="ln mar"/>`}
      return}
    if(l.t==='mar'){const [a,b]=[Math.min(l.x1,l.x2),Math.max(l.x1,l.x2)];g+=`<line x1="${X(a)+W/2}" x2="${X(b)-W/2}" y1="${Y(l.r)+H/2}" y2="${Y(l.r)+H/2}" class="ln mar"/>`;return}
    const y0=Y(l.r)+H,ym=y0+GY/2,y1=Y(l.r+1),xs=l.to.map(X),a=Math.min(X(l.fromX),...xs),b=Math.max(X(l.fromX),...xs);
    g+=`<path d="M${X(l.fromX)},${y0}V${ym}M${a},${ym}H${b}${xs.map(x=>`M${x},${ym}V${y1}`).join('')}" class="ln"/>`;
  });
  const cut=(t,n)=>t.length>n?t.slice(0,n-1)+'…':t;
  nodes.forEach(n=>{
    const o=n.o,x=X(n.x)-W/2,y=Y(n.r),f=o.gender==='Female',m=o.gender==='Male';
    const ko=o.name_ko||o.displayTitle||'',en=o.name_ko?(o.displayTitle||''):'';
    const yrs=o.birthYear?yr(o.birthYear):'';
    const sym=f?'<tspan class="sf">♀</tspan> ':m?'<tspan class="sm">♂</tspan> ':'';
    g+=`<g class="tn ${n.cls} ${f?'f':m?'m':'u'}" ${o.id?go('person',o.id):''}><title>${f?'여성':m?'남성':''} ${esc(ko)}${en?'; '+esc(en):''}${yrs?' · '+esc(yrs):''}</title>
      <rect x="${x}" y="${y}" width="${W}" height="${H}" rx="8"/><rect x="${x}" y="${y}" width="5" height="${H}" rx="2" class="bar"/>
      <text x="${x+W/2+3}" y="${y+18}" class="k">${sym}${esc(cut(ko,7))}</text><text x="${x+W/2+3}" y="${y+34}" class="e">${esc(cut(en+(yrs&&en?' ':'')+yrs,17))}</text>
      ${n.tag?`<text x="${x+W-4}" y="${y-4}" class="tg">${esc(n.tag)}</text>`:''}</g>`;
  });
  const lab=rows.map(r=>`<text x="6" y="${Y(r)-6}" class="rl">${({'-2':'조부모','-1':'부모','0':'본인 대','1':'자녀','2':'손주'})[r]}</text>`).join('');
  return `<div class="tree"><svg width="${Wd}" height="${Hd}" viewBox="0 0 ${Wd} ${Hd}" xmlns="http://www.w3.org/2000/svg">${lab}${g}</svg></div>`;
}
window.addEventListener('message',e=>{if(e.data&&e.data.treeH){document.querySelectorAll('iframe.ftree').forEach(f=>{if(f.contentWindow===e.source)f.style.height=Math.min(720,Math.max(160,e.data.treeH))+'px'})}});
async function showPerson(id){
  const d=await api('/api/person/'+id),p=d.person,k=d.kinship;
  let n=0;const pts=d.journey.map(j=>(n++,{...j.place,n,kind:j.kind,label:`${yr(j.year)} · ${j.labels.join(', ')}`}));
  CUR_ROUTES=d.routes||[];const hasRt=CUR_ROUTES.some(Boolean);UBSR=d.ubsRoutes||[];
  const rtOn=d.journey.some(j=>{const y=parseFloat(j.year);return !isNaN(y)&&y>=-63});  // 로마 시대(폼페이우스 예루살렘 정복 이후)면 기본으로 켬
  const used=new Set(pts.map(x=>x.id));
  const co=d.coPlaces.filter(x=>!used.has(x.id)).map(x=>({...x,kind:'co',label:`구절 동시언급 ${x.count}회`}));
  const fam=(t,l)=>l&&l.length?`<div><b>${t}:</b> ${L_(l,pc)}</div>`:'';
  const sibTag=p=>p.share==='부모 모두'?'':p.share==='아버지'?'엄마 '+(p.mom||'미상'):p.share==='어머니'?'아빠 '+(p.dad||'미상'):(p.mom?'엄마 '+p.mom:'');
  const sibc=p=>{const t=sibTag(p);return pc(p).replace('</small></span>',`${t?' · <b style="color:var(--f)">'+esc(t)+'</b>':''}</small></span>`)};
  const famS=(t,l)=>l&&l.length?`<div><b>${t}:</b> ${l.map(sibc).join('')}</div>`:'';
  const ptn=k.partners.length?`<div><b>배우자 (${k.partners.length}):</b> ${k.partners.map(x=>pc(x).replace('</small></span>',` · <b style="color:var(--f)">${esc(x.role)}</b>${x.refs?' '+esc(x.refs):''}</small></span>`)).join('')}</div>`:'';
  const famTable=k=>{
    const row=(label,html)=>html?`<tr><th>${label}</th><td>${html}</td></tr>`:'';
    const pre=(txt,chip)=>`<span style="white-space:nowrap;display:inline-block"><span class="pref">${esc(txt)}의</span>${chip}</span>`;
    const parents=[...k.father,...k.mother];
    const ptnChips=k.partners.map(x=>pc(x).replace('</small></span>',` · <b style="color:var(--f)">${esc(x.role)}</b>${x.refs?' '+esc(x.refs):''}</small></span>`)).join('');
    /* 자녀: 전체 출생년도순, 앞에 상대 부모(엄마 또는 아빠) 이름 */
    const kids=[];(k.childGroups||[]).forEach(g=>g.children.forEach(c=>kids.push({c,par:g.parent})));
    const yk=c=>{const y=parseInt(c.birthYear);return isNaN(y)?1e9:y};
    kids.sort((a,b)=>yk(a.c)-yk(b.c));
    const kidChips=kids.map(o=>o.par?pre(koName(o.par),pc(o.c)):pc(o.c)).join('');
    const gcChips=(k.grandchildrenVia||[]).map(o=>pre(koName(o.via),pc(o.person))).join('');
    const sib=(l)=>l&&l.length?l.map(sibc).join(''):'';
    const h=row('조부모',k.grandparents.map(pc).join(''))+row('부모',parents.map(pc).join(''))+row(`배우자${k.partners.length>1?' ('+k.partners.length+')':''}`,ptnChips)
      +row(`자녀${kids.length>1?' ('+kids.length+')':''}`,kidChips)+row(`손주${(k.grandchildrenVia||[]).length>1?' ('+k.grandchildrenVia.length+')':''}`,gcChips)
      +row('형제·자매',sib(k.siblings))+row('이복 (같은 아버지)',sib(k.halfFather))+row('이부 (같은 어머니)',sib(k.halfMother))+row('형제·자매 (추정)',sib(k.siblingsInferred));
    return h?`<table class="fam">${h}</table>`:'<span class="mu">DB에 기록된 가족 정보 없음</span>';
  };
  const kidsH=k.childGroups&&k.childGroups.length?`<div><b>자녀 (${k.children.length}) — ${k.childGroups[0].parentType}별, 출생년도순:</b>`+k.childGroups.map(g=>`<div style="margin:4px 0 4px 12px;padding-left:8px;border-left:2px solid var(--bd)">
      <span class="mu">${g.parent?`${g.parentType} ${pc(g.parent)}${g.parent.role?' <small>('+esc(g.parent.role)+')</small>':''}의 자녀 ${g.children.length}명`:`${g.parentType} 기록 없음`}</span><br>${g.children.map((c,i)=>`<span class="mu">${i+1}.</span>${pc(c)}`).join('')}</div>`).join('')+'</div>':'';
  const BADGE={high:'#16a34a',low:'#d97706',review:'#7c3aed'};
  const ST={existing:'기존DB와 일치',new_applied:'DB에 반영',conflict:'기존DB와 다름',ext_only:'보관',ext_only_low:'보관(추정)',ext_only_review:'보관(인물 검토중)',same_verse:'동시대/같은 족보 인물',gender_conflict:'성별 충돌',cycle_conflict:'순환 충돌'};
  const extH=(d.ext||[]).length?`<table style="width:100%;font-size:13px;border-collapse:collapse">${d.ext.map(x=>`<tr style="border-bottom:1px solid var(--bd)">
      <td style="padding:4px">${pc(x.other)}</td><td>${esc(x.josa)} <b>${esc(x.relKo)}</b>${x.rel_type!==x.relKo?' <span class="mu">('+esc(x.rel_type)+')</span>':''}</td>
      <td><span class="badge" style="background:${BADGE[x.confidence]||'#475569'};color:#fff">${esc(x.catKo)}${x.is_inverse?' · 역방향':''}</span>${x.confidence==='low'?' <span class="badge" style="background:#7c2d12;color:#fed7aa">추정</span>':''}</td>
      <td class="mu">${esc(x.reference||'')}${x.notes?' · '+esc(x.notes):''}</td><td class="mu">${esc(ST[x.status]||x.status)}</td></tr>`).join('')}</table>`:'<span class="mu">없음</span>';
  const labH=(d.labels||[]).length?d.labels.map(l=>`<div style="margin:3px 0"><b>${esc(l.english_label||'')}</b> <span class="mu">[${esc(l.label_type||'')}]</span> ${l.hebrew_label?`<span style="font-size:16px">${esc(l.hebrew_label)}</span> ${esc(l.hebrew_label_transliterated||'')} — ${esc(l.hebrew_label_meaning||'')} <span class="mu">${esc(l.hebrew_strongs_number||'')}</span>`:''}${l.greek_label?` <span style="font-size:15px">${esc(l.greek_label)}</span> ${esc(l.greek_label_transliterated||'')} — ${esc(l.greek_label_meaning||'')} <span class="mu">${esc(l.greek_strongs_number||'')}</span>`:''} <span class="mu">${esc(l.label_reference_id||'')}</span></div>`).join(''):'';
  const epH=(d.epochs||[]).length?d.epochs.map(e=>`<div style="margin:3px 0"><span class="badge">${esc(e.epoch_type||'')}</span><b>${esc(e.epoch_name)}</b> <span class="mu">${yr(e.start_year)} ~ ${e.end_year!=null?yr(e.end_year):'?'}${e.period_length?' ('+esc(e.period_length)+'년)':''}</span></div>`).join(''):'';
  const m=d.meta||{};
  /* 🎲 게임 데이터 (추정치 — 성경 기반 아님) */
  const G=d.game;
  const gbar=(v,c)=>v==null?'<span class="mu">-</span>':`<span class="gbar"><i style="width:${Math.max(0,Math.min(100,v))}%;background:${c}"></i></span><b>${v}</b>`;
  const gSide=s=>s?`${esc(s.type)} · 친밀 ${gbar(s.i,'#4ade80')} 적대 ${gbar(s.h,'#f87171')}`:'<span class="mu">—</span>';
  const gRel=(G&&G.relations)||[];
  const jeFam=gRel.filter(x=>x.je&&/(아내|남편|어머니|아버지|아들|딸|누이|형제|자매|양어머니|양딸|양아들|같은 인물|쌍둥이|장인|사위)/.test(((x.in||x.out).type)||''));
  const gRelH=gRel.length?`<table><tr><th>상대</th><th>이 인물 → 상대</th><th>상대 → 이 인물</th><th>근거</th></tr>${gRel.map(x=>`<tr><td>${x.other.je?jeChip(x.other):pc(x.other)}${x.je?'<span class="jetag">전승(JE)</span>':x.curated?'':' <span class="mu" style="font-size:11px">(관계유형 기본값)</span>'}</td><td>${gSide(x.out)}</td><td>${gSide(x.in)}</td><td class="mu">${esc([x.out&&x.out.basis,x.in&&x.in.basis].filter(Boolean).filter((v,i,a)=>a.indexOf(v)===i).join(' / '))}</td></tr>`).join('')}</table>`:'<span class="mu">없음</span>';
  const gRow=(l,v)=>v?`<tr><th>${l}</th><td>${v}</td></tr>`:'';
  const gameH=G?`<div class="gamebox"><div class="gt">🎲 게임 데이터 <span class="gwarn">게임 추정치 · 성경 기반 아님</span></div>${statH(G.stats||[])}
    <table>${gRow('종합 소속',esc(G.game_affiliation||''))}
    ${gRow('지파',G.game_tribe?esc(G.game_tribe)+(G.game_tribe_src?` <span class="mu" style="font-size:11px">(${esc(G.game_tribe_src)})</span>`:''):'')}
    ${gRow('가문',esc(G.game_clan||''))}${gRow('민족·세력',esc(G.game_nation||''))}${gRow('직분',esc(G.game_role||''))}
    ${gRow('여호와 신앙',gbar(G.game_faith_yhwh,'#38bdf8'))}${gRow('타신앙·대적',gbar(G.game_faith_other,'#f87171'))}
    ${gRow('섬긴 신',esc(G.game_faith_god||''))}
    ${gRow('신·우상 설명',(G.deities||[]).map(x=>`<details style="margin:2px 0"><summary style="cursor:pointer"><b>${esc(x.ko)}</b> <span class="mu">— ${esc(x.title)} (Jewish Encyclopedia)</span></summary><div class="dict clamp" style="font-size:12px">${esc(x.text)}</div><span class="more" onclick="dMore(this)">더보기 ▾</span>${x.url?` · <a href="${esc(x.url)}" target="_blank" rel="noopener" style="color:var(--ac);font-size:11px">원문</a>`:''} · <span style="cursor:pointer;text-decoration:underline;font-size:11px" ${go('deity',x.ko)}>이 신을 섬긴 인물 보기 →</span></details>`).join(''))}${gRow('신앙 근거',G.game_faith_note?`<span class="mu">${esc(G.game_faith_note)}</span>`:'')}
    ${gRow('추정 출생',G.game_birth_year!=null?`<b>${yr(G.game_birth_year)}</b>${G.game_birth_margin?` <span class="mu">±${G.game_birth_margin}년</span>`:''}${G.game_birth_src?` <span class="mu" style="font-size:11px">(${esc(G.game_birth_src)})</span>`:''}`:'')}
    ${gRow('MBTI',G.game_mbti?`<span class="gmbti">${esc(G.game_mbti)}</span>`:'')}
    ${gRow('📜 전승 이름',G.game_je_alias?`<b>${esc(G.game_je_alias)}</b> <span class="jetag">전승(JE)</span>`:'')}
    ${gRow('📜 전승 출생',G.game_je_birth_year!=null?`<b>${yr(G.game_je_birth_year)}</b> <span class="jetag">전승(JE)</span> <span class="mu" style="font-size:11px">${esc(G.game_je_birth_note||'')}</span>`:'')}
    ${gRow('📜 전승 장소',G.game_je_place?`${esc(G.game_je_place)} <span class="jetag">전승(JE)</span>`:'')}
    ${gRow('📜 전승 이야기',G.game_je_summary?`${esc(G.game_je_summary)} <span class="jetag">전승(JE)</span>`:'')}
    ${gRow('📜 전승 원문',G.game_je_tradition?`<details><summary style="cursor:pointer">Jewish Encyclopedia — 「${esc(G.game_je_title||'')}」 랍비·외경 전승 부분 (영문) 펼치기</summary><div class="dict clamp" style="font-size:12px;white-space:pre-wrap">${esc(G.game_je_tradition)}</div><span class="more" onclick="dMore(this)">더보기 ▾</span></details>`:'')+(G.game_je_url&&(G.game_je_tradition||G.game_je_alias||G.game_je_summary)?`<tr><th></th><td><a href="${esc(G.game_je_url)}" target="_blank" rel="noopener" style="color:#d8b4fe;font-size:12px">Jewish Encyclopedia 원문 ↗</a> <span class="mu" style="font-size:11px">— 전승(랍비·외경·아랍)은 성경 기록이 아닌 후대 전설 · 게임 소재</span></td></tr>`:'')}</table>
    ${(gRel.length>FOLD_N?secF:sec)(`인물 관계 수치 (${gRel.length}) <span class="mu" style="font-weight:400;font-size:12px">— 친밀도·적대도 0~100, 방향별</span>`,gRelH)}</div>`:'';
  const h=`<h2 style="margin:0">${nm(p)} ${gs(p.gender)} <span class="mu">(${p.birthYear?yr(p.birthYear):'?'} ~ ${p.deathYear?yr(p.deathYear):'?'})</span> <a href="/tree?id=${encodeURIComponent(p.id)}" target="_blank" style="font-size:13px;font-weight:600;margin-left:8px;padding:4px 10px;border:1px solid #fbbf24;border-radius:6px;color:#fbbf24;text-decoration:none;vertical-align:middle">🌳 가계도 새 창 (옵션)</a> <span class="mu" style="font-size:11px;font-weight:400;vertical-align:middle;margin-left:8px;user-select:all">🆔 <b>${esc(p.id)}</b>${p.personID?` · No.${esc(p.personID)}`:''}${p.tipnr_id?` · TIPNR <b>${esc(p.tipnr_id)}</b>`:''}${p.bd_person_id?` · BibleData <b>${esc(p.bd_person_id)}</b>`:''}${p.wikidata_qid?` · Wikidata <a style="color:var(--ac)" target="_blank" rel="noopener" href="https://www.wikidata.org/wiki/${esc(p.wikidata_qid)}">${esc(p.wikidata_qid)}</a>`:''}${p.source?` · 출처 ${esc(p.source)}`:''}</span></h2>
  ${affTable(p,d.personPlaces,d.gamePlaces)}
  <details class="fold"><summary class="st" style="cursor:pointer">📝 요약·별칭·이름 뜻·출처 <span class="mu" style="font-weight:400">— 눌러서 펼치기</span></summary>
  ${p.tipnr_brief?`<div class="mu">요약(STEPBible): <span style="color:var(--tx)">${esc(p.tipnr_brief)}</span>${p.heb_names?` · <span style="font-size:15px">${esc(p.heb_names)}</span>`:''}${p.strongs?` <span style="font-size:11px">${esc(p.strongs)}</span>`:''}</div>`:''}
  ${p.alsoCalled?`<div class="mu">별칭: ${esc(p.alsoCalled)}</div>`:''}
  ${p.founder_ko?`<div style="margin:4px 0"><span style="background:#78350f;color:#fde68a;border:1px solid #f59e0b;border-radius:6px;padding:2px 8px;font-weight:700">🏛 ${esc(p.founder_ko)}</span> <span class="mu" style="font-size:12px">${esc(p.founder_note||'')}</span></div>`:''}
  ${(k.sameAs||[]).length?`<div style="margin:4px 0">🔗 <b>같은 인물로 보는 기록:</b> ${k.sameAs.map(x=>pc(x)+`<span class="mu" style="font-size:12px">${esc(x.note)}</span>`).join(' ')}</div>`:''}
  ${m.bd_unique_attribute?`<div class="mu">구분: ${esc(m.bd_unique_attribute)}</div>`:''}
  ${(m.name_ko_catholic||m.name_ko_protestant||m.name_cpdv||m.surname)?`<div class="mu">이름 표기: ${m.name_ko_catholic?'가톨릭 <b style="color:var(--tx)">'+esc(m.name_ko_catholic)+'</b>':''}${m.name_ko_protestant?' · 개신교식 <b style="color:var(--tx)">'+esc(m.name_ko_protestant)+'</b>':''}${m.name_cpdv?' · CPDV '+esc(m.name_cpdv):''}${m.surname?' · 이름 '+esc(m.name||'')+' / 성 <b style="color:var(--tx)">'+esc(m.surname)+'</b>':''}</div>`:''}
  ${m.wikidata&&m.wikidata.status==='auto'?`<div class="mu">Wikidata: <a style="color:var(--ac)" target="_blank" href="https://www.wikidata.org/wiki/${esc(m.wikidata.qid)}">${esc(m.wikidata.qid)}</a>${m.name_ko_wikidata?' · 한국어 이름 <b style="color:var(--tx)">'+esc(m.name_ko_wikidata)+'</b>':''} · ${esc(m.wikidata.wd_desc||'')}${m.wikidata.enwiki?` · <a style="color:var(--ac)" target="_blank" href="${esc(m.wikidata.enwiki)}">영문 위키백과</a>`:''}${m.wikidata.kowiki?` · <a style="color:var(--ac)" target="_blank" href="${esc(m.wikidata.kowiki)}">한국어 위키백과</a>`:''}<br><span style="font-size:11px">판별 근거: ${esc(m.wikidata.evidence||'')}</span></div>`:''}
  ${d.meaning?`<div class="mu">이름 뜻(Hitchcock): <b style="color:var(--tx)">${esc(d.meaning.meaning)}</b></div>`:''}
  ${d.jeMeaning?`<div class="mu">이름 뜻(Jewish Encyclopedia): <b style="color:var(--tx)">${esc(d.jeMeaning.meaning)}</b> <a href="${esc(d.jeMeaning.url)}" target="_blank" rel="noopener" style="color:var(--ac);font-size:11px">원문</a></div>`:''}
  <div class="mu" style="font-size:11px">출처: ${m.source==='bibledata'?'BibleData 신규 인물':'Theographic'}${m.match_confidence&&m.source!=='bibledata'?' · BibleData 연결 '+esc(m.match_confidence):''}${m.year_source?' · 생몰년 BibleData 보강':''}</div>
  ${d.groups.length?`<div style="margin-top:6px">소속: ${d.groups.map(grc).join('')}</div>`:''}
  </details>
  ${gameH?`<details class="fold"><summary class="st" style="cursor:pointer">🎲 게임 데이터 <span class="gwarn">게임 추정치 · 성경 기반 아님</span> <span class="mu" style="font-weight:400">— 눌러서 펼치기</span></summary>${gameH}</details>`:''}
  ${sec('가족·혈연 관계'+(jeFam.length?` <label style="font-weight:400;font-size:12px;margin-left:8px;cursor:pointer;color:#d8b4fe"><input type="checkbox" id="jetog" ${jeOn()?'checked':''} onchange="jeToggle(this.checked)"> 📜 전승(JE) 가족 보기 (${jeFam.length})</label>`:''),
    famTable(k)+(jeFam.length?`<div class="jefam" id="jefam"${jeOn()?'':' style="display:none"'}><div class="jh">📜 <b>전승(JE) 가족</b> — Jewish Encyclopedia의 랍비·외경 전승에만 나오는 관계 · 성경 기록 아님 · 🎲 게임 DB</div>${jeFam.map(x=>`<div style="margin:3px 0"><span class="pref">${esc(((x.in||x.out).type)||'')}</span> ${x.other.je?jeChip(x.other):pc(x.other)}<span class="mu" style="font-size:11px"> ${esc(((x.in&&x.in.basis)||(x.out&&x.out.basis)||''))}</span></div>`).join('')}</div>`:''))}
  ${sec('가계도 <span class="mu" style="font-weight:400;font-size:12px">— 부부는 한 칸(친자 앞·배우자 뒤), 조부모 아래 삼촌·사촌까지. 이름을 누르면 그 인물로 이동</span> <button onclick="window.open(\'/tree?id='+encodeURIComponent(p.id)+'\',\'_blank\')" style="margin-left:8px;background:#1e293b;color:#f1f5f9;border:1px solid #475569;border-radius:6px;padding:3px 10px;cursor:pointer;font-size:12px">🌳 전체 가계도 (새 창·옵션)</button>',`<iframe class="ftree" src="/tree?id=${encodeURIComponent(p.id)}&embed=1&span=2&up=2&down=4&mo=0&disc=1&era=1&sp=1&sib=1&en=0&yr=0&fs=15&je=${jeOn()?1:0}" style="width:100%;height:320px;border:1px solid var(--bd);border-radius:10px;background:#0b1220"></iframe>`)}
  ${secF(`관련 사건 (${d.events.length})`,d.events.length?d.events.map(e=>`<div style="margin:4px 0">${evc(e)} <span class="mu">${(e.places||[]).map(x=>`<span class="chip pl" ${go('place',x.id)}>📍 ${nm(x)}</span>`).join('')}</span></div>`).join(''):'<span class="mu">없음</span>')}
  ${secMap('🗺 이동 경로 지도 (출생 → 사건 → 사망)'+(hasRt?` <label style="font-weight:400;font-size:12px;margin-left:8px;cursor:pointer"><input type="checkbox" id="rtog" ${rtOn?'checked':''} onchange="drawRoutes(CUR_ROUTES,this.checked)"> 로마 도로·항로 경로 보기</label>`:'')
    +(UBSR.length?` <label style="font-weight:400;font-size:12px;margin-left:8px;cursor:pointer;color:#fbbf24"><input type="checkbox" id="ubstog" ${ubsOn()?'checked':''} onchange="ubsToggle(this.checked)"> 🧭 성경 이동 경로 (UBS ${UBSR.length})</label>`:''),
    MAPBOX+ubsLegend()+(hasRt?`<div class="legend"><i style="background:#f97316"></i>도로(도보 30km/일)<i style="background:#38bdf8"></i>연안·나룻배<i style="background:#2563eb"></i>원양<i style="background:#22d3ee"></i>강</div><div class="mu" style="font-size:11px">경로·일수는 ORBIS(기원후 200년경 로마 도로·항로망, 여름 항해 기준) 계산값입니다.${rtOn?'':' <b style="color:#f59e0b">이 인물은 로마 시대 이전이라 참고용입니다 — 당시 길과 다를 수 있습니다.</b>'} 출처: ORBIS (Scheidel &amp; Meeks, Stanford)</div>`:''))}
  ${d.journey.length?`<details class="fold"><summary>📅 연도별 이벤트 (${d.journey.length}) <span class="mu">— 눌러서 펼치기</span></summary>`+d.journey.map((j,i)=>`<div class="tl ${j.kind}" id="tl${i+1}" onmouseenter="focusPin(${i+1})"><span class="num">${i+1}</span><b>${yr(j.year)}</b> —
   <span class="chip pl" ${go('place',j.place.id)}>📍 ${nm(j.place)}</span>${mapLink(j.place)}
   <div class="mu">${j.labels.map((l,x)=>j.eventId&&x===0?`<span style="cursor:pointer;text-decoration:underline" ${go('event',j.eventId)}>${esc(l)}</span>`:esc(l)).join(' · ')}</div>${legH(d.routes,i)}</div>`).join('')+'</details>':'<div class="mu">기록된 이동 경로 없음 (DB에 장소가 연결된 사건이 없습니다)</div>'}
  ${secA(`같은 구절에 함께 등장한 인물 (${d.coPeople.length})`,L_(d.coPeople,pc),d.coPeople.length)}
  ${sec(`같은 구절에 함께 등장한 장소 (${d.coPlaces.length})`,L_(d.coPlaces,plc))}
  ${sec(`성경 구절 (${d.verseTotal})`,verses(d.verses,d.verseTotal))}
  ${dictH(p.dictionaryText,d.dictSupp)}
  ${josH(d.josephus,p)}
  ${(d.items||[]).length?secA(`관련 아이템 (${d.items.length}) <span class="mu" style="font-weight:400;font-size:12px">— 만들었거나 소유·사용·이동에 관련된 것</span>`,d.items.map(x=>`<span class="chip" style="cursor:pointer" ${go('item',x.id)}>🗝 ${esc(x.name_ko)} <small class="mu">${esc(x.roles.join('·'))}</small></span>`).join(''),d.items.length):''}
  ${(d.pharaohIds||[]).length?sec('역사 속 동일 인물(학설) <span class="mu" style="font-weight:400;font-size:12px">— 이집트 왕 동일시 · 확실/유력/학설</span>',d.pharaohIds.map(x=>`<div style="margin:4px 0"><span class="chip" style="cursor:pointer" ${go('egypt',x.ruler_qid)}>👑 ${esc(x.name_ko||x.name_en||x.ruler_qid)} <small class="mu">${esc(x.name_en||'')}</small></span> <b style="color:${CFC[x.confidence]||'inherit'}">${esc(x.confidence)}</b> <span class="mu" style="font-size:12px">${esc(x.dynasty_ko||'')}${x.reign_start?` · 재위 약 ${egY(x.reign_start)}~${egY(x.reign_end)}`:''} — ${esc(x.note||'')}${x.contemporaries?' · '+esc(x.contemporaries):''}</span></div>`).join('')+'<div class="mu" style="font-size:11px">이름을 누르면 그 왕의 왕조 계보 · 연대는 관례 연대(대략, 학자마다 다름) · 출처: Wikidata, 학설은 정리 목록</div>'):''}
  ${secA(`BibleData 관계 (${(d.ext||[]).length}) — 이 인물은 [상대]의 [관계]`,extH,(d.ext||[]).length)}
  ${epH?sec('생애·통치 구간 (BibleData)',epH):''}
  ${labH?sec('원어 이름·칭호 (BibleData)',labH):''}`;
  $('#detail').innerHTML=h;CUR_PTS=pts.concat(co);drawMap(CUR_PTS,true);drawRoutes(CUR_ROUTES,hasRt&&rtOn);drawUbs(ubsOn());
}
/* 📜 전승(JE) 인물 칩: 성경 DB에 없는 인물 — 누르면 이야기 펼침 */
function jeChip(o){
  const g=o.gender==='Female'?'♀ ':o.gender==='Male'?'♂ ':'';
  return `<details class="jed"><summary><span class="jec">📜 ${g}${esc(o.name_ko||o.displayTitle||'')}<small>전승(JE)</small></span></summary><div class="jest">
    <div><b>${esc(o.name_ko||'')}</b> <span style="color:#c4b5fd">${esc(o.displayTitle||'')}</span></div>
    <div style="margin:4px 0">${esc(o.story||'')}</div>
    <div style="font-size:11px;color:#c4b5fd">출처: ${esc(o.src||'')} · Jewish Encyclopedia${o.url?` <a href="${esc(o.url)}" target="_blank" rel="noopener" style="color:#e9d5ff">원문 ↗</a>`:''}${o.birthYear!=null?` · 🎲 추정 출생 ${yr(o.birthYear)}${o.birthMargin?' ±'+o.birthMargin+'년':''}`:''}</div>
    <div style="font-size:11px;color:#a78bfa">성경 기록이 아닌 후대 전승 · 게임 추정치 · <span style="cursor:pointer;text-decoration:underline;color:#e9d5ff" ${go('je',o.id)}>상세 보기 →</span></div></div></details>`;
}
function jeOn(){try{return localStorage.getItem('jeFam')==='1'}catch(e){return false}}
function jeToggle(on){try{localStorage.setItem('jeFam',on?'1':'0')}catch(e){}const d=document.getElementById('jefam');if(d)d.style.display=on?'':'none';
  document.querySelectorAll('iframe.ftree').forEach(f=>{f.src=f.src.replace(/([?&])je=[01]/,'$1je='+(on?1:0))})}
/* 📜 요세푸스 보조자료 — 성경 본문이 아님. 평행 서술(청록) / 성경 밖 내용 = 요세푸스의 서술(주황) */
const JOS_CONF={high:'높음',medium:'중간',low:'낮음'};
function josH(J,p){
  const isJos=p&&p.source==='manual:josephus';
  const ban=isJos?`<div style="margin:4px 0 8px;padding:6px 8px;border:1px solid #b45309;border-radius:6px;background:#221a0c;color:#fde68a">📜 <b>성경 외 인물</b> — 성경 본문에는 나오지 않고 요세푸스의 서술에만 나오는 인물입니다.${p.name_ko_note?`<div class="mu" style="font-size:12px;color:#d6b77a;margin-top:2px">${esc(p.name_ko_note)}</div>`:''}</div>`:'';
  if(!J&&!ban)return '';
  const items=(J&&J.items)||[];
  const one=x=>`<div class="josit ${x.kind}"><span class="josref" onclick="josOpen(this,'${esc(x.ref)}')">『${esc(x.workKo)}』 ${esc(x.loc)}</span>
    <span class="jostag ${x.kind}">${x.kind==='parallel'?'성경 평행':'요세푸스의 서술 · 성경 밖'}</span>${x.scope&&x.kind==='parallel'?` <span class="mu" style="font-size:11px">≒ ${esc(x.scope)}</span>`:''}
    <span class="mu" style="font-size:11px"> · ${esc(x.title||'')}</span>${x.extra?`<div style="font-size:11px;color:#fbbf24">⚠ ${esc(x.extra)}</div>`:''}
    <div style="font-size:12px;margin-top:2px">${esc(x.snip)}</div>
    <div class="mu" style="font-size:10px">연결 근거: ${esc(x.method)} · 신뢰 ${JOS_CONF[x.conf]||esc(x.conf)} · 이름 ${esc(x.names)}${x.hits>1?` ×${x.hits}`:''}</div></div>`;
  const par=items.filter(x=>x.kind==='parallel'),ext=items.filter(x=>x.kind!=='parallel');
  const grp=(t,l)=>l.length?`<details class="fold"${l.length<=6?' open':''}><summary style="cursor:pointer;font-weight:700">${t} (${l.length})</summary>${l.map(one).join('')}</details>`:'';
  const body=ban+grp('📖 성경과 같은 사건을 다룬 서술',par)+grp('📜 요세푸스의 서술 — 성경 밖 내용',ext)
    +(J&&J.total>items.length?`<div class="mu">… 외 ${J.total-items.length}절</div>`:'')
    +`<div class="mu" style="font-size:11px;margin-top:6px">보조자료 · 성경 본문 아님 · Flavius Josephus 『유대 고대사』(AD 93)·『유대 전쟁사』(AD 75) — William Whiston 영역(1737, 퍼블릭 도메인, Sefaria) · 절 번호는 Sefaria 판 기준(표준 Whiston 번호와 1~2절 다를 수 있음) · 동명이인은 성경 평행 장의 구절·연대·'○○의 아들' 표현으로 가림(신뢰 '낮음'은 직접 확인 필요)</div>`;
  return `<div class="josbox"><div class="st" style="margin-top:0">📜 요세푸스 보조자료 ${J?`(${J.total}절)`:''} <span class="jostag">보조자료</span></div>${body}</div>`;
}
async function josOpen(el,ref){
  const box=el.parentNode.querySelector('.josfull');if(box){box.remove();return}
  const d=await api('/api/josephus/'+encodeURIComponent(ref)),s=d.section;
  const div=document.createElement('div');div.className='josfull';
  div.innerHTML=`${esc(s.text)}${(s.footnotes||[]).length?`<div class="mu" style="font-size:11px;margin-top:6px">각주(Whiston): ${s.footnotes.map(f=>esc(f)).join('<br>')}</div>`:''}
    ${d.people.length?`<div style="margin-top:6px;font-size:12px">이 절의 인물: ${d.people.map(x=>`<span class="chip" style="cursor:pointer" ${go('person',x.id)}>${x.source==='manual:josephus'?'📜 ':''}${esc(x.name_ko||x.displayTitle)}</span>`).join('')}</div>`:''}
    ${d.places.length?`<div style="font-size:12px">이 절의 지명: ${d.places.map(x=>`<span class="chip pl" style="cursor:pointer" ${go('place',x.id)}>📍 ${esc(x.name_ko||x.displayTitle)}</span>`).join('')}</div>`:''}`;
  el.parentNode.appendChild(div);
}
/* 성경사전: 기존 Easton + 보강 사전(Smith's·Hastings·Schaff)을 한 칸에 탭으로 */
let DK=0;
function dictH(main,ds){
  const all=(main&&main.trim()?[{source:"Easton's Bible Dictionary (1897)",text:main.trim(),base:1}]:[]).concat(ds||[]);
  if(!all.length)return '';
  const k='dk'+(++DK),nm_=s=>s.replace(/'s Bible Dictionary| Dictionary of the Bible|'s Dictionary of the Bible/,'').replace(/\s*\(\d{4}\)/,'');
  const tabs=all.length>1?`<div>${all.map((x,i)=>`<button class="dtab${i?'':' on'}" onclick="dTab('${k}',${i},this)">${esc(nm_(x.source))}${x.base?'':' ·보강'}</button>`).join('')}</div>`:'';
  const isJE=x=>/^Jewish Encyclopedia/.test(x.source||'');
  const jeUrl=x=>{const m=(x.match||'').match(/https:\/\/www\.jewishencyclopedia\.com\/articles\/\d+/);return m?m[0]:''};
  const sub=x=>x.base?'':x.ubs?(x.entry?` — 「${esc(x.entry)}」`:'')+' · United Bible Societies (CC BY-SA 4.0)':isJE(x)?` — 「${esc(x.entry||'')}」 성경 기록 부분${jeUrl(x)?` · <a href="${jeUrl(x)}" target="_blank" rel="noopener" style="color:var(--ac)">원문</a>`:''}`:' — 기존 설명이 없거나 짧아 보강';
  const panes=all.map((x,i)=>`<div class="dpane" data-k="${k}"${i?' style="display:none"':''}><div class="mu" style="font-size:11px">${esc(x.source)}${sub(x)}</div><div class="dict${x.text.length>500?' clamp':''}">${esc(x.text)}</div>${x.text.length>500?`<span class="more" onclick="dMore(this)">더보기 ▾</span>`:''}</div>`).join('');
  const note=(all.some(x=>!x.base&&!isJE(x)&&!x.ubs)?'<div class="mu" style="font-size:11px;margin-top:4px">보강 사전 출처: neuu-org/bible-dictionary-dataset (CC BY 4.0) · 원본 사전은 퍼블릭 도메인 · 근거 구절이 겹치는 항목으로 자동 연결</div>':'')
    +(all.some(x=>x.ubs)?'<div class="mu" style="font-size:11px;margin-top:2px">UBS: Semantic Dictionary of Biblical Hebrew / Greek NT, Flora·Fauna·Realia © United Bible Societies — CC BY-SA 4.0 (github.com/ubsicap/ubs-open-license) · 성경 구절·스트롱 번호가 맞는 항목으로 자동 연결 · ◄ 출신·관계 ► 역할·사건</div>':'')
    +(all.some(isJE)?'<div class="mu" style="font-size:11px;margin-top:2px">Jewish Encyclopedia (1901–1906, 퍼블릭 도메인, jewishencyclopedia.com) · 성경 기록·지명·신 설명만 실음(랍비 전승은 🎲 게임 데이터 쪽) · 본문 인용 구절이 겹치는 문서로 자동 연결 · 1906년 학설이라 연대·고고학은 지금과 다를 수 있음</div>':'');
  return sec(all.length>1?`성경사전 (${all.length})`:`성경사전 · ${esc(nm_(all[0].source))}`,tabs+panes+note);
}
function dTab(k,i,b){document.querySelectorAll('.dpane[data-k="'+k+'"]').forEach((e,j)=>e.style.display=j===i?'':'none');b.parentNode.querySelectorAll('.dtab').forEach(x=>x.classList.toggle('on',x===b))}
function dMore(s){const d=s.previousElementSibling;d.classList.toggle('clamp');s.textContent=d.classList.contains('clamp')?'더보기 ▾':'접기 ▴'}
function plHtml(p,an){
  const y=v=>v==null?'?':(v<0?'기원전 '+(-v):'기원후 '+v)+'년';
  let h=`<div><b>${esc(p.pleiades_title||'')}</b>${p.pleiades_types?` <span class="mu">(${esc(p.pleiades_types)})</span>`:''}</div>`;
  if(p.pleiades_desc)h+=`<div class="mu">${esc(p.pleiades_desc)}</div>`;
  if(p.attested_from!=null)h+=`<div>기록이 확인되는 시기: <b>${y(p.attested_from)} ~ ${y(p.attested_to)}</b> <span class="mu">(고대 기록 기준, 기원후 640년까지만 계산)</span></div>`;
  if(an.length){const g={};an.forEach(n=>(g[n.language]=g[n.language]||[]).push(n));
    h+=Object.entries(g).map(([l,ns])=>`<div><span class="badge">${esc(l)}</span> ${ns.map(n=>esc(n.attested_form||n.romanized)+(n.attested_form&&n.romanized&&n.romanized!==n.attested_form?` <span class="mu">(${esc(n.romanized)})</span>`:'')+(n.certainty&&n.certainty!=='certain'?` <span class="mu">[${esc(n.certainty)}]</span>`:'')).join(', ')}</div>`).join('')}
  return h+'<div class="mu" style="margin-top:4px">출처: Pleiades (CC BY 3.0)</div>';
}
async function showPlace(id){
  const d=await api('/api/place/'+id),p=d.place;
  const pts=[{...p,kind:'cur',label:'현재 장소'}];
  d.nearest.forEach(x=>pts.push({...x,kind:'near',label:x.km+'km 거리'}));
  const cands=d.candidates||[];
  cands.forEach(c=>{if(c.lat==null||c.lon==null)return;
    if(c.rank===0&&p.latitude&&Math.abs(+p.latitude-c.lat)<1e-4&&Math.abs(+p.longitude-c.lon)<1e-4)return;
    pts.push({...p,latitude:c.lat,longitude:c.lon,kind:'cand',label:`위치 후보 ${c.rank+1}: ${c.description||''} (${Math.max(0,Math.round((c.time_total||0)/10))}%)`})});
  const names=[p.kjvName,p.esvName,p.otherNames,p.aliases].filter(Boolean).filter((v,i,a)=>a.indexOf(v)===i).join(' / ');
  const CC={'확실':'#16a34a','유력':'#0ea5e9','추정':'#f59e0b','불확실':'#ef4444'};
  const conf=p.loc_confidence_ko?` · 위치 신뢰도: <b style="color:${CC[p.loc_confidence_ko]||'inherit'}">${esc(p.loc_confidence_ko)}</b> (${Math.round((p.loc_confidence||0)/10)}%)`:'';
  const links=[p.wikidata_qid?`<a href="https://www.wikidata.org/wiki/${encodeURIComponent(p.wikidata_qid)}" target="_blank" rel="noopener">Wikidata ${esc(p.wikidata_qid)}</a>`:'',
    p.ob_id?`<a href="https://www.openbible.info/geo/ancient/${encodeURIComponent(p.ob_id)}" target="_blank" rel="noopener">OpenBible</a>`:'',
    p.pleiadesUri?`<a href="${esc(p.pleiadesUri)}" target="_blank" rel="noopener">Pleiades</a>`:''].filter(Boolean).join(' · ');
  const candHtml=cands.length?cands.map(c=>`<div class="item"><span class="badge" style="background:${c.rank===0?'#ec4899':'#64748b'}">${c.rank+1}순위</span> <b>${esc(c.description||'?')}</b>
    <span class="mu">${esc([c.class,c.types].filter(Boolean).join(' / '))} · 신뢰 ${Math.max(0,Math.round((c.time_total||0)/10))}% · 자료 ${c.vote_count||0}건${c.lat!=null?` · ${(+c.lat).toFixed(4)}, ${(+c.lon).toFixed(4)}`:' · 좌표 없음'}</span></div>`).join('')
    +'<div class="mu" style="margin-top:4px">신뢰 % = OpenBible 점수(0~1000)÷10, 최근 학계 자료 기준. 출처: OpenBible.info Bible Geocoding Data (CC BY 4.0)</div>':'';
  $('#detail').innerHTML=`<h2 style="margin:0">📍 ${nm(p)} <span class="mu">(${esc(p.featureType||'')}${p.featureSubType?' / '+esc(p.featureSubType):''})</span></h2>
  <div class="mu">좌표: ${p.latitude||'?'}, ${p.longitude||'?'}${mapLink(p)}${conf}${names?` · 다른 이름: ${esc(names)}`:''}</div>${p.comment?`<div class="mu">비고: ${esc(p.comment)}</div>`:''}
  ${links?`<div class="mu">외부 자료: ${links}</div>`:''}
  ${(d.levite||[]).map(l=>`<div style="margin:4px 0"><span class="badge" style="background:#1e3a8a">🏕 레위 성읍</span>${l.refuge?'<span class="badge" style="background:#b91c1c">🛡 도피성</span>':''} ${esc(l.tribe_ko)} 지파가 <b>${esc(l.family)}</b>에게 줌 <span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',l.verse_id)}>${esc(okr(l.ref))}</span>${l.refuge_verse_id?`<span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',l.refuge_verse_id)}>${esc(okr(l.refuge_ref))}</span>`:''} <span class="chip" style="cursor:pointer" ${go('tribe',encodeURIComponent('레위'))}>레위 성읍 전체 →</span></div>`).join('')}
  ${d.jeMeaning?`<div class="mu">이름 뜻(Jewish Encyclopedia): <b style="color:var(--tx)">${esc(d.jeMeaning.meaning)}</b> <a href="${esc(d.jeMeaning.url)}" target="_blank" rel="noopener" style="color:var(--ac);font-size:11px">원문</a></div>`:''}
  ${sec('위치 지도 (가까운 장소'+(cands.length>1?' · 분홍 = 다른 위치 후보':'')+')',MAPBOX)}
  ${cands.length?sec(`위치 후보 (${cands.length})`,candHtml):''}
  ${(p.pleiades_title||(d.ancientNames||[]).length)?sec('고대 지명 (Pleiades)',plHtml(p,d.ancientNames||[])):''}
  ${d.partOf.length?sec('상위 지역',L_(d.partOf,plc)):''}${d.parts.length?sec('하위 지역',L_(d.parts,plc)):''}
  ${(d.landmarks||[]).length?sec(`🏛 명소 — 이곳의 인공 고정 구조물·제단·무덤 (${d.landmarks.length})`,d.landmarks.map(l=>`<div style="margin:3px 0"><span class="badge">${esc(l.kind)}</span><span class="chip" style="cursor:pointer" ${go('item',l.item_id)}>🗝 ${esc(l.name_ko)}</span>${l.movable?' <small class="mu">(이동식)</small>':''}${l.conf==='문맥'?' <span class="badge" style="background:#78350f" title="본문이 자리를 직접 적지 않음 — 앞뒤 문맥으로 본 자리">자리: 문맥</span>':''}
    ${l.landmark_place_id&&l.landmark_place_id!==p.id?`<span class="chip pl" style="cursor:pointer" ${go('place',l.landmark_place_id)}>📍 ${esc(l.lm_ko||'')}</span>`:''}${l.landmark_place_id===p.id&&l.place_id?`<span class="mu" style="font-size:12px">지역: </span><span class="chip pl" style="cursor:pointer" ${go('place',l.place_id)}>📍 ${esc(l.rg_ko||'')}</span>`:''}
    ${l.verse_id?`<span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',l.verse_id)}>${esc(okr(l.ref))}</span>`:''}${l.note?` <span class="mu" style="font-size:12px">${esc(l.note)}</span>`:''}${l.fate?` <span class="mu" style="font-size:12px">· 최후: ${esc(l.fate)}</span>`:''}</div>`).join('')):''}
  ${sec(`이곳에서 일어난 사건 (${d.eventsHere.length})`,L_(d.eventsHere,evc))}
  ${secA(`사건에 참여한 인물 (${d.visitors.length})`,L_(d.visitors,pc),d.visitors.length)}
  ${sec('출생 / 사망 인물',`<div><b>출생:</b> ${L_(d.peopleBorn,pc)}</div><div><b>사망:</b> ${L_(d.peopleDied,pc)}</div>`)}
  ${sec(`같은 구절에 함께 등장한 인물 (${d.coPeople.length})`,L_(d.coPeople,pc))}
  ${sec('DB에 기록된 인근 장소',L_(d.nearby,plc))}${sec('좌표상 가까운 장소 (거리순)',L_(d.nearest,plc))}
  ${dictH(p.dictionaryText,d.dictSupp)}
  ${josH(d.josephus,null)}
  ${sec(`성경 구절 (${d.verseTotal})`,verses(d.verses,d.verseTotal))}`;
  drawMap(pts,false);
}
async function showEvent(id){
  const d=await api('/api/event/'+id),e=d.event;let n=0;
  const pts=d.locations.map(x=>(n++,{...x,n,kind:'event',label:'발생 장소'})).concat(d.versePlaces.map(x=>({...x,kind:'co',label:'구절 언급 장소'})));
  $('#detail').innerHTML=`<h2 style="margin:0">⚑ ${e.title_ko?esc(e.title_ko)+'<span class="en">; '+esc(e.title)+'</span>':esc(e.title)} <span class="mu">(${yr(e.startDate)}${e.duration?', 기간 '+esc(e.duration):''})</span></h2>
  ${e.notes?`<div class="mu">${esc(e.notes)}</div>`:''}${d.groups.length?`<div>집단: ${d.groups.map(grc).join('')}</div>`:''}
  ${sec('발생 장소 지도',MAPBOX)}${sec('발생 장소',L_(d.locations,plc))}${d.versePlaces.length?`<div class="mu">구절 언급 장소: ${d.versePlaces.map(plc).join('')}</div>`:''}
  ${secA(`참여 인물 (${d.participants.length}) — 남 ${d.participants.filter(x=>x.gender==='Male').length} / 여 ${d.participants.filter(x=>x.gender==='Female').length}`,L_(d.participants,pc),d.participants.length)}
  ${d.versePeople.length?`<div class="mu">구절 언급 인물: ${d.versePeople.map(pc).join('')}</div>`:''}
  ${sec('사건 흐름',`<div><b>이전:</b> ${L_(d.predecessor,evc)}</div><div><b>다음:</b> ${L_(d.successors,evc)}</div>`+(d.partOf.length?`<div><b>상위 사건:</b> ${L_(d.partOf,evc)}</div>`:'')+(d.subEvents.length?`<div><b>하위 사건:</b> ${L_(d.subEvents,evc)}</div>`:''))}
  ${sec(`성경 구절 (${d.verseTotal})`,verses(d.verses,d.verseTotal))}`;
  drawMap(pts,pts.filter(x=>x.n).length>1);
}
async function showGroup(id){
  const d=await api('/api/group/'+id);
  $('#detail').innerHTML=`<h2 style="margin:0">👥 ${d.group.name_ko?esc(d.group.name_ko)+'<span class="en">; '+esc(d.group.groupName)+'</span>':esc(d.group.groupName)}</h2>
  ${d.partOf.length?`<div>상위: ${d.partOf.map(grc).join('')}</div>`:''}
  ${/(지파|족속)$/.test(d.group.name_ko||'')?`<div style="margin:6px 0">${trc(trKey(d.group.name_ko))} <span class="mu">← 족속·지파 설명 (시조·Nave·Easton·땅·본문)</span></div>`:''}
  ${secA(`구성원 (${d.members.length}) — 남 ${d.members.filter(x=>x.gender==='Male').length} / 여 ${d.members.filter(x=>x.gender==='Female').length}`,L_(d.members,pc),d.members.length)}
  ${sec(`관련 사건 (${d.events.length})`,L_(d.events,evc))}`;
}
async function showVerse(id){
  const d=await api('/api/verse/'+id),v=d.verse;let n=0;
  $('#detail').innerHTML=`<h2 style="margin:0">${esc(v.osisRef)} <span class="mu">${v.yearNum?yr(v.yearNum):''}</span></h2><div class="verse" style="font-size:15px"><span class="mu" style="font-size:12px">[${VERNAME[VER]}]</span> ${esc(vt(v))}</div>
  ${Object.keys(VERCOL).filter(c=>c!==VER&&v[VERCOL[c]]).map(c=>`<div class="mu" style="margin:4px 0;font-size:13px">[${VERNAME[c]}] ${esc(v[VERCOL[c]])}</div>`).join('')}
  ${sec('등장 인물',L_(d.people,pc))}${sec('등장 장소',L_(d.places,plc))}${sec('관련 사건',L_(d.events,evc))}${d.groups.length?sec('집단',d.groups.map(grc).join('')):''}
  ${(d.items||[]).length?sec(`아이템 (${d.items.length})`,d.items.map(x=>`<span class="chip" style="cursor:pointer" ${go('item',x.id)}>🗝 ${esc(x.name_ko)}</span>`).join('')):''}
  ${(d.topics||[]).length?sec(`주제 (Nave's) (${d.topics.length})`,d.topics.map(t=>`<div style="margin:3px 0"><span class="chip" style="cursor:pointer" ${go('topic',t.topic_id)}>🏷 ${t.subject_ko?esc(t.subject_ko)+'; ':''}${esc(t.subject)}</span> <span class="mu" style="font-size:12px">${t.notes.map(esc).join(' · ')}</span></div>`).join('')):''}`;
}
async function showTopic(id){
  const d=await api('/api/topic/'+id),t=d.topic;
  const body=d.entries.map(e=>`<div style="margin:4px 0 4px ${e.depth*18}px">${e.text?`<b>${esc(e.text)}</b> `:''}${e.verses.length?e.verses.slice(0,80).map(v=>`<span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',v.id)}>${esc(v.osisRef)}</span>`).join('')+(e.verses.length>80?` <span class="mu">외 ${e.verses.length-80}절</span>`:''):(e.refs?` <span class="mu">${esc(e.refs)}</span>`:'')}</div>`).join('');
  $('#detail').innerHTML=`<h2 style="margin:0">🏷 ${t.subject_ko?esc(t.subject_ko)+'<span class="en">; '+esc(t.subject)+'</span>':esc(t.subject)} <span class="mu">(항목 ${t.entry_count} · 구절 ${t.verse_count})</span></h2>
  ${sec("Nave's Topical Bible",body)}<div class="mu" style="font-size:11px">출처: Nave's Topical Bible (1896, 퍼블릭 도메인) · BibleData (Brady Stephenson, CC BY 4.0)</div>`;
}
async function showItem(id){
  const d=await api('/api/item/'+encodeURIComponent(id)),t=d.item;
  const pch=(pid,ko,fb)=>pid?`<span class="chip" style="cursor:pointer" ${go('person',pid)}>${esc(ko||fb||'')}</span>`:'';
  const vr=(vid,ref)=>ref?(vid?`<span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',vid)}>${esc(ref)}</span>`:`<span class="mu">${esc(ref)}</span>`):'';
  const mk=d.makers.length?d.makers.map(m=>`<div style="margin:3px 0"><b>${esc(m.role||'')}</b> · ${m.person_id?pch(m.person_id,m.p_ko||m.name_ko,m.p_en):esc(m.name_ko||'')} ${vr(m.verse_id,m.ref)}</div>`).join(''):'<span class="mu">기록 없음</span>';
  const ch=d.chain.length?d.chain.map((o,i)=>`<div class="tl event" style="margin:4px 0"><span class="num">${i+1}</span><b>${esc(o.how||'')}</b> — ${esc(o.holder_ko||'')}
    ${o.person_id?pch(o.person_id,o.p_ko):''}${o.place_id?`<span class="chip pl" style="cursor:pointer" ${go('place',o.place_id)}>📍 ${esc(o.pl_ko||o.pl_en||'')}</span>`:''} ${vr(o.verse_id,o.ref)}</div>`).join(''):'<span class="mu">기록 없음</span>';
  const vs=d.verses.map(v=>`<span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',v.id)}>${esc(v.osisRef)}</span>`).join('');
  $('#detail').innerHTML=`<h2 style="margin:0">🗝 ${esc(t.name_ko)}<span class="en">; ${esc(t.name_en||'')}</span> <span class="mu">(${esc(t.category||'')}${t.subcategory?' / '+esc(t.subcategory):''})</span></h2>
  ${d.group?`<div style="margin:4px 0"><span class="chip" style="cursor:pointer;border-color:${SIDEC[d.group.side]||'var(--ac)'}" data-go="itemgroup/${encodeURIComponent(d.group.grp)}">${GICON[d.group.grp]||'🗂'} ${esc(d.group.grp)} 묶음</span> › <b>${esc(d.group.sub)}</b> <span class="badge" style="background:${SIDEC[d.group.side]||'#64748b'}">${esc(d.group.deity)}</span></div>`
    :((d.landmarks||[]).length?`<div style="margin:4px 0"><span class="chip" style="cursor:pointer" data-go="itemgroup/${encodeURIComponent(d.landmarks[0].kind)}">${GICON[d.landmarks[0].kind]||'🗂'} ${esc(d.landmarks[0].kind)} 묶음</span></div>`:'')}
  ${t.origin_note?`<div style="margin:4px 0">${esc(t.origin_note)}</div>`:''}
  ${d.wikidata?`<div class="mu">Wikidata: <a style="color:var(--ac)" target="_blank" rel="noopener" href="https://www.wikidata.org/wiki/${encodeURIComponent(d.wikidata.qid)}">${esc(d.wikidata.qid)}</a> ${esc(d.wikidata.label_en||'')}${d.wikidata.label_ko?' · '+esc(d.wikidata.label_ko):''} — <span style="font-size:12px">${esc(d.wikidata.description||'')}</span>${d.wikidata.status==='candidate'?' <b style="color:#f59e0b">(후보 — 확인 필요)</b>':''}</div>`:''}
  <div class="mu">출처: <b style="color:var(--tx)">${esc(t.origin_type||'?')}</b>${t.fate?` · 최후: <b style="color:var(--tx)">${esc(t.fate)}</b>`:''}${t.strong?` · 원어 ${esc(t.strong)}`:''}${t.place_id?` · 장소 <span class="chip pl" style="cursor:pointer" ${go('place',t.place_id)}>📍 ${esc(t.place_ko||t.place_title||'')}</span>`:''}${t.confidence&&t.confidence!=='기록'?` · <b style="color:#f59e0b">${esc(t.confidence)}</b>`:''}</div>
  ${(d.landmarks||[]).length?sec(`🏛 명소 위치 (${d.landmarks.length})`,d.landmarks.map(l=>`<div style="margin:3px 0"><span class="badge">${esc(l.kind)}</span>${l.place_id?`<span class="chip pl" style="cursor:pointer" ${go('place',l.place_id)}>📍 ${esc(l.rg_ko||l.rg_en||'')}</span>`:''}${l.landmark_place_id?` › <span class="chip pl" style="cursor:pointer" ${go('place',l.landmark_place_id)}>🏛 ${esc(l.lm_ko||l.lm_en||'')}</span>`:''}${l.movable?' <small class="mu">(이동식)</small>':''}${l.conf==='문맥'?' <span class="badge" style="background:#78350f" title="본문이 자리를 직접 적지 않음 — 앞뒤 문맥으로 본 자리">자리: 문맥</span>':''}
    ${l.verse_id?`<span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',l.verse_id)}>${esc(okr(l.ref))}</span>`:''}${l.note?` <span class="mu" style="font-size:12px">${esc(l.note)}</span>`:''}</div>`).join('')):''}
  ${sec('만든 사람',mk)}${sec(`주인·이동 기록 (${d.chain.length})`,ch)}${secA(`등장 구절 (${d.verses.length})`,vs,d.verses.length)}
  ${dictH('',d.dictSupp)}
  <div class="mu" style="font-size:11px">근거: 성경 본문 구절 · 목록은 원문 단어 연관 분석 후 검토하여 작성 (${esc(t.source||'')})</div>`;
}
/* 아이템 전체 목록 (검토용 표) */
let ITEMS=null;
async function showItems(){
  ITEMS=ITEMS||await api('/api/items');
  const cats=[...new Set(ITEMS.map(x=>x.category))];
  const gch=await groupChips('');
  $('#detail').innerHTML=`<h2 style="margin:0">🗝 아이템 목록 <span class="mu">(${ITEMS.length}) — 검토용</span></h2>
  ${gch?`<div class="mu" style="font-size:12px;margin-top:4px">🗂 비슷한 항목 묶음 — 누르면 묶음 요약·위치 지도·하위 갈래</div>${gch}`:''}
  <div style="margin:6px 0;display:flex;gap:6px;flex-wrap:wrap;align-items:center">
   <select id="ic"><option value="">분류 전체</option>${cats.map(c=>`<option>${esc(c)}</option>`).join('')}</select>
   <select id="iconf"><option value="">신뢰도 전체</option><option value="기록">기록</option><option value="추정">추정</option></select>
   <label class="mu"><input type="checkbox" id="inochain"> 이동 기록 없는 것만</label>
   <select id="iwd"><option value="">Wikidata 전체</option><option value="auto">자동 연결</option><option value="candidate">후보(확인 필요)</option><option value="none">없음</option></select>
   <input id="iq" placeholder="이름·설명·인물 검색" style="flex:1;min-width:160px">
   <button onclick="itemsCSV()">CSV 내려받기</button></div>
  <div class="mu" style="font-size:12px">행을 누르면 상세 화면 · 고칠 곳은 CSV에 표시해 주시면 반영합니다 · 원본: 잔여\\items\\*.json</div>
  <div id="itab"></div>`;
  ['ic','iconf','inochain','iq','iwd'].forEach(k=>$('#'+k).addEventListener(k==='iq'?'input':'change',drawItems));
  drawItems();
}
function itemsFiltered(){
  const c=$('#ic').value,cf=$('#iconf').value,nc=$('#inochain').checked,q=$('#iq').value.trim().toLowerCase(),w=$('#iwd').value;
  return ITEMS.filter(x=>(!c||x.category===c)&&(!cf||x.confidence===cf)&&(!nc||!x.chain.length)&&
    (!w||(w==='none'?!x.wd:(x.wd&&x.wd.status===w)))&&
    (!q||[x.name_ko,x.name_en,x.origin_note,x.fate,x.makers.join(' '),x.chain.join(' ')].join(' ').toLowerCase().includes(q)));
}
function drawItems(){
  const L=itemsFiltered(),td='style="padding:4px 6px;border-bottom:1px solid var(--bd);vertical-align:top"';
  $('#itab').innerHTML=`<div class="mu" style="margin:4px 0">${L.length}개</div><div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:13px">
  <tr style="text-align:left;color:var(--mu)"><th ${td}>분류</th><th ${td}>이름</th><th ${td}>출처</th><th ${td}>만든 사람</th><th ${td}>주인·이동</th><th ${td}>최후</th><th ${td}>구절</th><th ${td}>신뢰</th></tr>
  ${L.map(x=>`<tr style="cursor:pointer" ${go('item',x.item_id)}><td ${td}><span class="badge">${esc(x.category)}</span><div class="mu" style="font-size:11px">${esc(x.subcategory||'')}</div></td>
   <td ${td}><b>${esc(x.name_ko)}</b><div class="mu" style="font-size:11px">${esc(x.name_en||'')}${x.strong?' · '+esc(x.strong):''}${x.wd?` · <span style="color:${x.wd.status==='auto'?'var(--ac)':'#f59e0b'}">${esc(x.wd.qid)}${x.wd.status==='auto'?'':'?'}</span>`:''}</div></td>
   <td ${td}>${esc(x.origin_type||'')}<div class="mu" style="font-size:11px">${esc((x.origin_note||'').slice(0,80))}</div></td>
   <td ${td} class="mu">${esc(x.makers.join(', '))}</td>
   <td ${td} style="font-size:12px">${x.chain.map((s,i)=>`<div>${i+1}. ${esc(s)}</div>`).join('')}</td>
   <td ${td} class="mu" style="font-size:12px">${esc(x.fate||'')}</td><td ${td}>${x.verses}</td>
   <td ${td}>${x.confidence==='추정'?'<b style="color:#f59e0b">추정</b>':'기록'}</td></tr>`).join('')}</table></div>`;
}
function itemsCSV(){
  const L=itemsFiltered(),q=s=>'"'+String(s??'').replace(/"/g,'""')+'"';
  const head=['item_id','분류','세부','이름','영문','원어','Wikidata','Wikidata 상태','출처','출처 설명','만든 사람','주인·이동','최후','첫 구절','구절 수','신뢰도','검토 메모'];
  const rows=L.map(x=>[x.item_id,x.category,x.subcategory,x.name_ko,x.name_en,x.strong,x.wd?x.wd.qid:'',x.wd?(x.wd.status==='auto'?'자동':'후보'):'',x.origin_type,x.origin_note,x.makers.join(' / '),x.chain.join(' → '),x.fate,x.first_ref,x.verses,x.confidence,'']);
  const csv='﻿'+[head,...rows].map(r=>r.map(q).join(',')).join('\r\n');
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv'}));a.download='bible_items_review.csv';a.click();
}
/* ───── 이집트 왕조 계보 (성경 people 표와 분리된 egypt_* 표) ───── */
const CFC={'확실':'#16a34a','유력':'#0ea5e9','학설':'#f59e0b'};
const egY=y=>y==null?'?':(y<0?'기원전 '+(-y):'기원후 '+y);
const REL={father:'아버지',mother:'어머니',spouse:'배우자',child:'자녀',sibling:'형제자매'};
async function showEgypt(qid){
  const d=await api('/api/egypt/'+encodeURIComponent(qid)),r=d.ruler,s=d.succ,nm_=d.names;
  const nameOf=q=>nm_[q]||q;
  const box=(x,me)=>`<div ${go('egypt',x.qid)} style="cursor:pointer;display:inline-block;padding:4px 10px;margin:2px 0;border-radius:8px;border:${me?'2px solid var(--ac)':'1px solid var(--bd)'};background:${me?'#0c4a6e':'var(--card)'}">
     <b>${esc(x.name_ko||x.name_en)}</b> <small class="mu">${esc(x.name_en||'')}</small> <small class="mu">· ${egY(x.reign_start)}~${egY(x.reign_end)}</small>
     ${(x.ids||[]).map(i=>`<span class="chip" style="cursor:pointer;font-size:11px" onclick="event.stopPropagation();location.hash='#person/${i.person_id}'">📖 ${esc(i.name_ko||'')} <b style="color:${CFC[i.confidence]}">${esc(i.confidence)}</b></span>`).join('')}
     ${(x.sim||[]).map(m=>`<span class="badge" title="${esc(m.note)}" style="background:#7c2d12">동시 재위: ${esc(nameOf(m.qid))}</span>`).join('')}</div>`;
  let succ='',prev=null;
  d.blocks.forEach(b=>{
    if(prev!==null)succ+=`<div style="margin:8px 0;padding:4px 8px;border-top:2px solid #f59e0b;color:#f59e0b;font-weight:700">⇣ 왕조 교체: ${esc(prev)} → ${esc(b.dynasty_ko)}</div>`;
    else succ+=`<div style="margin:4px 0;color:#f59e0b;font-weight:700">${esc(b.dynasty_ko)}</div>`;
    succ+=`<div style="border-left:2px dashed var(--mu);margin-left:10px;padding-left:12px">`+b.rulers.map(x=>`<div style="position:relative">${box(x,x.qid===qid)}</div>`).join('')+'</div>';
    prev=b.dynasty_ko});
  let fam='';
  if(d.certain){
    const g=k=>d.family.filter(f=>f.rel===k);
    const fc=f=>`<span ${f.is_ruler?go('egypt',f.other_qid):''} style="${f.is_ruler?'cursor:pointer;':''}display:inline-block;padding:3px 8px;margin:2px;border:1px solid var(--bd);border-radius:6px;background:var(--card)">${esc(f.name||'')} <small class="mu">${REL[f.rel]}</small>${f.is_ruler?' 👑':''}</span>`;
    const row=(t,a)=>a.length?`<div style="text-align:center"><div class="mu" style="font-size:11px">${t}</div>${a.map(fc).join('')}</div><div style="width:0;height:14px;border-left:2px solid var(--tx);margin:0 auto"></div>`:'';
    fam=`<div style="padding:8px;border:1px solid var(--bd);border-radius:10px">${row('부모',[...g('father'),...g('mother')])}
      <div style="text-align:center"><span style="display:inline-block;padding:6px 12px;border:2px solid var(--ac);border-radius:8px;background:#0c4a6e"><b>${esc(s.name_ko||r.name_ko||r.name_en)}</b></span>
      ${g('spouse').length?' <span class="mu">═</span> '+g('spouse').map(fc).join(''):''}</div>
      ${g('child').length?`<div style="width:0;height:14px;border-left:2px solid var(--tx);margin:0 auto"></div><div style="text-align:center"><div class="mu" style="font-size:11px">자녀</div>${g('child').map(fc).join('')}</div>`:''}
      ${g('sibling').length?`<div class="mu" style="font-size:12px;margin-top:6px">형제자매: ${g('sibling').map(f=>esc(f.name||'')).join(', ')}</div>`:''}
      <div class="mu" style="font-size:11px;margin-top:4px">실선 = 가족 관계(Wikidata) · 👑 = 이 목록의 왕</div></div>`;
  }
  $('#detail').innerHTML=`<h2 style="margin:0">👑 ${esc(s.name_ko||r.name_ko||r.name_en||qid)} <span class="en">; ${esc(s.name_en||r.name_en||'')}</span> <span class="mu">(${esc(s.dynasty_ko||'')}${s.reign_start?' · 재위 약 '+egY(s.reign_start)+'~'+egY(s.reign_end):''})</span></h2>
   ${r.description?`<div class="mu">${esc(r.description)}</div>`:''}
   ${!qid.startsWith('local:')?`<div class="mu">Wikidata: <a style="color:var(--ac)" target="_blank" rel="noopener" href="https://www.wikidata.org/wiki/${encodeURIComponent(qid)}">${esc(qid)}</a></div>`:''}
   ${d.ids.length?sec('성경 속 동일 인물',d.ids.map(i=>`<div style="margin:3px 0"><span class="chip" style="cursor:pointer" ${go('person',i.person_id)}>📖 ${esc(i.name_ko||'')}</span> <b style="color:${CFC[i.confidence]}">${esc(i.confidence)}</b> <span class="mu" style="font-size:12px">${esc(i.note||'')}${i.contemporaries?' · '+esc(i.contemporaries):''}</span></div>`).join('')):''}
   ${d.certain?sec('가계도 (확실하게 동일시된 왕)',fam):`<div class="mu" style="margin:6px 0">가계도는 성경 인물과 <b>확실</b>하게 동일시된 왕(시삭·디르하가·느고·호브라)만 보여 줍니다.</div>`}
   ${sec('왕위 순서 <span class="mu" style="font-weight:400;font-size:12px">— 점선 = 왕위 계승 순서 · 앞뒤 왕조 포함 · 연대는 관례 연대(대략)</span>',succ)}
   <div class="mu" style="font-size:11px">출처: Wikidata(파라오·가족 관계), 왕위 순서·연대·동일시 학설은 정리 목록(잔여\\egypt\\egypt_curated.json)</div>`;
}
async function showEgyptList(){
  const L=await api('/api/egyptlist');
  $('#detail').innerHTML=`<h2 style="margin:0">👑 이집트 왕조 <span class="mu">— 성경과 관련된 ${L.length}개 왕조</span></h2>
  <div class="mu" style="font-size:12px;margin:4px 0">왕 이름을 누르면 계보 화면 · 📖 = 성경 인물과 동일시(확실/유력/학설) · 연대는 관례 연대(대략, 학자마다 다름)</div>
  ${L.map(b=>`<div class="st" style="margin-top:10px;color:#f59e0b">${esc(b.dynasty_ko)} <span class="mu" style="font-weight:400">· ${egY(b.rulers[0].reign_start)}~${egY(b.rulers[b.rulers.length-1].reign_end)}</span></div>
   <div style="border-left:2px dashed var(--mu);margin-left:10px;padding-left:12px">${b.rulers.map(x=>`<div ${go('egypt',x.qid)} style="cursor:pointer;margin:3px 0">
     <b>${esc(x.name_ko)}</b> <small class="mu">${esc(x.name_en)} · ${egY(x.reign_start)}~${egY(x.reign_end)}</small>
     ${x.ids.map(i=>`<span class="chip" style="font-size:11px">📖 ${esc(i.name_ko||'')} <b style="color:${CFC[i.confidence]}">${esc(i.confidence)}</b></span>`).join('')}
     ${x.sim?'<span class="badge" style="background:#7c2d12">동시 재위</span>':''}</div>`).join('')}</div>`).join('')}`;
}
/* 📜 전승(JE) 인물 상세 — 성경 DB에 없는 인물 */
async function showJe(id){
  const d=await api('/api/je/'+encodeURIComponent(id)),p=d.person;
  const rel=d.relations.map(x=>`<tr><td>${x.other.je?`<span class="chip" style="cursor:pointer;border-color:#a855f7" ${go('je',x.other.id)}>📜 ${esc(x.other.name_ko||'')}</span>`:pc(x.other)}</td>
    <td><b>${esc(x.type||'')}</b> <span class="mu" style="font-size:11px">(상대가 이 인물에게)</span></td><td>친밀 <b>${x.i??'-'}</b> · 적대 <b>${x.h??'-'}</b>${x.back?` <span class="mu" style="font-size:11px">/ 이 인물→상대: ${esc(x.back.game_rel_type||'')} 친밀 ${x.back.game_intimacy??'-'} 적대 ${x.back.game_hostility??'-'}</span>`:''}</td><td class="mu" style="font-size:12px">${esc(x.basis||'')}</td></tr>`).join('');
  $('#detail').innerHTML=`<h2 style="margin:0">📜 ${gs(p.game_gender)} ${esc(p.game_name_ko||'')} <span class="en">${esc(p.game_name_en||'')}</span> <span class="jetag">전승(JE)</span></h2>
  <div class="gamebox" style="border-color:#a855f7;background:#160b26;color:#ede9fe"><div class="gt" style="color:#d8b4fe">📜 전승 인물 <span class="gwarn" style="background:#7c3aed;color:#f5f3ff">성경 기록 아님 · 후대 전승 · 🎲 게임 DB</span></div>
  <div style="margin:6px 0;line-height:1.6">${esc(p.game_story||'')}</div>
  <table><tr><th>출처 문헌</th><td>${esc(p.game_src||'')}</td></tr>
  <tr><th>추정 출생</th><td>${p.game_birth_year!=null?`<b>${yr(p.game_birth_year)}</b>${p.game_birth_margin?' ±'+p.game_birth_margin+'년':''} <span class="mu" style="font-size:11px">${esc(p.game_birth_src||'')}</span>`:'<span class="mu">-</span>'}</td></tr>
  <tr><th>원문</th><td>${p.game_je_url?`<a href="${esc(p.game_je_url)}" target="_blank" rel="noopener" style="color:#e9d5ff">Jewish Encyclopedia ↗</a>`:''}</td></tr></table>
  ${sec(`전승 관계 (${d.relations.length})`,d.relations.length?`<table>${rel}</table>`:'<span class="mu">없음</span>')}</div>`;
}
/* 신·우상 상세 — 설명은 성경 DB(JE), 섬긴 인물 목록은 🎲 게임 DB */
async function showDeity(name){
  try{name=decodeURIComponent(name)}catch(e){}
  const d=await api('/api/deity/'+encodeURIComponent(name));
  const refs=d.refs.slice(0,40).map(r=>`<span class="chip" style="font-size:12px">${esc(r)}</span>`).join('');
  const ppl=d.people.map(p=>`<div style="margin:3px 0">${pc(p)} <span class="mu" style="font-size:12px">${esc(p.game_faith_god||'')} · 타신앙·대적 ${p.game_faith_other??'-'}</span></div>`).join('');
  $('#detail').innerHTML=`<h2 style="margin:0">신·우상: ${esc(d.name)} <span class="en">${esc(d.title||'')}</span></h2>
  ${sec('설명 · Jewish Encyclopedia (1906)',`<div class="dict${d.text.length>800?' clamp':''}">${esc(d.text)}</div>${d.text.length>800?'<span class="more" onclick="dMore(this)">더보기 ▾</span>':''}<div class="mu" style="font-size:11px;margin-top:4px">퍼블릭 도메인 · 1906년 학설${d.url?` · <a href="${esc(d.url)}" target="_blank" rel="noopener" style="color:var(--ac)">원문</a>`:''}</div>`)}
  ${refs?sec(`본문이 인용한 구절 (${d.refs.length})`,refs):''}
  ${d.people.length?`<div class="gamebox"><div class="gt">🎲 이 신을 섬기거나 허용한 인물 (${d.people.length}) <span class="gwarn">게임 추정치 · 성경 기반 아님</span></div>${ppl}</div>`:''}`;
}
/* ───── 족속·지파 (기존 DB 자료 모음: 시조·이름 뜻·Nave 주제·Easton 사전·TIPNR·땅·구성원·사는 곳·구절) ───── */
const trKey=s=>String(s||'').replace(/\(.*?\)/g,'').replace(/\s*(지파|족속).*$/,'').trim();
const trc=k=>`<span class="chip" style="border-color:#f59e0b" ${go('tribe',encodeURIComponent(k))}>🏕 ${esc(k)}</span>`;
/* 왼쪽 패널: 족속·지파 목록 (한 번 불러와 캐시 · 거르기 · 현재 항목 강조) */
let TRL=null,TRF='';
const LVC={'조상 계열':'#57534e','민족':'#7c2d12','지파':'#1e3a8a','족속':'#14532d','도시':'#4c1d95','지역':'#4c1d95'};
const LVO={'조상 계열':0,'민족':1,'지파':2,'족속':3,'도시':4,'지역':5};
async function tribeLeft(cur){
  if(!TRL)TRL=await api('/api/tribes');
  const el=$('#results');
  const draw=()=>{const f=TRF.trim();
    const it=(x,dep)=>`<div class="item" ${go('tribe',encodeURIComponent(x.key))} title="${esc(x.lineage||'')}" style="padding:4px 8px;margin-left:${dep*16}px;${x.key===cur?'background:#273549;border-color:var(--ac)':''}">${dep?'<span class="mu">└ </span>':''}<span class="badge" style="background:${LVC[x.level]||'#334155'}">${esc(x.level||x.kind)}</span><b>${esc(x.key)}</b> <span class="mu">${x.n}명</span></div>`;
    if(!TRL.some(x=>x.level)){ // tribe_level 표가 없는 DB: 예전 두 묶음
      const A=TRL.filter(x=>!f||x.key.includes(f));
      el.querySelector('#trl').innerHTML=sec('이스라엘 지파',L_(A.filter(x=>x.kind==='지파'),x=>it(x,0)))+sec('족속·민족·세력',L_(A.filter(x=>x.kind!=='지파'),x=>it(x,0)));return}
    if(f){el.querySelector('#trl').innerHTML=L_(TRL.filter(x=>x.key.includes(f)||(x.parent||'').includes(f)),x=>it(x,0));return}
    /* 나무: 상위 집단(parent) 아래로 들여쓰기 · 묶음 = 맨 위 집단의 단계 */
    const K={};TRL.forEach(x=>K[x.key]=x);const kids=k=>TRL.filter(x=>x.parent===k).sort((a,b)=>(LVO[a.level]-LVO[b.level])||(b.n-a.n));
    const tree=(x,d)=>it(x,d)+kids(x.key).map(y=>tree(y,d+1)).join('');
    const roots=TRL.filter(x=>!x.parent||!K[x.parent]);
    const G=[['아브라함 계열 (이스라엘·이스마엘·에돔·그두라 자손)',r=>r.level==='조상 계열'],['민족 (창 10 · 롯의 자손 · 제국)',r=>r.level==='민족'],['족속 (상위 민족이 본문에 없음)',r=>r.level==='족속'],['도시·지역 주민 (혈통 단위 아님)',r=>r.level==='도시'||r.level==='지역'],['단계 미정',r=>!r.level]];
    el.querySelector('#trl').innerHTML=G.map(([t,fn])=>{const R=roots.filter(fn).sort((a,b)=>b.n-a.n);return R.length?sec(t,R.map(r=>tree(r,0)).join('')):''}).join('')};
  if(!el.querySelector('#trl')){
    el.innerHTML=`<div style="display:flex;gap:6px;align-items:center"><b style="cursor:pointer" ${go('tribes','all')}>👥 족속·지파 ${TRL.length}개</b>
      <input id="trq" placeholder="이름 거르기" style="flex:1;min-width:0" value="${esc(TRF)}"></div><div id="trl"></div>`;
    el.querySelector('#trq').oninput=e=>{TRF=e.target.value;draw()};
  }
  draw();
}
/* 12지파 설명: 야곱의 열두 아들 → 땅을 나눈 열두 지파 (요셉 = 에브라임+므낫세, 레위 = 땅 없음) · 목록마다 다른 명단 */
const T12=[ // [이름, 어머니, 출생순, 창49, 민1·26, 수13-19 땅, 신33, 계7, 겔48 땅, 겔48 성문]
 ['르우벤','레아',1,1,1,'요단 동편',1,1,1,1],['시므온','레아',2,1,1,'유다 기업 안',0,1,1,1],['레위','레아',3,1,0,'땅 없음 · 48성읍',1,1,'거룩한 구역',1],
 ['유다','레아',4,1,1,'서편 남부',1,1,1,1],['단','빌하(라헬의 여종)',5,1,1,'서편 → 북쪽 라이스',1,0,1,1],['납달리','빌하(라헬의 여종)',6,1,1,'서편 북부',1,1,1,1],
 ['갓','실바(레아의 여종)',7,1,1,'요단 동편',1,1,1,1],['아셀','실바(레아의 여종)',8,1,1,'서편 북부',1,1,1,1],['잇사갈','레아',9,1,1,'서편 북부',1,1,1,1],
 ['스불론','레아',10,1,1,'서편 북부',1,1,1,1],['요셉','라헬',11,1,'→',"→ 두 지파",1,1,'→',1],['  에브라임','(요셉의 아들)','',0,1,'서편 중부',"(17절)",0,1,0],
 ['  므낫세','(요셉의 아들)','',0,1,'반은 동편 · 반은 서편',"(17절)",1,1,0],['베냐민','라헬',12,1,1,'서편 중부',1,1,1,1]];
/* 지파 색 (도식 지도·지리 지도 공통) — 이웃 지파끼리 대비가 크게 */
const TRCOL={'르우벤':'#ef4444','갓':'#14b8a6','므낫세':'#ec4899','유다':'#facc15','에브라임':'#a855f7','베냐민':'#fb7185','시므온':'#fb923c',
  '스불론':'#818cf8','잇사갈':'#38bdf8','아셀':'#22d3ee','납달리':'#4ade80','단':'#a3e635','레위':'#e2e8f0'};
/* 12지파 분할 도식 (지리 지도 아님): 모든 지파가 분배받은 땅을 다 차지했을 때 — 여호수아 13–19장의 상대 위치 */
function tribeSchematic(){
  const cx=y=>Math.round(130-90*(y-40)/810),W=y=>[cx(y),y],P=a=>a.map(p=>p.join(',')).join(' ');
  const T=[ // [지파, 꼭짓점, 이름 위치, 근거, 부분 이름]
   ['아셀',[W(40),[230,40],[230,360],W(360)],[160,210],'수 19:24–31'],
   ['납달리',[[230,40],[300,40],[300,100],[380,100],[380,300],[230,300]],[300,205],'수 19:32–39'],
   ['단',[[300,40],[430,40],[430,100],[300,100]],[365,68],'수 19:47','북쪽 단'],
   ['스불론',[[230,300],[340,300],[340,360],[230,360]],[285,334],'수 19:10–16'],
   ['잇사갈',[[340,300],[380,300],[380,400],[230,400],[230,360],[340,360]],[300,386],'수 19:17–23'],
   ['므낫세',[W(360),[230,360],[230,400],[380,400],[380,480],W(480)],[235,445],'수 17:1–13','서편 반'],
   ['에브라임',[W(480),[380,480],[380,550],[200,550],[200,520],W(520)],[295,512],'수 16장'],
   ['단',[W(520),[200,520],[200,600],W(600)],[138,565],'수 19:40–46','처음 기업'],
   ['베냐민',[[200,550],[380,550],[380,600],[200,600]],[290,578],'수 18:11–28'],
   ['유다',[W(600),[380,600],[380,860],[300,860],[300,780],W(780)],[225,690],'수 15장'],
   ['시므온',[W(780),[300,780],[300,860],W(860)],[170,822],'수 19:1–9','유다 안'],
   ['므낫세',[[380,100],[560,100],[560,360],[380,360]],[475,175],'수 13:29–31','동편 반'],
   ['갓',[[380,360],[560,360],[560,560],[380,560]],[470,455],'수 13:24–28'],
   ['르우벤',[[380,560],[560,560],[560,720],[380,720]],[470,635],'수 13:15–23']];
  let s=`<svg class="t12" viewBox="0 0 600 880" style="width:100%;max-width:560px;display:block;margin:6px auto;background:#e7dcc3;border-radius:10px">
   <polygon points="0,0 ${P([W(0),W(880)])} 0,880" fill="#7dd3fc"/><text x="30" y="470" font-size="15" fill="#0c4a6e" font-weight="700" transform="rotate(-90 30 470)">대해 (지중해)</text>
   <polygon points="380,720 560,720 560,880 380,880" fill="#c9bfa8"/><text x="470" y="800" text-anchor="middle" font-size="14" fill="#57534e" font-weight="700">모압</text>
   <polygon points="430,40 560,40 560,100 430,100" fill="#c9bfa8"/><text x="495" y="75" text-anchor="middle" font-size="11" fill="#57534e">아람·헤르몬</text>
   <text x="150" y="28" font-size="11" fill="#57534e" font-weight="700">↑ 시돈·두로 (수 19:28–29)</text>`;
  s+=T.map(([k,pts,[x,y],r,part])=>`<polygon class="tp" points="${P(pts)}" fill="${TRCOL[k]}" ${go('tribe',encodeURIComponent(k))}><title>${k}${part?' ('+part+')':''} — ${r}</title></polygon>`).join('');
  // 요단·갈릴리 바다·염해
  s+=`<line x1="380" y1="100" x2="380" y2="720" stroke="#0369a1" stroke-width="5"/><ellipse cx="380" cy="255" rx="15" ry="32" fill="#38bdf8" stroke="#0369a1" stroke-width="2"/>
   <ellipse cx="380" cy="665" rx="20" ry="62" fill="#38bdf8" stroke="#0369a1" stroke-width="2"/>
   <text x="400" y="300" font-size="10" fill="#0c4a6e" font-weight="700">← 긴네렛 바다</text><text x="403" y="670" font-size="10" fill="#0c4a6e" font-weight="700">염해</text><text x="386" y="520" font-size="10" fill="#0c4a6e" font-weight="700" transform="rotate(90 386 520)">요단</text>`;
  s+=T.map(([k,pts,[x,y],r,part])=>`<text class="tn" x="${x}" y="${y}" text-anchor="middle">${k}</text>${part?`<text class="tr" x="${x}" y="${y+14}" text-anchor="middle">(${part})</text>`:''}<text class="tr" x="${x}" y="${y+(part?27:15)}" text-anchor="middle">${r}</text>`).join('');
  s+=`<text x="110" y="652" font-size="10" fill="#713f12" font-style="italic">블레셋 해안도 유다 몫 (수 15:45–47)</text></svg>`;
  return s+`<div class="mu" style="font-size:12px;line-height:1.6">📐 <b>도식 — 실제 지형·거리·경계선 아님.</b> 여호수아 13–19장이 적은 지파들의 상대 위치(북→남, 요단 동편·서편)만 나타냄 · 분배받은 땅을 모두 차지했다고 볼 때(블레셋 해안 = 유다·단, 아셀 = 시돈 쪽까지)
    · 레위 = 땅 기업 없음, 각 지파 안의 48성읍 (수 13:14, 21장) · 시므온 = 유다 기업 안 (수 19:1·9) · 단 = 처음 기업을 잃고 북쪽으로 (수 19:47, 삿 18장) · 지파를 누르면 상세</div>`;
}
/* ───── 📖 책 읽기 (제2경전 포함) ───── */
async function showBook(arg){
  const [osis,ch]=decodeURIComponent(arg).split(':');
  const d=await api(`/api/book/${encodeURIComponent(osis)}${ch?'?ch='+encodeURIComponent(ch):''}`);
  const b=d.book,nmB=b.name_ko_catholic||b.bookName;
  const chs=d.chapters.map(c=>`<span class="chip" style="cursor:pointer;${c===d.ch?'background:#4f46e5;color:#fff':''}" data-go="book/${esc(b.osisName)}:${esc(c)}">${c==='0'?'머리말':c}</span>`).join('');
  const vs=d.verses.map(v=>`<div class="item" ${go('verse',v.id)}><b>${esc(okr(v.osisRef))}</b>${v.ref_cpdv&&v.ref_cpdv!==v.osisRef?` <span class="mu" style="font-size:11px">(CPDV ${esc(v.ref_cpdv)})</span>`:''} ${esc(vt(v))}`
    +(v.people.length||v.places.length?`<div style="margin-top:2px">${v.people.map(p=>`<span class="chip" ${go('person',p[0])}>👤 ${esc(p[1])}</span>`).join('')}${v.places.map(p=>`<span class="chip pl" ${go('place',p[0])}>📍 ${esc(p[1])}</span>`).join('')}</div>`:'')+`</div>`).join('');
  $('#detail').innerHTML=`<h2 style="margin:0">📖 ${esc(nmB)} <span class="mu">${d.ch==='0'?'머리말':d.ch+'장'}</span></h2>
   <div class="mu" style="font-size:12px;margin:2px 0 6px">${esc(b.bookName)} · ${b.canon==='deuterocanon'?'가톨릭 제2경전 — 본문 CPDV(퍼블릭 도메인), 장절은 불가타 번호':'66권'} · ${b.chapterCount}장 ${b.verseCount}절</div>
   <div style="margin-bottom:6px">${chs}</div>${vs||'<span class="mu">절 없음</span>'}`;
}
/* ───── 📚 자료 출처·라이선스 ───── */
const SOURCES=[ // [묶음, 자료, 쓰는 곳, 라이선스, 확인 필요?]
 ['성경 본문','개역한글 (대한성서공회, 1961)','구절 본문(기본) · 모든 근거 절 인용','퍼블릭 도메인으로 확정되지 않음 — 대한성서공회가 저작권을 주장. 개인 열람용으로만 쓰고 게임·배포에는 넣지 않음',1],
 ['성경 본문','OpenKr (bible-open-korean.json 현대어)','구절 본문(선택)','원 저장소 라이선스 확인 필요',1],
 ['성경 본문','King James Version (KJV, 1611)','영문 본문 · 율법·계명·절기의 영문','퍼블릭 도메인',0],
 ['성경 본문','World English Bible (WEB)','영문 본문(선택)','퍼블릭 도메인',0],
 ['성경 본문','Catholic Public Domain Version (CPDV, Ronald L. Conte Jr., 2009)','가톨릭 제2경전 7권(토빗·유딧·마카베오 상·하·지혜서·집회서·바룩) 본문 · 에스테르·다니엘 추가분 · 66권 중 에스테르·다니엘 대조 본문','퍼블릭 도메인 — 번역·편집자가 저작권을 포기(누구나 전부 또는 일부를 출판 가능, CPDV라는 이름만 상표로 쓸 수 없음)',0],
 ['성경 본문','가톨릭 『성경』(한국천주교주교회의, 2005) — 굿뉴스','제2경전 인물·지명의 한글 표기(이름만 대조, 본문은 싣지 않음)','© 한국천주교주교회의 — 본문은 복제하지 않고 고유명사 표기만 참고',1],
 ['기본 DB','Theographic Bible Metadata (Robert Rouse)','인물·장소·사건·구절 연결의 바탕 · 구절 연대(yearNum)','CC BY-SA 4.0',0],
 ['인물·지명','STEPBible TIPNR (Tyndale House, Cambridge)','인물·지명 식별·설명','CC BY 4.0',0],
 ['인물·지명','BibleData (Brady Stephenson)','인물·집단·Nave 연결','CC BY 4.0',0],
 ['인물·지명','Wikidata','한글 이름·인물·이집트 왕·아이템 연결','CC0 1.0',0],
 ['사전',"Easton's Bible Dictionary (1897)",'사전 설명','퍼블릭 도메인',0],
 ['사전',"Nave's Topical Bible (1896)",'주제 · 계명·십계명·율법 주제','퍼블릭 도메인',0],
 ['사전','Jewish Encyclopedia (1901–1906)','전승 인물·이름 뜻·신과 우상·613 계명 영문 목록','퍼블릭 도메인',0],
 ['사전','이름 뜻 목록 (name_meaning)','인물·시조 이름 뜻',"출처 표기 없음 — Hitchcock's Bible Names Dictionary(1869, 퍼블릭 도메인)와 같은 내용으로 보임",1],
 ['지리','OpenBible.info Bible Geocoding Data','장소 좌표·위치 후보·영역 다각형(@geo/ob)','CC BY 4.0',0],
 ['지리','Pleiades (고대 지명)','고대어 지명·좌표','CC BY 3.0',0],
 ['지리','UBS MARBLE 이동 경로 (© United Bible Societies 2023, Leen Ritmeyer)','성경 이동 경로 · UBS 이름·동식물·생활 자료','CC BY-SA 4.0',0],
 ['지리','ORBIS — Stanford Geospatial Network Model of the Roman World','로마 도로·항로 거리','출처 표시 — 원 사이트 라이선스 확인 필요',1],
 ['지도','OpenStreetMap 지도 타일','배경 지도','© OpenStreetMap 기여자 — ODbL',0],
 ['지도','Leaflet','지도 라이브러리','BSD-2-Clause',0],
 ['외부 사료(인용)','마이모니데스 《세페르 하미츠보트》 — 613 계명 목록','율법·계명','중세 문헌(퍼블릭 도메인) — 영문은 Jewish Encyclopedia',0],
 ['외부 사료(인용)','요세푸스 · 헤로도토스 · 크세노폰 · 폴리비오스 · 베게티우스 · 키케로','직급 체계(외부 사료)','고대 문헌 — 장·절만 인용',0],
 ['외부 사료(인용)','함무라비 법전 · 텔레피누 칙령 · 아마르나 서신 · 신앗수르 문서 · 베히스툰 비문','직급 체계(외부 사료)','고대 문서 — 이름·조항 번호만 인용',0],
 ['외부 사료(인용)','메사 비문 · 에그론 비문 · 실완 비문 · 므깃도 인장 · 빌라도 비문','직급 체계(고고학)','고대 비문 — 이름·내용만 인용',0],
 ['외부 사료(인용)','마카베오기 상·하(가톨릭 제2경전 — 성경 DB에는 CPDV 본문으로 들어 있음) · 미쉬나 · 디다케 · 이그나티우스 서신','직급 체계(중간기·신약·교부)','고대 문헌 — 장·절만 인용',0],
 ['이 프로젝트','한글 번역·분류·관계·명소·직급·절기 정리, 🎲 게임 추정치','613 계명 한글, 세력 관계, 명소 묶음 등','이 DB에서 만든 정리 (성경 본문 근거 절 표시) — 🎲 게임 값은 추정치',0],
];
const SRC_LINE='자료: 개역한글 · KJV/WEB/CPDV(퍼블릭 도메인) · Theographic(CC BY-SA 4.0) · STEPBible·BibleData·OpenBible(CC BY 4.0) · Wikidata(CC0) · Easton·Nave·Jewish Encyclopedia(퍼블릭 도메인) · UBS(CC BY-SA 4.0) · Pleiades(CC BY) · © OpenStreetMap';
function showSources(){
  const G=[...new Set(SOURCES.map(s=>s[0]))];
  $('#detail').innerHTML=`<h2 style="margin:0">📚 자료 출처·라이선스</h2>
   <div class="mu" style="font-size:12px;margin:4px 0">이 화면에 쓰인 자료와 라이선스 · <b style="color:#fcd34d">⚠ 표시</b>는 라이선스를 원 사이트에서 다시 확인해야 하는 자료 · CC BY·CC BY-SA 자료는 출처 표시가 필요하고, CC BY-SA 자료를 고쳐 다시 배포할 때는 같은 라이선스를 따라야 함</div>
   ${G.map(g=>sec(esc(g),`<table style="border-collapse:collapse;width:100%;font-size:13px">${SOURCES.filter(s=>s[0]===g).map(s=>`<tr style="border-bottom:1px solid var(--bd)">
     <td style="padding:5px 8px 5px 0;width:34%"><b>${esc(s[1])}</b></td><td style="padding:5px 8px;color:#cbd5e1">${esc(s[2])}</td>
     <td style="padding:5px 0;width:30%;${s[4]?'color:#fcd34d':''}">${s[4]?'⚠ ':''}${esc(s[3])}</td></tr>`).join('')}</table>`)).join('')}`;
}
/* ───── 🎖 시대별·문화별 직급 체계 ───── */
let RANKS=null;
const CULC={'쿰란 공동체':'#0f766e','유다(남왕국)':'#f59e0b','북이스라엘':'#a78bfa','아람':'#b91c1c','모압':'#9a3412','암몬':'#a16207','블레셋':'#0891b2','두로':'#7c3aed','헷(히타이트)':'#65a30d','메소포타미아(고바벨론)':'#c2410c','가나안(아마르나 시대)':'#15803d','헬라(셀레우코스)':'#0284c7','하스몬(유대)':'#4f46e5','로마(공화정)':'#be123c',
  '이스라엘':'#3b82f6','이스라엘(제사)':'#8b5cf6','유다·이스라엘':'#3b82f6','유다(귀환)':'#3b82f6','에돔':'#b45309','애굽':'#ca8a04','앗수르':'#dc2626','바벨론':'#ea580c','바사':'#0d9488','로마':'#be123c','유대':'#6366f1','초대 교회':'#16a34a'};
async function showRanks(arg){
  RANKS=RANKS||await api('/api/ranks');
  let bibleOnly=false;try{bibleOnly=localStorage.getItem('rankBibleOnly')==='1'}catch(e){}
  const R=bibleOnly?RANKS.filter(r=>r.source!=='외부 사료'):RANKS;
  const fm=/^r(\d+)$/.exec(arg||''),focus=fm?+fm[1]:null,fr=focus&&RANKS.find(r=>r.id===focus);
  const eras=[...new Set(R.map(r=>r.era))],sel=fr?fr.era:decodeURIComponent(arg||'all');
  rankLeft(focus);
  const vch=(id,ref)=>ref?`<span class="chip" style="cursor:pointer;font-size:11px" ${id?go('verse',id):''}>${esc(okrR(ref))}</span>`:'';
  const kids=(p,pool)=>pool.filter(r=>r.parent_id===p).sort((a,b)=>a.level-b.level||a.id-b.id);
  const ext=r=>r.source==='외부 사료',byId={};R.forEach(r=>byId[r.id]=r);
  const node=(r,pool,dep)=>`<div id="rk_${r.id}" style="margin:3px 0 3px ${dep*18}px;padding:4px 8px;border-left:3px ${ext(r)?'dashed':'solid'} ${CULC[r.culture]||'#64748b'};background:${ext(r)?'repeating-linear-gradient(135deg,#0b1220 0 10px,#111a2e 10px 20px)':'#0b1220'};border-radius:0 6px 6px 0">
     ${dep?'<span class="mu">└ </span>':''}<b>${esc(r.title_ko)}</b> <span class="mu" style="font-size:12px">${esc(r.title_en)}</span> <span class="badge" style="background:#334155">${esc(r.domain)}</span>
     ${ext(r)?'<span class="badge" style="background:#78350f" title="성경 본문이 아닌 외부 역사 자료">📚 외부 사료</span>':vch(r.verse_id,r.ref)}
     ${r.equiv_id&&byId[r.equiv_id]?` <span class="mu" style="font-size:12px">≈ 성경의</span> <b style="font-size:12px;color:#93c5fd">${esc(byId[r.equiv_id].title_ko)}</b> ${vch(byId[r.equiv_id].verse_id,byId[r.equiv_id].ref)}`:''}
     ${r.description?`<div style="font-size:12.5px">${esc(r.description)}</div>`:''}
     ${ext(r)&&r.source_detail?`<div style="font-size:11.5px;color:#fcd34d">출처: ${esc(r.source_detail)}</div>`:''}
     ${r.n_people?`<div style="font-size:12px">👤 ${r.people.map(p=>`<span class="chip" style="cursor:pointer;font-size:11px" ${go('person',p.id)}>${esc(p.name)}</span>`).join('')}${r.n_people>r.people.length?` <span class="mu">외 ${r.n_people-r.people.length}명</span>`:''}</div>`:''}</div>`
     +kids(r.id,pool).map(k=>node(k,pool,dep+1)).join('');
  const block=era=>{const E=R.filter(r=>r.era===era),cul=[...new Set(E.map(r=>r.culture))];
    return sec(`${esc(era)} <span class="mu" style="font-weight:400">— ${cul.map(esc).join(' · ')}</span>`,`<div style="display:flex;flex-wrap:wrap;gap:10px">${cul.map(c=>{const C=E.filter(r=>r.culture===c),ids=new Set(C.map(r=>r.id));
      const roots=C.filter(r=>!r.parent_id||!ids.has(r.parent_id));
      return `<div style="flex:1;min-width:300px;border:2px solid ${CULC[c]||'#64748b'};border-radius:10px;padding:6px 8px"><div style="font-weight:800;color:${CULC[c]||'#e2e8f0'}">${esc(c)}</div>${roots.map(r=>{
        const par=r.parent_id&&!ids.has(r.parent_id)?R.find(x=>x.id===r.parent_id):null;
        return (par?`<div class="mu" style="font-size:11px">↑ 윗 직급: ${esc(par.title_ko)} (${esc(par.era)})</div>`:'')+node(r,C,0)}).join('')}</div>`}).join('')}</div>`)};
  $('#detail').innerHTML=`<h2 style="margin:0">🎖 성경의 직급 체계 <span class="mu" style="font-size:14px">— 시대별·문화별 ${R.length}개 직급</span></h2>
   <div class="mu" style="font-size:12px;margin:4px 0">들여쓰기 = 윗 직급 아래 · 색 = 문화권 · 👤 = 인물 직책 칸이 같은 인물(시대 구분 없이 같은 낱말) · 직급 이름은 개역 표기, 영문 병기 · 근거 절을 누르면 본문
    · <span style="color:#fcd34d">빗금·점선 = 📚 외부 사료</span>(애굽·앗수르 문서, 헤로도토스, 요세푸스, 폴리비오스, 미쉬나, 이그나티우스, 비문·인장 — 성경 본문 아님) ${RANKS.filter(r=>r.source==='외부 사료').length}개</div>
   <label style="font-size:13px;cursor:pointer"><input type="checkbox" id="rkb" ${bibleOnly?'checked':''}> 성경 본문 직급만 보기</label>
   <div style="margin:6px 0">${['all',...eras].map(e=>`<span class="chip" style="cursor:pointer;${sel===e?'border-color:var(--ac);background:#0c4a6e':''}" data-go="ranks/${encodeURIComponent(e)}">${e==='all'?'전체':esc(e)} <small>${e==='all'?R.length:R.filter(r=>r.era===e).length}</small></span>`).join('')}</div>
   ${(sel==='all'?eras:[sel]).filter(e=>R.some(r=>r.era===e)).map(block).join('')}`;
  $('#rkb').onchange=e=>{try{localStorage.setItem('rankBibleOnly',e.target.checked?'1':'0')}catch(err){}showRanks(arg)};
  if(focus){const el=document.getElementById('rk_'+focus);if(el){el.scrollIntoView({block:'center'});el.style.outline='2px solid #fbbf24';setTimeout(()=>el.style.outline='',2500)}}
}
/* 왼쪽 패널 목록: 직급 (시대 › 문화 › 직급) */
function rankLeft(cur){
  const R=RANKS||[],el=$('#results');if(!el)return;const eras=[...new Set(R.map(r=>r.era))];
  el.innerHTML=`<b style="cursor:pointer" data-go="ranks/all">🎖 직급 ${R.length}개</b> <span class="mu" style="font-size:11px">· 📚 = 외부 사료</span>`+eras.map(e=>{const E=R.filter(r=>r.era===e);
    return `<details ${cur&&E.some(r=>r.id===cur)?'open':''}><summary class="st" style="cursor:pointer;margin:8px 0 2px">${esc(e)} <span class="mu">${E.length}</span></summary>${[...new Set(E.map(r=>r.culture))].map(c=>
      `<div class="mu" style="font-size:11px;margin:4px 0 0 4px;color:${CULC[c]||'#94a3b8'}">${esc(c)}</div>`+E.filter(r=>r.culture===c).map(r=>`<div class="item" data-go="ranks/r${r.id}" style="padding:2px 8px;margin-left:${(r.level-1)*8}px;${r.id===cur?'background:#273549;border-color:var(--ac)':''}">${r.source==='외부 사료'?'📚 ':''}${esc(r.title_ko)}</div>`).join('')).join('')}</details>`}).join('');
}
/* 왼쪽 패널 목록: 절기·히브리력 달 */
function feastLeft(cur){
  const D=FEASTS,el=$('#results');if(!D||!el)return;
  el.innerHTML=`<b style="cursor:pointer" data-go="feasts/all">📅 절기 ${D.feasts.length}개</b>`+
    [...new Set(D.feasts.map(f=>f.kind))].map(k=>`<div class="st" style="margin:8px 0 2px">${esc(k)}</div>`+D.feasts.filter(f=>f.kind===k).map(f=>`<div class="item" data-go="feasts/${f.seq}" style="padding:3px 8px;${String(f.seq)===String(cur)?'background:#273549;border-color:var(--ac)':''}"><b>${esc(f.name_ko)}</b> <span class="mu" style="font-size:12px">${f.month?f.month+'월 ':''}${esc(f.day)}</span></div>`).join('')).join('')+
    `<div class="st" style="margin:10px 0 2px">히브리력 열두 달</div>`+D.months.map(m=>`<div class="item" data-go="feasts/all" style="padding:2px 8px">${m.num}월 <b>${esc(m.name_ko)}</b> <span class="mu" style="font-size:12px">${esc(m.modern)}</span></div>`).join('');
}
/* ───── 📅 절기 · 히브리력 ───── */
let FEASTS=null;
async function showFeasts(arg){
  FEASTS=FEASTS||await api('/api/feasts');const D=FEASTS,F=D.feasts;feastLeft(arg);
  const vch=(id,ref)=>ref?`<span class="chip" style="cursor:pointer;font-size:11px" ${id?go('verse',id):''}>📖 ${esc(okrR(ref))}</span>`:'';
  const KC={'매주':'#64748b','매달':'#64748b','봄 절기':'#16a34a','가을 절기':'#ea580c','해':'#0d9488','후대 절기':'#7c3aed'};
  const cal=D.months.map(m=>{const fs=F.filter(f=>f.month===m.num);
    return `<div style="flex:1;min-width:120px;border:1px solid var(--bd);border-radius:8px;padding:5px 6px;background:#0b1220">
     <div style="font-weight:800">${m.num}월 <span style="color:#fbbf24">${esc(m.name_ko)}</span></div><div class="mu" style="font-size:11px">${esc(m.name_en)} · 지금 ${esc(m.modern)}</div>
     <div style="font-size:11px">${vch(m.verse_id,m.ref)}</div>
     ${fs.map(f=>`<div style="font-size:12px;margin-top:2px;cursor:pointer;color:${KC[f.kind]||'#e2e8f0'}" data-go="feasts/${f.seq}">● ${esc(f.name_ko)} <span class="mu">${esc(f.day)}</span></div>`).join('')}</div>`}).join('');
  const card=f=>{const more=JSON.parse(f.refs||'[]'),mz=JSON.parse(f.mitzvot||'[]');
    return `<div id="fe_${f.seq}" style="margin:8px 0;padding:8px 12px;border-left:5px solid ${KC[f.kind]||'#64748b'};background:#0b1220;border-radius:0 10px 10px 0">
     <div><b style="font-size:16px">${esc(f.name_ko)}</b> <span class="mu">${esc(f.name_en)} · ${esc(f.name_heb)}</span> <span class="badge" style="background:${KC[f.kind]||'#64748b'}">${esc(f.kind)}</span>${f.pilgrimage?' <span class="badge" style="background:#b45309">세 순례 절기</span>':''}</div>
     <div style="font-size:13px">📅 ${f.month?f.month+'월 ':''}${esc(f.day)}${f.duration?' · '+esc(f.duration):''}${f.season?' · '+esc(f.season):''}</div>
     <div style="margin-top:3px"><b>의미</b> ${esc(f.meaning)}${f.practice?`<br><b>지키는 법</b> ${esc(f.practice)}`:''}${f.nt?`<br><b>신약</b> ${esc(f.nt)} ${vch(f.nt_verse_id,f.nt_ref)}`:''}</div>
     <div style="margin-top:3px">${vch(f.verse_id,f.ref)}${more.map(r=>vch(D.vid[r.replace(/-\d+$/,'')],r)).join('')}</div>
     <details><summary style="cursor:pointer;font-size:12px">제정 본문 (개역·KJV)</summary><div style="font-size:13px;line-height:1.55">${esc(f.text_ko)}</div><div class="mu" style="font-size:12px;font-style:italic">${esc(f.text_en)}</div></details>
     ${mz.length?`<div style="font-size:12px">📜 613 계명: ${mz.map(i=>D.mitzvot[i]?`<span class="chip" style="cursor:pointer;font-size:11px" data-go="law/${i}" title="${esc(D.mitzvot[i].text_en)}">${i[0]==='P'?'해야':'금지'} ${esc(D.mitzvot[i].num_label)} ${esc(D.mitzvot[i].text_ko)}</span>`:'').join('')}</div>`:''}</div>`};
  const groups=['매주','매달','봄 절기','가을 절기','해','후대 절기'];
  $('#detail').innerHTML=`<h2 style="margin:0">📅 성경의 절기 <span class="mu" style="font-size:14px">— ${F.length}개 · 히브리력 열두 달</span></h2>
   <div class="mu" style="font-size:12px;margin:4px 0">세 순례 절기 — 모든 남자는 일 년에 세 번 여호와 앞에 보일 것: 무교절·칠칠절·초막절 ${vch(null,'Deut.16.16')} · 봄 절기는 첫째 달, 가을 절기는 일곱째 달 (레 23장) · 달은 음력이라 지금 달력과는 해마다 다름</div>
   ${sec('🗓 히브리력과 절기',`<div style="display:flex;flex-wrap:wrap;gap:6px">${cal}</div>`)}
   ${groups.map(g=>{const a=F.filter(f=>f.kind===g);return a.length?sec(`${esc(g)} (${a.length})`,a.map(card).join('')):''}).join('')}
   <div class="mu" style="font-size:11px">근거: 개역한글·KJV 본문 · 613 계명은 마이모니데스 목록 · 수전절은 구약 정경 이후(마카비 시대)의 절기로 요 10:22에 나옴</div>`;
  if(arg&&arg!=='all'){const el=document.getElementById('fe_'+arg);if(el){el.scrollIntoView({block:'center'});el.style.outline='2px solid #fbbf24';setTimeout(()=>el.style.outline='',2500)}}
}
/* ───── 🗂 아이템 묶음 (제단 = 하위 갈래·섬긴 대상 · 그 밖 = 명소 종류) ───── */
const SIDEC={'여호와':'#3b82f6','금송아지':'#f59e0b','다른 신':'#ef4444','증거':'#14b8a6','이방인':'#a855f7'};
const GICON={'성물':'✡','동물':'🐑','무기':'⚔','소유물':'👜','도구':'🔨','운송':'🚢','악기':'🎺','건축물':'🏛','제단':'🔥','무덤·매장지':'⚰','성·성벽':'🏰','우물·못':'💧','성문':'🚪','망대·탑':'🗼','궁·건물':'🏛','성전·성소':'⛪','산당':'⛰','신전':'🗿','기념비':'🪨','타작마당':'🌾','성전 시설':'🏺','우상 신당':'🐂','풀무':'🔥'};
async function groupChips(cur){const G=await api('/api/itemgroups').catch(()=>[]);
  const on=k=>k===cur?'border-color:var(--ac);background:#0c4a6e':'';
  const ch=g=>`<span class="chip" style="cursor:pointer;${on(g.grp)}" data-go="itemgroup/${encodeURIComponent(g.grp)}">${GICON[g.grp.replace('분류:','')]||(g.type==='분류'?'🗝':'🗂')} ${esc(g.grp.replace('분류:',''))} <small>${g.n}</small></span>`;
  const L=G.filter(g=>g.type==='명소'),C=G.filter(g=>g.type==='분류'),tot=C.reduce((a,g)=>a+g.n,0);
  return G.length?`<div style="margin:4px 0"><b class="mu" style="font-size:12px">🏛 명소</b> <span class="chip" style="cursor:pointer;${on('전체')}" data-go="itemgroup/${encodeURIComponent('전체')}">명소 전체</span>${L.map(ch).join('')}</div>
    <div style="margin:4px 0"><b class="mu" style="font-size:12px">🗝 아이템 분류</b> <span class="chip" style="cursor:pointer;${on('아이템 전체')}" data-go="itemgroup/${encodeURIComponent('아이템 전체')}">아이템 전체 <small>${tot}</small></span>${C.map(ch).join('')}</div>`:''}
async function showItemGroup(g){
  g=decodeURIComponent(g);const D=await api('/api/itemgroup/'+encodeURIComponent(g)),I=D.items,alt=g==='제단',allv=g==='전체',catv=g.startsWith('분류:')||g==='아이템 전체';
  const vch=(id,ref)=>ref?`<span class="chip" style="cursor:pointer;font-size:11px" ${id?go('verse',id):''}>${esc(okrR(ref))}</span>`:'';
  const pts=[];I.forEach(it=>it.places.forEach(p=>{if(p.latitude)pts.push({id:p.place_id,name_ko:it.name_ko,displayTitle:p.name_ko||p.displayTitle,latitude:p.latitude,longitude:p.longitude,
    kind:alt?('g_'+it.side):'center',label:`${esc(p.name_ko||'')}${it.deity?' · '+esc(it.deity):''}${p.conf==='문맥'?' · 자리: 문맥':''}`})}));
  const subs=[...new Set(I.map(it=>it.sub||'기타'))];
  const sideN=s=>I.filter(it=>it.side===s).length;
  const summary=alt?`<div style="line-height:1.7;font-size:13.5px;padding:8px 12px;border:1px solid var(--bd);border-radius:10px;background:#0b1220">
    <b>제단</b>(히브리어 미즈베아흐 — '잡는 곳')은 제물을 드리는 곳. 성경의 첫 제단은 홍수 뒤 노아의 제단 ${vch(null,'Gen.8.20')}.<br>
    · <b>쌓는 법</b>: 흙이나 <b>다듬지 않은 돌</b>로 쌓고 층계로 오르지 말라 ${vch(null,'Exod.20.24-26')} · 성막 번제단은 조각목에 놋 ${vch(null,'Exod.27.1-8')}, 분향단은 금 ${vch(null,'Exod.30.1-10')}<br>
    · <b>한 곳 예배</b>: 아무 곳에서나 번제를 드리지 말고 여호와께서 택하신 곳에서만 ${vch(null,'Deut.12.13-14')} — 그래서 요단 동편 지파는 엣 제단이 제사용이 아니라 '증거'라고 해명 ${vch(null,'Josh.22.26-27')}<br>
    · <b>다른 신의 제단</b>은 헐라 ${vch(null,'Exod.34.13')}${vch(null,'Deut.7.5')} — 기드온이 바알의 단을 헐고 ${vch(null,'Judg.6.28')}, 요시야가 벧엘 단과 므낫세의 단들을 헐음 ${vch(null,'2Kgs.23.12-15')}<br>
    <div style="margin-top:6px">${Object.keys(SIDEC).filter(sideN).map(s=>`<span class="badge" style="background:${SIDEC[s]}">${esc(s)} ${sideN(s)}</span>`).join(' ')}
     <span class="mu" style="font-size:12px">· 하위 갈래: ${subs.map(s=>esc(s)+' '+I.filter(it=>it.sub===s).length).join(' · ')}</span></div></div>`:'';
  const row=it=>`<div style="margin:4px 0;padding:5px 9px;border-left:4px solid ${alt?SIDEC[it.side]||'#64748b':'#64748b'}">
     <span class="chip" style="cursor:pointer" ${go('item',it.item_id)}>🗝 ${esc(it.name_ko)}</span> <span class="mu" style="font-size:12px">${esc(it.name_en||'')}</span>
     ${it.deity?`<span class="badge" style="background:${SIDEC[it.side]||'#64748b'}">${esc(it.deity)}</span>`:''} ${vch(it.verse_id,it.first_ref)}
     <div style="font-size:12.5px">${it.places.length?it.places.map(p=>`<span class="chip pl" style="cursor:pointer;font-size:12px" ${go('place',p.place_id)}>📍 ${esc(p.name_ko||p.displayTitle||'')}${p.lm_ko?' › '+esc(p.lm_ko):''}</span>${p.conf==='문맥'?'<span class="badge" style="background:#78350f">자리: 문맥</span>':''}${p.movable?'<small class="mu">(이동식)</small>':''}`).join(''):'<span class="mu">📍 자리 불명 (본문에 없음)</span>'}
      <span class="mu">${esc(it.note||it.description||'')}${it.fate?' · 최후: '+esc(it.fate):''}</span></div></div>`;
  $('#detail').innerHTML=`<h2 style="margin:0">${allv?'🏛 명소 전체':g==='아이템 전체'?'🗝 아이템 전체':catv?`${GICON[g.slice(3)]||'🗝'} 아이템 분류: ${esc(g.slice(3))}`:`${GICON[g]||'🗂'} ${esc(g)} 묶음`} <span class="mu" style="font-size:14px">— ${I.length}개</span></h2>
   ${catv?`<div class="mu" style="font-size:12px;margin:4px 0">DB의 모든 아이템 — 세부분류별 · 📍 = 명소 위치 또는 아이템 장소·주인/이동 기록의 장소 · 이름을 누르면 상세</div>`:''}
   ${allv?'<div class="mu" style="font-size:12px;margin:4px 0">성경에 나오는 인공 고정 구조물 — 제단·무덤·성·우물·성문·망대·궁·성전 등. 종류를 누르면 그 묶음의 요약·지도 (제단은 여호와/다른 신 갈래까지)</div>':''}
   ${await groupChips(g)}
   ${summary}
   ${pts.length?sec(`🗺 위치 (${pts.length}곳)`,`<div id="map"></div><div class="legend">${alt?Object.keys(SIDEC).filter(sideN).map(s=>`<i style="background:${SIDEC[s]}"></i>${esc(s)}`).join(''):'<i style="background:#fbbf24"></i>명소 위치'}</div>`):''}
   ${subs.map(s=>sec(`${esc(s)} (${I.filter(it=>(it.sub||'기타')===s).length})`,I.filter(it=>(it.sub||'기타')===s).map(row).join(''))).join('')}
   <div class="mu" style="font-size:11px">근거: 성경 본문 구절 · 묶음(item_group)·명소(item_landmark) 표 · '자리: 문맥' = 본문이 자리를 직접 적지 않고 앞뒤 문맥으로 본 것</div>`;
  if(pts.length)drawMap(pts);
}
/* ───── 📜 율법·계명: 예수님의 요약 · 십계명 · 613 계명 (영문·한글) ───── */
let LAW=null;
const okrR=r=>{if(!r)return '';const m=r.match(/^([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)(?:-(\d+))?$/);return m?(OKB[m[1]]||m[1])+' '+m[2]+':'+m[3]+(m[4]?'–'+m[4]:''):r};
async function showLaw(arg){
  LAW=LAW||await api('/api/law');const D=LAW;
  const vchip=(id,ref)=>`<span class="chip" style="cursor:pointer;font-size:12px" ${id?go('verse',id):''}>📖 ${esc(okrR(ref))}</span>`;
  const GC={'하나님 사랑':'#2563eb','이웃 사랑':'#16a34a','둘 다':'#7c3aed'};
  const S=D.summary,big=S.filter(s=>s.seq<=3),rest=S.filter(s=>s.seq>3);
  const card=(s,col)=>`<div style="flex:1;min-width:260px;border:2px solid ${col};border-radius:12px;padding:10px 12px;background:#0b1220">
     <div style="font-weight:800;font-size:15px;color:${col}">${esc(s.title_ko)}</div><div class="mu" style="font-size:12px">${esc(s.title_en)}</div>
     <div style="margin:6px 0;line-height:1.6">${esc(s.text_ko)}</div><div class="mu" style="font-size:12px;font-style:italic">${esc(s.text_en)} (KJV)</div>
     <div style="margin-top:4px">${vchip(s.verse_id,s.ref)}${s.cites?` ← 인용 ${vchip(s.cites_verse_id,s.cites)}`:''}</div></div>`;
  const sumH=`<div style="display:flex;gap:10px;flex-wrap:wrap">${card(big[0],GC['하나님 사랑'])}${card(big[1],GC['이웃 사랑'])}</div>
    <div style="margin:8px 0;padding:8px 12px;border-radius:10px;background:#1e293b;border-left:4px solid #7c3aed"><b>${esc(big[2].title_ko)}</b> <span class="mu">${esc(big[2].title_en)}</span><br>${esc(big[2].text_ko)} <span class="mu" style="font-style:italic">${esc(big[2].text_en)}</span> ${vchip(big[2].verse_id,big[2].ref)}</div>
    <details><summary style="cursor:pointer">율법을 요약한 다른 본문 ${rest.length}곳 (예수님·바울·야고보·모세·미가)</summary>${rest.map(s=>`<div style="margin:6px 0;padding:6px 10px;border-left:3px solid ${GC[s.great]||'#64748b'}">
      <span class="badge" style="background:${GC[s.great]||'#64748b'}">${esc(s.great)}</span> <b>${esc(s.title_ko)}</b> <span class="mu">${esc(s.title_en)} · ${esc(s.speaker)}</span><br>
      ${esc(s.text_ko)}<br><span class="mu" style="font-size:12px;font-style:italic">${esc(s.text_en)}</span> ${vchip(s.verse_id,s.ref)}${s.cites?` ← ${vchip(s.cites_verse_id,s.cites)}`:''}</div>`).join('')}</details>`;
  const mzById={};D.mitzvot.forEach(m=>mzById[m.id]=m);
  /* 돌판: 위가 둥근 아치 · 돌 질감 · 새긴 글씨 */
  const sch=(id,ref)=>ref?`<span class="schip" ${id?go('verse',id):''}>📖 ${esc(okrR(ref))}</span>`:'';
  const tcard=t=>`<div class="tcmd">
     <div class="tnum">${t.num||'序'}</div><div style="flex:1;min-width:0">
     <div class="tko">${esc(t.title_ko)}</div><div class="ten">${esc(t.title_en)}</div>
     <div class="tsub">유대 ${esc(t.num_jewish)} · 가톨릭·루터 ${esc(t.num_catholic)}</div>
     <details><summary>본문 (개역·KJV)</summary><div class="ttx">${esc(t.text_ko)}</div><div class="ttx" style="font-style:italic;opacity:.8">${esc(t.text_en)}</div></details>
     <div>${sch(t.exod_verse_id,t.exod_ref)}${sch(t.deut_verse_id,t.deut_ref)}${JSON.parse(t.mitzvot||'[]').map(i=>mzById[i]?`<span class="schip" data-go="law/${i}" title="${esc(mzById[i].text_ko)}">613: ${i[0]==='P'?'해야':'금지'} ${esc(mzById[i].num_label)}</span>`:'').join('')}</div></div></div>`;
  const T=D.ten;
  const tenH=`<div class="tablets">
    <div class="tprolog">${tcard(T[0])}</div>
    <div class="tpair">
     <div class="tablet"><div class="thead">첫째 돌판<small>하나님 사랑 · 1–4</small></div>${T.filter(t=>t.num>=1&&t.num<=4).map(tcard).join('')}</div>
     <div class="tablet"><div class="thead">둘째 돌판<small>이웃 사랑 · 5–10</small></div>${T.filter(t=>t.num>=5).map(tcard).join('')}</div></div>
    <div class="mu" style="font-size:11px;text-align:center;margin-top:6px">"여호와께서 시내산 위에서 모세에게 이르시기를 마치신 때에 증거판 둘을 모세에게 주시니 이는 돌판이요 하나님이 친히 쓰신 것이더라" (출 31:18)</div></div>
    <div class="mu" style="font-size:12px">번호 매김은 전통마다 다름 — 개신교(개혁)·정교회: 위 순서 · 유대: 서문(출 20:2)이 1계명, 다른 신·우상이 합쳐 2계명 · 가톨릭·루터: 다른 신·우상이 1계명, 탐심이 9(아내)·10(재물)로 나뉨</div>`;
  const cats=[...new Set(D.mitzvot.map(m=>m.category))];const tot=c=>D.mitzvot.filter(m=>m.category===c).reduce((a,m)=>a+m.n,0);
  cats.sort((a,b)=>tot(b)-tot(a));
  $('#detail').innerHTML=`<h2 style="margin:0">📜 율법·계명</h2>
   <div class="mu" style="font-size:12px;margin:4px 0">예수님은 율법 전체를 두 계명 — 하나님 사랑과 이웃 사랑 — 으로 요약하셨다 (마 22:37–40). 십계명의 두 돌판과 613 계명도 이 두 줄기로 나눠 볼 수 있다.</div>
   ${sec('✝ 예수님의 율법 요약 — 첫째 계명과 둘째 계명',sumH)}
   ${sec('🪨 십계명 — 출애굽기 20장 · 신명기 5장',`<div id="lawten">${tenH}</div>`)}
   ${sec('📜 613 계명 — 마이모니데스 목록 (해야 할 것 248 · 하지 말 것 365)',`
    <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:6px">
     <select id="lk"><option value="">해야·금지 전체</option><option value="P">해야 할 계명 248</option><option value="N">하지 말아야 할 계명 365</option></select>
     <select id="lg"><option value="">하나님·이웃 전체</option><option value="하나님 사랑">하나님 사랑 ${D.mitzvot.filter(m=>m.great==='하나님 사랑').reduce((a,m)=>a+m.n,0)}</option><option value="이웃 사랑">이웃 사랑 ${D.mitzvot.filter(m=>m.great==='이웃 사랑').reduce((a,m)=>a+m.n,0)}</option></select>
     <select id="lc"><option value="">분류 전체 (${cats.length})</option>${cats.map(c=>`<option>${esc(c)}</option>`).join('')}</select>
     <label class="mu"><input type="checkbox" id="len" checked> 영문 보기</label>
     <input id="lq" placeholder="한글·영문 검색" style="flex:1;min-width:140px"></div>
    <div style="display:flex;flex-wrap:wrap;gap:2px;margin-bottom:6px">${cats.map(c=>{const n=tot(c);return `<span class="chip" style="cursor:pointer;font-size:12px" onclick="document.getElementById('lc').value='${esc(c)}';drawLaw()">${esc(c)} <b>${n}</b></span>`}).join('')}</div>
    <div id="lawlist"></div>
    <div class="mu" style="font-size:11px;margin-top:6px">출처: 마이모니데스 《세페르 하미츠보트》 목록 — Jewish Encyclopedia (1906, 퍼블릭 도메인) 'Commandments, the 613' 영문 · 한글 번역·분류·하나님/이웃 구분은 이 DB에서 붙임 (분류는 내용 기준, 랍비 전통의 해석이 들어 있음) · 원문은 몇 계명을 묶어 적은 곳이 있어 405항목 = 613 계명</div>`)}`;
  ['lk','lg','lc','len'].forEach(k=>$('#'+k).onchange=drawLaw);$('#lq').oninput=drawLaw;
  drawLaw();
  if(arg&&arg!=='all'){const el=arg==='ten'?$('#lawten'):document.getElementById('mz_'+arg);if(el){el.scrollIntoView({block:'center'});el.style.outline='2px solid #fbbf24';setTimeout(()=>el.style.outline='',2500)}}
}
function drawLaw(){
  const D=LAW,k=$('#lk').value,g=$('#lg').value,c=$('#lc').value,en=$('#len').checked,q=$('#lq').value.trim().toLowerCase();
  const L=D.mitzvot.filter(m=>(!k||m.kind===k)&&(!g||m.great===g)&&(!c||m.category===c)&&(!q||(m.text_ko+' '+m.text_en+' '+m.category).toLowerCase().includes(q)));
  const groups=[...new Set(L.map(m=>m.category))];
  $('#lawlist').innerHTML=`<div class="mu" style="font-size:12px">${L.length}항목 · ${L.reduce((a,m)=>a+m.n,0)}계명</div>`+groups.map(cg=>{const a=L.filter(m=>m.category===cg);
    return `<div class="st" style="margin-top:10px">${esc(cg)} <span class="mu">${a.reduce((s,m)=>s+m.n,0)}</span></div>`+a.map(m=>{const refs=JSON.parse(m.refs||'[]');
      return `<div id="mz_${m.id}" style="margin:3px 0;padding:4px 8px;border-left:3px solid ${m.kind==='P'?'#22c55e':'#ef4444'}">
       <span class="badge" style="background:${m.kind==='P'?'#15803d':'#b91c1c'}">${m.kind==='P'?'해야':'금지'} ${esc(m.num_label)}</span>
       <span class="badge" style="background:${m.great==='하나님 사랑'?'#1d4ed8':'#15803d'}">${esc(m.great)}</span>${m.ten?`<span class="badge" style="background:#b45309;cursor:pointer" data-go="law/ten">십계명 ${m.ten}</span>`:''}
       <b>${esc(m.text_ko)}</b>${en?`<br><span class="mu" style="font-size:12px;font-style:italic">${esc(m.text_en)}</span>`:''}
       <div>${refs.map(o=>`<span class="chip" style="cursor:pointer;font-size:11px" ${D.vid[o]?go('verse',D.vid[o]):''}>${esc(okrR(o))}</span>`).join('')}</div></div>`}).join('')}).join('');
}
/* ───── 세력 관계도 (group_relation) ───── */
const RTC={'전쟁':['#ef4444','⚔',''],'정복·지배':['#f97316','👑',''],'압제':['#c026d3','⛓',''],'동맹·우호':['#22c55e','🤝','6 4'],'언약':['#38bdf8','📜','6 4'],
  '혼인':['#ec4899','💍','2 4'],'다툼':['#eab308','💢','8 3'],'분열·배반':['#94a3b8','✂','10 4'],'형제':['#e2e8f0','🧬','1 5']};
/* 대략의 방향 배치 (가운데 = 이스라엘 지파, 둘레 = 주변 민족 — 지리 지도 아님) */
const RPOS={'이스라엘':[450,360],'단':[450,215],'에브라임':[385,295],'므낫세':[525,275],'갓':[575,355],'르우벤':[565,445],'베냐민':[385,400],'유다':[440,490],'시므온':[345,540],
  '시돈':[370,70],'두로':[275,110],'아람':[600,110],'앗수르':[760,80],'메대':[870,140],'바벨론':[845,250],'바사':[870,360],'암몬':[730,300],'모압':[730,450],'이스마엘':[860,480],
  '미디안':[780,580],'에돔':[640,600],'아말렉':[500,660],'겐':[350,650],'애굽':[170,630],'블레셋':[210,470],'로마':[60,240],
  '가나안':[230,255],'헷':[130,190],'기르가스':[120,300],'히위':[265,170],'브리스':[140,390],'기브온':[290,385],'여부스':[300,450],'아모리':[660,200]};
const yrKo=y=>y==null?'':(y<0?`기원전 약 ${-y}년`:`기원후 약 ${y}년`);
const byYear=(a,b)=>(a.year??9999)-(b.year??9999)||a.id-b.id;
function relLine(r){const c=RTC[r.type]||['#888',''];return `${r.year!=null?`<span class="badge" style="background:#1e293b;border:1px solid #475569;min-width:92px;text-align:center" title="${esc((r.year_src||'')+' — Theographic 연대 기준 추정')}">${yrKo(r.year)}</span> `:''}<span style="color:${c[0]}">${c[1]}</span> <b>${esc(r.a)}</b> ${r.directed?'→':'↔'} <b>${esc(r.b)}</b> <span class="badge" style="background:${c[0]};color:#0b1220">${esc(r.type)}</span>${r.period?` <span class="mu" style="font-size:12px">${esc(r.period)}</span>`:''}
  <span class="chip" style="cursor:pointer;font-size:12px" ${go('verse',r.verse_id)} title="${esc(r.quote||'')}">${esc(okr(r.ref))}</span> <span class="mu" style="font-size:12px">${esc(r.note||'')}</span>`}
async function relGraph(){
  const el=$('#relg');if(!el)return;
  const D=await api('/api/group_relations').catch(()=>null);if(!D||!D.relations.length){el.innerHTML='<span class="mu">관계 자료 없음</span>';return}
  const R=D.relations.slice().sort(byYear),pos=k=>RPOS[k]||[450,700];
  const ys=R.map(r=>r.year).filter(y=>y!=null),y0=Math.min(...ys),y1=Math.max(...ys);
  const cnt={};R.forEach(r=>cnt[r.type]=(cnt[r.type]||0)+1);
  const pairN={},pairI={};R.forEach(r=>{const p=[r.a,r.b].sort().join('|');pairN[p]=(pairN[p]||0)+1});
  let s=`<svg viewBox="0 0 940 700" style="width:100%;background:#0b1220;border:1px solid var(--bd);border-radius:10px" id="relsvg"><defs>${Object.entries(RTC).map(([t,c],i)=>`<marker id="ra${i}" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0L10,5L0,10z" fill="${c[0]}"/></marker>`).join('')}</defs>
   <ellipse cx="460" cy="380" rx="170" ry="210" fill="#1e293b" stroke="#334155" stroke-dasharray="4 4"/><text x="460" y="185" text-anchor="middle" font-size="11" fill="#64748b">이스라엘 지파</text>`;
  const TI=Object.keys(RTC);
  R.forEach((r,i)=>{const [x1,y1]=pos(r.a),[x2,y2]=pos(r.b),p=[r.a,r.b].sort().join('|'),k=(pairI[p]=(pairI[p]||0)+1)-1,n=pairN[p];
    const off=(k-(n-1)/2)*34,mx=(x1+x2)/2,my=(y1+y2)/2,dx=x2-x1,dy=y2-y1,L=Math.hypot(dx,dy)||1,qx=mx-dy/L*off,qy=my+dx/L*off;
    const sh=24/L,ex=x2-dx*sh,ey=y2-dy*sh,c=RTC[r.type]||['#888','',''],ti=TI.indexOf(r.type);
    s+=`<path class="re" data-t="${esc(r.type)}" data-y="${r.year??''}" data-a="${esc(r.a)}" data-b="${esc(r.b)}" d="M${x1},${y1} Q${qx},${qy} ${ex},${ey}" fill="none" stroke="${c[0]}" stroke-width="2.6" stroke-dasharray="${c[2]}" opacity=".85" ${r.directed?`marker-end="url(#ra${ti})"`:''} style="cursor:pointer" ${go('verse',r.verse_id)}><title>${yrKo(r.year)} · ${esc(r.a)} ${r.directed?'→':'↔'} ${esc(r.b)} · ${esc(r.type)} · ${esc(okr(r.ref))}\n${esc(r.note||'')}</title></path>`});
  D.nodes.forEach(n=>{const [x,y]=pos(n.key),isT=n.level==='지파'||n.key==='이스라엘',col=TRCOL[n.key]||LVC[n.level]||'#475569',r=n.key==='이스라엘'?30:isT?20:22;
    s+=`<g class="rn" data-k="${esc(n.key)}" style="cursor:pointer" ${go('tribe',encodeURIComponent(n.key))}><circle cx="${x}" cy="${y}" r="${r}" fill="${col}" stroke="#fff" stroke-width="2"/>
     <text x="${x}" y="${y+4}" text-anchor="middle" font-size="${n.key.length>3?11:13}" font-weight="800" fill="${isT?'#0b1220':'#fff'}" style="pointer-events:none">${esc(n.key)}</text></g>`});
  s+='</svg>';
  el.innerHTML=`<div style="display:flex;flex-wrap:wrap;gap:4px 10px;margin:4px 0">${Object.entries(RTC).filter(([t])=>cnt[t]).map(([t,c])=>`<label style="font-size:12px;cursor:pointer;white-space:nowrap"><input type="checkbox" class="rtf" value="${esc(t)}" checked> <i style="display:inline-block;width:18px;height:0;border-top:3px ${c[2]?'dashed':'solid'} ${c[0]};vertical-align:middle"></i> ${c[1]} ${esc(t)} <span class="mu">${cnt[t]}</span></label>`).join('')}</div>`+s+
   `<div class="mu" style="font-size:12px;margin-top:4px">화살표 = 공격·지배·압제·배반하는 쪽 → 받는 쪽 · 선을 누르면 근거 구절, 동그라미를 누르면 그 집단 설명 · 동그라미에 마우스 = 그 집단 관계만 강조 · 배치는 대략의 방향(지리 지도 아님) · 북이스라엘은 선지서 표현대로 '에브라임'(사 7:2·17)</div>
   <div style="margin:8px 0;display:flex;align-items:center;gap:8px;flex-wrap:wrap"><b style="font-size:13px">⏳ 연대</b>
    <input type="range" id="ryr" min="${y0}" max="${y1}" value="${y1}" step="1" style="flex:1;min-width:220px">
    <span id="ryrl" style="font-size:13px;min-width:170px"></span><label class="mu" style="font-size:12px"><input type="checkbox" id="ryra"> 그 해 앞뒤 150년만</label></div>
   <details open style="margin-top:6px"><summary style="cursor:pointer;font-weight:700">📜 연대순 관계 목록 (${R.length})</summary><div id="rlist"></div>
    <div class="mu" style="font-size:11px">연대 = 근거 구절의 연대(Theographic 자료, 추정) — 구절에 값이 없으면 같은 장·같은 책의 가까운 구절 연대, 눅 2:1은 헤롯 왕 때(기원전 약 4년)로 고정 · 학자마다 연대가 다름(왕 계보 화면은 Thiele 연대)</div></details>`;
  const svg=$('#relsvg'),apply=()=>{const on=new Set([...el.querySelectorAll('.rtf:checked')].map(x=>x.value)),Y=+$('#ryr').value,win=$('#ryra').checked;
    const vis=r=>on.has(r.type)&&(r.year==null||(r.year<=Y&&(!win||r.year>=Y-150)));
    $('#ryrl').textContent=(win?`${yrKo(Y-150)} ~ `:'~ ')+yrKo(Y);
    svg.querySelectorAll('.re').forEach(p=>{const y=p.dataset.y===''?null:+p.dataset.y;p.style.display=on.has(p.dataset.t)&&(y==null||(y<=Y&&(!win||y>=Y-150)))?'':'none'});
    $('#rlist').innerHTML=R.filter(vis).map(r=>`<div style="margin:3px 0">${relLine(r)}</div>`).join('')||'<span class="mu">이 범위에 관계 없음</span>'};
  el.querySelectorAll('.rtf').forEach(x=>x.onchange=apply);$('#ryr').oninput=apply;$('#ryra').onchange=apply;apply();
  svg.querySelectorAll('.rn').forEach(g=>{g.onmouseenter=()=>svg.querySelectorAll('.re').forEach(p=>p.style.opacity=(p.dataset.a===g.dataset.k||p.dataset.b===g.dataset.k)?'1':'.08');
    g.onmouseleave=()=>svg.querySelectorAll('.re').forEach(p=>p.style.opacity='.85')});
}
function twelveTribes(){
  const c=v=>v===1?'<td style="text-align:center;color:#4ade80">●</td>':v===0?'<td style="text-align:center;color:#64748b">—</td>':`<td style="text-align:center;font-size:12px">${esc(v)}</td>`;
  const MC={'레아':'#f59e0b','라헬':'#ec4899'};
  const rows=T12.map(r=>{const k=r[0].trim(),sub=r[0].startsWith(' ');return `<tr style="${sub?'background:#132036':''}"><td style="white-space:nowrap;${sub?'padding-left:18px':''}"><span ${go('tribe',encodeURIComponent(k))} style="cursor:pointer;text-decoration:underline dotted">${sub?'└ ':''}${esc(k)}</span></td>
    <td style="font-size:12px;color:${MC[r[1]]||'var(--mu)'}">${esc(r[1])}</td><td style="text-align:center" class="mu">${r[2]}</td>${c(r[3])}${c(r[4])}<td style="font-size:12px">${esc(r[5])}</td>${c(r[6])}${c(r[7])}${c(r[8])}${c(r[9])}</tr>`}).join('');
  const th='style="padding:4px 6px;text-align:center;color:var(--mu);font-weight:600;font-size:12px;border-bottom:1px solid var(--bd)"';
  return `
  ${sec('🏕 이스라엘 12지파 — 야곱의 열두 아들에서 열두 지파로',`
   <div style="line-height:1.7;font-size:13.5px">
   <b>① 야곱의 열두 아들</b> (창 29:31–30:24, 35:16–18 · 요약 창 35:23–26): 레아 6명(르우벤·시므온·레위·유다·잇사갈·스불론), 라헬 2명(요셉·베냐민), 라헬의 여종 빌하 2명(단·납달리), 레아의 여종 실바 2명(갓·아셀). 야곱의 축복(창 49)도 이 열두 이름이다.<br>
   <b>② 후대의 열두 지파</b> — 야곱이 요셉의 두 아들을 자기 아들로 삼았다: "에브라임과 므낫세는 르우벤과 시므온처럼 내 것이 될 것이요"(창 48:5). 그래서 <b>요셉 자리에 에브라임·므낫세 두 지파</b>가 들어서고(수 14:4), <b>레위는 땅 기업을 받지 않는다</b> — "여호와가 그들의 기업"(민 18:20–24, 수 13:14·33), 대신 48성읍(수 21:41). 계산: 12아들 − 레위 − 요셉 + 에브라임 + 므낫세 = <b>땅을 나눈 12지파</b>. 인구조사(민 1:47–49, 26장)에서도 레위는 따로 센다.<br>
   <b>③ 빠지거나 흡수된 지파</b><br>
   · <b>시므온</b> — 기업이 유다 땅 안에 있음(수 19:1·9), 모세의 축복(신 33)에 이름이 없다.<br>
   · <b>단</b> — 처음 기업을 지키지 못해 북쪽 라이스로 옮김(수 19:47, 삿 18:29). 요한계시록 7:5–8의 인친 자 명단에 없다(에브라임도 없고, 대신 레위·요셉이 들어감).<br>
   · <b>르우벤</b> — 장자권이 요셉에게 넘어감(대상 5:1–2). 르우벤·갓·므낫세 반 지파는 요단 동편(민 32, 수 13:8).<br>
   <b>④ 왕국 분열</b> — 북이스라엘 열 지파(왕상 11:31), 남유다는 "유다 온 족속과 베냐민 지파"(왕상 12:21), 레위인은 유다로 옮겨 옴(대하 11:13–14).</div>`)}
  ${sec('📊 명단 비교 — 본문마다 열두 지파의 구성이 다르다',`<div style="overflow-x:auto"><table style="border-collapse:collapse;width:100%;font-size:13px">
   <tr><th ${th.replace('text-align:center','text-align:left')}>아들·지파</th><th ${th}>어머니</th><th ${th}>출생순</th><th ${th}>창 49<br>축복</th><th ${th}>민 1·26<br>인구조사</th><th ${th}>수 13–19<br>땅 분배</th><th ${th}>신 33<br>모세 축복</th><th ${th}>계 7<br>인친 자</th><th ${th}>겔 48<br>땅</th><th ${th}>겔 48<br>성문</th></tr>${rows}</table></div>
   <div class="mu" style="font-size:11px;margin-top:4px">● = 명단에 있음 · — = 없음 · 신 33:17은 요셉의 축복 안에서 에브라임·므낫세를 언급 · 겔 48:31–34 성문 이름은 레위·요셉을 포함한 야곱의 열두 아들 · 겔 48:13 레위인 몫은 지파 몫이 아닌 거룩한 구역</div>`)}
  ${sec('📐 12지파 땅 분할 — 도식 지도 (모든 지파가 분배받은 땅을 다 차지했을 때)',tribeSchematic())}
  ${sec('🕸 세력 관계도 — 지파·민족·족속 사이 전쟁·지배·동맹·형제 (본문 근거)','<div id="relg"><span class="mu">불러오는 중…</span></div>')}
  ${sec('🧭 단위: 민족 › 지파 › 족속 › 가족',`<div style="line-height:1.7;font-size:13.5px">
   여호수아 7:14의 제비뽑기 순서가 본문의 단위다: "<b>지파</b>대로 … 그 <b>족속</b>대로 … 그 <b>가족</b>대로 … 그 <b>남자</b>대로". 예: 유다 지파 › 세라 족속 › 삽디 가족 › 아간(수 7:17–18).<br>
   <span class="mu">민족(히브리어 암/고이) › 지파(셰베트·맛테) › 족속(미쉬파하 — 민 26의 '하녹 족속' 등) › 가족(베트 아브, 아버지의 집).</span><br>
   개역의 '<b>족속</b>'은 여러 단계에 쓰인다(지파 아래 씨족, 가나안의 아들들에게서 나온 '헷 족속·여부스 족속'(창 10:15–18), 때로는 지파 전체 '유다 족속'). 그래서 이름 뒤 글자가 아니라 본문 근거로 단계를 정했다 — 왼쪽 목록은 <b>민족 › 지파 › 족속</b> 나무(tribe_level 표, 항목마다 근거 절). 이스라엘 밖에서 지파 단계가 본문에 있는 경우: 이스마엘의 열두 방백(창 25:16) · 에돔 족장들(창 36:15–43).</div>`)}`;
}
async function showTribeList(){
  await tribeLeft('');
  $('#detail').innerHTML=`<h2 style="margin:0">👥 족속·지파 <span class="mu">— 왼쪽 목록에서 고르세요 (${TRL.length}개)</span></h2>
   <div class="mu" style="font-size:12px;margin:4px 0">인물의 지파·세력·시조 칸과 집단 표에서 모은 이름 · 이름을 누르면 설명(시조·이름 뜻·Nave 주제·Easton 사전·땅·구성원·본문)</div>
   ${twelveTribes()}
   <div class="gamebox"><div class="gt">🗺 12지파 땅 분배 — 추정 영역 지도 <span class="gwarn">게임 추정치 · 성경 기반 아님</span></div>
    <div id="map" style="height:520px"></div>
    <div style="font-size:12px;line-height:1.6">여호수아 13–19장 분배 단락에 나오는 지명 좌표를 둘러싼 볼록 껍질 · 본문이 경계를 좌표로 적은 것이 아니므로 대략의 범위 · 지파를 누르면 상세(쓴 지명·뺀 지명과 이유)<br>
    레위 = 땅 기업 없음(수 13:14) · 시므온 = 유다 안(수 19:1) · 단 = 처음 기업 + 북쪽 단(수 19:47) · 므낫세 = 동편 반·서편 반</div></div>`;
  relGraph();
  const TT=await api('/api/tribe_territories').catch(()=>[]);
  if(!window.L||!TT.length){const m=$('#map');if(m)m.outerHTML='<div class="mu">추정 영역 자료 없음 (게임 DB) 또는 지도 라이브러리를 불러오지 못함</div>';return}
  if(LM){LM.remove();LM=null}
  LM=L.map('map');L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:17,attribution:'© OpenStreetMap'}).addTo(LM);
  const fg=L.featureGroup();
  TT.forEach((t,i)=>{const c=TRCOL[t.tribe]||'#f59e0b';
    L.geoJSON(t.geojson,{style:{color:c,weight:3,opacity:1,fillColor:c,fillOpacity:.45}}).eachLayer(ly=>{
      const p=ly.feature.properties;ly.bindTooltip(`${esc(t.tribe)}${p.part?' '+esc(p.part):''}`,{permanent:true,direction:'center',className:'trtip'});
      ly.on('click',()=>{location.hash='#tribe/'+encodeURIComponent(t.tribe)});ly.addTo(fg)})});
  fg.addTo(LM);LM.fitBounds(fg.getBounds(),{padding:[10,10]});
  /* 레위 성읍 48 · 도피성 6 (성경 본문 수 21장 — 점은 성경 데이터, 면은 추정) */
  const LV=await api('/api/levite_cities').catch(()=>[]);
  LV.filter(l=>l.latitude).forEach(l=>L.circleMarker([+l.latitude,+l.longitude],{radius:l.refuge?8:5,color:'#fff',weight:1,fillColor:l.refuge?'#ef4444':'#22c55e',fillOpacity:.95})
    .bindPopup(`<b>${l.refuge?'🛡 도피성 · ':''}${esc(l.name_ko)}</b><br>레위 성읍 — ${esc(l.tribe_ko)} 지파 → ${esc(l.family)}<br>${esc(okr(l.ref))}${l.refuge_ref?' · '+esc(okr(l.refuge_ref)):''}<br><a href="#place/${l.place_id}">장소 상세 →</a>`).addTo(LM));
  if(LV.length)$('#map').insertAdjacentHTML('afterend',`<div class="legend" style="color:#fde68a"><i style="background:#22c55e"></i>레위 성읍 ${LV.length} (수 21장)<i style="background:#ef4444"></i>도피성 ${LV.filter(l=>l.refuge).length} (수 20:7–8) — 점은 성경 본문 · 색 면만 추정</div>`);
}
async function showTribe(k){
  k=decodeURIComponent(k);tribeLeft(k).catch(()=>{});const d=await api('/api/tribe/'+encodeURIComponent(k));
  if(d.error){$('#detail').innerHTML=`<div class="err">${esc(d.error)}</div>`;return}
  const kp=p=>(p.kp||'').includes('K')?'👑':'',pp=p=>(p.kp||'').includes('P')?'📣':'';
  const mc=p=>`<span class="chip ${p.gender==='Female'?'f':'m'}" ${go('person',p.id)} title="${esc((p.why||[]).join(', ')+(p.role_ko?' · '+p.role_ko:''))}">${kp(p)}${pp(p)}${p.gender==='Female'?'♀':'♂'} ${nm(p)}</span>`;
  const kings=d.members.filter(p=>(p.kp||'').includes('K')),props=d.members.filter(p=>(p.kp||'').includes('P'));
  const vref=r=>r?`<span class="mu" style="font-size:11px">${esc(r)}</span>`:'';
  const topic=t=>`<div style="margin:6px 0"><span class="chip" style="cursor:pointer" ${go('topic',t.topic_id)}>📚 ${esc(t.subject_ko||'')} <span class="en">; ${esc(t.subject)}</span></span> <span class="mu">구절 ${t.verse_count}</span>
    <ul style="margin:4px 0 0 18px;padding:0">${t.entries.map(e=>`<li style="margin:2px 0;${e.depth?'margin-left:14px;list-style:circle':''}">${esc(e.text)} ${vref(e.refs)}</li>`).join('')}</ul></div>`;
  const lv=d.level,LVW={'민족':'','지파':' 지파','족속':' 족속','도시':' 사람','지역':' 사람','조상 계열':''};
  const tch=x=>`<span class="chip" style="cursor:pointer" ${go('tribe',encodeURIComponent(x.key))}><span class="badge" style="background:${LVC[x.level]||'#334155'}">${esc(x.level||'')}</span>${esc(x.key)}</span>`;
  const vr=(r,vid,q)=>r?`<span class="chip" style="cursor:pointer;font-size:12px" ${vid?go('verse',vid):''} title="${esc(q||'')}">📖 ${esc(okr(r))}</span>`:'';
  /* 지도: ★ 중심 도시(본문) · 같은 이름의 땅 · 구성원이 살던 곳 */
  const mp={};(d.places||[]).forEach(p=>mp[p.id]={...p,kind:'mem',label:`구성원 ${p.kind} ${p.n}명`});
  (d.lands||[]).forEach(l=>mp[l.id]={...l,kind:'land',label:'같은 이름의 땅 (지역 대표 좌표)'});
  (d.levite||[]).forEach(l=>mp[l.place_id]={id:l.place_id,name_ko:l.name_ko,displayTitle:l.displayTitle,latitude:l.latitude,longitude:l.longitude,kind:l.refuge?'refuge':'lev',label:`${l.refuge?'🛡 도피성 · ':''}레위 성읍 · ${l.tribe_ko} → ${l.family} · ${okr(l.ref)}`});
  (d.centers||[]).forEach(c=>mp[c.place_id]={id:c.place_id,name_ko:c.place_ko,displayTitle:c.displayTitle,latitude:c.latitude,longitude:c.longitude,kind:'center',label:`★ ${c.role} · ${okr(c.ref)}`});
  const pts=Object.values(mp);
  $('#detail').innerHTML=`<h2 style="margin:0">${d.kind==='지파'?'🏕':'🛡'} ${esc(d.key)}${lv?LVW[lv.level]||'':(d.kind==='지파'?' 지파':' 족속')} ${lv?`<span class="badge" style="background:${LVC[lv.level]};font-size:12px">${esc(lv.level)}</span>`:''} <span class="mu" style="font-size:13px">구성원 ${d.members.length}명 · 본문 ${d.vcount}절</span></h2>
   ${lv?`<div class="crumbs" style="margin-top:4px">${[...d.chain,{key:d.key,level:lv.level}].map((x,i,a)=>i<a.length-1?`<span ${go('tribe',encodeURIComponent(x.key))}>${esc(x.key)}</span> <small>(${esc(x.level||'')})</small>`:`<b style="color:var(--tx)">${esc(x.key)}</b>`).join(' › ')}</div>
     <div style="font-size:13px;margin:4px 0">${lv.lineage?`계보: <b>${esc(lv.lineage)}</b> · `:''}${lv.note?esc(lv.note)+' ':''}${vr(lv.ref,lv.vid,lv.quote)}</div>
     ${lv.quote?`<div class="mu" style="font-size:12px;margin-left:8px">“${esc(lv.quote)}”</div>`:''}`:''}
   ${(d.children||[]).length?sec(`하위 집단 (${d.children.length})`,d.children.map(tch).join('')):''}
   ${(d.relations||[]).length?sec(`🕸 세력 관계 (${d.relations.length}) <span class="mu" style="font-weight:400;font-size:12px">— 연대순 · 본문 근거 · 전체 관계도는 족속·지파 첫 화면</span>`,d.relations.slice().sort(byYear).map(r=>`<div style="margin:4px 0">${relLine(r)}</div>`).join('')):''}
   ${d.key==='이스라엘'?sec('📐 12지파 땅 분할 — 도식 지도 (모든 지파가 분배받은 땅을 다 차지했을 때)',tribeSchematic()):''}
   ${(d.centers||[]).length?sec(`★ 중심 도시 — 본문이 밝힌 수도·왕성·중심 성읍 (${d.centers.length})`,d.centers.map(c=>`<div style="margin:3px 0"><span class="chip" style="cursor:pointer;border-color:#fbbf24" ${go('place',c.place_id)}>★ ${esc(c.place_ko)}</span> ${esc(c.role)} ${vr(c.ref,c.vid,c.quote)}${c.note?` <span class="mu" style="font-size:12px">${esc(c.note)}</span>`:''}</div>`).join('')):''}
   ${pts.some(p=>p.latitude)||d.territory?sec('🗺 세력 영역',`<div id="map"></div><div class="legend"><i style="background:#fbbf24"></i>중심 도시 (본문)<i style="background:#a855f7"></i>같은 이름의 땅<i style="background:#0ea5e9"></i>구성원이 살던 곳 (출신·거주·출생·통치)${d.territory?'<span style="color:#f59e0b;margin-left:10px">▨ 호박색 점선 = 🎲 게임 추정 영역</span>':''}${(d.levite||[]).length?'<i style="background:#22c55e"></i>레위 성읍<i style="background:#ef4444"></i>도피성':''}</div>
     <div class="mu" style="font-size:11px">${(d.shapes||[]).length?'<span style="color:#c084fc">▨ 보라 점선 면</span> = OpenBible.info 추정 영역 (CC BY 4.0 · 학자 재구성, 성경 본문이 경계를 적은 것 아님) · ':'영역 다각형 자료 없음 — 점들의 분포로 범위를 가늠 · '}구성원 지점은 개인의 행적이라 영역과 다를 수 있음</div>`):''}
   ${(d.levite||[]).length?sec(`🏕 레위 성읍 ${d.levite.length} · 🛡 도피성 ${d.levite.filter(l=>l.refuge).length} — 수 21장 (땅 기업 대신 각 지파가 성읍과 들을 줌)`,levTable(d.levite)):''}
   ${d.territory?`<div class="gamebox"><div class="gt">🎲 추정 영역 — ${esc(d.key)} 지파 <span class="gwarn">게임 추정치 · 성경 기반 아님</span></div>
     <div style="font-size:13px;line-height:1.6">근거 단락: <b>${esc(d.territory.refs||'')}</b>${d.territory.note?' · '+esc(d.territory.note):''}<br><span class="mu">방법: ${esc(d.territory.method||'')}</span></div>
     <details><summary style="cursor:pointer">영역에 쓴 지명 ${d.territory.used.length}곳</summary>${d.territory.used.map(u=>`<span class="chip" style="cursor:pointer" ${go('place',u.id)}>${esc(u.name)}${u.part?` <small>${esc(u.part)}</small>`:''}</span>`).join('')}</details>
     <details><summary style="cursor:pointer">뺀 지명 ${d.territory.excluded.length}곳 (이유)</summary>${d.territory.excluded.map(u=>`<div style="font-size:12px"><span ${go('place',u.id)} style="cursor:pointer;text-decoration:underline dotted">${esc(u.name)}</span> <span class="mu">— ${esc(u.why)}</span></div>`).join('')}</details></div>`:''}
   ${d.founders.length?sec('시조',d.founders.map(p=>`<div style="margin:3px 0">${mc(p)} <span class="mu">${esc(p.founder_ko||'')}</span></div>`).join('')):''}
   ${d.meanings.length?sec('시조 이름 뜻',d.meanings.map(m=>`<div><b>${esc(m.name)}</b> — ${esc(m.meaning)}</div>`).join('')):''}
   ${d.lands.length?sec('땅 (같은 이름의 장소)',d.lands.map(l=>`<span class="chip" style="cursor:pointer" ${go('place',l.id)}>📍 ${esc(l.name_ko||'')} <span class="en">; ${esc(l.displayTitle)}</span></span>`).join('')):''}
   ${d.groups.length?sec('집단 표',d.groups.map(g=>grc(g)+(g.tipnr_desc?` <span class="mu" style="font-size:12px">TIPNR: ${esc(g.tipnr_desc)}</span>`:'')).join('<br>')):''}
   ${d.topics.length?sec(`설명 — Nave's 주제 (${d.topics.length})`,d.topics.map(topic).join('')):''}
   ${d.easton.length?sec('설명 — Easton 성경사전 (영문)',d.easton.map(e=>`<details ${d.topics.length?'':'open'} style="margin:4px 0"><summary><b>${esc(e.term)}</b> <span class="mu">${esc(e.text.slice(0,90))}…</span></summary><div style="white-space:pre-wrap;font-size:13px;margin:4px 0 0 10px">${esc(e.text)}</div></details>`).join('')):''}
   ${kings.length?sec(`👑 왕·통치자 (${kings.length})`,kings.map(mc).join('')):''}
   ${props.length?sec(`📣 선지자 (${props.length})`,props.map(mc).join('')):''}
   ${secA(`구성원 (${d.members.length}) — 남 ${d.members.filter(x=>x.gender==='Male').length} / 여 ${d.members.filter(x=>x.gender==='Female').length}`,L_(d.members,mc),d.members.length)}
   ${d.places.length?sec('구성원이 살던 곳 (출신·거주·출생·통치)',d.places.map(p=>`<span class="chip" style="cursor:pointer" ${go('place',p.id)}>📍 ${esc(p.name_ko||p.displayTitle)} <small>${esc(p.kind)} ${p.n}</small></span>`).join('')):''}
   ${sec(`본문 — '${esc(d.key)} 족속·사람·자손·지파·백성·왕' (개역, ${d.vcount}절 중 ${d.verses.length})`,d.verses.map(v=>`<div class="item" ${go('verse',v.id)}><b>${esc(v.osisRef)}</b> <span class="mu">${esc((v.text_krv||'').slice(0,110))}</span></div>`).join('')||'<span class="mu">없음</span>')}
   <div class="mu" style="font-size:11px;margin-top:6px">출처: 인물 표(지파·세력·시조 칸), people_groups(TIPNR·BibleData), Nave's Topical Bible, Easton's Bible Dictionary, name_meaning, person_place, tribe_level·tribe_center(본문 근거 절), 개역한글 본문 · 마우스를 올리면 구성원으로 잡힌 이유</div>`;
  if(pts.some(p=>p.latitude))drawMap(pts);
  else if(d.territory&&window.L&&$('#map')){if(LM){LM.remove();LM=null}LM=L.map('map');L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:17,attribution:'© OpenStreetMap'}).addTo(LM);LM.setView([31.8,35.2],8)}
  /* 🎲 게임 추정 영역 (수 13–19 지명 좌표의 볼록 껍질) — 호박색 점선, 성경 데이터와 구분 */
  if(window.L&&LM&&d.territory){const tl=L.geoJSON(d.territory.geojson,{style:{color:'#f59e0b',weight:3,opacity:1,dashArray:'8 5',fillColor:TRCOL[d.key]||'#f59e0b',fillOpacity:.38}})
    .bindPopup(f=>`<b>🎲 ${esc(d.key)} ${esc(f.feature.properties.part||'')}</b><br><span style="font-size:11px">게임 추정 영역 · 성경 본문 경계 아님<br>${esc(d.territory.refs||'')} 지명 ${f.feature.properties.n}곳의 볼록 껍질</span>`).addTo(LM);
    tl.bringToBack();try{LM.fitBounds(tl.getBounds().extend(LM.getBounds()),{padding:[20,20],maxZoom:9})}catch(e){}}
  /* 영역 다각형 (OpenBible.info 추정 영역 · 성경 본문 아님) — 점(Point)·선은 빼고 면만 */
  if(window.L&&LM&&(d.shapes||[]).length){const fg=L.featureGroup();
    await Promise.all(d.shapes.map(async s=>{try{const g=await api('/api/geo/'+s.file);
      L.geoJSON(g,{filter:f=>/Polygon/.test(f.geometry&&f.geometry.type),style:{color:'#c084fc',weight:3,opacity:1,dashArray:'5 4',fillColor:'#a855f7',fillOpacity:.32}})
       .bindPopup(`<b>${esc(s.name_ko||'')}; ${esc(s.displayTitle||'')}</b><br><span style="font-size:11px">OpenBible.info 추정 영역 (CC BY 4.0) · 성경 본문 아님</span>`).addTo(fg)}catch(e){}}));
    if(fg.getLayers().length){fg.addTo(LM);fg.bringToBack();try{const bb=fg.getBounds();if(bb.isValid())LM.fitBounds(bb.extend(LM.getBounds()),{padding:[20,20],maxZoom:9})}catch(e){}}}
}
/* 레위 성읍 표: 받은 가족별 · 준 지파 · 도피성 */
function levTable(L){
  const fams=[...new Set(L.map(l=>l.family))];
  return fams.map(f=>{const a=L.filter(l=>l.family===f);
    return `<div style="margin:6px 0"><b>${esc(f)}</b> <span class="mu">${a.length}성읍</span><div style="margin-left:10px">${[...new Set(a.map(l=>l.tribe_ko))].map(t=>`<div><span class="mu" style="display:inline-block;min-width:110px">${esc(t)} 지파 →</span>${a.filter(l=>l.tribe_ko===t).map(l=>`<span class="chip" style="cursor:pointer;${l.refuge?'border-color:#ef4444;background:#450a0a':''}" ${go('place',l.place_id)} title="${esc(okr(l.ref)+(l.refuge_ref?' · 도피성 '+okr(l.refuge_ref):'')+(l.note?' · '+l.note:''))}">${l.refuge?'🛡 ':''}${esc(l.name_ko)}</span>`).join('')}</div>`).join('')}</div></div>`}).join('')
   +`<div class="mu" style="font-size:12px">🛡 도피성 6: 요단 서편 — 갈릴리 게데스·세겜·헤브론, 동편 — 베셀·길르앗 라못·바산 골란 (수 20:7–8) · 성읍 둘레 들(목초지)은 민 35:4–5 · 이름 위에 마우스 = 근거 절</div>`;
}
const OKB={Gen:'창',Exod:'출',Num:'민',Deut:'신',Josh:'수',Judg:'삿','1Sam':'삼상','2Sam':'삼하','1Kgs':'왕상','2Kgs':'왕하','1Chr':'대상','2Chr':'대하',Ezra:'스',Esth:'에',Isa:'사',Jer:'렘',Ezek:'겔',Dan:'단',Amos:'암',Nah:'나',Acts:'행',Rev:'계',Lev:'레',Ruth:'룻',Neh:'느',Matt:'마',Mark:'막',Luke:'눅',John:'요',
  Job:'욥',Ps:'시',Prov:'잠',Eccl:'전',Song:'아',Lam:'애',Hos:'호',Joel:'욜',Obad:'옵',Jonah:'욘',Mic:'미',Hab:'합',Zeph:'습',Hag:'학',Zech:'슥',Mal:'말',
  Rom:'롬','1Cor':'고전','2Cor':'고후',Gal:'갈',Eph:'엡',Phil:'빌',Col:'골','1Thess':'살전','2Thess':'살후','1Tim':'딤전','2Tim':'딤후',Titus:'딛',Phlm:'몬',
  Heb:'히',Jas:'약','1Pet':'벧전','2Pet':'벧후','1John':'요일','2John':'요이','3John':'요삼',Jude:'유',
  Tob:'토빗',Jdt:'유딧','1Macc':'1마카','2Macc':'2마카',Wis:'지혜',Sir:'집회',Bar:'바룩',AddDan:'다니(추가)'};
const okr=r=>{if(!r)return '';const [b,c,v]=r.split('.');return (OKB[b]||b)+' '+c+':'+v};
const VIEW={book:showBook,sources:showSources,ranks:showRanks,feasts:showFeasts,itemgroup:showItemGroup,law:showLaw,tribe:showTribe,tribes:showTribeList,person:showPerson,place:showPlace,event:showEvent,group:showGroup,verse:showVerse,topic:showTopic,item:showItem,items:showItems,egypt:showEgypt,egyptlist:showEgyptList,je:showJe,deity:showDeity};
async function route(){
  const m=location.hash.match(/^#(person|place|event|group|verse|topic|item|items|egyptlist|egypt|je|deity|tribes|tribe|law|itemgroup|ranks|feasts|sources|book)\/(.+)$/);if(!m)return;
  $('#detail').innerHTML='<div class="mu">불러오는 중...</div>';
  try{await VIEW[m[1]](m[2]);window.scrollTo({top:0})}catch(err){$('#detail').innerHTML=`<div class="err">오류: ${esc(err.message)}</div>`}
}
fetch('/api/versions').then(r=>r.json()).then(vs=>{const sel=$('#ver');sel.innerHTML=vs.map(v=>`<option value="${v.code}" ${v.available?'':'disabled'}>${v.name}${v.available?'':' (DB 갱신 필요)'}</option>`).join('');
  if(!vs.some(v=>v.code===VER&&v.available)){VER=(vs.find(v=>v.available)||{code:'kjv'}).code}sel.value=VER;route()}).catch(()=>{});
$('#ver').value=VER;$('#ver').addEventListener('change',e=>{VER=e.target.value;try{localStorage.setItem('bibleVer',VER)}catch(err){}route()});
window.addEventListener('hashchange',route);route();try{document.getElementById('srcl').textContent=SRC_LINE}catch(e){}
</script></body></html>"""


# ───────────────────────── 전체 가계도 (새 창) ─────────────────────────
# 예수 양가 가계도: 이 가족 안의 누구를 기준으로 그려도 요셉 쪽(야곱)과 마리아 쪽(엘리사벳의 아버지 → 헬리의 아내·엘리사벳)을 함께 그림
HOLY_FAMILY = {"main": "reco9bEDv9NKzhzvv",                     # 야곱 (요셉의 아버지, 마 1:16)
               "extra": "tip_father_of_Elizabeth@Luk.1.5",     # 엘리사벳의 아버지 (헬리의 아내·엘리사벳의 아버지, 추정)
               "depth": 3}                                     # 두 꼭짓점에서 몇 대 아래까지를 '이 가족'으로 볼지
@app.route("/api/tree/<pid>")
def api_tree(pid):
    """기준 인물에서 위(조상)·아래(후손)로 가능한 만큼 가계를 모은다. 형제·배우자 포함."""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        up = max(0, min(200, num(request.args.get("up"), 200)))
        down = max(0, min(200, num(request.args.get("down"), 200)))
        limit = 6000
        cols = list(dict.fromkeys(P_COLS + ["father", "mother", "children", "partners", "siblings",
                                            "halfSiblingsSameFather", "halfSiblingsSameMother", "era_ko", "era_order", "founder_ko", "role_ko"]))
        have = {r[1] for r in cur.execute("PRAGMA table_info(people)")}
        cols = [c for c in cols if c in have]
        cache = {}
        god = {r[0] for r in cur.execute("SELECT id FROM people WHERE displayTitle IN ('God','Yahweh','LORD')")} - {pid}
        # 왕·선지자 표시: 직책(role_ko)의 낱말이 '…왕'이거나(왕후·왕의 시종 제외) 왕 계보표(israel_kings)에 있으면 왕
        KINGSET = {r[0] for r in cur.execute("SELECT person_id FROM israel_kings WHERE person_id IS NOT NULL")} if has_table(cur, "israel_kings") else set()

        def kp_of(i, role):
            toks = [t.strip() for t in re.split(r"[,·/]", role or "") if t.strip()]
            k = i in KINGSET or any(t == "왕" or t.endswith(" 왕") or t == "여왕" or t.startswith("분봉왕") for t in toks)
            p = any(t in ("선지자", "여선지자", "선견자", "예언자") for t in toks)
            return ("K" if k else "") + ("P" if p else "")

        # TIPNR 이 세대 수를 맞추려고 넣은 '이름 없는 조상'(tip_Unnamed_…)은 기본으로 건너뛴다
        hide_unn = request.args.get("unnamed", "0") != "1" and not pid.startswith("tip_Unnamed_")
        UNN = lambda x: hide_unn and str(x).startswith("tip_Unnamed_")
        gap = {}

        def raw_ids(i, col):
            q = cur.execute(f"SELECT {col} FROM people WHERE id=?", (i,)).fetchone()
            return ids(q[0]) if q else []

        def climb(x):  # 이름 없는 부모면 이름 있는 조상까지 올라감
            n = 0
            while UNN(x) and n < 50:
                f = raw_ids(x, "father")
                if not f:
                    return None
                x, n = f[0], n + 1
            return x

        # 📜 전승(JE) 가족 (옵션 je=1): game_data.sqlite 의 전승 관계를 읽을 때만 덧붙임 — 성경 DB는 바꾸지 않음
        JEX, JEP = {}, {}
        if (request.args.get("je") == "1" or pid.startswith("je_")) and "game_relation" in game_tables(cur):
            def jadd(a, col, b):
                lst = JEX.setdefault(a, {}).setdefault(col, [])
                if b not in lst:
                    lst.append(b)
            for a, b_, t in cur.execute("SELECT person_id_1, person_id_2, game_rel_type FROM g.game_relation WHERE game_rel_src='je'").fetchall():
                t = re.sub(r"\(.*?\)", "", t or "")
                if t in ("아내", "남편"):
                    jadd(a, "partners", b_); jadd(b_, "partners", a)
                elif t in ("어머니", "아버지"):
                    jadd(b_, "mother" if t == "어머니" else "father", a); jadd(a, "children", b_)
                elif t in ("형제", "자매", "누이"):
                    jadd(a, "siblings", b_); jadd(b_, "siblings", a)
            if "game_je_people" in game_tables(cur):
                for r in cur.execute("SELECT * FROM g.game_je_people").fetchall():
                    JEP[r["person_id"]] = {"id": r["person_id"], "name_ko": r["game_name_ko"], "displayTitle": r["game_name_en"],
                                           "gender": r["game_gender"], "birthYear": r["game_birth_year"]}

        def row(i):
            if i in god or UNN(i):
                return None
            if i not in cache:
                if i in JEP:
                    d = {c: None for c in cols}
                    d.update(JEP[i])
                else:
                    r = cur.execute(f"SELECT {', '.join(cols)} FROM people WHERE id=?", (i,)).fetchone()
                    d = dict(r) if r else None
                if d and i in JEX:
                    for c, add in JEX[i].items():
                        if c in ("father", "mother") and ids(d.get(c)):
                            continue  # 성경에 기록된 부모가 있으면 전승 부모로 바꾸지 않음 (성경 우선)
                        if c in ("father", "mother"):
                            d.setdefault("_jepar", []).extend(add)  # 전승으로 붙인 부모 (배우자 추정에 쓰지 않음)
                        d[c] = json.dumps(list(dict.fromkeys(ids(d.get(c)) + add)))
                    d["_je"] = 1
                if d and hide_unn:
                    for c in ("father", "mother"):
                        if any(UNN(x) for x in ids(d.get(c))):
                            d[c] = json.dumps([y for y in (climb(x) for x in ids(d.get(c))) if y])
                cache[i] = d
            return cache[i]

        def expand(k, n=0):  # 이름 없는 자녀 → 그 아래 이름 있는 후손
            if not UNN(k):
                return [(k, n)]
            out_ = []
            for c in list(dict.fromkeys(raw_ids(k, "children") + rel_sources(cur, "people", "father", k))):
                out_ += expand(c, n + 1) if n < 50 else []
            return out_

        def kids_of(i):
            r = row(i) or {}
            ks0 = list(dict.fromkeys(ids(r.get("children")) + rel_sources(cur, "people", "father", i)
                                     + rel_sources(cur, "people", "mother", i)))
            ks = []
            for k in ks0:
                for kk, n in expand(k):
                    if n and kk not in ks0:
                        gap[kk] = n
                    ks.append(kk)
            ks = [k for k in dict.fromkeys(ks) if k != i and row(k)]
            dec = []
            for idx, k in enumerate(ks):
                y = num(row(k).get("birthYear"), None)
                dec.append(((0, y) if y is not None else (1, idx), k))
            return [k for _, k in sorted(dec)]

        def other_parent(kid, par):
            r = row(kid) or {}
            if par in (r.get("_jepar") or []):
                return None  # 전승 부모(예: 디나→아스낫)와 성경 부모(보디베라)를 부부로 엮지 않음
            op = [x for x in ids(r.get("father")) + ids(r.get("mother")) if x != par]
            return op[0] if op else None

        ext_ok = has_table(cur, "person_relation_ext")

        def spouse_roles(i, sp):
            """배우자별 관계: 아내 / 첩 / 남편 (person_relation_ext 기준, 없으면 성별로)"""
            rl = {}
            if ext_ok and sp:
                for r in cur.execute("SELECT rel_type, person_id_2 FROM person_relation_ext WHERE person_id_1=? AND "
                                     "rel_type IN ('husband','wife','concubinator','concubine')", (i,)):
                    rl.setdefault(r[1], []).append(PARTNER_ROLE.get(r[0], r[0]))
            out_ = {}
            for x in sp:
                v = rl.get(x)
                if v:
                    out_[x] = "첩" if "첩" in v else v[0]
                else:
                    out_[x] = "아내" if (row(x) or {}).get("gender") == "Female" else "남편"
            return out_

        def spouses_of(i, ks):
            r = row(i) or {}
            sp = list(dict.fromkeys(ids(r.get("partners")) + [other_parent(k, i) for k in ks]))
            return [x for x in sp if x and x != i and row(x)]

        out = {}

        def put(i, **extra):
            r = row(i)
            if not r:
                return
            if i not in out and has_col(cur, "people", "same_as"):
                al = [q[0] or q[1] for q in cur.execute("SELECT name_ko, displayTitle FROM people WHERE same_as=?", (i,))]
            else:
                al = None
            d = out.setdefault(i, {"id": i, "ko": r.get("name_ko") or "", "en": r.get("displayTitle") or "",
                                   "g": r.get("gender") or "", "y": r.get("birthYear")})
            if r.get("founder_ko"):
                d["fd"] = r.get("founder_ko")
            kp = kp_of(i, r.get("role_ko"))
            if kp:
                d["kp"] = kp
            if i in JEP:
                d["je"] = 1  # 전승(JE) 인물
            if r.get("era_ko") and "era" not in d:
                d["era"], d["eo"] = r.get("era_ko"), num(r.get("era_order"), None)
            if al:
                d["al"] = al
            d.update(extra)

        span = max(0, min(200, num(request.args.get("span"), 200)))
        put(pid)
        truncated = False

        # ── 예수 양가 가계도 판정 ──
        def desc_depth(ap, lim):
            dd, fr, lv = {ap: 0}, [ap], 0
            while fr and lv < lim:
                nx_ = []
                for i in fr:
                    for k in kids_of(i):
                        if k not in dd:
                            dd[k] = lv + 1
                            nx_.append(k)
                fr, lv = nx_, lv + 1
            return dd

        hf = None
        if request.args.get("hf", "1") == "1" and row(HOLY_FAMILY["main"]) and row(HOLY_FAMILY["extra"]):
            Dm = desc_depth(HOLY_FAMILY["main"], HOLY_FAMILY["depth"])
            De = desc_depth(HOLY_FAMILY["extra"], HOLY_FAMILY["depth"])
            pt = lambda x: [y for y in ids((row(x) or {}).get("partners")) if row(y)]
            off = None  # 마리아 쪽 꼭짓점이 요셉 쪽 꼭짓점보다 몇 대 위인지 (요셉–마리아 혼인으로 계산)
            for x, dx in Dm.items():
                for y in pt(x):
                    if y in De:
                        off = De[y] - dx
                        break
                if off is not None:
                    break
            if off is not None:
                me_ = pid if (pid in Dm or pid in De) else next((y for y in pt(pid) if y in Dm or y in De), None)
                if me_ is not None:
                    main_row = -Dm[me_] if me_ in Dm else -De[me_] + off
                    hf = {"main_row": main_row, "extra_row": main_row - off, "De": De}

        # 펼침 꼭짓점: 기준 인물에서 span 대 위 (아버지 쪽 우선, 없으면 어머니)
        apex, line, real = pid, [pid], 0
        if hf:
            apex, real = HOLY_FAMILY["main"], -hf["main_row"]
            if pid in Dm:  # 기준 인물 → 야곱 직계는 굵게
                x = pid
                while x != apex:
                    x = next((y for y in ids((row(x) or {}).get("father")) + ids((row(x) or {}).get("mother")) if y in Dm and Dm[y] < Dm[x]), None)
                    if x is None:
                        break
                    line.append(x)
            put(apex)
            span = 0
        for _ in range(int(span)):
            r = row(apex) or {}
            nx = [x for x in ids(r.get("father")) + ids(r.get("mother")) if row(x)][:1]
            if not nx:
                break
            apex = nx[0]
            line.append(apex)
            real += 1
            put(apex)
        # 조상: 꼭짓점 위로, 아버지·어머니 첫 번째 값 (기준 인물 쪽 직계는 꼭짓점까지 별도로 기록)
        for a, b in zip(line, line[1:]):
            r = row(a) or {}
            f = [x for x in ids(r.get("father")) if row(x)][:1]
            m = [x for x in ids(r.get("mother")) if row(x)][:1]
            for x in f + m:
                put(x)
            out[a]["f"], out[a]["m"] = (f[0] if f else None), (m[0] if m else None)
        up = max(0, up - real)
        frontier, lvl, seen_up = [apex], 0, {apex}
        while frontier and lvl < up:
            nxt = []
            for i in frontier:
                r = row(i) or {}
                f = [x for x in ids(r.get("father")) if row(x)][:1]
                m = [x for x in ids(r.get("mother")) if row(x)][:1]
                out[i]["f"], out[i]["m"] = (f[0] if f else None), (m[0] if m else None)
                for x in f + m:
                    if x not in seen_up:
                        seen_up.add(x)
                        put(x)
                        nxt.append(x)
            frontier, lvl = nxt, lvl + 1
            if len(out) > limit:
                truncated = True
                break
        # 후손 (꼭짓점부터: 형제·삼촌·사촌과 그 배우자·자녀까지)
        down0 = down
        down = down + real
        # 1) 후손 집합 (아버지·어머니 어느 쪽으로든)
        D, frontier, lvl = {apex: 0}, [apex], 0
        while frontier and lvl < down:
            nxt = []
            for i in frontier:
                for k in kids_of(i):
                    if k not in D:
                        D[k] = lvl + 1
                        nxt.append(k)
            frontier, lvl = nxt, lvl + 1
            if len(D) > limit:
                truncated = True
                break

        apex2, down2 = None, 0
        if hf:  # 마리아 쪽(엘리사벳의 아버지) 후손도 같은 그림에 넣는다
            apex2, down2 = HOLY_FAMILY["extra"], max(0, down0 - hf["extra_row"])
            put(apex2)
            D2 = desc_depth(apex2, down2)
            for k, v in D2.items():
                D.setdefault(k, v)

        # 2) 자녀는 아버지가 트리 안에 있으면 아버지 아래, 아니면 어머니 아래에 둔다
        #    (양가 가계도: 어머니가 마리아 쪽 가지에 있으면 어머니 아래 — 예: 예수는 마리아 아래)
        def tree_par(k):
            r = row(k) or {}
            if hf:
                m = [x for x in ids(r.get("mother")) if x in D2 and x != k]
                if m:
                    return m[0]
            f = [x for x in ids(r.get("father")) if x in D and x != k]
            if f:
                return f[0]
            m = [x for x in ids(r.get("mother")) if x in D and x != k]
            return m[0] if m else None

        ch = {}
        for k in D:
            if k != apex:
                tp = tree_par(k)
                if tp:
                    ch.setdefault(tp, []).append(k)
        # 3) 꼭짓점부터 내려가며 배치 확정
        seen_dn = {apex} | ({apex2} if apex2 else set())
        for ap_, dn_ in [(apex, down)] + ([(apex2, down2)] if apex2 else []):
          frontier, lvl = [ap_], 0
          while frontier:
              nxt = []
              for i in frontier:
                  ks_all = kids_of(i)
                  sp = spouses_of(i, ks_all)
                  spr = spouse_roles(i, sp)
                  sp = sorted(sp, key=lambda x: spr.get(x) == "첩")
                  for x in sp:
                      put(x)
                      if "spx" not in out[x]:  # 배우자의 다른 배우자 (예: 나하스의 아내 → 나하스·이새)
                          out[x]["spx"] = [y for y in ids((row(x) or {}).get("partners")) if row(y)]
                  out[i]["sp"], out[i]["spr"] = sp, spr
                  order = {k: n for n, k in enumerate(ks_all)}
                  mine = sorted([k for k in ch.get(i, []) if k not in seen_dn], key=lambda k: order.get(k, 9999))
                  if lvl < dn_ and mine:
                      seen_dn.update(mine)
                      for k in mine:
                          put(k, mo=other_parent(k, i))
                          nxt.append(k)
                      out[i]["kids"], out[i]["more"] = mine, 0
                  else:
                      out[i]["kids"], out[i]["more"] = [], (len(ks_all) if lvl >= dn_ else 0)
              frontier, lvl = nxt, lvl + 1
        # 형제자매 (기준 인물)
        r = row(pid) or {}
        sib = ids(r.get("siblings")) + ids(r.get("halfSiblingsSameFather")) + ids(r.get("halfSiblingsSameMother"))
        for par in ids(r.get("father")) + ids(r.get("mother")):
            if par not in god:
                sib += kids_of(par)
        sib = [x for x in dict.fromkeys(sib) if x != pid and row(x)]
        if not [x for x in ids(r.get("father")) + ids(r.get("mother")) if x not in god]:
            sib = []  # 부모가 하나님뿐인 경우(아담·하와 등)는 형제 관계로 보지 않음
        dec = []
        for idx, s in enumerate(sib):
            y = num(row(s).get("birthYear"), None)
            dec.append(((0, y) if y is not None else (1, idx), s))
        sib = [s for _, s in sorted(dec)]
        for s in sib:
            put(s)
            if "sp" not in out[s]:
                out[s]["sp"] = spouses_of(s, kids_of(s))
                out[s]["spr"] = spouse_roles(s, out[s]["sp"])
                for x in out[s]["sp"]:
                    put(x)
        out[pid]["sib"] = sib
        for k, n in gap.items():
            if k in out:
                out[k]["gap"] = n
        # 열두 제자 (기준 인물이 예수일 때): 마 10:2-4 순서, 혈연이면 관계 표시
        disciples = []
        jr = cur.execute("SELECT displayTitle FROM people WHERE id=?", (pid,)).fetchone()
        if request.args.get("disc", "1") == "1" and jr and jr[0] == "Jesus Christ":
            TW = ["recX9MMADoVI2CSP1", "recpvMKljbEMuiK9e", "rechkAyIwugqcLaaY", "recvAB7vkczUEFH8Z", "recg3914bVvyjBOfN",
                  "recb1JorKSXGAF6Vg", "reckJ4vuXzqDbTrMP", "recVRtBEdN8mgLhHN", "rec9fHLTg7VkJ0h4l", "recjr23nobw1dkYdl",
                  "recONdJVwpYA57oAi", "rec95raiD3sLuptbO"]
            has_sa = has_col(cur, "people", "same_as")

            def canon(x):
                if not has_sa:
                    return x
                q = cur.execute("SELECT same_as FROM people WHERE id=?", (x,)).fetchone()
                return q[0] if q and q[0] else x

            def ancestors(x, depth=3):
                res, front = {}, [(canon(x), 0, None)]
                while front:
                    nf = []
                    for y, dd, side in front:
                        if dd >= depth:
                            continue
                        r = row(y) or {}
                        for col, sd in (("father", "아버지"), ("mother", "어머니")):
                            for z in ids(r.get(col)):
                                z = canon(z)
                                if z in god or not row(z):
                                    continue
                                if z not in res or res[z][0] > dd + 1:
                                    res[z] = (dd + 1, side or sd)
                                    nf.append((z, dd + 1, side or sd))
                    front = nf
                return res

            ja = ancestors(pid)
            for d_ in TW:
                r = row(d_)
                if not r:
                    continue
                c_ = canon(d_)
                note, kin = "", ""
                fa = [x for x in ids(r.get("father")) if row(x)]
                if fa:
                    note = (row(fa[0]).get("name_ko") or row(fa[0]).get("displayTitle")) + "의 아들"
                if c_ != d_:
                    kin = "= " + ((row(c_) or {}).get("name_ko") or "") + " (전통)"
                    if c_ in out:
                        kin += " · 가계도에 있음"
                da = ancestors(d_)
                best = None
                for a_, (dj, side) in ja.items():
                    if a_ in da:
                        dd = da[a_][0]
                        if best is None or dj + dd < best[0] + best[1]:
                            best = (dj, dd, side, da[a_][1])
                if best:
                    dj, dd, side, dside = best
                    lab = {(1, 1): "형제", (2, 2): "사촌", (3, 3): "육촌", (2, 1): "삼촌", (1, 2): "조카"}.get((dj, dd), f"{dj}·{dd}촌 관계")
                    if (dj, dd) == (2, 2):
                        lab = {("아버지", "아버지"): "친사촌", ("아버지", "어머니"): "고종사촌",
                               ("어머니", "어머니"): "이종사촌", ("어머니", "아버지"): "외사촌"}.get((side, dside), "사촌")
                    kin = (kin + " · " if kin else "") + "예수의 " + lab
                sib = [x for x in ids(r.get("siblings")) if x in TW]
                disciples.append({"id": d_, "ko": r.get("name_ko") or "", "en": r.get("displayTitle") or "",
                                  "g": r.get("gender") or "", "note": note, "kin": kin, "sib": sib,
                                  "blood": bool(best) or c_ in out})
        return jsonify({"root": pid, "apex": apex, "span": real, "line": line, "people": out, "truncated": truncated,
                        "disciples": disciples, "apex2": apex2, "apex2Row": hf["extra_row"] if hf else None})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


TREE_PAGE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>가계도</title>
<style>
:root{--bg:#0f172a;--card:#1e293b;--bd:#334155;--tx:#f1f5f9;--mu:#94a3b8;--m:#38bdf8;--f:#f472b6}
*{box-sizing:border-box}html,body{height:100%;margin:0}body{font-family:-apple-system,"Segoe UI","Malgun Gothic",sans-serif;background:var(--bg);color:var(--tx);display:flex;flex-direction:column}
.op{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--bd);background:#0b1220;font-size:13px}
.op h1{font-size:16px;margin:0 8px 0 0}.op label{display:flex;gap:5px;align-items:center;color:var(--mu)}
.op select,.op button,.op input[type=range]{background:var(--card);color:var(--tx);border:1px solid var(--bd);border-radius:6px;padding:4px 8px;font:inherit}
.op button{cursor:pointer}.op button:hover{border-color:var(--tx)}
#info{color:var(--mu);font-size:12px;padding:4px 14px;border-bottom:1px solid var(--bd)}
body.embed .op{display:none}body.embed #info{font-size:11px;padding:3px 10px}
#wrap{flex:1;overflow:hidden;position:relative;cursor:grab;background:#0b1220}#wrap.drag{cursor:grabbing}
svg{position:absolute;left:0;top:0;transform-origin:0 0}
.ln{fill:none;stroke:#64748b;stroke-width:1.4}.ln.mar{stroke:#f472b6;stroke-dasharray:5 4;stroke-width:1.3;opacity:.85}
.bx{fill:#1e293b;stroke:#334155}.bx.anc{fill:#1a2436}.bx.me{fill:#422006;stroke:#fbbf24;stroke-width:2.5}.bx.sib{fill:#172033;stroke-dasharray:4 3}.bx.line{fill:#2a2410;stroke:#a16207}
.nm{cursor:pointer}.nm:hover{text-decoration:underline}
.d{fill:#f1f5f9;font-weight:700}.s{fill:#cbd5e1}.en{fill:#94a3b8;font-weight:400}.mm{fill:#64748b}.mo{fill:#f9a8d4}.gm{fill:#38bdf8}.gf{fill:#f472b6}
.rl{fill:#475569}
.cb{fill:#fdba74}.cbt{fill:#fb923c;font-size:.85em}
.ln.mar2{stroke:#ef4444;stroke-dasharray:6 4;stroke-width:2;fill:none}.ln.mar2.far{stroke-width:1.6;opacity:.9}.dot{fill:#ef4444}
.bx.spb{fill:#2a1822;stroke:#9f3a5a}.bx.cbb{fill:#2a1d12;stroke:#c2410c;stroke-dasharray:3 2}.gapt{fill:#a3a3a3;font-style:italic}
.bx.fdb{stroke:#f59e0b;stroke-width:3;fill:#2b1d0e}.fdt{fill:#fbbf24;font-weight:700}
.bx.jeb{fill:#2e1065;stroke:#a855f7;stroke-width:1.8;stroke-dasharray:4 3}.jet{fill:#d8b4fe}
.eraL{stroke:#facc15;stroke-width:1.5;stroke-dasharray:10 5;opacity:.85}.eraT{fill:#facc15;font-weight:600}
.bx.dsn{fill:#12301f;stroke:#22c55e}.bx.dsb{fill:#0f2f33;stroke:#2dd4bf;stroke-width:1.8}.ln.dsl{stroke:#22c55e;stroke-dasharray:3 3}.ln.dsib{stroke:#86efac;stroke-width:2}.dl{fill:#4ade80}.dk{fill:#5eead4}
</style></head><body>
<div class="op">
  <h1 id="ttl">가계도</h1>
  <label>조상 <select id="up"><option value="0">없음</option><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option>10</option><option value="200" selected>전체</option></select></label>
  <label>후손 <select id="down"><option value="0">없음</option><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option>10</option><option value="200" selected>전체</option></select></label>
  <label>펼침 범위 <select id="span"><option value="0">본인 가족만</option><option value="1">부모대 (형제자매·조카)</option><option value="2">조부모대 (+삼촌·고모·사촌)</option><option value="3">증조부모대 (+할아버지 형제·육촌)</option><option value="4">고조부모대</option><option value="6">6대 위</option><option value="10">10대 위</option><option value="200" selected>전체 (최상위 조상부터 모두)</option></select></label>
  <label><input type="checkbox" id="sib" checked>형제자매(본인 가족만일 때)</label>
  <label><input type="checkbox" id="sp" checked>배우자</label>
  <label><input type="checkbox" id="mo">자녀 위 부·모 이름</label>
  <label><input type="checkbox" id="disc" checked>열두 제자(예수)</label>
  <label><input type="checkbox" id="era" checked>시대 구분선</label>
  <label><input type="checkbox" id="en">영문 병기</label>
  <label><input type="checkbox" id="yr">출생년도</label>
  <label title="TIPNR이 세대 수를 맞추려고 넣은 이름 없는 인물"><input type="checkbox" id="unn">이름 없는 추정 조상</label>
  <label title="Jewish Encyclopedia의 랍비·외경 전승에만 나오는 가족 (성경 기록 아님 · 게임 DB)" style="color:#d8b4fe"><input type="checkbox" id="je">📜 전승(JE) 인물</label>
  <label>글자 <input type="range" id="fs" min="9" max="16" value="12" style="width:80px;padding:0"></label>
  <button id="fit">화면 맞춤</button><button id="png">PNG 저장</button><button id="det">인물 상세</button>
</div>
<div id="info">불러오는 중…</div>
<div id="wrap"><svg id="sv" xmlns="http://www.w3.org/2000/svg"></svg></div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const yr=y=>{const n=parseInt(y);return isNaN(n)?'':(n<0?'BC '+(-n):'AD '+n)};
const QS=new URLSearchParams(location.search),EMBED=QS.get('embed')==='1';if(EMBED)document.body.classList.add('embed');
let ROOT=QS.get('id'),DATA=null,view={s:1,x:20,y:20};
const OPT=['span','up','down','sib','sp','mo','disc','era','en','yr','unn','je','fs'];
try{if(!EMBED){const o=JSON.parse(localStorage.getItem('treeOpt3')||'{}');OPT.forEach(k=>{if(o[k]!==undefined){const e=$('#'+k);e.type==='checkbox'?e.checked=o[k]:e.value=o[k]}})}}catch(e){}
OPT.forEach(k=>{if(QS.has(k)){const e=$('#'+k);e.type==='checkbox'?e.checked=QS.get(k)==='1':e.value=QS.get(k)}});
const opt=()=>{const o={};OPT.forEach(k=>{const e=$('#'+k);o[k]=e.type==='checkbox'?e.checked:e.value});if(!EMBED)try{localStorage.setItem('treeOpt3',JSON.stringify(o))}catch(e){}return o};
async function load(){
  const o=opt();$('#info').textContent='불러오는 중…';
  const r=await fetch(`/api/tree/${encodeURIComponent(ROOT)}?up=${o.up}&down=${o.down}&span=${o.span}&unnamed=${o.unn?1:0}&je=${o.je?1:0}`);DATA=await r.json();
  if(DATA.error){$('#info').textContent='오류: '+DATA.error;return}
  if(!EMBED)history.replaceState(null,'','?id='+encodeURIComponent(ROOT));draw(true);
}
function draw(refit){
  const o=opt(),P=DATA.people,R=P[ROOT];
  const name=p=>p?(p.ko||p.en):'';
  document.title='가계도 · '+name(R);$('#ttl').textContent='가계도 · '+name(R);
  const f1=+o.fs,f2=Math.max(9,f1-2),L1=Math.round(f1*1.4),L2=Math.round(f2*1.45),PADX=8;
  const HY=o.yr?Math.round(f2*1.3):0;
  const Hfull=8+L1+L2+HY+4,Hs=8+L1+HY+2;
  const GX=Math.round(f1*0.9),GY=Math.round(f1*2.8)+(o.mo?f2+4:0),CH=Math.round(f1*1.6);
  const tw=(t,f)=>{let w=0;for(const c of String(t))w+=/[ᄀ-ᇿ㄰-㆏가-힯]/.test(c)?f*1.02:/[A-Z]/.test(c)?f*0.66:f*0.55;return w};
  const cut=(t,n)=>t.length>n?t.slice(0,n-1)+'…':t;
  const sym=p=>p&&p.g==='Female'?'♀':'♂';
  const MAXN=o.en?14:11;
  const nmS=p=>cut(name(p),MAXN);
  const enS=p=>o.en&&p.ko?cut(p.en,14):'';
  const nameW=(p,f)=>tw('♂ '+nmS(p),f)+(p&&p.kp?f*1.15*p.kp.length:0)+(enS(p)?tw(' '+enS(p),f-2):0);
  const APEX=DATA.apex||ROOT,SP=DATA.span||0,LINE=new Set(DATA.line||[ROOT]);
  const SPR=id=>(P[id]&&P[id].spr)||{};
  // ── 순서 정리용 1차 순회: 다른 가지와 결혼한 자녀는 그 가지 쪽 끝으로 ──
  const ord={},end={};let cnt0=0;
  (function pre(id){ord[id]=cnt0++;(P[id].kids||[]).forEach(k=>{if(P[k]&&ord[k]===undefined)pre(k)});end[id]=cnt0-1})(APEX);
  const sideKey=k=>{let v=0;(P[k].sp||[]).forEach(s=>{if(ord[s]===undefined)return;if(ord[s]<ord[k])v=-1;else if(ord[s]>end[k])v=v||1});return v};
  // ── 배치 (픽셀 단위 윤곽 비교, 최소 간격 GX) ──
  const nodes=[],edges=[],chains=[],SPBOX={},LINKS=[];
  const mk=(id,kind,r,extra)=>{const n=Object.assign({id,kind,r,x:0},extra);nodes.push(n);return n};
  const pack=(blocks,gap)=>{let acc=null;const offs=[];
    blocks.forEach(b=>{let off=0;
      if(acc){off=-1e9;for(let d=0;d<Math.min(acc.length,b.cont.length);d++)off=Math.max(off,acc[d][1]-b.cont[d][0]+gap)}
      offs.push(off);
      if(!acc)acc=b.cont.map(([a,c])=>[a+off,c+off]);
      else b.cont.forEach(([a,c],d)=>{if(d<acc.length){acc[d][0]=Math.min(acc[d][0],a+off);acc[d][1]=Math.max(acc[d][1],c+off)}else acc.push([a+off,c+off])});
    });return {offs,acc}};
  function layItem(node,kids,depth){
    const blocks=kids.map(k=>layP(k,depth+1));
    node.kidsB=blocks;let cont=[[-node.w/2,node.w/2]];node.rel=[];
    if(blocks.length){const {offs,acc}=pack(blocks,GX);const mid=(offs[0]+offs[offs.length-1])/2;node.rel=offs.map(v=>v-mid);cont=cont.concat(acc.map(([a,c])=>[a-mid,c-mid]))}
    return {node,cont};
  }
  function layP(id,depth){
    const p=P[id];let kids=(p.kids||[]).filter(k=>P[k]);
    kids=kids.map((k,i)=>[sideKey(k),i,k]).sort((a,b)=>a[0]-b[0]||a[1]-b[1]).map(z=>z[2]);
    let sp=o.sp?(p.sp||[]).filter(s=>P[s]):[];
    // 이미 다른 사람(형제 등)의 배우자 칸으로 그려진 사람은 다시 그리지 않고 점선으로만 잇는다 (예: 나하스–나하스의 아내)
    sp.filter(s=>SPBOX[s]).forEach(s=>LINKS.push([id,s]));sp=sp.filter(s=>!SPBOX[s]);
    const FD=!!p.fd,FF=FD?f1+4:f1;
    const leaf=!kids.length&&!p.more&&!FD;
    const kind=id===ROOT?'me':(LINE.has(id)?'line':'');
    if(sp.length>=2){ // 배우자가 여럿: 본인 칸 + 배우자 칸들을 같은 줄에 빨간 점선으로
      const own=kids.filter(k=>!sp.includes(P[k].mo));
      const me=mk(id,'person',depth,{cls:kind+(FD?' fdb':''),fd:FD,w:Math.max(Math.min(f1*13,nameW(p,FF)+PADX*2+(p.more?tw('+자녀 '+p.more,f2-1):0)),FD?tw('🏛 '+p.fd,f2)+PADX*2:0),h:FD?Hs+L2+8:Hs});
      // 다른 가족과 함께 얽힌 배우자(예: 형의 아내)는 오른쪽 끝, 나머지(본처 등)는 왼쪽
      const shared=sp.filter(s=>(P[s].spx||P[s].sp||[]).some(x=>x!==id&&ord[x]!==undefined));
      const leftS=shared.length?sp.filter(s=>!shared.includes(s)):[],rightS=shared.length?shared:sp;
      const mkS=s=>{const role=SPR(id)[s]||'';const sn=mk(s,'spouse',depth,{owner:id,role,w:Math.min(f1*12,tw('♀ '+nmS(P[s])+(role==='첩'?' (첩)':''),f2+1)+PADX*2),h:Hs});SPBOX[s]=sn;
        return layItem(sn,kids.filter(k=>P[k].mo===s),depth)};
      const items=[...leftS.map(mkS),layItem(me,own,depth),...rightS.map(mkS)],mi=leftS.length;
      const {offs,acc}=pack(items,GX*1.6);
      items.forEach((it,i)=>it.off=offs[i]-offs[mi]);
      chains.push(items.map(it=>it.node));
      return {items,anchor:me,cont:acc.map(([a,c])=>[a-offs[mi],c-offs[mi]])};
    }
    // 부부 한 칸 (배우자 0~1명)
    const s=sp[0]?P[sp[0]]:null,role=s?(SPR(id)[sp[0]]||''):'';
    const sTxt=s?(sym(s)+' '+nmS(s)+(role==='첩'?' (첩)':'')):'';
    let w,h;
    if(leaf){w=nameW(p,f1)+(s?tw(' / ',f2)+tw(sTxt,f2):0)+PADX*2;h=Hs}   // 자손 없음: 한 줄로 작게
    else{w=Math.max(nameW(p,FF),s?tw(sTxt,f2):0,FD?tw('🏛 '+p.fd,f2):0,p.more?tw('+자녀 '+p.more,f2-1)+tw('♂ ',f1):0)+PADX*2;h=(s||o.yr?Hfull:Hs)+(FD?L2+8:0)}
    const n=mk(id,'couple',depth,{cls:kind+(FD?' fdb':''),fd:FD,w:Math.max(f1*4,Math.min(f1*18,w)),h,leaf,sp1:sp[0]||null,role});
    const it=layItem(n,kids,depth);it.off=0;
    return {items:[it],cont:it.cont};
  }
  function place(block,x){block.items.forEach(it=>{const n=it.node;n.x=x+it.off;(n.kidsB||[]).forEach((b,i)=>place(b,n.x+n.rel[i]))})}
  const apB=layP(APEX,-SP);place(apB,0);
  // ── 양가 가계도: 마리아 쪽(엘리사벳의 아버지) 가지를 오른쪽에 나란히 ──
  const A2=DATA.apex2&&P[DATA.apex2]?DATA.apex2:null;
  if(A2){const r2=DATA.apex2Row,b2=layP(A2,r2),r1=-SP;let off=-1e9;
    apB.cont.forEach(([a,c],d)=>{const d2=r1+d-r2;if(d2>=0&&d2<b2.cont.length)off=Math.max(off,c-b2.cont[d2][0]+GX*3)});
    if(off<-1e8)off=Math.max(...apB.cont.map(z=>z[1]))-Math.min(...b2.cont.map(z=>z[0]))+GX*3;
    place(b2,off)}
  const persons={};nodes.forEach(n=>{if(n.kind!=='spouse')persons[n.id]=n});
  const meN=persons[ROOT]||nodes[0];
  const shiftD=-meN.x;nodes.forEach(n=>n.x+=shiftD);
  const apN=persons[APEX];
  // ── 형제자매 (본인 가족만 볼 때) ──
  const sibN=[];
  if(o.sib&&SP===0){let left=Math.min(...nodes.filter(n=>n.r===0).map(n=>n.x-n.w/2))-GX*2;
    [...(R.sib||[])].reverse().forEach(s=>{if(!P[s])return;const w=nameW(P[s],f1)+PADX*2;const n=mk(s,'couple',0,{cls:'sib',w,h:Hs,leaf:true});n.x=left-w/2;left-=w+GX;sibN.unshift(n)})}
  const rowMid=(SP>0||A2)?apN.x:(sibN.length?(sibN[0].x+meN.x)/2:meN.x);
  // ── 조상 (부부 한 칸) ──
  const AW=f1*8.5,AU=AW+GX;
  const anc=[];let aslot=0;const aseen=new Map();
  function layA(id,depth){
    const p=P[id];if(!p||depth>+o.up)return null;
    const f=p.f&&P[p.f]?p.f:null,m=p.m&&P[p.m]?p.m:null;if(!f&&!m)return null;
    const key=(f||'')+'|'+(m||'');if(aseen.has(key))return {ref:aseen.get(key)};
    const ph={};aseen.set(key,ph);
    const raw=[f&&layA(f,depth+1),m&&layA(m,depth+1)].filter(Boolean);
    const up=raw.filter(u=>!u.ref),refs=raw.filter(u=>u.ref).map(u=>u.ref);
    let x;if(!up.length){x=aslot*AU;aslot+=1}else x=(up[0].x+up[up.length-1].x)/2;
    return Object.assign(ph,{f,m,x,r:-depth,up,all:[...up,...refs],anc:1,w:AW,h:Hfull,kind:'anc'});
  }
  const aR=+o.up>SP?layA(APEX,SP+1):null;
  if(aR){aseen.forEach(n=>{if(n.anc)anc.push(n)});const d=rowMid-aR.x;anc.forEach(n=>n.x+=d)}
  // ── 좌표 ──
  const all=[...nodes,...anc];if(!all.length)return;
  const minX=Math.min(...all.map(n=>n.x-n.w/2)),maxXX=Math.max(...all.map(n=>n.x+n.w/2));
  const minR=Math.min(...all.map(n=>n.r)),maxR=Math.max(...all.map(n=>n.r));
  const X=x=>44+(x-minX),Y=r=>30+(r-minR)*(Hfull+GY);
  const Wd=maxXX-minX+88,Hd=Y(maxR)+Hfull+50;
  const topY=n=>Y(n.r)-(o.mo?f2+4:0);
  let g='',gTop='';
  const tx=(x,y,f,cls,t,id,anchor)=>`<text x="${x}" y="${y}" font-size="${f}" class="${cls}${id?' nm':''}" ${id?`data-id="${id}"`:''} ${anchor?`text-anchor="${anchor}"`:''}>${t}</text>`;
  const elbow=(x0,y0,xs,y1)=>{const ym=y0+Math.max(8,(y1-y0)/2),a=Math.min(x0,...xs),b=Math.max(x0,...xs);return `<path class="ln" d="M${x0},${y0}V${ym}M${a},${ym}H${b}${xs.map(x=>`M${x},${ym}V${y1}`).join('')}"/>`};
  // 부모 → 자녀
  nodes.forEach(n=>{if(n.kidsB&&n.kidsB.length){const xs=n.kidsB.map(b=>X((b.anchor||b.items[0].node).x));g+=elbow(X(n.x),Y(n.r)+n.h,xs,Y(n.r+1)-(o.mo?f2+4:0))}});
  // 본인–배우자들 빨간 점선
  chains.forEach(ch=>{for(let i=1;i<ch.length;i++){const a=ch[i-1],b=ch[i],y=Y(a.r)+Hs/2;gTop+=`<line class="ln mar2" x1="${X(a.x)+a.w/2}" x2="${X(b.x)-b.w/2}" y1="${y}" y2="${y}"/>`}});
  // 조상
  if(aR){const tg=(SP>0||(A2&&SP!==0))?[apN]:[...sibN,meN];g+=elbow(X(aR.x),Y(aR.r)+aR.h,tg.map(n=>X(n.x)),Y(tg[0].r)-(o.mo?f2+4:0))}
  anc.forEach(n=>{n.all.filter(u=>u.anc).forEach(u=>{
    const isF=n.f&&P[n.f]&&((P[n.f].f||'')+'|'+(P[n.f].m||''))===((u.f||'')+'|'+(u.m||''));
    g+=elbow(X(u.x),Y(u.r)+u.h,[X(n.x)+(isF?-1:1)*n.w*0.2],Y(n.r))})});
  // 이미 그려진 배우자 칸과의 연결 (예: 나하스의 아내 – 나하스)
  LINKS.forEach(([pid,sid])=>{const a0=persons[pid],b0=SPBOX[sid];if(!a0||!b0)return;const [a,b]=a0.x<=b0.x?[a0,b0]:[b0,a0];
    if(a.r===b.r){const y=Y(a.r)+Hs/2;gTop+=`<line class="ln mar2" x1="${X(a.x)+a.w/2}" x2="${X(b.x)-b.w/2}" y1="${y}" y2="${y}"/>`;return}
    const x1=X(a.x),y1=Y(a.r)+a.h,x2=X(b.x),y2=Y(b.r)+b.h,dip=Math.max(y1,y2)+GY*0.55;gTop+=`<path class="ln mar2 far" d="M${x1},${y1}C${x1},${dip} ${x2},${dip} ${x2},${y2}"/>`});
  // 다른 가지와의 혼인: 위에 덧그려 가려지지 않게
  const done=new Set();
  nodes.filter(n=>n.kind!=='spouse').forEach(n=>{(P[n.id].sp||[]).forEach(sid=>{const m=persons[sid];if(!m||m===n)return;const key=[n.id,sid].sort().join('|');if(done.has(key))return;done.add(key);
    const [a,b]=n.x<=m.x?[n,m]:[m,n];
    if(a.r===b.r&&(X(b.x)-b.w/2)-(X(a.x)+a.w/2)<GX*2.5){const y=Y(a.r)+Hs/2;gTop+=`<line class="ln mar2" x1="${X(a.x)+a.w/2}" x2="${X(b.x)-b.w/2}" y1="${y}" y2="${y}"/>`;return}
    const x1=X(a.x),y1=Y(a.r)+a.h,x2=X(b.x),y2=Y(b.r)+b.h,dip=Math.max(y1,y2)+GY*0.55;
    gTop+=`<path class="ln mar2 far" d="M${x1},${y1}C${x1},${dip} ${x2},${dip} ${x2},${y2}"/><circle cx="${x1}" cy="${y1}" r="2.5" class="dot"/><circle cx="${x2}" cy="${y2}" r="2.5" class="dot"/>`})});
  // 칸
  const symT=p=>`<tspan class="${p.g==='Female'?'gf':'gm'}">${sym(p)}</tspan> `;
  const jeT=p=>p&&p.je?'<tspan class="jet">📜</tspan>':'';
  const kpT=p=>p&&p.kp?`<tspan class="kpt">${p.kp.includes('K')?'👑':''}${p.kp.includes('P')?'📣':''}</tspan>`:'';
  const label=p=>jeT(p)+kpT(p)+symT(p)+esc(nmS(p))+(enS(p)?` <tspan class="en" font-size="${f2}">${esc(enS(p))}</tspan>`:'');
  const spT=(s,role)=>jeT(s)+kpT(s)+symT(s)+`<tspan class="nm${role==='첩'?' cb':''}${s.je?' jet':''}" data-id="${s.id}">${esc(nmS(s))}</tspan>`+(role==='첩'?'<tspan class="cbt"> (첩)</tspan>':'')+(s.je?'<tspan class="jet" font-size="0.8em"> (전승)</tspan>':'');
  nodes.forEach(n=>{
    const p=P[n.id],x0=X(n.x)-n.w/2,y=Y(n.r);let yy=y+6+f1,inner='';
    if(n.kind==='spouse'){
      inner=`<text x="${x0+PADX}" y="${yy}" font-size="${f2+1}" class="s">${spT(p,n.role)}</text>`;
      g+=`<g><rect class="bx spb${n.role==='첩'?' cbb':''}${p.je?' jeb':''}" x="${x0}" y="${y}" width="${n.w}" height="${n.h}" rx="7"/>${inner}</g>`;return}
    const s=n.sp1?P[n.sp1]:null;
    if(n.kind==='couple'&&n.leaf&&s){inner=`<text x="${x0+PADX}" y="${yy}" font-size="${f1}" class="d"><tspan class="nm" data-id="${n.id}">${label(p)}</tspan><tspan class="mm" font-size="${f2}"> / </tspan><tspan font-size="${f2}" class="s">${spT(s,n.role)}</tspan></text>`}
    else{if(n.fd)yy+=4;inner=tx(x0+PADX,yy,n.fd?f1+4:f1,'d',label(p),n.id);
      if(n.fd){yy+=L2+2;inner+=tx(x0+PADX,yy,f2,'fdt',esc('🏛 '+p.fd))}
      if(n.kind==='couple'&&s){yy+=L2;inner+=`<text x="${x0+PADX}" y="${yy}" font-size="${f2}" class="s">${spT(s,n.role)}</text>`}}
    if(o.yr&&p.y){yy+=HY;inner+=tx(x0+PADX,yy,f2-1,'mm',esc(yr(p.y)))}
    if(p.more)inner+=tx(x0+n.w-5,y+n.h-4,f2-1,'mm',`+자녀 ${p.more}`,null,'end');
    if(p.gap)inner+=tx(X(n.x),y-3-(o.mo&&p.mo?f2:0),f2-1,'gapt',esc('⋯ 중간 '+p.gap+'대 생략 (추정)'),null,'middle');
    if(o.mo&&p.mo&&n.id!==APEX&&P[p.mo])inner+=tx(X(n.x),y-3,f2-1,'mo',esc((P[p.mo].g==='Female'?'모: ':'부: ')+cut(name(P[p.mo]),8)),p.mo,'middle');
    if(p.al)inner+=`<text x="${x0+n.w-4}" y="${y+12}" font-size="10" class="mm" text-anchor="end">🔗</text>`;
    g+=`<g><title>${esc(name(p)+(p.en&&p.ko?'; '+p.en:'')+(p.al?' = '+p.al.join(', ')+' (같은 인물로 보는 전통)':'')+(p.je?' — 📜 전승(JE) 인물: 성경 기록 아님':''))}</title><rect class="bx ${n.cls||''}${p.je?' jeb':''}" x="${x0}" y="${y}" width="${n.w}" height="${n.h}" rx="7"/>${inner}</g>`;
  });
  anc.forEach(n=>{
    const x0=X(n.x)-n.w/2,y=Y(n.r);let yy=y+6+f1,inner='';
    const a=n.f?P[n.f]:null,b=n.m?P[n.m]:null;
    if(a){inner+=tx(x0+PADX,yy,f1,'d',label(a),a.id);yy+=L2}
    if(b){inner+=tx(x0+PADX,yy,a?f2:f1,'s',label(b),b.id)}
    g+=`<g><rect class="bx anc" x="${x0}" y="${y}" width="${n.w}" height="${n.h}" rx="7"/>${inner}</g>`;
  });
  for(let r=minR;r<=maxR;r++){const t=r===0?'기준':(r<0?(-r)+'대 위':r+'대 아래');g+=`<text x="6" y="${Y(r)-4}" font-size="10" class="rl">${t}</text>`}
  // ── 시대 경계 (노란 가로줄): 세대가 갈려도 '아래쪽'에 맞춤 = 그 줄부터 아래는 모두 새 시대 이후 ──
  if(o.era){const rowsE={};[...nodes.filter(n=>n.kind!=='spouse'),...anc.flatMap(n=>[n.f,n.m].filter(Boolean).map(id=>({id,r:n.r})))].forEach(n=>{const q=P[n.id];if(q&&q.eo!=null){(rowsE[n.r]=rowsE[n.r]||[]).push(q)}});
    const rs=Object.keys(rowsE).map(Number).sort((a,b)=>a-b);const eras={};rs.forEach(r=>rowsE[r].forEach(q=>eras[q.eo]=q.era));
    const eos=Object.keys(eras).map(Number).sort((a,b)=>a-b);let lastR=null;
    eos.slice(1).forEach(E=>{let br=null;for(let i=rs.length-1;i>=0;i--){if(Math.min(...rowsE[rs[i]].map(q=>q.eo))>=E)br=rs[i];else break}
      if(br===null||br===rs[0]||br===lastR)return;lastR=br;const yy=Y(br)-(o.mo?f2+4:0)-Math.round(GY*0.35);
      gTop+=`<line x1="0" x2="${Wd}" y1="${yy}" y2="${yy}" class="eraL"/><text x="${Wd-8}" y="${yy-4}" text-anchor="end" font-size="12" class="eraT">▼ ${esc(eras[E])}</text>`});
    if(rs.length){const e0=Math.min(...rowsE[rs[0]].map(q=>q.eo));gTop+=`<text x="${Wd-8}" y="16" text-anchor="end" font-size="12" class="eraT">${esc(eras[e0])}</text>`}}
  // ── 열두 제자 (예수 기준일 때) ──
  let Hd2=Hd,Wd2=Wd;
  const DS=(o.disc&&DATA.disciples)||[];
  if(DS.length){
    const y0=Hd-10,yb=y0+34,bh=Math.round(f1*1.4)+Math.round(f2*1.4)*2+10,gap=GX;
    const ws=DS.map(d=>Math.min(f1*14,Math.max(tw('♂ '+(d.ko||d.en),f1),tw(d.note,f2),tw(d.kin,f2-1))+PADX*2));
    const tot=ws.reduce((a,b)=>a+b,0)+gap*(DS.length-1)+(DS.filter((d,i)=>i&&!(d.sib||[]).includes(DS[i-1].id)).length)*gap*0.6;
    let x=Math.max(44,X(meN.x)-tot/2);const pos={};
    g+=`<text x="6" y="${y0+14}" font-size="12" class="dl">열두 제자 (마 10:2-4) — 초록: 혈연 아님 · 청록: 예수의 친족</text>`;
    const jx=X(meN.x),jy=Y(meN.r)+meN.h;
    g+=`<path class="ln dsl" d="M${jx},${jy}V${y0+22}"/>`;
    DS.forEach((d,i)=>{if(i&&!(d.sib||[]).includes(DS[i-1].id))x+=gap*0.6;pos[d.id]=[x,ws[i]];
      g+=`<line class="ln dsl" x1="${x+ws[i]/2}" x2="${x+ws[i]/2}" y1="${y0+22}" y2="${yb}"/>`;
      const cls=d.blood?'dsb':'dsn';
      g+=`<g><title>${esc((d.ko||d.en)+'; '+d.en+(d.kin?' · '+d.kin:''))}</title><rect class="bx ${cls}" x="${x}" y="${yb}" width="${ws[i]}" height="${bh}" rx="7"/>`+
        tx(x+PADX,yb+6+f1,f1,'d',`<tspan class="${d.g==='Female'?'gf':'gm'}">${d.g==='Female'?'♀':'♂'}</tspan> `+esc(cut(d.ko||d.en,11)),d.id)+
        (d.note?tx(x+PADX,yb+6+f1+Math.round(f2*1.4),f2,'s',esc(d.note)):'')+
        (d.kin?tx(x+PADX,yb+6+f1+Math.round(f2*1.4)*2,f2-1,'dk',esc(cut(d.kin,22))):'')+`</g>`;
      x+=ws[i]+gap});
    const xs=Object.values(pos).map(([a,w])=>a+w/2);g+=`<path class="ln dsl" d="M${Math.min(jx,...xs)},${y0+22}H${Math.max(jx,...xs)}"/>`;
    DS.forEach(d=>(d.sib||[]).forEach(s2=>{if(pos[s2]&&d.id<s2){const [a,wa]=pos[d.id],[b,wb]=pos[s2];const l=Math.min(a+wa,b+wb),r2=Math.max(a,b);
      g+=`<line class="ln dsib" x1="${Math.min(a,b)+ (a<b?wa:wb)}" x2="${Math.max(a,b)}" y1="${yb+bh/2}" y2="${yb+bh/2}"/>`}}));
    Hd2=yb+bh+30;Wd2=Math.max(Wd,x+40);
  }
  const sv=$('#sv');sv.setAttribute('width',Wd2);sv.setAttribute('height',Hd2);sv.setAttribute('viewBox',`0 0 ${Wd2} ${Hd2}`);
  sv.innerHTML=`<rect width="${Wd2}" height="${Hd2}" fill="#0b1220"/>`+g+gTop;
  const pc=nodes.filter(n=>n.kind!=='spouse').length+anc.reduce((a,n)=>a+(n.f?1:0)+(n.m?1:0),0);
  $('#info').textContent=`${name(R)} 기준 · 조상 ${-minR}대, 후손 ${maxR}대 · 인물 ${pc}명${DATA.truncated?' · 너무 커서 일부만 표시':''} · ${EMBED?'좌우로 끌어서 보기 · Ctrl+휠=확대/축소 · 이름 클릭=그 인물로 이동':'이름 클릭=그 사람 기준으로 다시 그리기, 휠=확대/축소, 드래그=이동'}`;
  if(refit)fit(true);
}
function apply(){$('#sv').style.transform=`translate(${view.x}px,${view.y}px) scale(${view.s})`}
function fitEmbed(){
  const sv=$('#sv'),w=+sv.getAttribute('width'),h=+sv.getAttribute('height'),W=$('#wrap').clientWidth||innerWidth;
  view.s=1;
  if(w*view.s<=W){view.x=(W-w*view.s)/2}else{const me=sv.querySelector('.bx.me');view.x=me?W/2-(+me.getAttribute('x')+60)*view.s:0}
  view.y=4;apply();
  try{parent.postMessage({treeH:Math.ceil(h*view.s)+$('#info').offsetHeight+12},'*')}catch(e){}
}
function fit(centerMe){if(EMBED)return fitEmbed();
  const sv=$('#sv'),w=+sv.getAttribute('width'),h=+sv.getAttribute('height'),W=$('#wrap').clientWidth,H=$('#wrap').clientHeight;
  view.s=Math.min(1,Math.min(W/w,H/h)*0.96);
  if(view.s<0.35&&centerMe){view.s=0.8;const me=sv.querySelector('.bx.me');if(me){const x=+me.getAttribute('x'),y=+me.getAttribute('y');view.x=W/2-x*view.s;view.y=H/2-y*view.s;apply();return}}
  view.x=(W-w*view.s)/2;view.y=Math.max(8,(H-h*view.s)/2);apply();
}
const wrap=$('#wrap');
wrap.addEventListener('wheel',e=>{if(EMBED&&!e.ctrlKey)return;e.preventDefault();const r=wrap.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top,k=e.deltaY<0?1.12:1/1.12;
  const ns=Math.max(0.05,Math.min(4,view.s*k));view.x=mx-(mx-view.x)*ns/view.s;view.y=my-(my-view.y)*ns/view.s;view.s=ns;apply()},{passive:false});
let dr=null,moved=false;
wrap.addEventListener('mousedown',e=>{dr={x:e.clientX,y:e.clientY,vx:view.x,vy:view.y};moved=false;wrap.classList.add('drag')});
window.addEventListener('mousemove',e=>{if(!dr)return;const dx=e.clientX-dr.x,dy=e.clientY-dr.y;if(Math.abs(dx)+Math.abs(dy)>4)moved=true;view.x=dr.vx+dx;view.y=dr.vy+dy;apply()});
window.addEventListener('mouseup',()=>{dr=null;wrap.classList.remove('drag')});
const detHash=id=>(String(id).startsWith('je_')?'#je/':'#person/')+id;
wrap.addEventListener('click',e=>{if(moved)return;const t=e.target.closest('[data-id]');if(!t)return;if(EMBED){try{parent.location.hash=detHash(t.dataset.id)}catch(err){}return}if(t.dataset.id!==ROOT){ROOT=t.dataset.id;load()}});
OPT.forEach(k=>$('#'+k).addEventListener(k==='fs'?'input':'change',()=>(k==='up'||k==='down'||k==='span'||k==='unn'||k==='je')?load():draw(false)));
$('#fit').onclick=()=>fit(false);
$('#det').onclick=()=>{if(window.opener&&!window.opener.closed){try{window.opener.location.hash=detHash(ROOT);window.opener.focus();return}catch(e){}}window.open('/'+detHash(ROOT),'_blank')};
$('#png').onclick=()=>{const sv=$('#sv'),w=+sv.getAttribute('width'),h=+sv.getAttribute('height');
  const css=[...document.styleSheets].map(s=>{try{return [...s.cssRules].map(r=>r.cssText).join('\n')}catch(e){return ''}}).join('\n');
  const src=new XMLSerializer().serializeToString(sv).replace('>',`><style>${css}</style>`).replace(/style="[^"]*transform[^"]*"/,'');
  const img=new Image(),sc=Math.min(2,16000/Math.max(w,h));img.onload=()=>{const c=document.createElement('canvas');c.width=w*sc;c.height=h*sc;const x=c.getContext('2d');x.scale(sc,sc);x.drawImage(img,0,0);
    c.toBlob(b=>{const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='가계도_'+(DATA.people[ROOT].ko||ROOT)+'.png';a.click()})};
  img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(src)};
window.addEventListener('resize',()=>fit(false));
if(ROOT)load();else $('#info').textContent='인물 id가 없습니다 (?id=...)';
</script></body></html>"""


@app.route("/api/book/<osis>")
def api_book(osis):
    """📖 책 한 장 읽기 — 장 목록 + 절(본문·인물·장소). 제2경전(CPDV)과 66권 모두"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        b = cur.execute("SELECT * FROM books WHERE osisName=?", (osis,)).fetchone()
        if not b:
            return jsonify({"error": "책 없음"}), 404
        b = dict(b)
        chs = [r[0] for r in cur.execute("SELECT chapterNum FROM chapters WHERE book=? ORDER BY CAST(chapterNum AS INTEGER)",
                                         (json.dumps([b["id"]]),))]
        ch = request.args.get("ch") or (chs[0] if chs else "1")
        cols = ", ".join(V_COLS + [c for c in ("people", "places", "ref_cpdv") if has_col(cur, "verses", c)])
        rows = [dict(r) for r in cur.execute(
            f"SELECT {cols} FROM verses WHERE chapter=(SELECT json_array(id) FROM chapters WHERE book=? AND chapterNum=?) "
            "ORDER BY CAST(verseID AS INTEGER)", (json.dumps([b["id"]]), str(ch)))]
        pid = {x for r in rows for x in ids(r.get("people"))}
        plid = {x for r in rows for x in ids(r.get("places"))}
        pn = {r["id"]: (r["name_ko"] if "name_ko" in r.keys() and r["name_ko"] else r["displayTitle"])
              for r in by_ids(cur, "people", list(pid))}
        pln = {r["id"]: (r["name_ko"] if "name_ko" in r.keys() and r["name_ko"] else r["displayTitle"])
               for r in by_ids(cur, "places", list(plid))}
        for r in rows:
            r["people"] = [[x, pn.get(x, x)] for x in ids(r.get("people"))]
            r["places"] = [[x, pln.get(x, x)] for x in ids(r.get("places"))]
        return jsonify({"book": {k: b.get(k) for k in ("osisName", "bookName", "name_ko_catholic", "canon", "catholic_order",
                                                          "chapterCount", "verseCount")},
                        "chapters": chs, "ch": str(ch), "verses": rows})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/versions")
def api_versions():
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        cols = {r[1] for r in cur.execute("PRAGMA table_info(verses)")}
        want = [("krv", "text_krv", "개역한글"), ("openkr", "text_openkr", "OpenKr"), ("kjv", "verseText", "KJV"), ("web", "text_web", "WEB"),
                ("cpdv", "text_cpdv", "CPDV (가톨릭·제2경전)")]
        return jsonify([{"code": c, "name": n, "available": col in cols} for c, col, n in want])
    finally:
        if conn:
            conn.close()


# ───────────────────────── 이스라엘·유다 왕 계보 (새 창) ─────────────────────────
@app.route("/api/kings")
def api_kings():
    """통일왕국·남유다·북이스라엘 왕 목록(israel_kings) + 기름부음·선지자·대립(israel_king_links)"""
    conn = None
    try:
        conn = get_db()
        cur = conn.cursor()
        if not has_table(cur, "israel_kings"):
            return jsonify({"error": "israel_kings 표가 없습니다 (DB 갱신 필요)"}), 404
        vid = {r[0]: r[1] for r in cur.execute("SELECT osisRef, id FROM verses WHERE osisRef IN "
                                                "(SELECT ref FROM israel_king_links UNION SELECT init_ref FROM israel_king_links UNION SELECT ref FROM israel_kings "
                                                "UNION SELECT how_ref FROM israel_kings UNION SELECT fin_ref FROM israel_kings "
                                                "UNION SELECT rival_ref FROM israel_kings)")}
        for r in cur.execute("SELECT osisRef, id FROM verses WHERE osisRef IN ('2Kgs.17.6','2Kgs.18.9','2Kgs.18.10','2Kgs.25.8','2Kgs.25.9','2Kgs.25.11')"):
            vid[r[0]] = r[1]  # 멸망 줄 구절
        kings = [dict(r) for r in cur.execute("SELECT * FROM israel_kings ORDER BY seq")]
        links = [dict(r) for r in cur.execute("SELECT * FROM israel_king_links")]
        ids_ = {x for l in links for x in (l["king_key"], l["other_id"]) if x} | {k["person_id"] for k in kings if k["person_id"]}
        names = {}
        for i in ids_:
            r = cur.execute("SELECT name_ko, displayTitle FROM people WHERE id=?", (i,)).fetchone()
            if r:
                names[i] = r[0] or r[1]
        tribes = {}  # 왕의 지파·세력 (성경 DB people.tribe_ko / faction_ko — 본문 근거만)
        for k in kings:
            if k["person_id"]:
                r = cur.execute("SELECT tribe_ko, tribe_basis, faction_ko FROM people WHERE id=?", (k["person_id"],)).fetchone()
                if r:
                    tribes[k["person_id"]] = {"t": r[0], "b": r[1], "f": r[2]}
        return jsonify({"kings": kings, "links": links, "names": names, "vid": vid, "tribes": tribes})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


KINGS_PAGE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>이스라엘·유다 왕 계보</title>
<style>
:root{--bg:#0f172a;--card:#1e293b;--bd:#334155;--tx:#f1f5f9;--mu:#94a3b8;--ac:#38bdf8;--j:#f59e0b;--i:#a78bfa;--u:#22c55e}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"Segoe UI","Malgun Gothic",sans-serif;background:var(--bg);color:var(--tx);font-size:13px}
header{position:sticky;top:0;z-index:5;background:#0b1220;border-bottom:1px solid var(--bd);padding:8px 14px}
h1{font-size:18px;margin:0 0 4px}.mu{color:var(--mu)}label{margin-right:12px;cursor:pointer}
.legend span{display:inline-block;margin-right:10px}
#wrap{position:relative;padding:10px 14px 40px}
#grid{display:grid;grid-template-columns:150px 250px 190px 74px 150px 250px 190px;column-gap:6px;row-gap:4px;position:relative}
.hd{position:sticky;top:64px;z-index:3;background:#0b1220;padding:6px;font-weight:700;text-align:center;border-bottom:2px solid var(--bd)}
.hd.j{color:var(--j)}.hd.i{color:var(--i)}
.yr{color:var(--mu);font-size:11px;text-align:center;border-top:1px dashed #334155;padding-top:3px}
.k{background:var(--card);border:1px solid var(--bd);border-radius:9px;padding:6px 8px;border-left:4px solid var(--bd);transition:box-shadow .3s}
.k.J{border-left-color:var(--j)}.k.I{border-left-color:var(--i)}.k.U{border-left-color:var(--u);text-align:center}
.k.fill{background:transparent;border-style:dashed;color:var(--mu)}
.k.flash{box-shadow:0 0 0 3px #fbbf24}
.nm{font-weight:700;font-size:15px;cursor:pointer}.nm:hover{text-decoration:underline}
.tag{display:inline-block;font-size:11px;padding:1px 6px;border-radius:9px;margin:1px 2px 1px 0}
.nb{background:#7f1d1d;color:#fecaca}.nd{background:#7c2d12;color:#fed7aa}.fo{background:#334155;color:#e2e8f0}
.tr{background:#1e3a8a;color:#bfdbfe;cursor:help}.trn{background:transparent;border:1px dashed #475569;color:var(--mu);cursor:help}
.ref{color:var(--ac);cursor:pointer;font-size:11px;white-space:nowrap}.ref:hover{text-decoration:underline}
.vs{display:inline-block;font-size:11px;padding:1px 6px;border-radius:6px;margin:2px 3px 0 0;cursor:pointer;border:1px solid}
.vs.대립{border-color:#ef4444;color:#fca5a5}.vs.찬탈,.vs.살해{border-color:#dc2626;color:#fecaca;background:#450a0a}
.ini{font-size:11px;margin-right:6px;white-space:nowrap}.atk{color:#f87171}.dfn{color:#60a5fa}.unk{color:var(--mu)}
.fs{display:inline-block;font-size:10px;padding:0 5px;border-radius:7px;margin-left:4px}.fs.내부{background:#7c2d12;color:#fed7aa}.fs.적국{background:#7f1d1d;color:#fecaca}.fs.타국{background:#4c1d95;color:#ddd6fe}.vs.동맹{border-color:#22c55e;color:#86efac}.vs.혼인{border-color:#ec4899;color:#f9a8d4}
.side{font-size:12px;padding:4px 2px}.side div{margin:2px 0}
.an .p{cursor:pointer;font-weight:600}.an .p:hover,.pr .p:hover{text-decoration:underline}
.pr .p{cursor:pointer}
.fin{color:#fca5a5;font-size:11px;margin-top:2px}
svg#ov{position:absolute;left:0;top:0;pointer-events:none;overflow:visible;z-index:0}
#grid>*{position:relative;z-index:1}
.end{background:#450a0a;border:1px solid #7f1d1d;border-radius:8px;text-align:center;padding:6px;font-weight:700;color:#fecaca}
</style></head><body>
<header><h1>👑 이스라엘·유다 왕 계보 <span class="mu" style="font-size:12px;font-weight:400">— 사울부터 시드기야·호세아까지 · 같은 높이 = 같은 시대</span></h1>
<div><label><input type="checkbox" id="lines" checked> 대립·동맹 선</label><label><input type="checkbox" id="prop" checked> 연관 선지자</label>
<span class="legend mu"><span><span class="tag nb">혈육 아님</span>앞 왕과 피가 이어지지 않음</span><span><span class="tag nd">다윗 왕통 아님</span></span>
<span style="color:#fca5a5">⚔ 대립</span><span style="color:#fecaca">🗡 찬탈(자국 왕을 죽이고 왕위) · 살해(타국 왕을 죽임 · 나라 간 전쟁은 아님)</span><span><span class="fs 내부">내부 반역</span><span class="fs 타국">타국 왕</span><span class="fs 적국">적국</span> = 죽음의 원인</span><span><b class="atk">▶ 먼저 공격</b> <b class="dfn">◀ 공격받음</b> (선의 화살표 = 공격 방향)</span><span style="color:#86efac">🤝 동맹</span><span style="color:#f9a8d4">💍 혼인</span>
<span>왼쪽 = 기름부은 사람·지명·옹립, 오른쪽 = 연관 선지자</span></span></div>
<div class="mu" style="font-size:11px">연대: Thiele 계열 관례 연대(기원전, 대략 · 학자마다 다름) · 공동통치는 '공동 ~'으로 표시 · 구절을 누르면 본문, 이름을 누르면 인물 상세 · 출처: israel_kings / israel_king_links (개역한글 본문 인용)</div></header>
<div id="wrap"><svg id="ov"></svg><div id="grid"></div></div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const BK={'1Sam':'삼상','2Sam':'삼하','1Kgs':'왕상','2Kgs':'왕하','1Chr':'대상','2Chr':'대하','Isa':'사','Jer':'렘','Ezek':'겔','Hos':'호','Amos':'암','Mic':'미','Zeph':'습','Jonah':'욘','Acts':'행'};
const kref=r=>{if(!r)return '';const [b,c,v]=r.split('.');return (BK[b]||b)+' '+c+':'+v};
const yr=y=>'기원전 '+Math.floor(y);
let D,trTag=()=>'';
const open=(h)=>{try{if(window.opener&&!window.opener.closed){window.opener.location.hash=h;window.opener.focus();return}}catch(e){}window.open('/'+h,'_blank')};
const P=(id,nm,cls='p')=>id?`<span class="${cls}" data-p="${id}">${esc(nm)}</span>`:`<span>${esc(nm)}</span>`;
const R=(ref,quote)=>ref?`<span class="ref" data-v="${ref}" title="${esc(quote||'')}">${kref(ref)}</span>`:'';
async function main(){
  D=await (await fetch('/api/kings')).json();
  if(D.error){$('#grid').innerHTML='<div class="mu">'+esc(D.error)+'</div>';return}
  const K=D.kings,L=D.links,N=D.names,TR=D.tribes||{};
  /* 왕의 지파 (성경 DB 지파 칸 · 부계 추정은 (추정) · 기록 없으면 회색) */
  trTag=id=>{const x=TR[id];if(!x)return '';
    if(x.t){const est=(x.b||'').startsWith('부계');return `<span class="tag tr" title="${esc('지파 근거: '+(x.b||''))}">🏕 ${esc(x.t.replace(/\s*지파$/,''))}${est?' <small>(추정)</small>':''}</span>`}
    return `<span class="tag trn" title="${esc('본문에 지파 기록 없음'+(x.f?' · 세력: '+x.f:''))}">🏕 지파 기록 없음</span>`};
  // 행 키: 각 왕의 시작 연도 + 멸망 연도
  const keys=[...new Set(K.map(k=>k.reign_start).concat([722,586]))].sort((a,b)=>b-a);
  const ri=y=>keys.indexOf(y)+2; // 1행 = 머리글
  const track=t=>K.filter(k=>k.kingdom==='U'||k.kingdom===t).sort((a,b)=>b.reign_start-a.reign_start);
  const nextStart=(k)=>{const ts=k.kingdom==='U'?['J','I']:[k.kingdom];let best=null;
    ts.forEach(t=>{const tr=track(t),i=tr.indexOf(k);const nx=i>=0&&i<tr.length-1?tr[i+1].reign_start:(t==='J'?586:722);if(best===null||nx>best)best=nx});return best};
  const col={J:[1,2,3],I:[5,6,7],U:[1,'2 / 7',7]};
  let h=`<div class="hd j" style="grid-column:1">기름부음·지명</div><div class="hd j" style="grid-column:2">🟧 남유다 왕</div><div class="hd j" style="grid-column:3">연관 선지자</div>
  <div class="hd" style="grid-column:4">연대</div><div class="hd i" style="grid-column:5">기름부음·지명</div><div class="hd i" style="grid-column:6">🟪 북이스라엘 왕</div><div class="hd i" style="grid-column:7">연관 선지자</div>`;
  keys.forEach(y=>{h+=`<div class="yr" style="grid-column:4;grid-row:${ri(y)}">${yr(y)}</div>`});
  const byKey=x=>L.filter(l=>l.king_key===x);
  const ICON={'기름부음':'🛢','지명':'☝','옹립':'👑','추대':'🙌'};
  const VSI={'대립':'⚔','찬탈':'🗡','살해':'🗡','동맹':'🤝','혼인':'💍'};
  const KD={};K.forEach(x=>{if(x.person_id)KD[x.person_id]=x.kingdom});const KN={J:'남유다 왕',I:'북이스라엘 왕',U:'통일 왕국 왕'};
  const side=(a,b)=>{const x=KD[a],y=KD[b];if(!y)return '';if(x===y||x==='U'||y==='U')return '자국';return KN[y]};
  K.forEach(k=>{
    const r0=ri(k.reign_start),r1=ri(nextStart(k)),rows=`grid-row:${r0} / ${r1}`;const [ca,ck,cp]=col[k.kingdom];
    if(k.filler){h+=`<div class="k fill" style="grid-column:${ck};${rows}">${esc(k.name_ko)} · ${esc(k.years)} ${R(k.ref)}<br><span style="font-size:11px">${esc(k.how)} ${R(k.how_ref,k.how_quote)}</span></div>`;return}
    const an=byKey(k.king_key).filter(l=>l.kind==='anoint'),pr=byKey(k.king_key).filter(l=>l.kind==='prophet');
    const vs=L.filter(l=>l.kind==='versus'&&(l.king_key===k.person_id||l.other_id===k.person_id));
    const tags=(k.blood_prev===0?`<span class="tag nb" title="앞 왕과 혈육 아님">혈육 아님</span>`:'')+(k.not_davidic?`<span class="tag nd">다윗 왕통 아님</span>`:'')+(/옹립/.test(k.how||'')?`<span class="tag fo">외세 옹립</span>`:'');
    h+=`<div class="k ${k.kingdom}" id="k_${k.king_key}" style="grid-column:${ck};${rows}">
      <div>${P(k.person_id,k.name_ko,'nm')} ${k.kingdom==='U'?'<span class="mu">(통일 왕국)</span>':''} ${trTag(k.person_id)} ${tags}</div>
      <div class="mu">${yr(k.reign_start)}~${Math.floor(k.reign_end)} · ${esc(k.years)} ${R(k.ref)}${k.co_start?` · 공동 ${Math.round(k.co_start)}~`:''}</div>
      ${k.rel_prev?`<div>${esc(k.rel_prev)}</div>`:''}
      ${k.how?`<div style="font-size:12px">${esc(k.how)} ${R(k.how_ref,k.how_quote)}</div>`:''}
      ${k.rival_id?`<div style="font-size:12px">경쟁 왕: ${P(k.rival_id,k.rival_name)} ${R(k.rival_ref,k.rival_quote)}</div>`:''}
      ${vs.length?`<div>${vs.map(l=>{const me=l.king_key===k.person_id,o=me?l.other_id:l.king_key,sd=side(k.person_id,o);
        const who=(sd&&sd!=='자국'?sd+' ':'')+esc(N[o]||o)+(sd==='자국'?' <small>(자국)</small>':'');
        const act={'찬탈':me?'찬탈(죽이고 왕위): ':'찬탈당함(자국 반역): ','살해':me?'살해: ':'피살: '}[l.subtype]||l.subtype+': ';
        const ini=l.init_ref?(l.init_id?(l.init_id===k.person_id?'<b class="atk">▶ 먼저 공격</b>':'<b class="dfn">◀ 공격받음</b>'):'<b class="unk">? 선공 기록 없음</b>'):'';
        return `<span class="vs ${l.subtype}" data-t="${o}" title="${esc(l.quote||'')}">${VSI[l.subtype]||''} ${act}${who}${l.subtype==='살해'&&!me?'에게':''} · ${kref(l.ref)}</span>${ini?`<span class="ini" title="${esc((l.init_note||'')+' — '+(l.init_quote||''))}">${ini} ${R(l.init_ref,l.init_quote)}</span>`:''}`}).join('')}</div>`:''}
      ${k.fin?`<div class="fin">☠ ${esc(k.fin)}${k.fin_side?`<span class="fs ${k.fin_side.split(' ')[0]}">${esc(k.fin_side)}</span>`:''} ${R(k.fin_ref,k.fin_quote)}</div>`:''}</div>`;
    h+=`<div class="side an" style="grid-column:${ca};grid-row:${r0}">${an.map(a=>`<div>${ICON[a.subtype]||''} ${P(a.other_id,a.other_name)} <span class="mu">${esc(a.subtype)}</span> ${R(a.ref,a.quote)}</div>`).join('')||'<span class="mu">—</span>'}</div>`;
    h+=`<div class="side pr" style="grid-column:${cp};grid-row:${r0} / ${r1}">${pr.map(a=>`<div>📣 ${P(a.other_id,a.other_name)} ${R(a.ref,a.quote)}</div>`).join('')}</div>`;
  });
  h+=`<div class="end" style="grid-column:5 / 8;grid-row:${ri(722)}">기원전 722 · 북이스라엘 멸망 — <b>앗수르</b> 왕 살만에셀이 사마리아를 3년 에워싸 함락, 백성을 앗수르로 끌어감 ${R('2Kgs.18.9')} ${R('2Kgs.18.10')} ${R('2Kgs.17.6')}</div>`;
  h+=`<div class="end" style="grid-column:1 / 4;grid-row:${ri(586)}">기원전 586 · 남유다 멸망 — <b>바벨론</b> 왕 느부갓네살의 시위대 장관 느부사라단이 성전·왕궁을 불사르고 백성을 사로잡아 감 ${R('2Kgs.25.8')} ${R('2Kgs.25.9')} ${R('2Kgs.25.11')}</div>`;
  $('#grid').innerHTML=h;lines();
}
function lines(){
  const sv=$('#ov'),g=$('#grid'),gb=g.getBoundingClientRect(),wb=$('#wrap').getBoundingClientRect();
  sv.setAttribute('width',wb.width);sv.setAttribute('height',wb.height);
  document.querySelectorAll('.side.pr').forEach(e=>e.style.visibility=$('#prop').checked?'visible':'hidden');
  if(!$('#lines').checked||!D){sv.innerHTML='';return}
  const C={'대립':'#ef4444','찬탈':'#dc2626','살해':'#dc2626','동맹':'#22c55e','혼인':'#ec4899'};let s='';
  s+=Object.entries(C).map(([k,v])=>`<marker id="ar_${encodeURIComponent(k).replace(/%/g,'')}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="${v}"/></marker>`).join('');s='<defs>'+s+'</defs>';
  D.links.filter(l=>l.kind==='versus').forEach(l=>{const a=document.getElementById('k_'+l.king_key),b=document.getElementById('k_'+l.other_id);if(!a||!b)return;
    const A=a.getBoundingClientRect(),B=b.getBoundingClientRect();if(Math.abs(A.left-B.left)<5)return; // 같은 나라 안은 칩으로만
    const [L_,R_]=A.left<B.left?[A,B]:[B,A];const x1=L_.right-wb.left,x2=R_.left-wb.left,y1=L_.top+Math.min(L_.height/2,30)-wb.top,y2=R_.top+Math.min(R_.height/2,30)-wb.top;
    s+=`<path d="M${x1},${y1}C${(x1+x2)/2},${y1} ${(x1+x2)/2},${y2} ${x2},${y2}" stroke="${C[l.subtype]}" stroke-width="2" fill="none" stroke-dasharray="${l.subtype==='동맹'||l.subtype==='혼인'?'2 4':'6 4'}" opacity=".75"${l.init_id?((l.init_id===l.king_key)===(A.left<B.left)?` marker-end="url(#ar_${encodeURIComponent(l.subtype).replace(/%/g,'')})"`:` marker-start="url(#ar_${encodeURIComponent(l.subtype).replace(/%/g,'')})"`):''}/>`});
  sv.innerHTML=s;
}
document.addEventListener('click',e=>{const p=e.target.closest('[data-p]');if(p){open('#person/'+p.dataset.p);return}
  const v=e.target.closest('[data-v]');if(v){const id=D.vid[v.dataset.v];if(id)open('#verse/'+id);return}
  const t=e.target.closest('[data-t]');if(t){const b=document.getElementById('k_'+t.dataset.t);if(b){b.scrollIntoView({behavior:'smooth',block:'center'});b.classList.add('flash');setTimeout(()=>b.classList.remove('flash'),1600)}}});
$('#lines').onchange=lines;$('#prop').onchange=lines;addEventListener('resize',lines);
main();
</script></body></html>"""


@app.route("/kings")
def kings_page():
    return Response(KINGS_PAGE, mimetype="text/html")


@app.route("/person-story")
def person_story_home():
    """인명 스토리 뷰어를 새 창으로 연다. 뷰어와 인물 HTML 이 같은 폴더에 있어야 한다."""
    viewer = os.path.join(PERSON_STORY_DIR, PERSON_STORY_FILE)
    if not os.path.exists(viewer):
        msg = (
            "<!doctype html><meta charset='utf-8'><title>인명 스토리</title>"
            "<div style='font:15px/1.7 system-ui,\'Malgun Gothic\',sans-serif;max-width:640px;margin:60px auto;padding:0 20px;color:#241f19'>"
            "<h2 style='font-size:19px'>인명 스토리 파일을 찾지 못했습니다</h2>"
            "<p>아래 폴더에 <b>성경인물_스토리_뷰어.html</b> 과 인물 HTML 362편을 함께 넣어 주세요.</p>"
            f"<p style='background:#f6f3ec;border:1px solid #e2dbcd;border-radius:10px;padding:10px 12px;word-break:break-all'>{PERSON_STORY_DIR}</p>"
            "<p style='color:#7b7365;font-size:13px'>다른 폴더를 쓰려면 환경 변수 PERSON_STORY_DIR 에 그 경로를 지정하세요.</p></div>"
        )
        return Response(msg, mimetype="text/html", status=404)
    return redirect("/person-story/" + quote(PERSON_STORY_FILE))


@app.route("/person-story/<path:name>")
def person_story_file(name):
    """뷰어가 같은 폴더의 인물 HTML 을 상대경로로 불러올 수 있게 그 폴더만 정적으로 내보낸다."""
    return send_from_directory(PERSON_STORY_DIR, name)


@app.route("/tree")
def tree_page():
    return Response(TREE_PAGE, mimetype="text/html")


@app.route("/")
def index():
    return Response(HTML_PAGE, mimetype="text/html")


def _port_busy(p):
    """다른 서버가 이미 그 포트에서 응답하는지 (Windows는 같은 포트를 여러 서버가 겹쳐 잡을 수 있어 bind 오류가 안 남)"""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", p)) == 0


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    if _port_busy(port):
        p0 = port
        while _port_busy(port) and port < p0 + 50:
            port += 1
        print(f"[주의] {p0}번 포트에 이미 다른 서버(이전에 띄운 app.py 등)가 실행 중입니다.\n"
              f"       그 서버는 옛 파일일 수 있으니 열려 있는 다른 검은 창을 닫으세요. 이번에는 {port}번 포트로 엽니다.")
    url = f"http://127.0.0.1:{port}"
    try:
        c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        n = c.execute("SELECT COUNT(*) FROM people").fetchone()[0]
        c.close()
    except Exception as e:
        _stop(f"DB를 열 수 없습니다: {DB_PATH}\n  {e}\n  파일이 손상되었거나 다른 파일일 수 있습니다. zip 에서 다시 풀어 보세요.")
    print(f"DB: {DB_PATH} (인물 {n}명)")
    print(f"게임 DB(추정치): {GAME_DB_PATH}" + ("" if os.path.exists(GAME_DB_PATH) else " — 없음, 게임 박스 숨김"))
    print(f"브라우저에서 {url} 이 열립니다. 끝내려면 이 창에서 Ctrl+C")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
    except OSError as e:
        _stop(f"{port}번 포트를 쓸 수 없습니다 (이미 app.py 가 실행 중일 수 있음): {e}\n"
              "  이미 열린 창을 닫거나, set PORT=5001 후 다시 실행하세요.")
