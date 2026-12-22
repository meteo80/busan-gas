# 부산 주유소 최저가

내 위치와 가는 길에서 싼 주유소를 찾는 앱입니다.

- `site/` 화면, `update.py` 가격 갱신(하루 4번 GitHub Actions), `history/` 날짜별 가격
- `app.py` PC에서만 쓰는 버전 (`주유소최저가_실행.vbs`)
- 오피넷 인증키는 저장소 Secrets의 `OPINET_KEY`에만 둡니다. 소스에 넣지 마세요.

가격 자료: 한국석유공사 오피넷. 지도·장소·길찾기: OpenStreetMap, Nominatim, OSRM.
