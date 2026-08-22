import streamlit as st
import pandas as pd
import numpy as np
import io
import re
from datetime import datetime

# ==========================================================
# PAGE HEADER
# ==========================================================
st.markdown(
    "<h2 style='text-align:center;'>Essakane — Blast File Generator</h2>",
    unsafe_allow_html=True,
)
st.markdown(
    "<p style='text-align:center; color:gray;'>"
    "Upload the hole coordinates TXT file(s) and the drilling Excel file to build "
    "the combined blast file (TXT and Excel).</p>",
    unsafe_allow_html=True,
)
st.markdown("---")

if st.button("Back to Menu", key="back_esk_blast"):
    st.session_state.page = "dashboard"
    st.rerun()

# ==========================================================
# INCH -> METER CONVERSION FACTOR
# ==========================================================
INCH_TO_M = 25.4 / 1000.0  # 0.0254

# ==========================================================
# HELPERS
# ==========================================================

def _to_number(val):
    """Try to convert an arbitrary value to float. Accepts both '.' and ','
    as decimal separators. Returns np.nan if the value can't be parsed."""
    if val is None:
        return np.nan
    if isinstance(val, (int, float, np.integer, np.floating)):
        return float(val)
    s = str(val).strip()
    if s == "" or s.lower() in ("nan", "none"):
        return np.nan
    # Normalize decimal separator: turn "1.234,56" or "1,23" into "1.23"
    if s.count(",") > 0 and s.count(".") == 0:
        s = s.replace(",", ".")
    else:
        # If both are present assume '.' is thousand separator
        if s.count(",") > 0 and s.count(".") > 0:
            s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return np.nan


