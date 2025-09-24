import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px

import requests
from bs4 import BeautifulSoup
import io, zipfile

@st.cache_data(show_spinner=False)
def list_poland_climate_files():
    base = "https://climate.onebuilding.org/WMO_Region_6_Europe/POL_Poland/"
    try:
        r = requests.get(base, timeout=10)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        files = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            if href.endswith(".zip"):
                text = a.text.strip()
                files.append((text, base + href))
        # unique by text
        seen = set()
        uniq = []
        for t,u in files:
            if t not in seen:
                uniq.append((t,u))
                seen.add(t)
        return uniq
    except Exception:
        return []

@st.cache_data(show_spinner=False)
def download_and_parse_epw(zip_url):
    try:
        r = requests.get(zip_url, timeout=20)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        epw_name = None
        for name in z.namelist():
            if name.lower().endswith(".epw"):
                epw_name = name
                break
        if epw_name is None:
            return None
        with z.open(epw_name) as f:
            data = f.read().decode("utf-8", errors="ignore").splitlines()
        import pandas as _pd
        df = _pd.read_csv(io.StringIO("\n".join(data[8:])), header=None)
        dry = df[6]
        avg = float(dry.mean())
        cdd = float((dry - 18).apply(lambda x: x if x > 0 else 0).sum())
        return {"avg_drybulb": avg, "cdd": cdd, "n_hours": len(dry)}
    except Exception:
        return None

st.set_page_config(page_title="RX Calculator — Cool Roof", layout="wide")

# Polish number formatter
def fmt_pl(n, dec=2):
    try:
        n = float(n)
    except Exception:
        return str(n)
    s_num = f"{n:,.{dec}f}"
    s_num = s_num.replace(",","X").replace(".",",").replace("X"," ")
    return s_num

# HEADER
c1, c2, c3 = st.columns([1, 6, 1])
with c1:
    st.image("soltherm.png", caption="SOLTHERM", use_container_width=True)
with c2:
    st.title("RX Calculator — Kalkulator Chłodnego Dachu")
    st.caption("""Pełna logika: szczegóły konfiguracji, 20-letnie oszczędności, opcjonalny czas zwrotu.
Usunięto krzywą CO₂ na wykresie kumulacyjnym. Skalowanie (diapazon) dla wszystkich wykresów.""")
st.info("""Uwaga: Wyniki kalkulatora mają charakter wyłącznie orientacyjny i służą celom poglądowym.
Obliczenia nie uwzględniają wszystkich czynników budowlanych.
Rzeczywiste oszczędności mogą się różnić w zależności od indywidualnych warunków budynku.
""")
with c3:
    st.image("bolix.png", caption="BOLIX", use_container_width=True)

# Constants
TSR = 0.88
EMISSIVITY = 0.904
SRI = 111
st.caption(f"Parametry powłoki: TSR={TSR*100:.0f}%, emisyjność={EMISSIVITY:.3f}, SRI={SRI}")

# Sidebar config
st.sidebar.header("Szczegóły konfiguracji")
default_price = 0.85
default_ef = 0.77

# Climate selection
_climate_options = list_poland_climate_files()
if _climate_options:
    city_display = [t for t,u in _climate_options][:120]
    sel = st.sidebar.selectbox("Wybierz stację pogodową (Polska)", city_display, index=0)
    selected_url = dict(_climate_options).get(sel, None)
else:
    st.sidebar.write("Nie można pobrać listy stacji.")
    selected_url = None

area_m2 = st.sidebar.number_input("Powierzchnia dachu (m²)", min_value=10.0, value=1000.0, step=10.0)
roof_type = st.sidebar.selectbox("Rodzaj dachu", ["Blacha (metal)", "Beton", "Papa/bitum"], index=0)

st.sidebar.subheader("Izolacja dachu")
lambda_roof = st.sidebar.number_input("λ dachu (W/mK)", min_value=0.01, max_value=0.1, value=0.034, step=0.001)
t_roof = st.sidebar.number_input("Grubość izolacji dachu (mm)", min_value=0.0, value=50.0, step=10.0) / 1000.0

st.sidebar.subheader("Izolacja ścian")
lambda_wall = st.sidebar.number_input("λ ścian (W/mK)", min_value=0.01, max_value=0.1, value=0.034, step=0.001)
t_wall = st.sidebar.number_input("Grubość izolacji ścian (mm)", min_value=0.0, value=80.0, step=10.0) / 1000.0

ac_band = st.sidebar.selectbox("Efektywność klimatyzacji", ["Stary", "Standard", "Wysoka sprawność"], index=1)
custom_eer_on = st.sidebar.checkbox("Podaj własny EER", value=False)
if custom_eer_on:
    eer = st.sidebar.number_input("EER", min_value=5.0, value=11.0, step=0.5)
