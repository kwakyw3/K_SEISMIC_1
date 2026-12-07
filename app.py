import os
import time
import csv
import re
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
st.set_page_config(page_title="K-SEISMIC | 한반도 지진 분석", page_icon="🇰🇷", layout="wide")

KOREA_BOUNDS = {"lat0": 32.0, "lat1": 40.5, "lon0": 123.0, "lon1": 132.5}
USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
KMA_URL = "https://apihub.kma.go.kr/api/typ01/url/eqk_list.php"
KMA_START = datetime(2001, 3, 1).date()

st.markdown("""
<style>
.stApp {background:#fff;color:#17212b;}
[data-testid="stSidebar"] {background:#f3f5f7;}
[data-testid="stSidebar"] * {color:#17212b;}
html, body, [class*="css"], p, label, span, h1, h2, h3, h4 {color:#17212b;}
div[data-testid="stMetric"] {background:#f7f9fb;border:1px solid #d9e0e7;padding:13px 15px;border-radius:11px;}
div[data-testid="stMetricLabel"] {color:#586574;}
div[data-testid="stMetricValue"] {color:#17212b;}
.location-title {color:#111827 !important;font-weight:800 !important;font-size:1.08rem !important;line-height:1.45;}
.event-card {background:#fff;border:1px solid #d9e0e7;border-radius:12px;padding:14px 16px;margin:8px 0;}
.muted {color:#586574;font-size:.88rem;}
</style>
""", unsafe_allow_html=True)

st.title("🇰🇷 K-SEISMIC")
st.markdown("**한반도 지진 모니터링 및 지진인자 분석**")
st.caption("기상청 국내 지진정보를 중심으로 발생 위치·규모·깊이·시간적 분포를 분석합니다.")


def get_api_key():
    """Read key from Streamlit Secrets (cloud) or environment/.env (local). Never request it from visitors."""
    try:
        key = st.secrets.get("KMA_API_KEY", "")
    except Exception:
        key = ""
    return key or os.getenv("KMA_API_KEY", "")


def parse_kma_text(raw):
    rows = []
    record_start = re.compile(
        r"(?<!\d)([23],\s*\d{12},\s*\d+,\s*\d{14}(?:\.\d+)?,\s*[-+]?\d+(?:\.\d+)?,\s*[-+]?\d+(?:\.\d+)?,\s*[-+]?\d+(?:\.\d+)?,)"
    )
    for raw_line in raw.splitlines():
        match = record_start.search(raw_line.strip())
        if not match:
            continue
        line = raw_line.strip()[match.start(1):].strip()
        if line.endswith(",="):
            line = line[:-2]
        try:
            parts = [str(x).strip().strip('"') for x in next(csv.reader([line], skipinitialspace=True))]
        except (csv.Error, StopIteration):
            continue
        if len(parts) < 8:
            continue
        tp, tm_fc, seq, tm_eqk_msc, mt, lat, lon, loc = parts[:8]
        event_time = pd.to_datetime(tm_eqk_msc, format="%Y%m%d%H%M%S.%f", errors="coerce")
        if pd.isna(event_time):
            event_time = pd.to_datetime(tm_eqk_msc, format="%Y%m%d%H%M%S", errors="coerce")
        if pd.isna(event_time):
            continue
        try:
            rows.append({
                "출처": "기상청(KMA)", "id": f"KMA-{tp}-{seq}-{tm_eqk_msc}", "kma_tp": int(tp),
                "발생시각_UTC": event_time.tz_localize("Asia/Seoul").tz_convert("UTC"),
                "규모": pd.to_numeric(mt, errors="coerce"), "발생위치": loc or "위치 정보 없음",
                "경도": pd.to_numeric(lon, errors="coerce"), "위도": pd.to_numeric(lat, errors="coerce"),
                "깊이_km": pd.NA, "상세정보": None,
            })
        except (ValueError, TypeError):
            continue
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.dropna(subset=["발생시각_UTC", "규모", "위도", "경도"])
    return df


