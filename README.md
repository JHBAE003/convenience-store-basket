# 편의점 장바구니 최종본 · GitHub 배포용

상품과 수량을 담으면 가격, 도보 거리, 방문 매장 수를 비교해 구매안을 추천합니다.
경로상 추천에서 출발지·목적지·경유지를 설정하면 기존 여정에 매장을 들르는 데 필요한 추가 거리도 확인할 수 있습니다.
지도 마커로 매장별 구매 목록을 열고 상품의 구매 여부를 체크할 수 있습니다.

## 실행과 배포

Python 3.11 이상에서 실행합니다.

```bash
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

Streamlit Community Cloud에서 저장소 `JHBAE003/convenience-store-basket`, 브랜치 `main`, 실행 파일 `streamlit_app.py`를 선택합니다.
배경 지도는 OpenStreetMap을 사용하며, 지도 API 키 설정 없이 시작합니다. 주소 검색은 사용자가 검색을 누르면 공개 검색 서비스에 요청합니다.
[Streamlit 배포 안내](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)

## 데이터와 지도

- 기본 모드는 TEST입니다. 상품과 점포 위치는 참고 자료를 바탕으로 구성했고, 가격·재고·행사 조건은 시연용 가상 자료입니다.
- 상품 그림은 상품을 구분하기 위해 만든 삽화입니다. 상품명과 규격을 함께 확인하세요.
- 학교 주변 도보 거리는 포함된 보행망으로 계산합니다. [보행망의 출처와 라이선스](data/maps/LICENSE.md)에 자료 범위를 표시했습니다.
- 재고·행사 LIVE는 기존 공급자 연결을 사용합니다. 최종본 정리 과정에서는 실제 LIVE 조회를 확인하지 않았습니다.

[이전 버전 보기](버전%20관리%20안내.md)
