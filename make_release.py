# -*- coding: utf-8 -*-
"""GitHub Releases 에 올릴 DB zip 만들기.
   python make_release.py            → release/theographic_bible_slim.zip (+ game_data.zip)
   app.py 는 같은 폴더의 theographic_bible_slim.zip 도 읽을 수 있으므로, 받은 사람은 zip 을 app.py 옆에 두면 됩니다.
"""
import datetime, os, shutil, sqlite3, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "release")
ALLOWED_TEXT = {"verseText", "text_krv", "text_openkr", "text_web", "text_cpdv"}  # 공개 가능한 본문 칸만 (CPDV = 퍼블릭 도메인)
DOCS = ["NOTICE.md", "DATA_LICENSE.md", "README.md"]


def check(db):
    c = sqlite3.connect(db)
    cols = {r[1] for r in c.execute("PRAGMA table_info(verses)")}
    extra = {x for x in cols if x.startswith("text_") or x == "verseText"} - ALLOWED_TEXT
    if extra:
        sys.exit(f"[중지] verses 표에 확인되지 않은 본문 칸이 있습니다: {extra} — 저작권을 확인한 뒤 ALLOWED_TEXT 에 넣거나 칸을 빼세요.")
    ok = c.execute("PRAGMA integrity_check").fetchone()[0]
    c.close()
    if ok != "ok":
        sys.exit(f"[중지] DB 무결성 검사 실패: {ok}")


def pack(name):
    src = os.path.join(HERE, name)
    if not os.path.exists(src):
        print(f"건너뜀: {name} 없음")
        return
    os.makedirs(OUT, exist_ok=True)
    tmp = os.path.join(OUT, name)
    shutil.copy2(src, tmp)
    if name.startswith("theographic"):
        check(tmp)
    c = sqlite3.connect(tmp)
    c.execute("VACUUM")
    c.close()
    zp = os.path.join(OUT, name.replace(".sqlite", ".zip"))
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(tmp, name)
        for d in DOCS:
            if os.path.exists(os.path.join(HERE, d)):
                z.write(os.path.join(HERE, d), d)
    os.remove(tmp)
    print(f"만듦: {zp}  ({os.path.getsize(zp) / 1048576:.1f} MB)")


if __name__ == "__main__":
    pack("theographic_bible_slim.sqlite")
    pack("game_data.sqlite")
    print(f"\nGitHub 저장소 → Releases → Draft a new release → 태그 예: db-{datetime.date.today():%Y%m%d} → 위 zip 파일을 끌어다 놓기")
