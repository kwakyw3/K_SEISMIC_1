import os
import time
import csv
from io import StringIO
from datetime import datetime, timedelta, timezone

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()  # 로컬 실행 시 .env 지원

# Streamlit Community Cloud에서는 App Settings > Secrets에서 KMA_API_KEY를 설정합니다.
def get_configured_api_key():
    try:
        cloud_key = st.secrets.get("KMA_API_KEY", "")
    except Exception:
        cloud_key = ""
    return cloud_key or os.getenv("KMA_API_KEY", "")

st.set_page_config(page_title="K-SEISMIC | 한반도 지진 분석", page_icon="🇰🇷", layout="wide")

st.caption("K-SEISMIC · 한반도 지진 모니터링 및 분석 웹 앱")

# 분석용 한반도 주변 사각 범위(공식 행정·지질 경계가 아님)
KOREA_BOUNDS = {"lat0": 32.0, "lat1": 40.5, "lon0": 123.0, "lon1": 132.5}
USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
KMA_URL = "https://apihub.kma.go.kr/api/typ01/url/eqk_list.php"

st.markdown("""
<style>
.stApp { background:#ffffff; color:#17212b; }
[data-testid="stSidebar"] { background:#f3f5f7; }
[data-testid="stSidebar"] * { color:#17212b; }
html, body, [class*="css"], p, label, span, h1, h2, h3, h4 { color:#17212b; }
div[data-testid="stMetric"] { background:#f7f9fb; border:1px solid #d9e0e7; padding:13px 15px; border-radius:11px; }
div[data-testid="stMetricLabel"] { color:#586574; }
div[data-testid="stMetricValue"] { color:#17212b; }
.small-muted { color:#586574; font-size:.9rem; }
</style>
""", unsafe_allow_html=True)

st.title("🇰🇷 K-SEISMIC")
st.markdown("**한반도 지진 모니터링 및 지진인자 분석**")
st.markdown('<div class="small-muted">기상청 국내 지진정보를 중심으로 한반도 및 주변 지역의 발생 위치·규모·깊이·시간적 분포를 분석합니다.</div>', unsafe_allow_html=True)


def magnitude_band(m):
    if pd.isna(m): return "미상"
    if m < 2: return "M < 2"
    if m < 3: return "2 ≤ M < 3"
    if m < 4: return "3 ≤ M < 4"
    if m < 5: return "4 ≤ M < 5"
    if m < 6: return "5 ≤ M < 6"
    if m < 7: return "6 ≤ M < 7"
    return "M ≥ 7"


def parse_kma_text(raw):
    """Parse KMA eqk_list CSV rows. KMA combines event time and milliseconds in TM_EQK.MSC."""
    import re

    rows = []
    # KMA response may prepend #START7777 and a header on the same line as
    # the first record. Extract actual data records beginning with TP=2 or TP=3.
    record_start = re.compile(
        r"(?<!\d)([23],\s*\d{12},\s*\d+,\s*\d{14}(?:\.\d+)?,"
        r"\s*[-+]?\d+(?:\.\d+)?,\s*[-+]?\d+(?:\.\d+)?,"
        r"\s*[-+]?\d+(?:\.\d+)?,)"
    )

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = record_start.search(line)
        if not match:
            continue
        # Ignore any response markers/header before the first numeric data field.
        data_line = line[match.start(1):].strip()
        if data_line.endswith(",="):
            data_line = data_line[:-2]
        try:
            parts = next(csv.reader([data_line], skipinitialspace=True))
        except (csv.Error, StopIteration):
            continue
        parts = [str(x).strip().strip('"') for x in parts]
        # Actual KMA eqk_list columns: TP, TM_FC, SEQ, TM_EQK.MSC, MT, LAT, LON, LOC, INT, REM, COR
        if len(parts) < 8:
            continue
        tp, tm_fc, seq, tm_eqk_msc, mt, lat, lon, loc = parts[:8]
        parsed_local = pd.to_datetime(
            tm_eqk_msc, format="%Y%m%d%H%M%S.%f", errors="coerce"
        )
        if pd.isna(parsed_local):
            parsed_local = pd.to_datetime(
                tm_eqk_msc, format="%Y%m%d%H%M%S", errors="coerce"
            )
        if pd.isna(parsed_local):
            continue
        try:
            rows.append({
                "source": "기상청(KMA)",
                "id": f"KMA-{tp}-{seq}-{tm_eqk_msc}",
                "kma_tp": int(tp),
                "time_utc": parsed_local.tz_localize("Asia/Seoul").tz_convert("UTC"),
                "magnitude": pd.to_numeric(mt, errors="coerce"),
                "place": loc or "위치 정보 없음",
                "longitude": pd.to_numeric(lon, errors="coerce"),
                "latitude": pd.to_numeric(lat, errors="coerce"),
                "depth_km": pd.NA,
                "url": None,
            })
        except (ValueError, TypeError):
            continue

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.dropna(subset=["time_utc", "magnitude", "latitude", "longitude"])
    return df


