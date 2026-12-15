import streamlit as st
import pandas as pd
import numpy as np
import io
from datetime import datetime
from openpyxl import load_workbook

# ==========================================================
# PAGE HEADER
# ==========================================================
st.markdown(
    "<h2 style='text-align:center;'>Essakane — Liste de Chargement Updater</h2>",
    unsafe_allow_html=True,
)
st.markdown(
    "<p style='text-align:center; color:gray;'>"
    "Upload the Liste de Chargement and at least one of QAQC Real / BC Commentaire "
    "to fill the measured columns (same Excel design).</p>",
    unsafe_allow_html=True,
)
st.markdown("---")
if st.button("Back to Menu", key="back_esk_loading"):
    st.session_state.page = "dashboard"
    st.rerun()

# ==========================================================
# SETTINGS
# ==========================================================
FIRST_DATA_ROW = 15          # first hole row in the Liste de Chargement
COL_HOLE = 1                 # A = Numéro du trou
COL_LENGTH = 3               # C = Longueur mesurée (m)
COL_STEMMING = 6             # F = Collet mesuré (m)
COL_CHARGE = 9               # I = Charge mesurée (kg)
COL_COMMENT = 10             # J = Commentaires

# Source columns: (header name, fallback Excel letter)
QAQC_HOLE = ("Borehole", "E")
QAQC_LENGTH = ("Hole Length (Actual)", "V")
QAQC_CHARGE = ("Explosive (kg) (Actual)", "Z")
QAQC_STEMMING = ("Stemming (Actual)", "AF")
BC_HOLE = ("Borehole", "F")
BC_COMMENT = ("Loading Comments", "AU")


