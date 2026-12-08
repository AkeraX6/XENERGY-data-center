import streamlit as st
import pandas as pd
import numpy as np
import io
import re
import csv

# ==========================================================
# OUTPUT FORMAT: X-2CRUSH "MODELO X-ENERGY" PROTOCOL (13 columns, no headers)
# ==========================================================
XENERGY_COLUMNS = [
    "Blast", "Hole_ID", "Coord_X", "Coord_Y", "Coord_Z",
    "Hole_Length", "Subdrill", "Burden", "Spacing", "Diameter",
    "Stemming", "Density_1", "Density_2"
]

# Three versions for the comparison
SCENARIOS = {
    "estimado": "Estimado (diseño, día de la propuesta)",
    "real_bc": "Real con densidad Blast Center",
    "real_calc": "Real con densidad calculada (kg reales)",
}

# Column names accepted in the input files (Blast Center QAQC, 16 or 18 columns, CSV / TXT / Excel)
COLUMN_ALIASES = {
    "blast": ["blast", "voladura", "tronadura"],
    "expansion": ["expansion", "expansión", "fase"],
    "level": ["level", "bench", "banco", "nivel"],
    "hole": ["borehole", "hole", "pozo", "taladro", "barreno", "hole name", "hole id"],
    "x": ["local x (design)", "local x", "coord x", "x", "este"],
    "y": ["local y (design)", "local y", "coord y", "y", "norte"],
    "diam_d": ["diameter (design)", "diametro (diseño)", "diameter"],
    "diam_a": ["diameter (actual)", "diametro (real)"],
    "density": ["density", "densidad"],
    "len_d": ["hole length (design)", "largo (diseño)", "hole length"],
    "len_a": ["hole length (actual)", "largo (real)"],
    "kg_d": ["explosive (kg) (design)", "kg (diseño)"],
    "kg_a": ["explosive (kg) (actual)", "kg (real)", "explosive (kg)"],
    "stem_d": ["stemming (design)", "taco (diseño)", "stemming"],
    "stem_a": ["stemming (actual)", "taco (real)"],
    "burden": ["burden (design)", "burden"],
    "spacing": ["spacing (design)", "spacing", "espaciamiento"],
    "subdrill": ["subdrill (design)", "subdrill", "pasadura"],
}

# Densities the model knows (g/cm3). Calculated densities outside this range are flagged.
DENS_MIN, DENS_MAX = 0.70, 1.33
DENS_IMPOSSIBLE_LOW, DENS_IMPOSSIBLE_HIGH = 0.60, 1.40


# ==========================================================
# HELPERS
# ==========================================================
def detect_delimiter(text: str) -> str:
    try:
        return csv.Sniffer().sniff(text, delimiters="\t;,").delimiter
    except csv.Error:
        for delim in ["\t", ";", ","]:
            if delim in text:
                return delim
    return r"\s+"


def to_number(series: pd.Series) -> pd.Series:
    """Text to number: accepts decimal comma (1,05) and thousands separators (1.234,5 / 1,234.5)."""
    if pd.api.types.is_numeric_dtype(series):
        return series.astype(float)
    s = series.astype(str).str.strip().str.replace(" ", "", regex=False)
    both = s.str.contains(",") & s.str.contains(r"\.")
    comma_last = s.str.rfind(",") > s.str.rfind(".")
    s = np.where(both & comma_last, s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False),
        np.where(both, s.str.replace(",", "", regex=False), s.str.replace(",", ".", regex=False)))
    return pd.to_numeric(pd.Series(s, index=series.index), errors="coerce")


def load_table(uploaded_file) -> pd.DataFrame:
    """Load a QAQC / design file with headers (Excel, CSV or TXT), auto-detect delimiter, all as text."""
    name = uploaded_file.name.lower()
    if name.endswith((".xlsx", ".xls")):
        return pd.read_excel(uploaded_file, dtype=str)
    raw = uploaded_file.read().decode("utf-8-sig", errors="replace")
    uploaded_file.seek(0)
    if raw.count("�") > 5:                       # not UTF-8: try Windows encoding
        raw = uploaded_file.read().decode("latin-1")
        uploaded_file.seek(0)
    delim = detect_delimiter(raw[:4096])
    return pd.read_csv(io.StringIO(raw), sep=delim, dtype=str, engine="python")