else:
    eer = 9.0 if ac_band == "Stary" else (11.0 if ac_band == "Standard" else 13.0)

price_pln = st.sidebar.number_input("Cena energii (zł/kWh)", min_value=0.0, value=default_price, step=0.05)
ef_kg_per_kwh = st.sidebar.number_input("Współczynnik emisji CO₂ (kg/kWh)", min_value=0.0, value=default_ef, step=0.01)

st.sidebar.markdown("---")
st.sidebar.subheader("Ustawienia wykresów")
auto_scale = st.sidebar.checkbox("Auto-dopasowanie", value=True)
cum_max_override = st.sidebar.number_input("Maks. oś Y (20 lat)", min_value=0.0, value=150000.0, step=5000.0)
trees_max_override = st.sidebar.number_input("Maks. drzewa", min_value=0.0, value=300.0, step=10.0)
km_max_override = st.sidebar.number_input("Maks. km", min_value=0.0, value=40000.0, step=1000.0)

# Model calculations
roof_multipliers = {"Blacha (metal)": 1.00, "Beton": 0.95, "Papa/bitum": 1.05}
roof_mult = roof_multipliers[roof_type]

R_roof_xps = (t_roof / lambda_roof) if t_roof > 0 else 0.0
R_wall_xps = (t_wall / lambda_wall) if t_wall > 0 else 0.0

R_base_roof = {"Blacha (metal)": 0.17, "Beton": 0.50, "Papa/bitum": 0.25}[roof_type]
R_si, R_se = 0.10, 0.04

R_total_roof = R_si + R_base_roof + R_roof_xps + R_se
R_base_wall = 0.45
R_total_wall = R_si + R_base_wall + R_wall_xps + R_se

beta = 0.12
insul_factor = 1.0 / (1.0 + beta * R_roof_xps)
wall_factor = 0.98 if R_wall_xps > 0 else 1.00

FT2_PER_M2 = 10.7639
BTU_TO_J = 1055.06

area_ft2 = area_m2 * FT2_PER_M2
reduction_btu_per_ft2_base = 5833.0

reduction_btu_per_ft2 = reduction_btu_per_ft2_base * roof_mult * insul_factor * wall_factor
total_reduction_btu = area_ft2 * reduction_btu_per_ft2
kwh_saved = total_reduction_btu / (eer * 1000.0)

# Climate multiplier
climate_multiplier = 1.0
if selected_url:
    climate_info = download_and_parse_epw(selected_url)
    if climate_info:
        cdd = climate_info.get("cdd", 0.0)
        avg_db = climate_info.get("avg_drybulb", None)
        climate_multiplier = 1.0 + (cdd / 5000.0)
        st.caption(f"Stacja: avg={avg_db:.2f}°C, CDD={cdd:.0f}, mnożnik={climate_multiplier:.3f}")
    else:
        st.caption("Nie udało się sparsować pliku pogodowego.")
else:
    st.caption("Brak wybranej stacji pogodowej.")

kwh_saved *= climate_multiplier
pln_saved = kwh_saved * price_pln
kg_co2_saved = kwh_saved * ef_kg_per_kwh
t_co2_saved = kg_co2_saved / 1000.0
gj_saved = (total_reduction_btu * BTU_TO_J) / 1e9

# Equivalents
trees_eq = kg_co2_saved / 22.0
km_eq = kg_co2_saved / 0.2

years = np.arange(1, 21)
kwh_yearly = np.full_like(years, kwh_saved, dtype=float)
pln_yearly = np.full_like(years, pln_saved, dtype=float)
kwh_cum = np.cumsum(kwh_yearly)
pln_cum = np.cumsum(pln_yearly)

# Tables
st.markdown("### Szczegóły konfiguracji")
col1, col2 = st.columns(2)
with col1:
    df_building = pd.DataFrame({
        "Parametr": ["Rodzaj dachu", "Izolacja dachu (mm, λ)", "Izolacja ścian (mm, λ)",
                     "U-value dachu", "U-value ścian", "EER"],
        "Wartość": [roof_type, f"{t_roof*1000:.0f} mm, λ={lambda_roof:.3f}",
                    f"{t_wall*1000:.0f} mm, λ={lambda_wall:.3f}",
                    f"{1/R_total_roof:.2f}", f"{1/R_total_wall:.2f}", f"{eer:.1f}"]
    })
    st.table(df_building)