@st.cache_data(ttl=300, show_spinner=False)
def get_kma(start_date, end_date, api_key):
    """Fetch KMA catalogue in one-calendar-year chunks; retain partial successes."""
    if not api_key:
        return pd.DataFrame(), "기상청 API 인증키가 입력되지 않았습니다. KMA 자료를 사용하려면 API허브 인증키를 입력해 주세요."

    session = requests.Session()
    chunks = []
    failures = []
    year = start_date.year
    while year <= end_date.year:
        chunk_start = max(start_date, datetime(year, 1, 1).date())
        chunk_end = min(end_date, datetime(year, 12, 31).date())
        params = {
            "tm1": chunk_start.strftime("%Y%m%d") + "0000",
            "tm2": chunk_end.strftime("%Y%m%d") + "2359",
            "disp": "1", "help": "0", "authKey": api_key,
        }
        response = None
        last_error = None
        # Retry transient 5xx / network timeouts. Never include the request URL,
        # because it contains the user's private API key.
        for attempt in range(3):
            try:
                response = session.get(KMA_URL, params=params, timeout=(8, 35))
                response.raise_for_status()
                last_error = None
                break
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: HTTP {getattr(getattr(exc, 'response', None), 'status_code', '연결 오류')}"
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))

        if last_error:
            failures.append(f"{year}년 요청 실패({last_error})")
        else:
            parsed = parse_kma_text(response.text)
            if parsed.empty:
                preview = response.text[:180].replace("\n", " ").replace(api_key, "[인증키 숨김]")
                failures.append(f"{year}년 응답은 받았지만 지진 데이터 행을 해석하지 못함. 응답 일부: {preview}")
            else:
                chunks.append(parsed)
        year += 1

    result = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame()
    if not result.empty:
        result = result.drop_duplicates(subset=["id"], keep="first")
    message = "\n".join(failures) if failures else None
    if chunks and failures:
        message = "일부 연도 자료만 수신했습니다.\n" + message
    return result, message


