# import Libreries
# Backend
import numpy as np
import pandas as pd
import openmeteo_requests
import requests_cache
from retry_requests import retry
# frontend
import streamlit as st
import plotly.graph_objects as go

########################
# Funzioni di Supporto #
########################
# Funzione per formatare i numeri grandi
def format_large_number(num):
    """Formatta i numeri grandi in 'k' (migliaia) o 'M' (milioni)."""
    if abs(num) >= 1_000_000:
        return f"{num/1_000_000:.2f} M"
    elif abs(num) >= 1_000:
        return f"{num/1_000:.2f} k"
    else:
        return f"{num:,.2f}" 

# Funzione per convertire il DataFrame in CSV (necessaria per il download)
def convert_df_to_csv(df):
    """Converte un DataFrame in formato CSV per il download."""
    return df.to_csv(index=False).encode('utf-8')

############
# BACK END #
############
#############################
# Create Satatic parameters #
#############################
# DF N_DAYS
giorni = 365
date_range = pd.date_range(start="2024-01-01", periods=giorni, freq="D")
df = pd.DataFrame(data = date_range, columns= ['DAY'])

# Produzione base pozzo (m3/giorno)
q_i = 13000
# declino
decline_rate = 0.001  

# Prezzo del gas (€ per m3)
prezzo_gas = 0.45

# Energia compressori
kwh_per_m3 = 0.15
costo_kwh = 0.25

# Emissioni
CO2_kg_per_m3 = 2.13
CH4_kg_per_m3 = 0.002
GWP_CH4 = 27

# Pesi
alpha = 0.15 # peso della pioggia
beta = 0.10 # peso dell'umidità

################
# API WEATHER #
################
# Setup the Open-Meteo API client with cache and retry on error
cache_session = requests_cache.CachedSession('.cache', expire_after = -1)
retry_session = retry(cache_session, retries = 5, backoff_factor = 0.2)
openmeteo = openmeteo_requests.Client(session = retry_session)

url = "https://archive-api.open-meteo.com/v1/archive"
params = {
	"latitude": 52.52,
	"longitude": 13.41,
	"start_date": "2024-01-01",
	"end_date": "2024-12-31",
	"daily": ["relative_humidity_2m_mean", "snowfall_water_equivalent_sum", "temperature_2m_mean"],
	"utm_source": "chatgpt.com",
}
responses = openmeteo.weather_api(url, params=params)

# Process first location. Add a for-loop for multiple locations or weather models
response = responses[0]

# Process daily data. The order of variables needs to be the same as requested.
daily = response.Daily()
daily_relative_humidity_2m_mean = daily.Variables(0).ValuesAsNumpy()
daily_snowfall_water_equivalent_sum = daily.Variables(1).ValuesAsNumpy()
daily_temperature_2m_mean = daily.Variables(2).ValuesAsNumpy()

daily_data = {"date": pd.date_range(
	start = pd.to_datetime(daily.Time(), unit = "s", utc = True),
	end =  pd.to_datetime(daily.TimeEnd(), unit = "s", utc = True),
	freq = pd.Timedelta(seconds = daily.Interval()),
	inclusive = "left"
)}

daily_data["relative_humidity_2m_mean"] = daily_relative_humidity_2m_mean
daily_data["snowfall_water_equivalent_sum"] = daily_snowfall_water_equivalent_sum
daily_data["temperature_2m_mean"] = daily_temperature_2m_mean

daily_dataframe = pd.DataFrame(data = daily_data)
daily_dataframe["DAY"] = daily_dataframe["date"].dt.strftime("%Y-%m-%d")
daily_dataframe.drop("date", axis=1, inplace=True)

################
# JOIN DAYS DF #
################
df["DAY"] = pd.to_datetime(df["DAY"])
daily_dataframe["DAY"] = pd.to_datetime(daily_dataframe["DAY"])
df = df.merge(daily_dataframe, on="DAY", how="left")

#############################
# PRODUZIONE BASE + DECLINO #
#############################
df["index"] = np.arange(len(df))
df["produzione_base"] = q_i * np.exp(-decline_rate * df["index"])

#######################################
# FATTORI AMBIENTALI SULLA PRODUZIONE #
#######################################

df["rain_norm"] = np.where(
    df["snowfall_water_equivalent_sum"].max() > 0,
    df["snowfall_water_equivalent_sum"] / df["snowfall_water_equivalent_sum"].max(),
    df["snowfall_water_equivalent_sum"])

df["relative_humidity_2m_mean"] = df["relative_humidity_2m_mean"] / 100.0

