# 출처와 라이선스 (NOTICE)

이 데이터베이스는 아래 공개 자료를 모아 한국어로 정리·연결하고, 성경 본문으로 검토·보완한 것입니다.
각 원 자료의 저작권은 원 저작자에게 있습니다.

## 성경 본문
| 칸 (verses 표) | 본문 | 라이선스 / 출처 |
|---|---|---|
| `text_krv` | 성경전서 개역한글판 (대한성서공회, 1961) | 저작재산권 보호기간 소멸 (2011-12-31, 대한성서공회 안내) — 본문 파일: Open Korean Bible 원문판 |
| `text_openkr` | Open Korean Bible 현대어판 (AI 현대어 풀이본) | **CC BY 4.0** — 한국어 현대어 성경 데이터셋, 기완 (https://github.com/open-korean-bible/open-korean-bible, 원 표기 https://github.com/korean-modern-bible/opensource-bible) |
| `text_web` | World English Bible | 퍼블릭 도메인 |
| `verseText` | King James Version | 퍼블릭 도메인 |
| `text_cpdv`, `ref_cpdv` | Catholic Public Domain Version — Ronald L. Conte Jr. (제2경전 포함) | 퍼블릭 도메인 |

> 개역개정판·새번역·공동번역·쉬운말성경 등 저작권이 살아 있는 번역본은 **포함하지 않습니다.**

## 인물·지명·사건·관계 데이터
| 자료 | 쓰인 곳 | 라이선스 |
|---|---|---|
| Theographic Bible Metadata — Robert Rouse (https://github.com/robertrouse/theographic-bible-metadata, viz.bible) | DB의 뼈대: people, places, events, verses, people_groups, easton | **CC BY-SA 4.0** |
| STEPBible TIPNR — Tyndale House, Cambridge (https://github.com/STEPBible/STEPBible-Data, www.STEPBible.org) | 인명 키(tipnr_id), 이름 구분, 정의 | CC BY 4.0 — "STEP Bible" 표기·링크 |
| BibleData — Brady Stephenson (https://github.com/BradyStephenson/bible-data) | 인물 관계(person_relation_ext), bd_* 표, Nave's 주제 표 | CC BY 4.0 |
| OpenBible.info Bible Geocoding Data (https://github.com/openbibleinfo/Bible-Geocoding-Data) | 지명 좌표·위치 비정(place_identifications 등) | CC BY 4.0 (OpenStreetMap 부분은 ODbL 1.0) |
| UBS Open License — United Bible Societies (https://github.com/ubsicap/ubs-open-license) | ubs_name, ubs_ffr(동식물·사물), ubs_route | **CC BY-SA 4.0** |
| ORBIS (v2) Network Edge and Node Tables — Walter Scheidel, Elijah Meeks, Stanford (https://purl.stanford.edu/mn425tz9757) | orbis_sites, orbis_routes | CC BY 3.0 |
| Wikidata (https://www.wikidata.org) | 인물·지명·물건 QID, 이집트 왕조(egypt_*) | CC0 |
| crizin/bible-db (https://github.com/crizin/bible-db) | 참고·대조 | 저장소 라이선스 따름 |

## 사전·주제 (퍼블릭 도메인)
- Easton's Bible Dictionary (1897) · Smith's Bible Dictionary (1863) · Hitchcock's Bible Names (1869)
- International Standard Bible Encyclopedia (1915) · Hastings' Dictionary of the Bible (1898–1904) · Schaff–Herzog Encyclopedia (1908–1914)
- Jewish Encyclopedia (1901–1906) — je_*, dict_supplement(JE)
- Nave's Topical Bible (1896) — topics, topic_entries, topic_verses (BibleData 경유)
- Flavius Josephus, *The Antiquities of the Jews* · *The War of the Jews* — William Whiston 영역(1737), 퍼블릭 도메인, 본문 파일: Sefaria-Export (https://github.com/Sefaria/Sefaria-Export) — josephus_section·josephus_person·josephus_place, 요세푸스 인물(people `manual:josephus`)·관계(person_relation_ext `extra-biblical`). 성경 본문이 아닌 보조자료

## 지명 고대 이름
| 자료 | 쓰인 곳 | 라이선스 |
|---|---|---|
| Pleiades (https://pleiades.stoa.org) | place_ancient_names, pleiades_* 칸 | CC BY 3.0 |

## 이 프로젝트에서 새로 만든 것
- 한글 인명·지명 정리, 동명이인 구분, 족·지파·세력·지역·직책 칸, person_place, 왕 계보(israel_kings, israel_king_links),
  물건(key_items) 정리, 예수·마리아 가족관계 등 수정 — 근거 구절은 각 행의 *_basis 칸과 user_edit_log 에 기록
- 일부는 AI(Claude, Gemini)의 도움으로 만들고 성경 본문으로 검토했습니다. 오류가 있을 수 있으니 본문으로 확인해 주세요.
- 연대(israel_kings 등)는 Thiele 계열 관례 연대로, 학자마다 다를 수 있습니다.