@st.cache_data(ttl=300, show_spinner=False)
def get_usgs_korea(start_date, end_date, min_mag):
    # USGS regional query is supplementary, not a substitute for the KMA domestic catalogue.
    params = {
        "format": "geojson",
        "starttime": f"{start_date:%Y-%m-%d}T00:00:00",
        "endtime": f"{end_date:%Y-%m-%d}T23:59:59",
        "minmagnitude": float(min_mag),
        "orderby": "time-asc",
        "limit": 20000,
        "minlatitude": KOREA_BOUNDS["lat0"], "maxlatitude": KOREA_BOUNDS["lat1"],
        "minlongitude": KOREA_BOUNDS["lon0"], "maxlongitude": KOREA_BOUNDS["lon1"],
    }
    response = requests.get(USGS_URL, params=params, timeout=60)
    response.raise_for_status()
    features = response.json().get("features", [])
    rows = []
    for feature in features:
        prop = feature.get("properties", {}) or {}
        coords = (feature.get("geometry", {}) or {}).get("coordinates") or []
        if len(coords) < 3:
            continue
        rows.append({
            "source": "USGS(보조)", "id": feature.get("id"),
            "time_utc": pd.to_datetime(prop.get("time"), unit="ms", utc=True, errors="coerce"),
            "magnitude": prop.get("mag"), "place": prop.get("place") or "위치 정보 없음",
            "longitude": coords[0], "latitude": coords[1], "depth_km": coords[2],
            "url": prop.get("url"),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.dropna(subset=["time_utc", "magnitude", "latitude", "longitude"])
    return df


def enrich(df):
    if df.empty:
        return df
    out = df.copy()
    out["time_local"] = pd.to_datetime(out["time_utc"], utc=True).dt.tz_convert("Asia/Seoul")
    out["magnitude"] = pd.to_numeric(out["magnitude"], errors="coerce")
    out["depth_km"] = pd.to_numeric(out["depth_km"], errors="coerce")
    out["magnitude_band"] = out["magnitude"].apply(magnitude_band)
    return out


with st.sidebar:
    st.header("⚙️ 분석 설정")
    today = datetime.now().date()
    date_range = st.date_input("조회 기간", value=(today - timedelta(days=365), today), max_value=today)
    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_date, end_date = date_range
    else:
        start_date, end_date = date_range, date_range
    if start_date > end_date:
        st.error("시작일은 종료일보다 앞서야 합니다.")
        st.stop()
    min_mag = st.slider("USGS 보조자료 최소 규모", 0.0, 6.0, 1.0, 0.5)
    st.markdown("---")
    st.subheader("기상청 자료 연동")
    kma_key = st.text_input("KMA API 인증키", value=get_configured_api_key(), type="password", help="배포 시에는 앱 설정의 Secrets에 KMA_API_KEY를 등록하면 방문자가 직접 입력하지 않아도 됩니다.")
    use_kma = st.checkbox("기상청 지진목록 불러오기", value=True)
    use_usgs = st.checkbox("USGS 한반도 주변 자료를 보조로 추가", value=True)
    if st.button("↻ 데이터 새로고침", use_container_width=True):
        st.cache_data.clear()
    st.caption("기상청 자료는 연도별로 나누어 요청하며, 결과는 5분간 캐시합니다.")

if not use_kma and not use_usgs:
    st.warning("최소 한 개의 데이터 출처를 선택해 주세요.")
    st.stop()

frames = []
kma_message = None
if use_kma:
    with st.spinner("기상청 지진목록을 불러오는 중..."):
        kma_df, kma_message = get_kma(start_date, end_date, kma_key)
    if not kma_df.empty:
        # KMA TP=3 means domestic earthquake bulletin; TP=2 means overseas earthquake information.
        # Keep TP=3 for the Korea-focused catalogue, then apply the study-area bounding box.
        if "kma_tp" in kma_df.columns:
            kma_df = kma_df[kma_df["kma_tp"] == 3].copy()
        kma_df = kma_df[
            kma_df["latitude"].between(KOREA_BOUNDS["lat0"], KOREA_BOUNDS["lat1"]) &
            kma_df["longitude"].between(KOREA_BOUNDS["lon0"], KOREA_BOUNDS["lon1"])
        ].copy()
        if not kma_df.empty:
            frames.append(kma_df)
if use_usgs:
    try:
        with st.spinner("USGS 한반도 주변 보조자료를 불러오는 중..."):
            usgs_df = get_usgs_korea(start_date, end_date, min_mag)
        if not usgs_df.empty:
            frames.append(usgs_df)
    except Exception as exc:
        st.warning(f"USGS 보조자료 요청 실패: {exc}")

if kma_message:
    st.warning(kma_message)

if frames:
    data = enrich(pd.concat(frames, ignore_index=True))
    data = data.drop_duplicates(subset=["source", "id"], keep="first")
else:
    data = pd.DataFrame()

if not data.empty:
    # Date filtering is applied again locally to guard against source/API boundary quirks.
    local_start = pd.Timestamp(start_date, tz="Asia/Seoul")
    local_end = pd.Timestamp(end_date, tz="Asia/Seoul") + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
    data = data[(data["time_local"] >= local_start) & (data["time_local"] <= local_end)].copy()

if data.empty:
    st.error("선택한 기간의 지진 데이터를 불러오지 못했습니다. 이것은 '지진이 없었다'는 뜻이 아닙니다.")
    if kma_message:
        st.write("**기상청 조회 결과**")
        st.code(kma_message)
    if not use_usgs:
        st.info("USGS 보조자료도 꺼져 있습니다. 왼쪽에서 'USGS 한반도 주변 자료를 보조로 추가'를 켜면 기상청 장애 중에도 비교용 자료를 확인할 수 있습니다.")
    st.stop()

# Summary
st.subheader("📡 한반도 관측 현황")
c1, c2, c3, c4 = st.columns(4)
c1.metric("조회된 지진", f"{len(data):,}건")
c2.metric("최대 규모", f"M {data['magnitude'].max():.1f}")
mean_depth = data["depth_km"].mean()
c3.metric("평균 진원 깊이", f"{mean_depth:.1f} km" if pd.notna(mean_depth) else "자료 없음")
c4.metric("조회 기간", f"{(end_date-start_date).days + 1:,}일")

# Korean-only map and analysis. No global map/tab.
tabs = st.tabs(["🇰🇷 한반도 지진 지도", "📊 발생 추이·지진인자 분석", "📋 데이터 목록", "ℹ️ 데이터 출처·방법론"])

with tabs[0]:
    st.subheader("한반도 및 주변 지진 발생 위치")
    st.caption("분석 범위: 위도 32.0–40.5°N, 경도 123.0–132.5°E. 편의를 위한 사각 조회 범위이며 공식 지질 경계는 아닙니다.")
    map_df = data.copy()
    map_df["규모"] = map_df["magnitude"].round(1)
    map_df["깊이(km)"] = map_df["depth_km"]
    map_df["발생시각(KST)"] = map_df["time_local"].dt.strftime("%Y-%m-%d %H:%M:%S")
    fig = px.scatter_map(
        map_df, lat="latitude", lon="longitude", color="규모", size=map_df["magnitude"].clip(lower=0.5),
        hover_name="place", hover_data={"깊이(km)": True, "발생시각(KST)": True, "source": True, "latitude": ":.3f", "longitude": ":.3f"},
        zoom=4.4, center={"lat": 36.2, "lon": 127.8}, map_style="carto-positron",
        color_continuous_scale="Viridis", size_max=22,
    )
    fig.update_layout(height=600, margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor="#ffffff")
    st.plotly_chart(fig, use_container_width=True)
    st.caption("점의 크기는 규모를 나타냅니다. 출처가 다른 동일 지진은 중복으로 포함될 수 있으므로 출처 열을 확인해 주세요.")

with tabs[1]:
    st.subheader("발생 추이 및 지진인자 분석")
    left, right = st.columns(2)
    with left:
        f1 = px.histogram(data, x="magnitude", nbins=20, title="규모 분포", template="plotly_white")
        f1.update_layout(height=340, paper_bgcolor="#ffffff")
        st.plotly_chart(f1, use_container_width=True)
    with right:
        depth = data.dropna(subset=["depth_km"])
        if not depth.empty:
            f2 = px.scatter(depth, x="magnitude", y="depth_km", color="source", hover_name="place", title="규모와 진원 깊이", template="plotly_white")
            f2.update_layout(height=340, paper_bgcolor="#ffffff")
            st.plotly_chart(f2, use_container_width=True)
        else:
            st.info("선택된 출처에 진원 깊이 자료가 없습니다. KMA 지진목록 기본 응답에는 깊이 항목이 포함되지 않을 수 있습니다.")
    daily = data.set_index("time_local").resample("MS").size().rename("발생 건수").reset_index()
    f3 = px.line(daily, x="time_local", y="발생 건수", markers=True, title="월별 지진 발생 건수(KST)", template="plotly_white")
    f3.update_layout(height=350, paper_bgcolor="#ffffff", xaxis_title="월")
    st.plotly_chart(f3, use_container_width=True)
    stats = data[["magnitude", "depth_km", "latitude", "longitude"]].describe().T
    stats.index = ["규모", "진원 깊이(km)", "위도", "경도"]
    st.markdown("#### 기술통계")
    st.dataframe(stats.round(3), use_container_width=True)
    st.caption("이 분석은 관측된 이벤트의 기술통계이며 지진 발생 예측이나 위험도 판정이 아닙니다.")

with tabs[2]:
    st.subheader("조회된 한반도 지진 데이터")
    show = data.copy()
    show["발생시각(KST)"] = show["time_local"].dt.strftime("%Y-%m-%d %H:%M:%S")
    show = show[["발생시각(KST)", "source", "magnitude", "depth_km", "latitude", "longitude", "place", "url"]]
    show = show.rename(columns={"source": "출처", "magnitude": "규모", "depth_km": "깊이(km)", "latitude": "위도", "longitude": "경도", "place": "위치", "url": "상세정보"})
    show = show.sort_values("발생시각(KST)", ascending=False)
    st.dataframe(show, use_container_width=True, height=500)
    st.download_button("⬇️ CSV 다운로드", show.to_csv(index=False).encode("utf-8-sig"), "k_seismic_korea.csv", "text/csv")

with tabs[3]:
    st.subheader("데이터 출처 및 해석 시 유의사항")
    st.markdown("""
**1. 기상청(KMA) 지진목록 — 국내 분석의 우선 출처**
- 기상청 API허브의 `eqk_list.php` 지진목록(임의기간 조회)을 사용합니다.
- 기상청 안내에 따르면 국내 지진정보는 국내 규모 2.0 이상 지진에 대해 발표한 자료이며, 보유기간은 2001년 3월부터 현재까지입니다.
- KMA 응답의 `TM_EQK.MSC`는 발생시각과 초 미만 값을 결합한 단일 필드로 파싱하며, 한국 표준시(KST)로 처리합니다.
- `TP=3`(국내 지진통보)만 국내 분석에 포함하고, `TP=2`(국외지진정보)는 제외합니다.
- API 인증키가 필요합니다. 인증키가 없으면 KMA 자료를 불러올 수 없습니다.

**2. USGS — 보조 출처**
- USGS FDSN Event Web Service에서 한반도 주변 좌표 범위만 조회합니다.
- USGS 자료는 기상청의 국내 지진목록을 대체하지 않습니다. 기관별 관측망·보고 기준 차이로 기록 건수가 다를 수 있습니다.

**3. 데이터 처리**
- 조회 시작일 00:00부터 종료일 23:59까지 포함합니다.
- KMA 시각은 KST로 해석한 뒤 내부 분석용 UTC 시각으로 변환하고, 화면에는 KST로 표시합니다.
- 두 기관의 동일 지진이 중복될 수 있으므로 기관별 출처를 유지합니다.
- 한반도 주변 범위는 위도 32.0–40.5°N, 경도 123.0–132.5°E의 사각 범위입니다. 공식 행정구역·단층 경계가 아닙니다.

**공식 문서**
- 기상청 지진/화산 API: https://apihub.kma.go.kr/apiList.do?seqApi=7
- USGS FDSN Event API: https://earthquake.usgs.gov/fdsnws/event/1/

이 앱은 교육·연구용 데이터 시각화 도구이며 지진 예측이나 공식 재난 경보 시스템이 아닙니다.
""")
    st.markdown("#### 출처별 조회 건수")
    st.dataframe(data.groupby("source").size().rename("건수").reset_index(), use_container_width=True)

st.markdown("---")
st.markdown('<div class="small-muted">K-SEISMIC · 한반도 지진 분석 프로토타입 · 공식 경보/예측 목적이 아님</div>', unsafe_allow_html=True)