df.rename(columns={
    "snowfall_water_equivalent_sum": "rain",
    "relative_humidity_2m_mean": "humidity"
}, inplace=True) 

df["fattore_env"] = alpha * df['rain_norm'] + beta * df['humidity']

df["produzione_eff"] = df["produzione_base"] * (1 - df['fattore_env'])

#####################################
# GIORNI DI FERMO IMPIANTO (GUASTO) #
####################################
df["downtime"] = np.random.choice([0, 1], size=giorni, p=[0.95, 0.05]) # 5% di fermo
df["produzione_eff"] = np.where(df["downtime"] == 1, 0, df["produzione_eff"])
df["produzione_base"] = np.where(df["downtime"] == 1, 0, df["produzione_base"])

##########################
# EMISSIONI INQUINAMENTO #
##########################
df["CO2_kg"] = df['produzione_eff'] * CO2_kg_per_m3
df["CH4_kg"] = df['produzione_eff'] * CH4_kg_per_m3
df["CH4_CO2e"] = df['CH4_kg'] * GWP_CH4 # convertire CH4 a CO2
df["Total_CO2e"] = df['CO2_kg'] + df['CH4_CO2e']

##########################
# COSTI OPERATIVI (OPEX) #
##########################
df["energia_kwh"] = df['produzione_eff'] * kwh_per_m3
df["costo_energia"] = df['energia_kwh'] * costo_kwh
df["costo_manutenzione"] = np.where(df["downtime"] == 1, 5000, 1500)
df["OPEX"] = df['costo_energia'] + df["costo_manutenzione"]

######################
# RICAVI GIORNALIERI #
######################
df["fatturato_gas"] = df['produzione_eff'] * prezzo_gas
df["ricavi"] = df['fatturato_gas'] - df['OPEX']

####################
# DATAFRAME FINALE #
####################
all_cols = ['DAY', 'humidity', 'rain', 'temperature_2m_mean', 'index',
       'produzione_base', 'rain_norm', 'fattore_env', 'produzione_eff',
       'downtime', 'CO2_kg', 'CH4_kg', 'CH4_CO2e', 'Total_CO2e', 'energia_kwh',
       'costo_energia', 'costo_manutenzione', 'OPEX', 'fatturato_gas',
       'ricavi']

# Select campi importanti per il dashboard
df_originale = df[['DAY', 'produzione_base', 'produzione_eff', 'Total_CO2e','fattore_env',
         'costo_energia','costo_manutenzione', 'OPEX','fatturato_gas','ricavi']]

#############
# FRONT END #
#############
##########################
# Filtri (Sulla Sidebar) #
##########################

st.title("Dashboard di Produzione e Costi")
st.sidebar.header("Filtri Dati (Intervallo di Date)")

# Slider per selezione date
data_inizio_default = df_originale["DAY"].min().to_pydatetime()
data_fine_default = df_originale["DAY"].max().to_pydatetime()

date_range = st.sidebar.slider(
    "Seleziona intervallo di date",
    min_value=data_inizio_default,
    max_value=data_fine_default,
    value=(data_inizio_default, data_fine_default),
    format="YYYY-MM-DD"
)

#####################################
# APPLICAZIONE FILTRI PER I GRAFICI #
#####################################
df_filtrato = df_originale.copy()

# Filtra per data (SOLO)
df_filtrato = df_filtrato[
    (df_filtrato["DAY"] >= date_range[0]) & 
    (df_filtrato["DAY"] <= date_range[1])
]

##################
# KPI Principali #
##################
# KPI CALC su df_filtrato
produzione_media = df_filtrato["produzione_eff"].mean()
emissioni_totali = df_filtrato["Total_CO2e"].sum()
ricavo_totale = df_filtrato["ricavi"].sum()
margine_medio = df_filtrato["ricavi"].mean()
giorni_registrati_filtrati = len(df_filtrato)

st.subheader("KPI")
col1, col2, col3, col4, col5 = st.columns(5)

col1.metric("PROD. MEDIA m³", format_large_number(produzione_media))
col2.metric("CO₂ TOT kg", format_large_number(emissioni_totali))
col3.metric("RICAVI TOT €", format_large_number(ricavo_totale))
col4.metric("MARGINE MEDIO €/g", format_large_number(margine_medio))
col5.metric("Giorni Registrati", f"{giorni_registrati_filtrati}")

st.divider()
######################
# Produzione Mensile #
######################

st.subheader("Produzione Mensile")

