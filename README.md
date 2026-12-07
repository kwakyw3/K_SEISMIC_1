# K-SEISMIC — 한반도 지진 분석 웹 앱

Streamlit 기반의 한반도 지진 데이터 조회·시각화 프로젝트입니다.

## 웹 URL 배포 (Streamlit Community Cloud)

1. GitHub에서 새 저장소를 만들고 **Public**으로 설정합니다.
2. ZIP 압축을 푼 뒤 `app.py`, `requirements.txt`, `README.md`, `.streamlit/config.toml`을 저장소에 업로드합니다.
3. https://share.streamlit.io/ 에서 GitHub로 로그인하고 **Create app**을 선택합니다.
4. 저장소, `main` 브랜치, 메인 파일 `app.py`를 선택하고 Deploy 합니다.
5. 배포가 완료되면 `https://....streamlit.app` 형태의 URL을 과제에 제출합니다.

## 기상청 API 인증키 설정 (필수 권장)

인증키를 GitHub 코드나 공개 파일에 절대 넣지 마세요.

Streamlit 앱의 **Manage app / Settings → Secrets**에서 아래 내용을 등록합니다.

```toml
KMA_API_KEY = "발급받은_기상청_API_인증키"
```

저장 후 앱을 재시작하면 앱이 Secrets에서 인증키를 읽습니다. 방문자는 별도로 인증키를 입력할 필요가 없습니다. 인증키가 없으면 KMA 데이터는 조회되지 않습니다.

## 기능
- 한반도 주변 지진 위치 지도
- 규모 분포, 월별 발생 추이, 규모·깊이 관계 및 기술통계
- 기상청 지진목록 API 연동 (국내 지진 분석 우선 출처)
- USGS 한반도 주변 자료 (보조 출처)
- CSV 다운로드

## 로컬 실행 (선택)

```bash
python -m pip install -r requirements.txt
streamlit run app.py
```

## 데이터 출처 및 주의사항
- 기상청 API허브 지진/화산: https://apihub.kma.go.kr/apiList.do?seqApi=7
- USGS FDSN Event API: https://earthquake.usgs.gov/fdsnws/event/1/
- KMA 인증키가 없거나 KMA 서버가 응답하지 않으면 국내 지진 목록이 비어 있을 수 있습니다. 이는 해당 기간에 지진이 없었다는 뜻이 아닙니다.
- USGS 자료는 KMA 국내 지진목록을 대체하지 않습니다. 기관별 관측·보고 기준이 다를 수 있습니다.
- 지도 범위(위도 32.0–40.5°N, 경도 123.0–132.5°E)는 분석 편의를 위한 사각 범위이며 공식 행정·지질 경계가 아닙니다.
- 이 앱은 교육·연구용 시각화 도구이며 지진 예측이나 공식 재난 경보 시스템이 아닙니다.

## 보안 및 공개 범위
이 앱을 Public 저장소와 공개 Streamlit 앱으로 배포하면 링크를 가진 누구나 접속할 수 있습니다. 공개 저장소에는 API 인증키를 포함하지 말고, 반드시 Streamlit Secrets에 보관하세요.