with col2:
    df_energy = pd.DataFrame({
        "Wskaźnik": ["Redukcja chłodu (Btu/ft²/rok)", "Redukcja chłodu (GJ/rok)",
                     "Oszczędność energii (kWh/rok)", "Oszczędność kosztów (zł/rok)",
                     "Redukcja CO₂ (kg/rok)", "Redukcja CO₂ (t/rok)"],
        "Wartość": [f"{reduction_btu_per_ft2:.0f}", f"{gj_saved:.2f}",
                    f"{kwh_saved:.0f}", f"{pln_saved:.0f}",
                    f"{kg_co2_saved:.0f}", f"{t_co2_saved:.2f}"]
    })
    st.table(df_energy)

# KPI
m1, m2, m3, m4 = st.columns(4)
m1.metric("Oszczędność energii", f"{kwh_saved:.0f} kWh/rok")
m2.metric("Oszczędność kosztów", f"{pln_saved:.0f} zł/rok")
m3.metric("Redukcja CO₂", f"{kg_co2_saved:.0f} kg/rok")
m4.metric("Redukcja chłodu", f"{gj_saved:.2f} GJ/rok")

# Nice ceiling helper
def nice_ceiling(x):
    import math
    exp = int(math.floor(math.log10(x)))
    base = x / (10 ** exp)
    if base <= 1:
        nice = 1
    elif base <= 2:
        nice = 2
    elif base <= 5:
        nice = 5
    else:
        nice = 10
    return nice * (10 ** exp)

# Chart 20 years cumulative
st.markdown("### 20-letnie oszczędności — kumulacja")
df_cum = pd.DataFrame({"Rok": years, "Energia (kWh)": kwh_cum, "Koszty (zł)": pln_cum})
fig1 = px.line(df_cum, x="Rok", y=["Energia (kWh)", "Koszty (zł)"], markers=True)
max_cum = float(np.nanmax([kwh_cum.max(), pln_cum.max()]))
target_max = nice_ceiling(max_cum * 1.25)
if not auto_scale:
    target_max = cum_max_override
fig1.update_yaxes(range=[0, target_max])
st.plotly_chart(fig1, use_container_width=True)

# Equivalents charts
st.markdown("### Roczne ekwiwalenty")
eq1, eq2 = st.columns(2)
with eq1:
    df_trees = pd.DataFrame({"Ekwiwalent": ["Drzewa"], "Wartość": [trees_eq]})
    bar1 = px.bar(df_trees, x="Ekwiwalent", y="Wartość", text="Wartość", title="🌳 Drzewa")
    ymax = nice_ceiling(max(trees_eq * 1.5, trees_max_override if not auto_scale else trees_eq * 1.5))
    bar1.update_yaxes(range=[0, ymax])
    bar1.update_traces(texttemplate="%{text:.0f}", textposition="outside")
    st.plotly_chart(bar1, use_container_width=True)
with eq2:
    distance_wp_km = 1367.0
    times = km_eq / distance_wp_km if distance_wp_km > 0 else 0.0
    df_km = pd.DataFrame({"Ekwiwalent": [f"Ile razy od Warszawy do Paryża (~{int(distance_wp_km)} km)"], "Wartość": [times]})
    bar2 = px.bar(df_km, x="Ekwiwalent", y="Wartość", text="Wartość")
    ymax2 = nice_ceiling(max(times * 1.5, km_max_override if not auto_scale else times * 1.5))
    bar2.update_yaxes(range=[0, ymax2])
    bar2.update_traces(texttemplate="%{text:.2f}", textposition="outside")
    st.plotly_chart(bar2, use_container_width=True)

# Payback
st.markdown("### Opcjonalnie: czas zwrotu")
if st.checkbox("Włącz obliczanie zwrotu"):
    unit_cost = st.number_input("Koszt powłoki (zł/m²)", min_value=0.0, value=50.0, step=5.0)
    capex = unit_cost * area_m2
    if pln_saved > 0:
        payback_years = capex / pln_saved
        st.info(f"Zwrot: {payback_years:.1f} lat (CAPEX {fmt_pl(capex,0)} zł / {fmt_pl(pln_saved,0)} zł/rok)")
    else:
        st.warning("Brak oszczędności kosztowych.")

# Download
st.markdown("---")
summary = pd.DataFrame([{
    "Powierzchnia_m2": area_m2,
    "Rodzaj_dachu": roof_type,
    "EER": eer,
    "Cena_energii_PLN_kWh": price_pln,
    "EF_kgCO2_kWh": ef_kg_per_kwh,
    "kWh_rok": kwh_saved,
    "PLN_rok": pln_saved,
    "kWh_20lat": kwh_cum[-1],
    "PLN_20lat": pln_cum[-1],
    "tCO2_rok": t_co2_saved,
}])
st.download_button("Pobierz podsumowanie (CSV)", summary.to_csv(index=False).encode("utf-8"),
                   "rx_calculator_podsumowanie.csv", "text/csv")