# Aggregazione mensile sul **df_filtrato**
df_mese_produzione = df_filtrato.copy()
df_mese_produzione["Mese"] = df_mese_produzione["DAY"].dt.to_period("M") 
df_mese_produzione = df_mese_produzione.groupby("Mese").agg({
    "produzione_base": "sum",
    "produzione_eff": "sum"
}).reset_index()

df_mese_produzione["Mese"] = df_mese_produzione["Mese"].astype(str)

# --- Crea figura ---
fig_produzione = go.Figure()

# Linea produzione base
fig_produzione.add_trace(go.Scatter(
    x=df_mese_produzione["Mese"],
    y=df_mese_produzione["produzione_base"],
    mode="lines+markers",
    name="Produzione Base",
    line=dict(color="#1f77b4", width=3),
))

# Linea produzione effettiva
fig_produzione.add_trace(go.Scatter(
    x=df_mese_produzione["Mese"],
    y=df_mese_produzione["produzione_eff"],
    mode="lines+markers",
    name="Produzione Effettiva",
    line=dict(color="#2ca02c", width=3),
))

# Layout
fig_produzione.update_layout(
    xaxis=dict(title="Mese"),
    yaxis=dict(title="Produzione (m³)", side="left"),
    legend_title="Legenda Produzione",
    hovermode="x unified",
    template="plotly_white",
    height=450
)

st.plotly_chart(fig_produzione)

st.divider()
##################
# Ricavi Mensili #
##################

st.subheader("Ricavi Mensili")

# Aggregazione mensile sul **df_filtrato**
df_mese_ricavi = df_filtrato.copy()
df_mese_ricavi["Mese"] = df_mese_ricavi["DAY"].dt.to_period("M") 
df_mese_ricavi = df_mese_ricavi.groupby("Mese").agg({
    "ricavi": "sum"
}).reset_index()

df_mese_ricavi["Mese"] = df_mese_ricavi["Mese"].astype(str)

# --- Crea figura Ricavi ---
fig_ricavi = go.Figure()

# Linea Ricavi
fig_ricavi.add_trace(go.Scatter(
    x=df_mese_ricavi["Mese"],
    y=df_mese_ricavi["ricavi"],
    mode="lines+markers",
    name="Ricavi Totali (€)",
    line=dict(color="#ff7f0e", width=3),
))

# Layout
fig_ricavi.update_layout(
    xaxis=dict(title="Mese"),
    yaxis=dict(title="Ricavi Totali (€)", side="left"),
    legend_title="Legenda",
    hovermode="x unified",
    template="plotly_white",
    height=450
)

st.plotly_chart(fig_ricavi)

st.divider()
############################################
# Analisi dei Costi Operativi Mensili OPEX #
############################################

st.subheader("Analisi dei Costi Operativi Mensili")

# Aggregazione mensile sul **df_filtrato**
df_mese_costi = df_filtrato.copy()
df_mese_costi["Mese"] = df_mese_costi["DAY"].dt.to_period("M")
df_mese_costi = df_mese_costi.groupby("Mese").agg({
    "costo_energia": "sum",
    "costo_manutenzione": "sum",
    "OPEX": "sum"
}).reset_index()
df_mese_costi["Mese"] = df_mese_costi["Mese"].astype(str)

# --- Crea grafico a barre ---
fig_costi = go.Figure()

fig_costi.add_trace(go.Bar(
    x=df_mese_costi["Mese"],
    y=df_mese_costi["costo_energia"],
    name="Energia",
    marker_color="#ff7f0e"
))

fig_costi.add_trace(go.Bar(
    x=df_mese_costi["Mese"],
    y=df_mese_costi["costo_manutenzione"],
    name="Manutenzione",
    marker_color="#d62728"
))

fig_costi.add_trace(go.Bar(
    x=df_mese_costi["Mese"],
    y=df_mese_costi["OPEX"],
    name="OPEX Totale",
    marker_color="#1f77b4"
))

fig_costi.update_layout(
    barmode="stack",
    xaxis_title="Mese",
    yaxis_title="Costo (€)",
    legend_title="Tipo di Costo",
    hovermode="x unified",
    template="plotly_white",
    height=450
)

st.plotly_chart(fig_costi)

st.divider()
##################################################
# Confronto Fatturato Gas, OPEX e Ricavi Mensili #
##################################################

st.subheader("Confronto Mensile: Ricavi, Fatturato Gas e OPEX")

