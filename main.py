# lisa_cost_dashboard.py
# LISA Tech & Personnel Cost Forecaster (2025–2030)
# - Monthly inputs, annual charts
# - Scenarios (Base/Optimistic/Conservative)
# - Presets including "LISA Defaults (Aug-2025)"
# - One-click Reset to LISA Defaults
# - Auto/manual per-year scaling for customers & vehicles
# - Legend presets (All / Personnel only / Tech only)
# - PNG/PDF chart export (via kaleido)
# - Diagnostics panel

import io
import math
import platform
import sys
from dataclasses import dataclass
from typing import Dict, List

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.io as pio
import streamlit as st

# ---------------------------- Page ----------------------------
st.set_page_config(
    page_title="LISA Cost Forecaster (2025–2030)",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------- Style ----------------------------
st.markdown(
    """
    <style>
      .big-number {font-size: 28px; font-weight: 700; margin-top: -10px;}
      .subtle {color: #6b7280;}
      .pill {display:inline-block; padding:4px 10px; border-radius:9999px; background:#eef2ff; color:#3730a3; font-weight:600; font-size:12px;}
      .card {border-radius:16px; padding:18px 18px 14px; background:#0b1220; border:1px solid #1f2937;}
      .muted {color:#9ca3af}
      div[data-testid="stMetricValue"] {font-size: 30px;}
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------- Constants ----------------------------
YEARS = list(range(2025, 2031))

# Major cost drivers only — monthly unit costs (EUR)
DEFAULT_TECH_COSTS: Dict[str, float] = {
    # Per-vehicle drivers
    "Compute & Kubernetes": 0.60,
    "Transactional DB (PostgreSQL)": 0.12,
    "Analytics (BigQuery)": 0.10,
    "Streaming (Pub/Sub)": 0.05,
    "Monitoring (Cloud Monitoring/Sentry)": 0.04,
    "Object Storage (GCS)": 0.06,
    "Auth (Firebase)": 0.03,
    # Per-customer driver
    "Support Tools (Intercom)": 49.0,  # per customer per month baseline
}

# Personnel monthly cost per FTE (EUR) — provided by LISA
DEFAULT_SALARIES: Dict[str, float] = {
    "Development": 9000.0,
    "Support": 7000.0,
}

# ---------------------------- Presets & Scenarios ----------------------------
@dataclass
class Preset:
    label: str
    tech_discount: float  # 0.20 -> -20% on tech unit costs
    salary_adjust: float  # -0.10 -> salaries 10% lower

PRESETS: Dict[str, Preset] = {
    "LISA Defaults (Aug-2025)": Preset("LISA Defaults (Aug-2025)", tech_discount=0.0, salary_adjust=0.0),
    "Standard (no discount)": Preset("Standard (no discount)", tech_discount=0.0, salary_adjust=0.0),
    "GCP Committed Use (-20% tech)": Preset("GCP Committed Use (-20% tech)", tech_discount=0.20, salary_adjust=0.0),
    "Aggressive Cloud Savings (-35% tech)": Preset("Aggressive Cloud Savings (-35% tech)", tech_discount=0.35, salary_adjust=0.0),
    "Emerging Market Salaries (-20% salaries)": Preset("Emerging Market Salaries (-20% salaries)", tech_discount=0.0, salary_adjust=-0.20),
    "Mixed: -20% tech & -10% salaries": Preset("Mixed: -20% tech & -10% salaries", tech_discount=0.20, salary_adjust=-0.10),
}

SCENARIOS: Dict[str, Dict[str, int]] = {
    "Base": {"cust_growth_pct": 60, "veh_growth_pct": 25, "tech_cpi": 5, "people_cpi": 6},
    "Optimistic": {"cust_growth_pct": 90, "veh_growth_pct": 40, "tech_cpi": 3, "people_cpi": 5},
    "Conservative": {"cust_growth_pct": 30, "veh_growth_pct": 15, "tech_cpi": 7, "people_cpi": 7},
}

# ---------------------------- Sidebar Controls ----------------------------
with st.sidebar:
    st.title("Controls")

    scenario = st.selectbox("Scenario", list(SCENARIOS.keys()), index=0)
    preset_label = st.selectbox(
        "Unit Cost Presets",
        list(PRESETS.keys()),
        index=0,
        help="Applies global adjustments to tech unit costs and/or salaries.",
    )
    preset = PRESETS[preset_label]

    # Helper: explain & reset when LISA Defaults is chosen
    if preset_label == "LISA Defaults (Aug-2025)":
        st.info("Preset loaded: LISA Defaults (Aug‑2025). Salaries and tech unit costs are monthly baselines; adjust as needed.")
        if st.button("Reset to LISA Defaults"):
            # Reset salary inputs (monthly)
            st.session_state["Development FTE"] = float(DEFAULT_SALARIES["Development"])  # €/FTE/month
            st.session_state["Support FTE"] = float(DEFAULT_SALARIES["Support"])          # €/FTE/month
            # Reset tech unit-cost inputs (€/unit/month)
            for _k, _v in DEFAULT_TECH_COSTS.items():
                st.session_state[_k] = float(_v)

    st.markdown("---")
    st.markdown("### Scale inputs (per **year**)")
    st.caption("Set **customers** and **avg vehicles per customer** for each year.")

    mode = st.radio("Scale input mode", ["Auto from 2025 base", "Manual per year"], index=0)

    if mode == "Auto from 2025 base":
        c1, c2 = st.columns(2)
        with c1:
            base_customers = st.number_input("2025 customers", min_value=0, value=8, step=1)
        with c2:
            base_vehicles_pc = st.number_input("2025 vehicles per customer", min_value=0, value=350, step=10)

        s = SCENARIOS[scenario]
        cust_growth_pct = st.slider("Customer growth per year (%)", 0, 400, s["cust_growth_pct"], step=5)
        veh_growth_pct = st.slider("Vehicles/customer growth per year (%)", 0, 200, s["veh_growth_pct"], step=5)

        customers_per_year = {}
        vehicles_pc_per_year = {}
        for yr in YEARS:
            if yr == 2025:
                customers_per_year[yr] = base_customers
                vehicles_pc_per_year[yr] = base_vehicles_pc
            else:
                dt = yr - 2025
                customers_per_year[yr] = int(round(base_customers * ((1 + cust_growth_pct / 100) ** dt)))
                vehicles_pc_per_year[yr] = int(round(base_vehicles_pc * ((1 + veh_growth_pct / 100) ** dt)))
    else:
        customers_per_year = {}
        vehicles_pc_per_year = {}
        for yr in YEARS:
            st.caption(f"**{yr}**")
            c1, c2 = st.columns(2)
            with c1:
                customers_per_year[yr] = st.slider(f"Customers {yr}", 0, 2000, 8 if yr == 2025 else 10, key=f"cust_{yr}")
            with c2:
                vehicles_pc_per_year[yr] = st.slider(
                    f"Vehicles per customer {yr}", 0, 20000, 350 if yr == 2025 else 400, step=10, key=f"vpc_{yr}"
                )

    st.markdown("---")

    s_defaults = SCENARIOS[scenario]
    tech_cpi = st.slider("Technology price increase per year (%)", 0, 30, s_defaults["tech_cpi"], step=1)
    people_cpi = st.slider("Personnel salary increase per year (%)", 0, 30, s_defaults["people_cpi"], step=1)

    st.markdown("---")
    st.markdown("### Personnel scaling")
    base_dev_team = st.number_input("Base Dev team (FTE)", min_value=0, value=4, step=1, help="Minimum engineering team to ship & operate.")
    vehicles_per_dev = st.number_input("Vehicles per Dev FTE", min_value=100, value=4500, step=100, help="Vehicles supported by one Dev FTE.")
    customers_per_support = st.number_input("Customers per Support FTE", min_value=1, value=15, step=1, help="LISA supports operators, not riders.")

    st.markdown("---")
    st.markdown("### Salaries (€/FTE/month)")
    salary_dev = st.number_input("Development FTE", min_value=1000.0, value=float(DEFAULT_SALARIES["Development"]), step=100.0, key="Development FTE")
    salary_support = st.number_input("Support FTE", min_value=1000.0, value=float(DEFAULT_SALARIES["Support"]), step=100.0, key="Support FTE")

    if preset.salary_adjust != 0.0:
        st.info(f"Preset applies {int(preset.salary_adjust*100)}% salary adjustment. You can override via inputs above.")
        salary_dev = salary_dev * (1 + preset.salary_adjust)
        salary_support = salary_support * (1 + preset.salary_adjust)

    st.markdown("---")
    st.markdown("### Tech unit costs (€/unit/month)")
    st.caption("Tune to your actual GCP/Firebase/Intercom pricing as contracts evolve.")
    tech_cost_inputs: Dict[str, float] = {}
    for k, v in DEFAULT_TECH_COSTS.items():
        adj = v * (1 - preset.tech_discount)
        tech_cost_inputs[k] = st.number_input(k, min_value=0.0, value=float(round(adj, 4)), step=0.01, key=k)

# ---------------------------- Calculations ----------------------------

def compound_factor(rate_pct: float, years_from_2025: int) -> float:
    return (1 + rate_pct / 100) ** years_from_2025

rows: List[dict] = []
for yr in YEARS:
    cust = int(customers_per_year[yr])
    vehicles_pc = int(vehicles_pc_per_year[yr])
    vehicles = cust * vehicles_pc

    # Personnel FTEs
    dev_fte = base_dev_team + math.ceil(max(0, vehicles) / max(1, vehicles_per_dev))
    support_fte = math.ceil(max(0, cust) / max(1, customers_per_support))

    # Inflation multipliers (compounded from 2025)
    t_mult = compound_factor(tech_cpi, yr - 2025)
    p_mult = compound_factor(people_cpi, yr - 2025)

    # Personnel costs (€/year)
    dev_cost_y = dev_fte * salary_dev * 12 * p_mult
    support_cost_y = support_fte * salary_support * 12 * p_mult

    # Technology costs — per-vehicle vs per-customer (€/year)
    tech_month_vehicle = {
        "Compute & Kubernetes": tech_cost_inputs["Compute & Kubernetes"] * vehicles,
        "Transactional DB (PostgreSQL)": tech_cost_inputs["Transactional DB (PostgreSQL)"] * vehicles,
        "Analytics (BigQuery)": tech_cost_inputs["Analytics (BigQuery)"] * vehicles,
        "Streaming (Pub/Sub)": tech_cost_inputs["Streaming (Pub/Sub)"] * vehicles,
        "Monitoring (Cloud Monitoring/Sentry)": tech_cost_inputs["Monitoring (Cloud Monitoring/Sentry)"] * vehicles,
        "Object Storage (GCS)": tech_cost_inputs["Object Storage (GCS)"] * vehicles,
        "Auth (Firebase)": tech_cost_inputs["Auth (Firebase)"] * vehicles,
    }
    tech_month_customer = {
        "Support Tools (Intercom)": tech_cost_inputs["Support Tools (Intercom)"] * cust,
    }

    tech_breakdown_year = {
        **{f"Tech: {k} (€)": v * 12 * t_mult for k, v in tech_month_vehicle.items()},
        **{f"Tech: {k} (€)": v * 12 * t_mult for k, v in tech_month_customer.items()},
    }

    tech_cost_y = sum(tech_breakdown_year.values())
    total_y = tech_cost_y + dev_cost_y + support_cost_y

    rows.append(
        {
            "Year": yr,
            "Customers": cust,
            "Vehicles per Customer": vehicles_pc,
            "Vehicles": vehicles,
            "Dev FTE": dev_fte,
            "Support FTE": support_fte,
            "Personnel: Development (€)": dev_cost_y,
            "Personnel: Support (€)": support_cost_y,
            **tech_breakdown_year,
            "Total Technology (€)": tech_cost_y,
            "Total Personnel (€)": dev_cost_y + support_cost_y,
            "Grand Total (€)": total_y,
        }
    )

df = pd.DataFrame(rows)

# ---------------------------- Header & Manual ----------------------------
st.markdown(
    """
    <div class=\"card\">
      <div style=\"display:flex; gap:12px; align-items:center;\">
        <span class=\"pill\">Forecast</span>
        <span class=\"muted\">2025–2030</span>
      </div>
      <h2 style=\"margin:6px 0 2px;\">LISA Cost Forecaster — Tech & Personnel</h2>
      <div class=\"subtle\">Monthly inputs → annual charts. Scale by customers and vehicles per customer; adjust inflation, presets, and unit costs.</div>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.expander("Manual — Components, scaling logic, and assumptions"):
    st.markdown(
        """
**Units & Charts**  
- **All inputs are monthly costs** (€/unit/**month**).  
- **All graphs show annual totals** (×12 automatically).

**Technology (per vehicle unless noted)**  
- **Compute & Kubernetes**: Core GKE workloads.  
- **Transactional DB (PostgreSQL)**: OLTP database.  
- **Analytics (BigQuery)**: BI/reporting scans.  
- **Streaming (Pub/Sub)**: Real‑time ingest/notifications.  
- **Monitoring (Cloud Monitoring/Sentry)**: Observability & errors.  
- **Object Storage (GCS)**: Blobs/exports/backups.  
- **Auth (Firebase)**: Authentication tokens/MAU proxy.  
- **Support Tools (Intercom)** *(per customer)*: Operator‑facing support.  
  _Note: LISA supports **operators**, not riders._

**Personnel**  
- **Development** (Backend, Frontend/Mobile, Platform/DevOps) scales with **vehicles** and a base team.  
- **Support** scales with **customers**.

**Scaling model**  
- Vehicles = Customers × Vehicles per Customer (per year).  
- Tech costs inflate by **Technology price increase** each year (compounded).  
- Salaries inflate by **Personnel salary increase** each year (compounded).  
- Dev FTE = Base Dev team + ⌈Vehicles / Vehicles per Dev FTE⌉.  
- Support FTE = ⌈Customers / Customers per Support FTE⌉.  

**Presets & Scenarios**  
- **Presets** apply global discounts/adjustments (e.g., committed‑use, regional salary bands).  
- **Scenarios** prefill growth/inflation assumptions (Base / Optimistic / Conservative).  
        """
    )

# ---------------------------- KPIs ----------------------------
c2030 = df.loc[df["Year"] == 2030].squeeze()
col1, col2, col3, col4, col5 = st.columns(5)
with col1:
    st.metric("2030 Customers", f"{int(c2030['Customers']):,}")
with col2:
    st.metric("2030 Vehicles/customer", f"{int(c2030['Vehicles per Customer']):,}")
with col3:
    st.metric("2030 Vehicles", f"{int(c2030['Vehicles']):,}")
with col4:
    st.metric("2030 Technology (€)", f"{c2030['Total Technology (€)']:,.0f}")
with col5:
    st.metric("2030 Personnel (€)", f"{c2030['Total Personnel (€)']:,.0f}")

# ---------------------------- Charts with Legend Presets ----------------------------
tech_cols = [c for c in df.columns if c.startswith("Tech: ")]

# Build tidy frame (long format)
tidy_rows: List[dict] = []
for _, r in df.iterrows():
    tidy_rows.append({"Year": int(r["Year"]), "Category": "Personnel: Development", "Cost (€)": r["Personnel: Development (€)"]})
    tidy_rows.append({"Year": int(r["Year"]), "Category": "Personnel: Support", "Cost (€)": r["Personnel: Support (€)"]})
    for c in tech_cols:
        tidy_rows.append({"Year": int(r["Year"]), "Category": c, "Cost (€)": r[c]})

tidy = pd.DataFrame(tidy_rows)

st.markdown("#### Legend preset")
legend_preset = st.radio(
    "Choose which categories to display across charts",
    ["All", "Personnel only", "Tech only"],
    index=0,
    horizontal=True,
)

tech_cats = sorted([c for c in tidy["Category"].unique() if str(c).startswith("Tech:")])
pers_cats = ["Personnel: Development", "Personnel: Support"]
if legend_preset == "Personnel only":
    allowed = set(pers_cats)
elif legend_preset == "Tech only":
    allowed = set(tech_cats)
else:
    allowed = set(pers_cats) | set(tech_cats)

COLOR_MAP = {
    "Personnel: Development": "#2563eb",
    "Personnel: Support": "#60a5fa",
    "Tech: Compute & Kubernetes (€)": "#10b981",
    "Tech: Transactional DB (PostgreSQL) (€)": "#34d399",
    "Tech: Analytics (BigQuery) (€)": "#059669",
    "Tech: Streaming (Pub/Sub) (€)": "#22c55e",
    "Tech: Monitoring (Cloud Monitoring/Sentry) (€)": "#6ee7b7",
    "Tech: Object Storage (GCS) (€)": "#a7f3d0",
    "Tech: Auth (Firebase) (€)": "#0ea5e9",
    "Tech: Support Tools (Intercom) (€)": "#14b8a6",
}
# Remove unused keys
for k in list(COLOR_MAP.keys()):
    if k not in tidy["Category"].unique():
        COLOR_MAP.pop(k, None)

# Total stacked
_tidy_total = tidy[tidy["Category"].isin(allowed)]
if _tidy_total.empty:
    st.info("No categories selected for the total chart — adjust the legend preset above.")
else:
    fig_total = px.area(
        _tidy_total,
        x="Year",
        y="Cost (€)",
        color="Category",
        color_discrete_map=COLOR_MAP,
        title="Accumulated Annual Cost by Category (2025–2030)",
    )
    fig_total.update_layout(legend_title=None, hovermode="x unified")
    st.plotly_chart(fig_total, use_container_width=True)

# Split charts
st.markdown("### Individual Cost Graphs")
left, right = st.columns(2)
with left:
    pers = tidy[tidy["Category"].isin(pers_cats)]
    if legend_preset == "Tech only":
        pers = pers.iloc[0:0]
    if pers.empty:
        st.info("No personnel categories selected.")
    else:
        fig_pers = px.bar(
            pers,
            x="Year",
            y="Cost (€)",
            color="Category",
            color_discrete_map=COLOR_MAP,
            title="Personnel Costs by Role",
        )
        fig_pers.update_layout(legend_title=None, barmode="stack", hovermode="x unified")
        st.plotly_chart(fig_pers, use_container_width=True)

with right:
    tech_tidy = tidy[tidy["Category"].str.startswith("Tech:")]
    if legend_preset == "Personnel only":
        tech_tidy = tech_tidy.iloc[0:0]
    if tech_tidy.empty:
        st.info("No technology categories selected.")
    else:
        fig_tech = px.area(
            tech_tidy,
            x="Year",
            y="Cost (€)",
            color="Category",
            color_discrete_map=COLOR_MAP,
            title="Technology Costs by Component",
        )
        fig_tech.update_layout(legend_title=None, hovermode="x unified")
        st.plotly_chart(fig_tech, use_container_width=True)

# ---------------------------- Summary Table ----------------------------
with st.expander("See summary table"):
    st.dataframe(
        df[[
            "Year",
            "Customers",
            "Vehicles per Customer",
            "Vehicles",
            "Dev FTE",
            "Support FTE",
            "Total Technology (€)",
            "Total Personnel (€)",
            "Grand Total (€)",
        ]].style.format({
            "Total Technology (€)": "{:,.0f}",
            "Total Personnel (€)": "{:,.0f}",
            "Grand Total (€)": "{:,.0f}",
        }),
        use_container_width=True,
    )

# ---------------------------- Downloads ----------------------------

def to_csv_bytes(df_: pd.DataFrame) -> bytes:
    s = io.StringIO()
    df_.to_csv(s, index=False)
    return s.getvalue().encode()

st.download_button(
    label="Download full forecast as CSV",
    data=to_csv_bytes(df),
    file_name="lisa_cost_forecast_2025_2030.csv",
    mime="text/csv",
)

with st.expander("Export charts as PNG/PDF"):
    fmt = st.selectbox("Format", ["png", "pdf"], index=0)
    scale = st.slider("Image scale (higher = larger)", 1, 5, 2)

    def export_bytes(fig):
        return pio.to_image(fig, format=fmt, scale=scale)

    c1, c2, c3 = st.columns(3)
    with c1:
        try:
            st.download_button("Download Total", data=export_bytes(fig_total), file_name=f"total_costs.{fmt}")
        except Exception as e:
            st.warning(f"Export not available yet: {e}")
    with c2:
        try:
            st.download_button("Download Personnel", data=export_bytes(fig_pers), file_name=f"personnel_costs.{fmt}")
        except Exception as e:
            st.warning(f"Export not available yet: {e}")
    with c3:
        try:
            st.download_button("Download Technology", data=export_bytes(fig_tech), file_name=f"technology_costs.{fmt}")
        except Exception as e:
            st.warning(f"Export not available yet: {e}")

# ---------------------------- Diagnostics ----------------------------
with st.expander("Diagnostics — package versions & environment"):
    import importlib.util

    def have_kaleido() -> bool:
        return importlib.util.find_spec("kaleido") is not None

    st.write({
        "python": sys.version.split(" ")[0],
        "platform": platform.platform(),
        "streamlit": st.__version__,
        "pandas": pd.__version__,
        # "plotly": px.__version__,
        "kaleido_installed": have_kaleido(),
    })

    try:
        # quick test
        _ = pio.to_image(px.line(pd.DataFrame({"x": [2025, 2026], "y": [1, 2]}), x="x", y="y"), format="png", scale=1)
        st.success("Kaleido export OK — PNG bytes generated.")
    except Exception as e:
        st.warning(f"Kaleido export not available yet: {e}")

st.caption("All inputs are monthly; charts display annual totals. Use presets for discounts and the Reset button to snap back to LISA Defaults.")
