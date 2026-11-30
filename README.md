# 성경 인물·지명·사건 DB (한국어)

성경에 나오는 인물·지명·사건·물건과 그 관계를 한국어로 정리한 SQLite 데이터베이스와, 내 컴퓨터에서 바로 띄우는 검색 앱입니다.
Theographic · STEPBible(TIPNR) · BibleData · OpenBible · UBS · Wikidata 의 공개 자료를 합치고, 개역한글 본문을 기준으로 검토·보완했습니다.

## 들어 있는 것
- **인물** 3,579명 — 성경 3,270 · 제2경전 193 · 요세푸스에만 나오는 인물 116 (하스몬 가문·헤롯 가문 등, `source='manual:josephus'`)
  - 한글/영문 이름, 동명이인 구분(TIPNR id·Wikidata QID), 부모·자녀·배우자, 족·지파, 소속 세력, 지역, 직책, 관련 구절
- **지명** 1,411곳 · **사건** 743건 · **물건** 393개 · **주제**(Nave's) 5,319개
- **성경 본문** 개역한글 · Open Korean Bible 현대어판 · WEB · KJV · CPDV(제2경전 포함, 35,767절)
- **보조자료** (성경 본문이 아님, 화면에서 따로 표시)
  - 성경사전: Easton · Smith · Hastings · Schaff · Jewish Encyclopedia · UBS
  - 📜 요세푸스 『유대 고대사』·『유대 전쟁사』(Whiston 영역) 2,154절 — 인물·지명별로 연결, "성경 평행 서술"과 "요세푸스의 서술(성경 밖 내용)"을 나눠 표시
- **🎲 게임 데이터** (`game_data.sqlite`, 성경 기반이 아닌 추정치) — 신앙·MBTI·능력치 24종·인물 관계 친밀도/적대도
- **화면** 인물 상세, 가계도(양가 가계도 포함), 족속·지파 설명, 이스라엘·유다 왕 계보, 이집트 왕조, 지도
- 검색: 이름·별칭·지명·구절·Q코드 (공백 = AND, `*` = 전체 목록)

## 실행 (Windows)
1. 저장소를 받습니다.
2. 오른쪽 **Releases** 에서 최신 DB 파일 `bible_db.7z` 를 받습니다.
3. [7-Zip](https://www.7-zip.org) 으로 압축을 풀고, 나온 `theographic_bible_slim.sqlite` (게임 데이터를 쓰려면 `game_data.sqlite` 도) 를 `app.py` 와 **같은 폴더**에 둡니다.
4. `run.bat` 을 실행합니다. Python·Flask 가 없으면 설치를 물어봅니다. 브라우저가 자동으로 열립니다.

다른 OS: `pip install flask` 후 `python app.py`

## 파일
| 파일 | 내용 |
|---|---|
| `app.py`, `run.bat` | 검색 앱 |
| `make_release.py` | DB 배포 파일 만들기 (본문 칸 저작권 검사 포함 — zip으로 만들면 압축을 풀지 않고 `app.py` 옆에 두기만 해도 됨) |
| `@geo/ob/` | 지도의 장소·지파 영역 다각형 (OpenBible.info GeoJSON, CC BY 4.0) |

데이터 적재 스크립트·작업 규칙 문서·원 자료 사본은 저장소에 넣지 않았습니다. 결과는 Releases 의 DB 에 들어 있습니다.
'📖 인명 스토리' 화면은 저장소에 없는 별도 파일이 필요해, 받은 그대로는 표시되지 않습니다.

## 라이선스
- **코드**: MIT (`LICENSE`)
- **데이터**: CC BY-SA 4.0 (`DATA_LICENSE.md`) — 원 자료별 출처·라이선스는 `NOTICE.md`
- 저작권이 살아 있는 번역본(개역개정·새번역·공동번역·쉬운말성경 등)은 포함하지 않습니다.

## 주의
- 일부 데이터는 AI의 도움으로 만들고 성경 본문으로 검토했습니다. 오류가 있을 수 있으니 본문으로 확인해 주세요.
- 해석이 갈리는 관계(예: 예수의 형제, 헬리, 엘리사벳)는 각 행의 근거 칸(`*_basis`, `notes`)과 `user_edit_log` 에 근거와 채택 기준을 적어 두었습니다.
- 요세푸스 인물·관계는 성경 기록이 아닙니다 (관계 category = `extra-biblical`). 요세푸스 절 번호는 Sefaria 판 기준이라 표준 Whiston 번호와 1~2절 다를 수 있습니다.
- Open Korean Bible 현대어판은 개역한글을 AI로 현대어로 풀어 쓴 데이터셋으로, 예배·교육용 번역본이 아닙니다.
- 오류 제보는 Issues 로 부탁드립니다.

## 후원
이 프로젝트가 도움이 되었다면 [GitHub Sponsors](https://github.com/sponsors/qune2002AI)로 응원해 주세요. 후원금은 자료 보강(인물·지명·요세푸스·신·우상 등)과 앱 개선에 씁니다.