# Aggregazione mensile sul **df_filtrato**
df_mese_nuovo = df_filtrato.copy()
df_mese_nuovo["Mese"] = df_mese_nuovo["DAY"].dt.to_period("M").astype(str)

df_confronto_nuovo = df_mese_nuovo.groupby("Mese").agg({
    "ricavi": "sum",
    "fatturato_gas": "sum",
    "OPEX": "sum"
}).reset_index()

# --- Crea grafico a barre ---
fig_confronto_nuovo = go.Figure(data=[
    go.Bar(
        x=df_confronto_nuovo["Mese"],
        y=df_confronto_nuovo["ricavi"],
        name="Ricavi Totali (€)",
        marker_color="#2ca02c"
    ),
    go.Bar(
        x=df_confronto_nuovo["Mese"],
        y=df_confronto_nuovo["fatturato_gas"],
        name="Fatturato Gas (€)",
        marker_color="#1f77b4"
    ),
    go.Bar(
        x=df_confronto_nuovo["Mese"],
        y=df_confronto_nuovo["OPEX"],
        name="OPEX Totale (€)",
        marker_color="#d62728"
    )
])

# Layout
fig_confronto_nuovo.update_layout(
    barmode="group",
    xaxis_title="Mese",
    yaxis_title="Valore (€)",
    legend_title="Legenda",
    hovermode="x unified",
    template="plotly_white",
    height=450
)

st.plotly_chart(fig_confronto_nuovo)

st.divider()
############################################################
# Analisi Ambientale: Produzione, CO2 e Fattore Ambientale #
############################################################

st.subheader("Analisi Ambientale: Produzione, CO₂ Totale e Fattore Ambientale")

# Aggregazione mensile sul **df_filtrato**
df_mese_env = df_filtrato.copy()
df_mese_env["Mese"] = df_mese_env["DAY"].dt.to_period("M").astype(str)

# Aggreghiamo Produzione e CO2 (somma), usiamo la media per il fattore ambientale
df_env_metrics = df_mese_env.groupby("Mese").agg({
    "produzione_eff": "sum",
    "Total_CO2e": "sum",
    "fattore_env": "mean"
}).reset_index()

# --- Crea figura a doppio asse (Barre + Linea) ---
fig_env = go.Figure()

# Asse Y1 (Volume): Produzione Effettiva (Barre)
fig_env.add_trace(go.Bar(
    x=df_env_metrics["Mese"],
    y=df_env_metrics["produzione_eff"],
    name="Produzione Effettiva (m³)",
    marker_color="#1f77b4",
    opacity=0.7,
    yaxis='y1'
))

# Asse Y1 (Volume): Emissioni CO2 Totali (Barre)
fig_env.add_trace(go.Bar(
    x=df_env_metrics["Mese"],
    y=df_env_metrics["Total_CO2e"],
    name="CO₂ Totale (kg)",
    marker_color="#ff7f0e",
    opacity=0.7,
    yaxis='y1'
))

# Asse Y2 (Indicatore): Fattore Ambientale (Linea)
fig_env.add_trace(go.Scatter(
    x=df_env_metrics["Mese"],
    y=df_env_metrics["fattore_env"],
    mode='lines+markers',
    name='Fattore Ambientale (Media)',
    line=dict(color='#2ca02c', width=4),
    yaxis='y2'
))

# Layout: doppio asse
fig_env.update_layout(
    barmode='group', # Le barre Produzione e CO2 sono affiancate
    xaxis_title="Mese",
    legend_title="Metriche Ambientali/Produzione",
    hovermode="x unified",
    template="plotly_white",
    height=500,
    # Asse Y principale (Sinistra)
    yaxis=dict(
        title="Volume (m³ / kg CO₂)",
        titlefont=dict(color="#1f77b4"),
        tickfont=dict(color="#1f77b4"),
        side='left',
        showgrid=False
    ),
    # Asse Y secondario (Destra)
    yaxis2=dict(
        title="Fattore Ambientale (Media)",
        titlefont=dict(color="#2ca02c"),
        tickfont=dict(color="#2ca02c"),
        overlaying='y',
        side='right'
    )
)

st.plotly_chart(fig_env)

st.divider()
############################
# Dati Completi e Download #
############################

st.header("Esportazione Dati Filtrati")

# Mostra la tabella
st.dataframe(df_filtrato)

# Prepara i dati per il download
csv = convert_df_to_csv(df_filtrato)

# Pulsante di download
st.download_button(
    label="Scarica Dati Filtrati in CSV",
    data=csv,
    file_name='dati_dashboard_filtrati.csv',
    mime='text/csv',
)