@st.cache_data(ttl=300, show_spinner=False)
def get_kma(start_date, end_date, api_key):
    if not api_key:
        return pd.DataFrame(), "인증키 미설정: 관리자가 Streamlit Secrets에 KMA_API_KEY를 등록해야 합니다.", []
    session = requests.Session()
    chunks, failures = [], []
    for year in range(start_date.year, end_date.year + 1):
        chunk_start = max(start_date, datetime(year, 1, 1).date())
        chunk_end = min(end_date, datetime(year, 12, 31).date())
        params = {"tm1": chunk_start.strftime("%Y%m%d") + "0000", "tm2": chunk_end.strftime("%Y%m%d") + "2359", "disp": "1", "help": "0", "authKey": api_key}
        response, error = None, None
        for attempt in range(3):
            try:
                response = session.get(KMA_URL, params=params, timeout=(8, 35))
                response.raise_for_status()
                error = None
                break
            except requests.RequestException as exc:
                status = getattr(getattr(exc, "response", None), "status_code", "연결 오류")
                error = f"HTTP {status}"
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
        if error:
            failures.append(f"{year}년: 요청 실패({error})")
            continue
        parsed = parse_kma_text(response.text)
        if parsed.empty:
            failures.append(f"{year}년: 응답은 받았으나 데이터 행을 해석하지 못함")
        else:
            chunks.append(parsed)
    result = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame()
    if not result.empty:
        result = result.drop_duplicates(subset=["id"], keep="first")
    return result, ("일부 연도 조회 실패:\n" + "\n".join(failures) if failures else None), failures