def parse_txt_file(uploaded_file) -> pd.DataFrame:
    """Read a TXT file with columns: HoleID X Y Z (whitespace / tab / ; / , separated).
    Returns a DataFrame with columns ['HoleID', 'X', 'Y', 'Z'] as strings/floats.
    Blank lines and non-data lines are skipped."""
    raw = uploaded_file.read()
    if isinstance(raw, bytes):
        text = None
        for enc in ("utf-8", "cp1252", "latin1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode("utf-8", errors="replace")
    else:
        text = raw

    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Split on any common delimiter
        parts = re.split(r"[\s;,\t]+", line)
        if len(parts) < 4:
            continue
        hole_id = parts[0]
        x = _to_number(parts[1])
        y = _to_number(parts[2])
        z = _to_number(parts[3])
        # Skip header rows (any of X/Y/Z not numeric)
        if np.isnan(x) or np.isnan(y) or np.isnan(z):
            continue
        rows.append({"HoleID": str(hole_id).strip(), "X": x, "Y": y, "Z": z})

    return pd.DataFrame(rows, columns=["HoleID", "X", "Y", "Z"])


def load_excel_holes(uploaded_file) -> pd.DataFrame:
    """Read the Excel file. Data starts on row 15 (1-based). Columns used:
    A = HoleID, B = Hole length, D = Colar, K = Diameter (inches).
    Returns a DataFrame indexed by HoleID (as string, stripped)."""
    # header=None so we can slice by fixed column letters. skiprows=14 so
    # the first data row (Excel row 15) becomes the first DataFrame row.
    df = pd.read_excel(uploaded_file, header=None, skiprows=14, engine="openpyxl")

    # Column indices: A=0, B=1, D=3, K=10
    needed_max = 10
    if df.shape[1] <= needed_max:
        raise ValueError(
            f"Excel file must contain at least column K (11 columns). "
            f"Found only {df.shape[1]} columns."
        )

    out = pd.DataFrame({
        "HoleID": df.iloc[:, 0].astype(str).str.strip(),
        "HoleLength": df.iloc[:, 1].map(_to_number),
        "Colar": df.iloc[:, 3].map(_to_number),
        "DiameterInch": df.iloc[:, 10].map(_to_number),
    })

    # Drop rows with empty / nan HoleID
    out = out[out["HoleID"].notna()]
    out = out[out["HoleID"].str.lower() != "nan"]
    out = out[out["HoleID"] != ""]

    # Convert inch -> m
    out["Diameter"] = out["DiameterInch"] * INCH_TO_M
    out = out.drop(columns=["DiameterInch"])

    # Keep first occurrence in case of duplicates
    out = out.drop_duplicates(subset=["HoleID"], keep="first")
    return out


def format_number(v) -> str:
    """Format a numeric value for the TXT output: numeric, dot -> comma.
    Empty / NaN becomes an empty string."""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    if np.isnan(f):
        return ""
    # Use general float repr, strip trailing zeros for cleanliness
    s = ("%.6f" % f).rstrip("0").rstrip(".")
    if s == "" or s == "-":
        s = "0"
    return s.replace(".", ",")


# ==========================================================
# UI - FILE UPLOADS
# ==========================================================

st.subheader("1. Upload coordinates TXT file(s)")
txt_files = st.file_uploader(
    "TXT file(s) with columns: HoleID  X  Y  Z (one or more; multiple files will be merged)",
    type=["txt"],
    accept_multiple_files=True,
    key="esk_blast_txt",
)

st.subheader("2. Upload drilling Excel file")
xlsx_file = st.file_uploader(
    "Excel file (data starts at row 15; A=HoleID, B=Hole length, D=Colar, K=Diameter in inches)",
    type=["xlsx", "xlsm", "xls"],
    accept_multiple_files=False,
    key="esk_blast_xlsx",
)

st.markdown("---")

# ==========================================================
# PROCESSING
# ==========================================================

if txt_files and xlsx_file:
    try:
        # 1) Read + merge TXT files (one under the other, preserving order)
        txt_frames = []
        for f in txt_files:
            df_txt = parse_txt_file(f)
            if df_txt.empty:
                st.warning(f"⚠️ No valid rows found in `{f.name}`.")
            txt_frames.append(df_txt)

        coords = pd.concat(txt_frames, ignore_index=True)
        if coords.empty:
            st.error("❌ No valid coordinate rows were found in the TXT file(s).")
            st.stop()

        # 2) Read Excel
        excel_holes = load_excel_holes(xlsx_file)

        # 3) Match by HoleID (case-insensitive, stripped)
        coords["_key"] = coords["HoleID"].astype(str).str.strip().str.lower()
        excel_holes["_key"] = excel_holes["HoleID"].astype(str).str.strip().str.lower()

        merged = coords.merge(
            excel_holes[["_key", "HoleLength", "Colar", "Diameter"]],
            on="_key",
            how="left",
        ).drop(columns=["_key"])

        # Report unmatched holes
        missing_mask = merged["HoleLength"].isna() & merged["Colar"].isna() & merged["Diameter"].isna()
        n_missing = int(missing_mask.sum())
        if n_missing:
            st.warning(
                f"⚠️ {n_missing} hole(s) from the TXT were not found in the Excel file. "
                "Their data columns will be left empty."
            )
            with st.expander("Show unmatched HoleIDs"):
                st.write(merged.loc[missing_mask, "HoleID"].tolist())

        # 4) Preview (numeric, dot notation for on-screen readability)
        preview = merged.copy()
        st.subheader("Preview")
        st.dataframe(preview, use_container_width=True)

        # 5) Build TXT output (no headers, comma decimal, whitespace separated)
        txt_lines = []
        for _, row in merged.iterrows():
            parts = [
                str(row["HoleID"]).strip(),
                format_number(row["X"]),
                format_number(row["Y"]),
                format_number(row["Z"]),
                format_number(row["HoleLength"]),
                format_number(row["Colar"]),
                format_number(row["Diameter"]),
            ]
            txt_lines.append("\t".join(parts))
        txt_output = "\n".join(txt_lines) + "\n"

        # 6) Build Excel output (with headers). Values written as text with
        #    comma decimal separator so the cells display "1,23" instead of "1.23".
        excel_out_df = merged.rename(columns={
            "HoleID": "Hole ID",
            "X": "X",
            "Y": "Y",
            "Z": "Z",
            "HoleLength": "Hole Length",
            "Colar": "Colar",
            "Diameter": "Diameter (m)",
        })[["Hole ID", "X", "Y", "Z", "Hole Length", "Colar", "Diameter (m)"]].copy()

        numeric_cols = ["X", "Y", "Z", "Hole Length", "Colar", "Diameter (m)"]
        for col in numeric_cols:
            excel_out_df[col] = excel_out_df[col].map(format_number)

        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            excel_out_df.to_excel(writer, index=False, sheet_name="Blast")
        excel_buffer.seek(0)

        # 7) Download buttons
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        st.markdown("---")
        st.subheader("Downloads")
        c1, c2 = st.columns(2)
        with c1:
            st.download_button(
                label="⬇️ Download TXT (no headers)",
                data=txt_output.encode("utf-8"),
                file_name=f"ESK_BLAST_{ts}.txt",
                mime="text/plain",
                use_container_width=True,
            )
        with c2:
            st.download_button(
                label="⬇️ Download Excel (with headers)",
                data=excel_buffer.getvalue(),
                file_name=f"ESK_BLAST_{ts}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )

        st.success(f"✅ Generated {len(merged)} rows.")

    except Exception as e:
        st.error(f"❌ Error while processing files: {e}")
        st.exception(e)
else:
    st.info("👆 Upload at least one TXT file and the Excel file to start.")