# ==========================================================
# HELPERS
# ==========================================================
def col_letter_to_index(letter: str) -> int:
    idx = 0
    for ch in letter.upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def norm_key(v) -> str:
    """Normalise a hole ID so '500', 500, 500.0 and ' b10 ' all match."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s.lower()


def to_number(val):
    if val is None:
        return np.nan
    if isinstance(val, (int, float, np.integer, np.floating)):
        return float(val)
    s = str(val).strip()
    if s in ("", "-") or s.lower() in ("nan", "none"):
        return np.nan
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return np.nan


def read_csv_any(uploaded_file) -> pd.DataFrame:
    raw = uploaded_file.getvalue()
    text = None
    for enc in ("utf-8-sig", "cp1252", "latin1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    first = text.splitlines()[0]
    sep = ";" if first.count(";") >= first.count(",") else ","
    df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def get_col(df: pd.DataFrame, spec, file_label: str) -> pd.Series:
    name, letter = spec
    if name in df.columns:
        return df[name]
    idx = col_letter_to_index(letter)
    if idx < df.shape[1]:
        st.warning(f"⚠️ '{name}' not found in {file_label}; using column {letter}.")
        return df.iloc[:, idx]
    raise ValueError(f"Column '{name}' (or {letter}) not found in {file_label}.")


def load_qaqc(f) -> dict:
    df = read_csv_any(f)
    out = pd.DataFrame({
        "key": get_col(df, QAQC_HOLE, "QAQC Real").map(norm_key),
        "length": get_col(df, QAQC_LENGTH, "QAQC Real").map(to_number),
        "charge": get_col(df, QAQC_CHARGE, "QAQC Real").map(to_number),
        "stemming": get_col(df, QAQC_STEMMING, "QAQC Real").map(to_number),
    })
    out = out[out["key"] != ""].drop_duplicates("key", keep="last")
    return out.set_index("key").to_dict("index")


def load_bc(f) -> dict:
    df = read_csv_any(f)
    out = pd.DataFrame({
        "key": get_col(df, BC_HOLE, "BC Commentaire").map(norm_key),
        "comment": get_col(df, BC_COMMENT, "BC Commentaire").astype(str).str.strip(),
    })
    # Only hole-level rows (the 'Total' rows carry the Borehole ID)
    out = out[out["key"] != ""]
    out = out[~out["comment"].str.lower().isin(["", "-", "nan", "none"])]
    out = out.drop_duplicates("key", keep="last")
    return dict(zip(out["key"], out["comment"]))


# ==========================================================
# UI - FILE UPLOADS
# ==========================================================
st.subheader("1. Liste de Chargement (mandatory)")
xlsx_file = st.file_uploader("Liste de Chargement Excel", type=["xlsx", "xlsm"], key="esk_lc_xlsx")

st.subheader("2. QAQC Real (optional)")
qaqc_file = st.file_uploader("QAQC Real CSV → C, F, I", type=["csv"], key="esk_lc_qaqc")

st.subheader("3. BC Commentaire (optional)")
bc_file = st.file_uploader("BC Commentaire CSV → J (Loading Comments)", type=["csv"], key="esk_lc_bc")

st.markdown("---")

# ==========================================================
# PROCESSING
# ==========================================================
RESULT_KEY = "esk_real_result"

if xlsx_file and (qaqc_file or bc_file):
    if st.button("▶️ Launch", type="primary", use_container_width=True):
        st.session_state.pop(RESULT_KEY, None)
        try:
            qaqc = load_qaqc(qaqc_file) if qaqc_file else {}
            bc = load_bc(bc_file) if bc_file else {}

            keep_vba = xlsx_file.name.lower().endswith(".xlsm")
            wb = load_workbook(io.BytesIO(xlsx_file.getvalue()), keep_vba=keep_vba)
            ws = wb.worksheets[0]

            preview, not_in_qaqc, seen = [], [], set()
            for r in range(FIRST_DATA_ROW, ws.max_row + 1):
                hole_val = ws.cell(r, COL_HOLE).value
                key = norm_key(hole_val)
                if not key:
                    continue
                seen.add(key)
                row_info = {"Row": r, "Numéro du trou": hole_val}

                if qaqc:
                    q = qaqc.get(key)
                    if q:
                        for col, field, label in (
                            (COL_LENGTH, "length", "Longueur mesurée (m)"),
                            (COL_STEMMING, "stemming", "Collet mesuré (m)"),
                            (COL_CHARGE, "charge", "Charge mesurée (kg)"),
                        ):
                            if not np.isnan(q[field]):
                                ws.cell(r, col).value = q[field]
                                row_info[label] = q[field]
                    else:
                        not_in_qaqc.append(hole_val)

                if bc and key in bc:
                    ws.cell(r, COL_COMMENT).value = bc[key]
                    row_info["Commentaires"] = bc[key]

                preview.append(row_info)

            buffer = io.BytesIO()
            wb.save(buffer)

            base = xlsx_file.name.rsplit(".", 1)[0]
            ext = "xlsm" if keep_vba else "xlsx"
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            st.session_state[RESULT_KEY] = {
                "data": buffer.getvalue(),
                "file_name": f"{base}_UPDATED_{ts}.{ext}",
                "mime": (
                    "application/vnd.ms-excel.sheet.macroEnabled.12"
                    if keep_vba
                    else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
                "preview": preview,
                "n_holes": len(preview),
                "has_qaqc": bool(qaqc),
                "not_in_qaqc": not_in_qaqc,
                "extra": sorted(set(qaqc) - seen),
                "has_bc": bool(bc),
                "n_comments": sum(1 for k in bc if k in seen),
            }
        except Exception as e:
            st.error(f"❌ Error while processing files: {e}")
            st.exception(e)
elif xlsx_file:
    st.info("👆 Upload at least QAQC Real or BC Commentaire to launch.")
else:
    st.info("👆 Upload the Liste de Chargement to start.")

# Rendered from session_state so results survive reruns (e.g. clicking Download).
res = st.session_state.get(RESULT_KEY)
if res and xlsx_file:
    st.success(f"✅ {res['n_holes']} holes processed.")
    if res["has_qaqc"]:
        st.write(f"QAQC Real: {res['n_holes'] - len(res['not_in_qaqc'])} holes filled (C, F, I).")
        if res["not_in_qaqc"]:
            with st.expander(f"⚠️ {len(res['not_in_qaqc'])} hole(s) not found in QAQC Real"):
                st.write(res["not_in_qaqc"])
        if res["extra"]:
            with st.expander(f"ℹ️ {len(res['extra'])} QAQC hole(s) not in Liste de Chargement"):
                st.write(res["extra"])
    if res["has_bc"]:
        st.write(f"BC Commentaire: {res['n_comments']} comment(s) written (J).")

    st.subheader("Preview")
    st.dataframe(pd.DataFrame(res["preview"]), use_container_width=True)

    st.download_button(
        label="⬇️ Download updated Liste de Chargement",
        data=res["data"],
        file_name=res["file_name"],
        mime=res["mime"],
        use_container_width=True,
    )