@st.cache_data(ttl=300, show_spinner=False)
def get_usgs_korea(start_date, end_date, min_mag):
    params = {
        "format": "geojson", "starttime": f"{start_date:%Y-%m-%d}T00:00:00", "endtime": f"{end_date:%Y-%m-%d}T23:59:59",
        "minmagnitude": float(min_mag), "orderby": "time-asc", "limit": 20000,
        "minlatitude": KOREA_BOUNDS["lat0"], "maxlatitude": KOREA_BOUNDS["lat1"],
        "minlongitude": KOREA_BOUNDS["lon0"], "maxlongitude": KOREA_BOUNDS["lon1"],
    }
    response = requests.get(USGS_URL, params=params, timeout=45)
    response.raise_for_status()
    rows = []
    for feature in response.json().get("features", []):
        prop = feature.get("properties", {}) or {}
        coords = (feature.get("geometry", {}) or {}).get("coordinates") or []
        if len(coords) < 3:
            continue
        rows.append({
            "출처": "USGS(보조)", "id": feature.get("id"),
            "발생시각_UTC": pd.to_datetime(prop.get("time"), unit="ms", utc=True, errors="coerce"),
            "규모": prop.get("mag"), "발생위치": prop.get("place") or "위치 정보 없음",
            "경도": coords[0], "위도": coords[1], "깊이_km": coords[2], "상세정보": prop.get("url"),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.dropna(subset=["발생시각_UTC", "규모", "위도", "경도"])
    return df


def enrich(df):
    if df.empty:
        return df
    out = df.copy()
    out["발생시각(KST)"] = pd.to_datetime(out["발생시각_UTC"], utc=True).dt.tz_convert("Asia/Seoul")
    for col in ["규모", "깊이_km", "위도", "경도"]:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    return out


def within_korea(df):
    if df.empty:
        return df
    return df[df["위도"].between(KOREA_BOUNDS["lat0"], KOREA_BOUNDS["lat1"]) & df["경도"].between(KOREA_BOUNDS["lon0"], KOREA_BOUNDS["lon1"])].copy()


# Sidebar settings
with st.sidebar:
    st.header("⚙️ 분석 설정")
    today = datetime.now().date()
    date_range = st.date_input(
        "조회 기간", value=(today - timedelta(days=365), today), min_value=KMA_START, max_value=today,
        help="기상청 자료 보유 시작 시점인 2001년 3월부터 선택할 수 있습니다. 한 번에 최대 5년까지 조회할 수 있습니다.",
    )
    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_date, end_date = date_range
    else:
        start_date = end_date = date_range
    max_end = start_date + relativedelta(years=5)
    if start_date > end_date:
        st.error("시작일은 종료일보다 앞서야 합니다.")
        st.stop()
    if end_date > max_end:
        st.error("조회 기간은 최대 5년까지 설정할 수 있습니다. 종료일을 줄여 주세요.")
        st.stop()
    st.caption("조회 기간 제한: 최대 5년")
    min_mag = st.slider("USGS 보조자료 최소 규모", 0.0, 6.0, 1.0, 0.5)
    st.markdown("---")
    use_kma = st.checkbox("기상청 지진목록 불러오기", value=True)
    use_usgs = st.checkbox("USGS 한반도 주변 보조자료 추가", value=True)
    if st.button("↻ 데이터 새로고침", use_container_width=True):
        st.cache_data.clear()
    st.caption("자료는 연도별로 나누어 조회하며, 조회 결과는 5분간 캐시합니다.")

api_key = get_api_key()
if use_kma and not api_key:
    st.error("기상청 인증키가 설정되지 않았습니다. 관리자는 Streamlit 앱의 Settings → Secrets에 KMA_API_KEY를 등록해 주세요.")
    st.stop()
if not use_kma and not use_usgs:
    st.warning("최소 한 개의 데이터 출처를 선택해 주세요.")
    st.stop()

kma_all = pd.DataFrame()
kma_message = None
failed_years = []
if use_kma:
    with st.spinner("기상청 자료를 연도별로 조회하고 있습니다..."):
        kma_all, kma_message, failed_years = get_kma(start_date, end_date, api_key)

# Separate KMA domestic bulletins (TP=3) and overseas notices (TP=2).
kma_domestic = pd.DataFrame()
kma_overseas = pd.DataFrame()
if not kma_all.empty:
    kma_domestic = kma_all[kma_all["kma_tp"] == 3].copy()
    kma_overseas = kma_all[kma_all["kma_tp"] == 2].copy()
    kma_domestic = within_korea(kma_domestic)

usgs_df = pd.DataFrame()
usgs_error = None
if use_usgs:
    try:
        with st.spinner("USGS 한반도 주변 보조자료를 조회하고 있습니다..."):
            usgs_df = get_usgs_korea(start_date, end_date, min_mag)
    except Exception as exc:
        usgs_error = f"USGS 보조자료 조회 실패: {type(exc).__name__}"

main_frames = []
if not kma_domestic.empty:
    main_frames.append(kma_domestic)
if not usgs_df.empty:
    main_frames.append(usgs_df)
data = enrich(pd.concat(main_frames, ignore_index=True)) if main_frames else pd.DataFrame()
overseas = enrich(kma_overseas) if not kma_overseas.empty else pd.DataFrame()

if not data.empty:
    local_start = pd.Timestamp(start_date, tz="Asia/Seoul")
    local_end = pd.Timestamp(end_date, tz="Asia/Seoul") + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
    data = data[(data["발생시각(KST)"] >= local_start) & (data["발생시각(KST)"] <= local_end)].copy()

if kma_message:
    st.warning(kma_message)
if usgs_error:
    st.warning(usgs_error)

# 4. Clear data status handling
if data.empty:
    st.error("한반도 분석에 표시할 데이터가 없습니다. 이는 해당 기간에 지진이 없었다는 뜻이 아닙니다.")
    if not failed_years and use_kma and kma_all.empty:
        st.info("기상청 요청은 완료됐지만 국내 지진(TP=3) 자료가 조회되지 않았습니다. 기간과 자료 유형을 확인해 주세요.")
    st.stop()

# Summary metrics: KMA domestic catalogue is distinguished from USGS supplementary records.
kma_count = len(kma_domestic)
max_mag = data["규모"].max()
mean_mag = data["규모"].mean()
depth_mean = data["깊이_km"].mean()
monthly = data.set_index("발생시각(KST)").resample("MS").size()
peak_month = f"{monthly.idxmax():%Y년 %m월}" if not monthly.empty and monthly.max() > 0 else "자료 없음"

st.subheader("📡 한반도 관측 현황")
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("한반도 조회 건수", f"{len(data):,}건")
c2.metric("기상청 국내 지진", f"{kma_count:,}건")
c3.metric("최대 규모", f"M {max_mag:.1f}")
c4.metric("평균 규모", f"M {mean_mag:.2f}")
c5.metric("평균 깊이", f"{depth_mean:.1f} km" if pd.notna(depth_mean) else "자료 없음")
st.caption(f"조회 기간: {start_date:%Y-%m-%d} ~ {end_date:%Y-%m-%d} · 월별 최다 발생: {peak_month} · 국내 분석은 기상청 TP=3 기준")

# 4. Domestic and overseas source categories are shown separately.
if not overseas.empty:
    with st.expander(f"🌏 기상청 국외 지진정보 별도 확인 ({len(overseas):,}건)"):
        overseas_view = overseas[["발생시각(KST)", "규모", "발생위치", "위도", "경도"]].copy()
        overseas_view["발생시각(KST)"] = overseas_view["발생시각(KST)"].dt.strftime("%Y-%m-%d %H:%M:%S")
        st.dataframe(overseas_view.rename(columns={"발생위치": "발생 위치", "위도": "위도(°)", "경도": "경도(°)"}), use_container_width=True, hide_index=True)

# Tabs
map_tab, analysis_tab, list_tab, source_tab = st.tabs(["🇰🇷 한반도 지진 지도", "📊 발생 추이·지진인자 분석", "📋 지진 정보 목록", "ℹ️ 데이터 출처·방법론"])
with map_tab:
    st.subheader("한반도 및 주변 지진 발생 위치")
    st.caption("분석 범위: 위도 32.0–40.5°N, 경도 123.0–132.5°E (분석용 사각 범위)")
    map_df = data.copy()
    map_df["규모 표시"] = map_df["규모"].round(1)
    map_df["발생 시각(KST)"] = map_df["발생시각(KST)"].dt.strftime("%Y-%m-%d %H:%M:%S")
    fig = px.scatter_map(map_df, lat="위도", lon="경도", color="규모 표시", size=map_df["규모"].clip(lower=0.5),
        hover_name="발생위치", hover_data={"발생 시각(KST)": True, "출처": True, "깊이_km": True, "위도": ":.3f", "경도": ":.3f"},
        zoom=4.4, center={"lat": 36.2, "lon": 127.8}, map_style="carto-positron", color_continuous_scale="Viridis", size_max=22)
    fig.update_layout(height=580, margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor="#ffffff")
    st.plotly_chart(fig, use_container_width=True)
    st.markdown("#### 최근 지진 정보")
    recent = data.sort_values("발생시각(KST)", ascending=False).head(8)
    for _, row in recent.iterrows():
        time_text = row["발생시각(KST)"].strftime("%Y년 %m월 %d일 %H:%M:%S")
        depth_text = f"{row['깊이_km']:.1f} km" if pd.notna(row["깊이_km"]) else "미제공"
        st.markdown(f'''<div class="event-card"><div style="display:flex;justify-content:space-between;align-items:center;gap:12px;"><span style="font-size:0.82rem;color:#475569;">{time_text} · {row['출처']}</span><strong style="color:#17212b;background:#eef2ff;padding:4px 9px;border-radius:8px;">규모 M {row['규모']:.1f}</strong></div><div class="location-title">{row['발생위치']}</div><div class="muted">진원 깊이: {depth_text}　|　위도 {row['위도']:.3f}°　경도 {row['경도']:.3f}°</div></div>''', unsafe_allow_html=True)

with analysis_tab:
    st.subheader("발생 추이 및 지진인자 분석")
    col_a, col_b = st.columns(2)
    with col_a:
        f1 = px.histogram(data, x="규모", nbins=20, title="규모별 지진 발생 분포", template="plotly_white")
        f1.update_layout(height=340, paper_bgcolor="#fff", xaxis_title="규모", yaxis_title="발생 건수")
        st.plotly_chart(f1, use_container_width=True)
    with col_b:
        depth = data.dropna(subset=["깊이_km"])
        if not depth.empty:
            f2 = px.scatter(depth, x="규모", y="깊이_km", color="출처", hover_name="발생위치", title="규모와 진원 깊이의 관계", template="plotly_white")
            f2.update_layout(height=340, paper_bgcolor="#fff", xaxis_title="규모", yaxis_title="진원 깊이(km)")
            st.plotly_chart(f2, use_container_width=True)
        else:
            st.info("현재 조회된 자료에는 진원 깊이 값이 없습니다. 기상청 지진목록의 기본 응답에는 깊이 항목이 포함되지 않을 수 있습니다.")
    monthly_df = data.set_index("발생시각(KST)").resample("MS").size().rename("발생 건수").reset_index()
    f3 = px.line(monthly_df, x="발생시각(KST)", y="발생 건수", markers=True, title="월별 지진 발생 건수", template="plotly_white")
    f3.update_layout(height=350, paper_bgcolor="#fff", xaxis_title="발생 월", yaxis_title="발생 건수")
    st.plotly_chart(f3, use_container_width=True)
    yearly_df = data.set_index("발생시각(KST)").resample("YS").size().rename("발생 건수").reset_index()
    f4 = px.bar(yearly_df, x="발생시각(KST)", y="발생 건수", title="연도별 지진 발생 건수", template="plotly_white")
    f4.update_layout(height=330, paper_bgcolor="#fff", xaxis_title="연도", yaxis_title="발생 건수")
    st.plotly_chart(f4, use_container_width=True)
    st.markdown("#### 기술통계")
    stats = data[["규모", "깊이_km", "위도", "경도"]].describe().T
    stats.index = ["규모", "진원 깊이(km)", "위도(°)", "경도(°)"]
    st.dataframe(stats.round(3), use_container_width=True)
    st.caption("관측된 이벤트의 기술통계이며 지진 발생 예측이나 공식 위험도 판정이 아닙니다.")

with list_tab:
    st.subheader("조회된 한반도 지진 데이터")
    view = data.copy()
    view["발생 시각(KST)"] = view["발생시각(KST)"].dt.strftime("%Y-%m-%d %H:%M:%S")
    view = view[["발생 시각(KST)", "출처", "규모", "깊이_km", "위도", "경도", "발생위치"]].rename(columns={"깊이_km": "진원 깊이(km)", "위도": "위도(°)", "경도": "경도(°)", "발생위치": "발생 위치"})
    view = view.sort_values("발생 시각(KST)", ascending=False)
    st.dataframe(view, use_container_width=True, height=480, hide_index=True)
    st.download_button("⬇️ CSV 다운로드", view.to_csv(index=False).encode("utf-8-sig"), "k_seismic_korea.csv", "text/csv")

with source_tab:
    st.subheader("데이터 출처 및 해석 시 유의사항")
    st.markdown("""
**1. 기상청(KMA) 지진목록**
- 기상청 API허브 `eqk_list.php`를 사용하며 연도별로 나누어 조회합니다.
- `TP=3`은 국내 지진통보, `TP=2`는 국외 지진정보로 구분해 별도 표시합니다.
- `TM_EQK.MSC`는 발생 시각과 초 미만 값을 포함하는 단일 필드로 파싱합니다.
- 화면의 발생 시각은 한국 표준시(KST)입니다.

**2. USGS 보조자료**
- USGS FDSN Event Web Service에서 한반도 주변 좌표 범위만 조회합니다.
- USGS 자료는 기상청 국내 지진목록을 대체하지 않으며, 출처별 집계는 구분해서 해석해야 합니다.

**3. 조회 및 데이터 처리**
- 조회 기간은 최대 5년으로 제한합니다.
- 조회 시작일 00:00부터 종료일 23:59까지 포함합니다.
- 기상청 인증키는 앱 관리자가 Streamlit Secrets에 등록하며 방문자에게 입력란을 노출하지 않습니다.
- 한반도 주변 범위는 위도 32.0–40.5°N, 경도 123.0–132.5°E의 분석용 사각 범위입니다.
- 조회 실패는 지진 발생 건수 0건과 구분해 안내합니다.

**공식 문서**
- 기상청 지진/화산 API: https://apihub.kma.go.kr/apiList.do?seqApi=7
- USGS FDSN Event API: https://earthquake.usgs.gov/fdsnws/event/1/

이 앱은 교육·연구용 데이터 시각화 도구이며 지진 예측이나 공식 재난 경보 시스템이 아닙니다.
""")
    source_counts = data.groupby("출처").size().rename("조회 건수").reset_index()
    st.dataframe(source_counts, use_container_width=True, hide_index=True)
    st.caption(f"마지막 조회 실행: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (앱 서버 기준)")

st.markdown("---")
st.caption("K-SEISMIC · 한반도 지진 분석 프로토타입 · 공식 경보/예측 목적이 아님")