def map_columns(df: pd.DataFrame) -> dict:
    """Find each needed column by its name (exact name first, then 'starts with')."""
    norm = {re.sub(r"\s+", " ", str(c)).strip().lower(): c for c in df.columns}
    found = {}
    for key, aliases in COLUMN_ALIASES.items():
        for a in aliases:
            if a in norm:
                found[key] = norm[a]
                break
        else:
            for a in aliases:
                hit = [c for n, c in norm.items() if n.startswith(a) and c not in found.values()]
                if len(a) > 2 and hit:
                    found[key] = hit[0]
                    break
    return found


def get_hole_number(name) -> str:
    """Hole number for the model: digits only (124, 217...). Letters are removed."""
    m = re.search(r"(\d+)", str(name))
    return m.group(1) if m else str(name).strip()


def level_from_blast_name(name) -> float:
    """F12_B2520_24_24B -> 2520"""
    m = re.search(r"B(\d{4})", str(name))
    return float(m.group(1)) if m else np.nan


def fmt(v) -> str:
    """Number as the MATLAB module reads it: up to 2 decimals, point, no trailing zeros (15.7, 0.1, 270)."""
    if pd.isna(v):
        return ""
    return f"{v:.2f}".rstrip("0").rstrip(".")


def clean_qaqc(df_raw: pd.DataFrame) -> tuple:
    """Standard table with one row per hole + list of corrections made."""
    cols = map_columns(df_raw)
    notes = []
    d = pd.DataFrame(index=df_raw.index)
    for key, col in cols.items():
        d[key] = df_raw[col] if key in ("blast", "hole") else to_number(df_raw[col])
    d["hole"] = d["hole"].astype(str).str.strip()

    # Blast Center sometimes loses the decimal point: 105 = 1.05 (x100), 7 = 0.70 (x10)
    if "density" in d:
        x100 = d["density"] >= 30
        x10 = (d["density"] > 3) & ~x100
        d.loc[x100, "density"] = d.loc[x100, "density"] / 100
        d.loc[x10, "density"] = d.loc[x10, "density"] / 10
        if x100.any() or x10.any():
            notes.append(f"{int(x100.sum() + x10.sum())} densidad(es) venían sin punto decimal "
                         f"(ej. 105 → 1.05, 7 → 0.70) y se corrigieron.")

    # Level: from its column, or from the blast name
    if "level" not in d and "blast" in d:
        d["level"] = d["blast"].map(level_from_blast_name)

    # Empty rows and duplicated holes
    n0 = len(d)
    d = d[d["hole"].ne("") & d["hole"].ne("nan")]
    if "x" in d and "y" in d:
        dup = d.duplicated(subset=["x", "y"], keep="first")
        if dup.any():
            notes.append(f"{int(dup.sum())} barreno(s) repetidos (mismas coordenadas) eliminados: "
                         f"{d.loc[dup, 'hole'].tolist()[:10]}")
            d = d[~dup]
    if len(d) < n0:
        notes.append(f"{n0 - len(d)} fila(s) vacías o repetidas eliminadas.")
    return d.reset_index(drop=True), notes, cols


def needed_columns(scenario: str) -> list:
    base = ["hole", "x", "y", "burden", "spacing", "subdrill"]
    if scenario == "estimado":
        return base + ["len_d", "stem_d", "density"]
    if scenario == "real_bc":
        return base + ["len_a", "stem_a", "density"]
    return base + ["len_a", "stem_a", "kg_a"]


def build_protocol(d: pd.DataFrame, scenario: str, blast_code: int, z_collar: float,
                   fix_impossible: bool) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build the 13-column table for one scenario. Returns (export table, dropped rows with reason)."""
    diam = d["diam_a"] if "diam_a" in d and d["diam_a"].notna().any() else d.get("diam_d", pd.Series(270.0, index=d.index))
    diam = diam.fillna(270.0)
    if scenario == "estimado":
        L, T, dens = d["len_d"], d["stem_d"], d["density"]
    else:
        L, T = d["len_a"], d["stem_a"]
        if scenario == "real_bc":
            dens = d["density"]
        else:
            vol_m3 = np.pi / 4 * (diam / 1000) ** 2 * (L - T)        # charged volume
            dens = (d["kg_a"] / (vol_m3 * 1000)).round(2)              # kg / (m3 * 1000) = g/cm3
            if fix_impossible and "density" in d:
                imp = (dens < DENS_IMPOSSIBLE_LOW) | (dens > DENS_IMPOSSIBLE_HIGH)
                dens = dens.where(~imp, d["density"])

    out = pd.DataFrame({
        "Blast": blast_code, "Hole_ID": d["hole"].map(get_hole_number),
        "Coord_X": d["x"], "Coord_Y": d["y"], "Coord_Z": z_collar,
        "Hole_Length": L, "Subdrill": d["subdrill"], "Burden": d["burden"], "Spacing": d["spacing"],
        "Diameter": diam, "Stemming": T, "Density_1": dens, "Density_2": dens,
    })

    # Rows the model cannot use
    reason = pd.Series("", index=out.index)
    reason[out[XENERGY_COLUMNS[2:]].isna().any(axis=1)] = "dato vacío"
    reason[(reason == "") & (out["Hole_Length"] <= out["Stemming"])] = "largo ≤ taco (sin carga)"
    reason[(reason == "") & (out["Density_1"] <= 0)] = "densidad 0 (no cargado)"
    dropped = d.loc[reason != "", ["hole"]].assign(motivo=reason[reason != ""])
    return out[reason == ""].reset_index(drop=True), dropped


def to_txt(df: pd.DataFrame) -> str:
    """TAB separated, no headers, Windows line ends (CRLF), as the MATLAB module wants."""
    lines = ["\t".join([str(int(r.Blast)), str(r.Hole_ID)] + [fmt(v) for v in list(r)[2:]])
             for r in df.itertuples(index=False)]
    return "\r\n".join(lines) + "\r\n"


def quality_check(d: pd.DataFrame, out: pd.DataFrame, scenario: str) -> list:
    issues = []
    dens = out["Density_1"]
    low = out[(dens < DENS_IMPOSSIBLE_LOW) | (dens > DENS_IMPOSSIBLE_HIGH)]
    if len(low):
        issues.append(f"❌ **{len(low)}** barreno(s) con densidad imposible (< {DENS_IMPOSSIBLE_LOW} o > "
                      f"{DENS_IMPOSSIBLE_HIGH}): {list(zip(low.Hole_ID, low.Density_1.round(2)))[:10]}. "
                      f"Revisar kg, largo o taco reales.")
    odd = out[((dens < DENS_MIN) | (dens > DENS_MAX)) & ~out.index.isin(low.index)]
    if len(odd):
        issues.append(f"⚠️ **{len(odd)}** barreno(s) con densidad fuera del rango del modelo "
                      f"({DENS_MIN}–{DENS_MAX}): {list(zip(odd.Hole_ID, odd.Density_1.round(2)))[:10]}")
    if scenario != "estimado" and "len_d" in d:
        short = d[d["len_a"] < 0.8 * d["len_d"]]
        if len(short):
            issues.append(f"⚠️ **{len(short)}** barreno(s) con largo real < 80 % del diseño: "
                          f"{short['hole'].tolist()[:10]}")
    if "kg_a" in d and "density" in d and scenario != "estimado":
        diam = d["diam_a"].fillna(d.get("diam_d", 270)) if "diam_a" in d else d.get("diam_d", 270)
        fit = d["density"] * np.pi / 4 * (diam / 1000) ** 2 * 1000 * (d["len_a"] - d["stem_a"])
        bad = d[(abs(d["kg_a"] / fit - 1) > 0.10) & (fit > 0)]
        if len(bad):
            issues.append(f"ℹ️ **{len(bad)}** barreno(s) donde los kg reales difieren > 10 % de "
                          f"densidad BC × volumen (por eso la densidad calculada cambia).")
    dup = out[out["Hole_ID"].duplicated(keep=False)]
    if len(dup):
        issues.append(f"ℹ️ **{dup['Hole_ID'].nunique()}** número(s) de barreno repetidos (ej. 118 y 118_24B quedan "
                      f"los dos como 118): {sorted(dup['Hole_ID'].unique())[:10]}. La app los ubica por coordenadas.")
    for col, lo, hi, label in [("Burden", 3, 15, "burden"), ("Spacing", 3, 15, "espaciamiento"),
                               ("Diameter", 150, 400, "diámetro"), ("Subdrill", -3, 4, "pasadura")]:
        b = out[(out[col] < lo) | (out[col] > hi)]
        if len(b):
            issues.append(f"⚠️ **{len(b)}** barreno(s) con {label} raro (fuera de {lo}–{hi}).")
    return issues


# ==========================================================
# PAGE HEADER
# ==========================================================
st.markdown(
    "<h2 style='text-align:center;'>X-2Crush — Protocolo Modelo X-Energy</h2>",
    unsafe_allow_html=True,
)
st.markdown(
    "<p style='text-align:center;color:gray;'>Convierte el diseño o el QAQC de Blast Center en el TXT de 13 columnas "
    "que lee el módulo MATLAB (Insertar Nuevo Diseño Protocolo → Modelo X-Energy).</p>",
    unsafe_allow_html=True,
)
st.markdown("---")

if st.button("⬅️ Back to Menu", key="back_xenergy_protocol"):
    st.session_state.page = "dashboard"
    st.rerun()

# ==========================================================
# FILE UPLOADS
# ==========================================================
col_up1, col_up2 = st.columns(2)

with col_up1:
    st.markdown("**📤 1. Diseño (día de la propuesta)**")
    st.caption("Genera: Estimado. Usa largo, taco y densidad de diseño.")
    design_file = st.file_uploader(
        "Upload design file",
        type=["xlsx", "xls", "csv", "txt"],
        key="xe_design",
    )

with col_up2:
    st.markdown("**📤 2. QAQC Blast Center (después de cargar)**")
    st.caption("Genera: Real con densidad BC y Real con densidad calculada.")
    qaqc_file = st.file_uploader(
        "Upload QAQC file",
        type=["xlsx", "xls", "csv", "txt"],
        key="xe_qaqc",
    )

if not design_file and not qaqc_file:
    st.info("📂 Sube el archivo de diseño, el QAQC, o los dos.")
    st.stop()

# ==========================================================
# SETTINGS
# ==========================================================
with st.expander("⚙️ Parámetros", expanded=True):
    c1, c2, c3, c4 = st.columns(4)
    blast_code = c1.number_input("Código voladura (col. 1)", value=5000, step=1)
    bench_h = c2.number_input("Altura de banco (m)", value=15.0, step=0.5)
    z_override = c3.number_input("Cota Z collar (0 = banco + altura)", value=0.0, step=1.0)
    fix_imp = c4.checkbox("Densidad calculada imposible → usar la de BC", value=False,
                          help="Si kg / volumen da < 0,6 o > 1,4 g/cm3, se deja la densidad de Blast Center.")

# ==========================================================
# LOAD + CLEAN + BUILD
# ==========================================================
jobs = []
if design_file:
    jobs.append((design_file, ["estimado"]))
if qaqc_file:
    jobs.append((qaqc_file, ["real_bc", "real_calc"]))

results = {}
for upl, scenarios in jobs:
    df_raw = load_table(upl)
    d, notes, cols = clean_qaqc(df_raw)
    st.success(f"✅ {upl.name}: {len(df_raw)} filas leídas | {len(d)} barrenos")
    for n in notes:
        st.caption(f"🧹 {n}")

    level = d["level"].dropna().iloc[0] if "level" in d and d["level"].notna().any() else np.nan
    z_collar = z_override if z_override > 0 else (level + bench_h if pd.notna(level) else np.nan)
    if pd.isna(z_collar):
        st.error("❌ No se encontró el banco (columna Level o nombre tipo F12_B2520_...). Escribe la cota Z.")
        st.stop()

    for sc in scenarios:
        miss = [k for k in needed_columns(sc) if k not in d]
        if sc == "estimado" and "len_d" not in d and "len_a" in d:     # design file with a single length column
            d = d.assign(len_d=d["len_a"], stem_d=d["stem_a"])
            miss = [k for k in needed_columns(sc) if k not in d]
        if miss:
            st.warning(f"⚠️ {SCENARIOS[sc]}: faltan columnas {miss}. Se omite.")
            continue
        out, dropped = build_protocol(d, sc, int(blast_code), float(z_collar), fix_imp)
        results[sc] = (d, out, dropped, z_collar)

if not results:
    st.error("❌ No se pudo generar ningún archivo.")
    st.stop()

# ==========================================================
# RESULT PREVIEW
# ==========================================================
st.markdown("---")
st.subheader("📋 Result Preview")

tabs = st.tabs([SCENARIOS[s] for s in results])
for tab, (sc, (d, out, dropped, z)) in zip(tabs, results.items()):
    with tab:
        vol = np.pi / 4 * (out["Diameter"] / 1000) ** 2 * (out["Hole_Length"] - out["Stemming"]) * 1000
        kg_model = (out["Density_1"] * vol).sum() / 1000
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Barrenos", len(out))
        m2.metric("Cota Z", fmt(z))
        m3.metric("Densidad media", f"{out['Density_1'].mean():.2f}")
        m4.metric("Explosivo que verá el modelo", f"{kg_model:,.1f} t")
        if sc != "estimado" and "kg_a" in d:
            st.caption(f"Explosivo real cargado (QAQC): {d['kg_a'].sum() / 1000:,.1f} t")
        st.dataframe(out.head(30), use_container_width=True, hide_index=True)
        if len(dropped):
            st.warning(f"⚠️ {len(dropped)} barreno(s) no incluidos:")
            st.dataframe(dropped, use_container_width=True, hide_index=True)

# ==========================================================
# QUALITY CHECK
# ==========================================================
st.markdown("---")
st.subheader("🔍 Quality Check")

if st.button("▶️ Run Quality Check", use_container_width=True, key="xe_qc"):
    for sc, (d, out, dropped, z) in results.items():
        issues = quality_check(d, out, sc)
        st.markdown(f"**{SCENARIOS[sc]}**")
        if not issues:
            st.success("✅ Sin problemas: el archivo está listo para la app.")
        else:
            for issue in issues[:30]:
                st.markdown(f"- {issue}")

# ==========================================================
# EXPORT
# ==========================================================
st.markdown("---")
st.subheader("💾 Export")

blast_name = ""
for sc, (d, out, dropped, z) in results.items():
    if "blast" in d and d["blast"].notna().any():
        blast_name = str(d["blast"].dropna().iloc[0]).strip() + "_"
        break

FILE_NAMES = {
    "estimado": "Modelo_X-Energy_estimado.txt",
    "real_bc": "Modelo_X-Energy_real_densidad_BC.txt",
    "real_calc": "Modelo_X-Energy_real_densidad_calculada.txt",
}
cols = st.columns(len(results))
for col, (sc, (d, out, dropped, z)) in zip(cols, results.items()):
    with col:
        st.download_button(
            f"📄 {SCENARIOS[sc]} (TXT)",
            to_txt(out),
            file_name=blast_name + FILE_NAMES[sc],
            mime="text/plain",
            use_container_width=True,
            key=f"dl_{sc}",
        )

excel_buffer = io.BytesIO()
with pd.ExcelWriter(excel_buffer, engine="openpyxl") as xw:
    for sc, (d, out, dropped, z) in results.items():
        out.to_excel(xw, sheet_name=sc, index=False)
excel_buffer.seek(0)
st.download_button(
    "📘 Download Excel (todas las versiones, con encabezados)",
    excel_buffer,
    file_name=blast_name + "Modelo_X-Energy_comparacion.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    use_container_width=True,
)

st.markdown("<hr>", unsafe_allow_html=True)
st.caption("Built by Maxam - Omar El Kendi")
