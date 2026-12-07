import os
import re
import warnings
import openpyxl
import pandas as pd
import numpy as np
from datetime import datetime
from typing import List, Dict, Any, Optional
from app.domain.services.geo_service import resolver_origen_impo, resolve_paraguay_border_crossing, get_coords
from app.domain.services.pricing_engine import PricingEngine

from app.domain.services.merchandise_service import (
    categorizar_mercaderia,
    clean_product_name,
    CATEGORIAS_DEFINICION as MERC_CATEGORIAS
)

INVALID_TEXT_VALUES = {
    "", "nan", "none", "null", "no disponible", "no determinado",
    "nd", "n/d", "sin dato", "sin datos", "-", "--", "0",
}

COUNTRY_CANONICAL_MAP = {
    "ARGENTINA": "Argentina",
    "REP. ARGENTINA": "Argentina",
    "REPUBLICA ARGENTINA": "Argentina",
    "CHILE": "Chile",
    "BRASIL": "Brasil",
    "BRAZIL": "Brasil",
    "PARAGUAY": "Paraguay",
    "URUGUAY": "Uruguay",
    "PERU": "Perú",
    "PERÚ": "Perú",
    "BOLIVIA": "Bolivia",
    "COLOMBIA": "Colombia",
    "ECUADOR": "Ecuador",
    "MEXICO": "México",
    "MÉXICO": "México",
    "ESTADOS UNIDOS": "Estados Unidos",
    "USA": "Estados Unidos",
    "EE.UU.": "Estados Unidos",
    "EEUU": "Estados Unidos",
    "CHINA": "China",
    "ESPAÑA": "España",
    "ESPANA": "España",
    "ALEMANIA": "Alemania",
}

ROAD_REGEX = r"CARRETERO|TERRESTRE|CAMION|CAMIÓN|RODOVIARIO|RODOVIÁRIO|TRUCK|AUTOMOTOR"


def normalize_country_name(raw_country: Optional[str], default: Optional[str] = None) -> str:
    """Normaliza nombres de países aduaneros para evitar duplicación de corredores por mayúsculas o tildes."""
    s = _safe_str(raw_country)
    if not s:
        return default or ""
    # Si viene una lista separada por coma o barra en Parámetros, tomamos el primero limpio si no es multi
    cleaned = re.sub(r"\s+", " ", s).strip(" -.,;:")
    upper = cleaned.upper()
    if upper in COUNTRY_CANONICAL_MAP:
        return COUNTRY_CANONICAL_MAP[upper]
    for key, canon in COUNTRY_CANONICAL_MAP.items():
        if key == upper:
            return canon
    return cleaned.title()[:80]


def _safe_str(val) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null", "no disponible", "no determinado", "n/d", "nd") else s


def _safe_num(series: pd.Series) -> pd.Series:
    cleaned = series.astype(str).str.strip()
    # Manejar formatos con separador decimal coma o punto sin romper miles
    has_comma_and_dot = cleaned.str.contains(r"\.", regex=True) & cleaned.str.contains(",", regex=False)
    cleaned = np.where(
        has_comma_and_dot,
        cleaned.str.replace(".", "", regex=False).str.replace(",", ".", regex=False),
        cleaned.str.replace(",", ".", regex=False),
    )
    return pd.to_numeric(pd.Series(cleaned, index=series.index), errors="coerce").fillna(0.0)


def clean_brand_name(raw_brand: Optional[str]) -> Optional[str]:
    """Limpia marcas aduaneras de Softtrade (ej. 'NESTLE ARGENTINA-F' -> 'NESTLE ARGENTINA')."""
    s = _safe_str(raw_brand).upper()
    if not s:
        return None
    s = re.sub(r"[-_\s]+F$", "", s).strip(" -_./*()")
    noise = {
        "S/M", "SM", "SIN MARCA", "SIN-MARCA", "N/A", "NO APLICA", "D", "F", "M",
        "S.A.", "S.A", "SA", "SRL", "S.R.L.", "LTDA", "SPA", "GENERICO", "GENERICA",
        "NO DECLARADA", "NO DECLARADO", "SIN DATO", "SIN DATOS",
    }
    if len(s) < 2 or s in noise or s.isdigit():
        return None
    return s[:150]


def normalize_payment_terms(raw_pay: Optional[str]) -> Optional[str]:
    """Normaliza la columna Forma de Pago de Softtrade corrigiendo problemas de encoding."""
    s = _safe_str(raw_pay).upper()
    if not s:
        return None
    if "ANTICIP" in s or "CONTADO" in s:
        return "PAGO ANTICIPADO"
    if "ACREDIT" in s or "CREDITO" in s or "CRÉDITO" in s or "CARTA" in s:
        return "ACREDITIVO / CARTA DE CRÉDITO"
    if "COBRANZA" in s and ("1 A" in s or "ANO" in s or "AÑO" in s):
        return "COBRANZA HASTA 1 AÑO"
    if "COBRANZA" in s:
        return "COBRANZA DOCUMENTARIA"
    if "SIN PAGO" in s or "SIN VALOR" in s:
        return "SIN PAGO / MUESTRA"
    return s[:110]


def _col_lookup(df: pd.DataFrame) -> Dict[str, str]:
    """Mapa case-insensitive (y sin espacios dobles) -> nombre real de columna en el DataFrame."""
    lookup: Dict[str, str] = {}
    for c in df.columns:
        norm = re.sub(r"\s+", " ", str(c).strip()).lower()
        lookup.setdefault(norm, c)
    return lookup


def _pick_col(df: pd.DataFrame, candidates: List[str], default_val: str = "") -> pd.Series:
    lookup = _col_lookup(df)
    for c in candidates:
        if c in df.columns:
            return df[c]
        norm = re.sub(r"\s+", " ", c.strip()).lower()
        if norm in lookup:
            return df[lookup[norm]]
    return pd.Series([default_val] * len(df), index=df.index)


def _has_any_col(df: pd.DataFrame, candidates: List[str]) -> bool:
    lookup = _col_lookup(df)
    for c in candidates:
        if c in df.columns or re.sub(r"\s+", " ", c.strip()).lower() in lookup:
            return True
    return False


def _coalesce_cols(df: pd.DataFrame, candidates: List[str], default_val: str = "") -> pd.Series:
    """
    Combina múltiples columnas candidatas fila a fila tomando el primer valor válido
    (fundamental para Paraguay DNIT donde 'Importador' puede venir 'No disponible' pero
    'Probable Importador' o 'Probable Comprador' trae la razón social reconstruida).
    """
    lookup = _col_lookup(df)
    matched_cols: List[str] = []
    for c in candidates:
        real_c = c if c in df.columns else lookup.get(re.sub(r"\s+", " ", c.strip()).lower())
        if real_c and real_c not in matched_cols:
            matched_cols.append(real_c)

    if not matched_cols:
        return pd.Series([default_val] * len(df), index=df.index)

    result = pd.Series([""] * len(df), index=df.index, dtype=object)
    for col in matched_cols:
        vals = df[col].fillna("").astype(str).str.strip()
        is_valid = ~vals.str.lower().isin(INVALID_TEXT_VALUES)
        need_fill = result == ""
        result = np.where(need_fill & is_valid, vals, result)
        result = pd.Series(result, index=df.index, dtype=object)

    if default_val:
        result = result.where(result != "", default_val)
    return result


def _coalesce_num_cols(df: pd.DataFrame, candidates: List[str], default_val: float = 0.0) -> pd.Series:
    """Combina columnas numéricas fila a fila (ej. Kgs. Brutos -> fallback a Kgs. Netos si es 0)."""
    lookup = _col_lookup(df)
    matched_cols: List[str] = []
    for c in candidates:
        real_c = c if c in df.columns else lookup.get(re.sub(r"\s+", " ", c.strip()).lower())
        if real_c and real_c not in matched_cols:
            matched_cols.append(real_c)

    if not matched_cols:
        return pd.Series([default_val] * len(df), index=df.index, dtype=float)

    result = pd.Series([0.0] * len(df), index=df.index, dtype=float)
    for col in matched_cols:
        nums = _safe_num(df[col])
        result = result.where(result > 0, nums)
    return result


def _parse_dates_series(series: pd.Series) -> pd.Series:
    """Parsea fechas aduaneras soportando ISO (YYYY-MM-DD), timestamps y DD/MM/YYYY."""
    raw = series.fillna("").astype(str).str.strip()
    # Si la mayoría empieza con 4 dígitos (YYYY-MM-DD), parseo estándar ISO; si no, dayfirst=True
    sample = raw[raw != ""].head(30)
    iso_ratio = sample.str.match(r"^\d{4}[-/]").mean() if len(sample) else 1.0
    if iso_ratio >= 0.5:
        parsed = pd.to_datetime(raw, errors="coerce")
    else:
        parsed = pd.to_datetime(raw, errors="coerce", dayfirst=True)
    return parsed.dt.date


def _find_target_sheet(sheet_names: List[str]) -> str:
    for sn in sheet_names:
        if sn.strip().lower() == "detalle":
            return sn
    for sn in sheet_names:
        if "par" not in sn.strip().lower():
            return sn
    return sheet_names[0]


def _find_params_sheet(sheet_names: List[str]) -> Optional[str]:
    for sn in sheet_names:
        low = sn.strip().lower()
        if low in ("parámetros", "parametros") or "parámetro" in low or "parametro" in low:
            return sn
    return None


def detect_softtrade_metadata(file_path: str, original_filename: Optional[str] = None) -> Dict[str, Any]:
    """
    Inspecciona rápidamente un Excel aduanero (leyendo la hoja 'Parámetros' y los encabezados
    de 'Detalle' con ws.reset_dimensions() para evitar el bug '<dimension ref=\"A1\"/>' de Softtrade).
    Autodetecta IMPO/EXPO, país origen, país destino, período, vía de transporte y esquema.
    """
    meta: Dict[str, Any] = {
        "detected": False,
        "fuente": None,
        "reporting_country": None,
        "origin_country": None,
        "destination_country": None,
        "period_label": None,
        "transport_filter": None,
        "road_suggested": False,
        "sheet_names": [],
        "detail_sheet": None,
        "params_lines": [],
        "columns": [],
        "schema_hint": "GENERIC",
        "has_probable_entities": False,
    }

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            meta["sheet_names"] = list(wb.sheetnames)
            detail_sn = _find_target_sheet(wb.sheetnames)
            meta["detail_sheet"] = detail_sn
            params_sn = _find_params_sheet(wb.sheetnames)

            # 1. Leer hoja Parámetros (si existe)
            parsed_origin = None
            parsed_dest = None
            if params_sn:
                ws_p = wb[params_sn]
                ws_p.reset_dimensions()
                lines: List[str] = []
                for idx, row in enumerate(ws_p.iter_rows(values_only=True)):
                    if idx > 45:
                        break
                    cells = [str(v).strip() for v in row if v is not None and str(v).strip() != ""]
                    if not cells:
                        continue
                    line = " ".join(cells)
                    lines.append(line)

                    low = line.lower()
                    # Encabezado típico: "Chile - Importaciones", "Paraguay - Exportaciones", "Argentina - Importaciones"
                    m_title = re.match(r"^([A-Za-zÁÉÍÓÚáéíóúÑñ\s\.]+?)\s*[-–—]\s*(Importaci[oó]n(?:es)?|Exportaci[oó]n(?:es)?)", line, re.IGNORECASE)
                    if m_title:
                        meta["reporting_country"] = normalize_country_name(m_title.group(1))
                        meta["fuente"] = "IMPO" if m_title.group(2).lower().startswith("import") else "EXPO"
                        meta["detected"] = True

                    # Período: 09/2026 - 09/2026
                    m_per = re.search(r"per[ií]odo\s*:\s*(.+)$", line, re.IGNORECASE)
                    if m_per:
                        meta["period_label"] = m_per.group(1).strip()

                    # País de Origen / Procedencia
                    m_orig = re.search(r"pa[ií]s\s+de\s+(?:origen|procedencia)\s*:\s*(.+)$", line, re.IGNORECASE)
                    if m_orig:
                        raw_o = m_orig.group(1).strip()
                        # Si hay múltiples países separados por coma, no forzamos uno solo salvo el primero como default
                        first_o = raw_o.split(",")[0].strip()
                        parsed_origin = normalize_country_name(first_o)

                    # País de Destino
                    m_dest = re.search(r"pa[ií]s\s+de\s+destino\s*:\s*(.+)$", line, re.IGNORECASE)
                    if m_dest:
                        raw_d = m_dest.group(1).strip()
                        first_d = raw_d.split(",")[0].strip()
                        parsed_dest = normalize_country_name(first_d)

                    # Transporte: Carretero-Terrestre
                    m_tr = re.search(r"(?:v[ií]a\s+de\s+)?transporte\s*:\s*(.+)$", line, re.IGNORECASE)
                    if m_tr:
                        tr_val = m_tr.group(1).strip()
                        meta["transport_filter"] = tr_val
                        if re.search(ROAD_REGEX, tr_val, re.IGNORECASE):
                            meta["road_suggested"] = True

                meta["params_lines"] = lines

            # 2. Leer fila de encabezados de Detalle (sin cargar todo el archivo)
            ws_d = wb[detail_sn]
            ws_d.reset_dimensions()
            headers: List[str] = []
            for idx, row in enumerate(ws_d.iter_rows(values_only=True)):
                non_empty = [str(v).strip() for v in row if v is not None and str(v).strip() != ""]
                if len(non_empty) >= 3:
                    headers = [str(v).strip() if v is not None else "" for v in row]
                    break
                if idx > 10:
                    break
            meta["columns"] = [h for h in headers if h]
        finally:
            wb.close()

    headers_lower = {h.lower() for h in meta["columns"]}
    has_probable = any("probable " in h for h in headers_lower)
    meta["has_probable_entities"] = has_probable

    if has_probable:
        meta["schema_hint"] = "PARAGUAY_DNIT"
    elif any("ncm-sim" in h or "ncm sim" in h for h in headers_lower):
        meta["schema_hint"] = "ARGENTINA_SIM"
    elif any("código sach" in h or "codigo sach" in h for h in headers_lower):
        meta["schema_hint"] = "CHILE_SACH"
    elif any("ncm" in h for h in headers_lower):
        meta["schema_hint"] = "MERCOSUR_NCM"

    # Resolver fuente por encabezados o nombre de archivo si no vino en Parámetros
    fname_low = (original_filename or os.path.basename(file_path) or "").lower()
    if not meta["fuente"]:
        if "export" in fname_low or "expo" in fname_low:
            meta["fuente"] = "EXPO"
        elif "import" in fname_low or "impo" in fname_low:
            meta["fuente"] = "IMPO"
        elif any(h in headers_lower for h in ("exportador", "probable exportador")) and not any(
            h in headers_lower for h in ("importador", "probable importador")
        ):
            meta["fuente"] = "EXPO"
        else:
            meta["fuente"] = "IMPO"

    # Combinar reporting_country con parsed_origin / parsed_dest
    rep_c = meta["reporting_country"]
    if meta["fuente"] == "IMPO":
        meta["destination_country"] = parsed_dest or rep_c
        meta["origin_country"] = parsed_origin
    else:
        meta["origin_country"] = parsed_origin or rep_c
        meta["destination_country"] = parsed_dest

    # Heurística de respaldo desde el nombre del archivo si faltan países
    if not meta["origin_country"] or not meta["destination_country"]:
        country_hints = [
            ("argentina", "Argentina"), ("arg", "Argentina"),
            ("chile", "Chile"), ("chl", "Chile"),
            ("paraguay", "Paraguay"), ("pry", "Paraguay"), ("py", "Paraguay"),
            ("brasil", "Brasil"), ("brazil", "Brasil"), ("bra", "Brasil"),
            ("uruguay", "Uruguay"), ("ury", "Uruguay"),
            ("peru", "Perú"), ("perú", "Perú"),
            ("bolivia", "Bolivia"),
        ]
        found_in_name: List[str] = []
        for token, canon in country_hints:
            if re.search(rf"(?<![a-z]){re.escape(token)}(?![a-z])", fname_low):
                if canon not in found_in_name:
                    found_in_name.append(canon)
        if not meta["origin_country"] and len(found_in_name) >= 1:
            meta["origin_country"] = found_in_name[0]
        if not meta["destination_country"] and len(found_in_name) >= 2:
            meta["destination_country"] = found_in_name[1]

    # Defaults finales seguros
    if not meta["origin_country"]:
        meta["origin_country"] = "Argentina" if meta["fuente"] == "IMPO" else "Chile"
    if not meta["destination_country"]:
        meta["destination_country"] = "Chile" if meta["fuente"] == "IMPO" else "Argentina"

    return meta


def _read_sheet_as_df(wb, sheet_name: str, keep_cols: Optional[List[str]] = None) -> pd.DataFrame:
    ws = wb[sheet_name]
    ws.reset_dimensions()

    rows_iter = ws.iter_rows(values_only=True)
    header_row = None
    for idx, row in enumerate(rows_iter):
        non_empty = [v for v in row if v is not None and str(v).strip() != ""]
        if len(non_empty) >= 2:
            header_row = [str(v).strip() if v is not None else f"col_{i}" for i, v in enumerate(row)]
            break
        if idx > 15:
            break

    if not header_row:
        return pd.DataFrame()

    # Desduplicar encabezados repetidos si existieran
    seen: Dict[str, int] = {}
    clean_headers: List[str] = []
    for h in header_row:
        if h in seen:
            seen[h] += 1
            clean_headers.append(f"{h}_{seen[h]}")
        else:
            seen[h] = 0
            clean_headers.append(h)

    if keep_cols is not None:
        keep_low = {c.lower() for c in keep_cols}
        col_indices = [i for i, h in enumerate(clean_headers) if h.lower() in keep_low]
        if not col_indices:
            return pd.DataFrame()
        out_headers = [clean_headers[i] for i in col_indices]
        data_rows = []
        for row in rows_iter:
            if row is None:
                continue
            r_len = len(row)
            picked = tuple(row[i] if i < r_len else None for i in col_indices)
            if any(v is not None and v != "" for v in picked):
                data_rows.append(picked)
        return pd.DataFrame(data_rows, columns=out_headers) if data_rows else pd.DataFrame(columns=out_headers)

    n_cols = len(clean_headers)
    data_rows = []
    for row in rows_iter:
        if row is None or not any(v is not None and v != "" for v in row):
            continue
        if len(row) < n_cols:
            row = tuple(row) + (None,) * (n_cols - len(row))
        elif len(row) > n_cols:
            row = row[:n_cols]
        data_rows.append(row)

    if not data_rows:
        return pd.DataFrame(columns=clean_headers)
    return pd.DataFrame(data_rows, columns=clean_headers)


def _read_customs_excel(file_path: str) -> pd.DataFrame:
    """
    Lee la hoja 'Detalle' (o primera hoja de datos) usando openpyxl read_only + reset_dimensions()
    para garantizar lectura íntegra incluso cuando Softtrade escribe '<dimension ref=\"A1\"/>'.
    Si además existe la hoja 'SubItems' (formato Paraguay DNIT), cruza automáticamente
    'Marca Subitem', 'Descripción Subitem' y 'Unitario FOB' por (Despacho, Item) sin duplicar pesos ni FOB.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            target_sheet = _find_target_sheet(wb.sheetnames)
            df = _read_sheet_as_df(wb, target_sheet)
            if df.empty:
                return df

            sub_sn = next((sn for sn in wb.sheetnames if sn.strip().lower() == "subitems"), None)
            if sub_sn and "Despacho" in df.columns:
                sub_df = _read_sheet_as_df(
                    wb,
                    sub_sn,
                    keep_cols=[
                        "Despacho", "Item", "Marca Subitem", "Descripción Subitem",
                        "Descripcion Subitem", "Unitario FOB",
                    ],
                )
                if not sub_df.empty and "Despacho" in sub_df.columns:
                    join_keys = ["Despacho", "Item"] if ("Item" in df.columns and "Item" in sub_df.columns) else ["Despacho"]

                    def _norm_key(s: pd.Series) -> pd.Series:
                        return s.fillna("").astype(str).str.strip().str.replace(r"\.0$", "", regex=True)

                    for k in join_keys:
                        df[f"_jk_{k}"] = _norm_key(df[k])
                        sub_df[f"_jk_{k}"] = _norm_key(sub_df[k])

                    jk_cols = [f"_jk_{k}" for k in join_keys]

                    def _first_valid(series: pd.Series) -> str:
                        for v in series:
                            sv = _safe_str(v)
                            if sv and sv not in ("0", "0.0"):
                                return sv
                        return ""

                    agg_spec: Dict[str, Any] = {}
                    for col_name in ("Marca Subitem", "Descripción Subitem", "Descripcion Subitem", "Unitario FOB"):
                        if col_name in sub_df.columns and col_name not in df.columns:
                            agg_spec[col_name] = _first_valid

                    if agg_spec:
                        sub_agg = sub_df.groupby(jk_cols, as_index=False).agg(agg_spec)
                        df = df.merge(sub_agg, on=jk_cols, how="left")

                    df.drop(columns=jk_cols, inplace=True, errors="ignore")
        finally:
            wb.close()

    return df


def parse_softtrade_impo(
    file_path: str,
    road_only: bool = True,
    ftl_only: bool = True,
    default_origin_country: str = "Argentina",
    default_destination_country: str = "Chile",
    parse_stats: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """
    Lee y limpia archivos aduaneros IMPO (Importaciones) de cualquier país/aduana
    (Chile, Paraguay DNIT con columnas 'Probable ...', Argentina SIM, Brasil, Uruguay, etc.)
    rescatando métricas FTL y columnas comerciales CrossTrade.
    """
    df = _read_customs_excel(file_path)
    raw_rows_count = len(df)
    if parse_stats is not None:
        parse_stats["raw_rows_count"] = raw_rows_count
        parse_stats["skipped_no_company"] = 0

    if df.empty:
        return []

    via_candidates = ['Vía Transporte', 'Via Transporte', 'Vía', 'Via', 'Medio Transporte', 'Medio de Transporte', 'Modo Transporte', 'Transporte']
    df['_via'] = _coalesce_cols(df, via_candidates, 'CARRETERO-TERRESTRE').astype(str).str.strip().str.upper()
    if road_only and _has_any_col(df, via_candidates):
        df = df[df['_via'].str.contains(ROAD_REGEX, regex=True, na=False)].copy()

    # Coalesce inteligente: si 'Importador' viene 'No disponible' (caso Paraguay DNIT), cae a 'Probable Importador' / 'Probable Comprador'
    df['_emp'] = _coalesce_cols(
        df,
        [
            'Importador', 'Probable Importador', 'Probable Comprador',
            'Consignatario', 'Empresa', 'Razón Social', 'Razon Social', 'Comprador',
        ],
        '',
    ).astype(str).str.strip()
    before_emp = len(df)
    df = df[~df['_emp'].str.lower().isin(INVALID_TEXT_VALUES) & (df['_emp'].str.len() > 2)].copy()
    if parse_stats is not None:
        parse_stats["skipped_no_company"] = max(0, before_emp - len(df))

    if df.empty:
        return []

    # Contraparte (Exportador / Probable Exportador / Probable Proveedor) para CrossTrade Supply/Market
    df['_counterparty'] = _coalesce_cols(
        df,
        ['Exportador', 'Probable Exportador', 'Probable Proveedor', 'Proveedor', 'Vendedor', 'Remitente'],
        '',
    ).astype(str).str.strip()

    df['_rut'] = _coalesce_cols(
        df,
        ['RUT', 'CUIT', 'RUC', 'CNPJ', 'RUT Importador', 'CUIT Importador', 'RUC Importador', 'Documento Fiscal'],
        '',
    ).astype(str).str.strip()

    df['_transportista'] = _coalesce_cols(
        df,
        ['Transportista', 'Empresa Transportista', 'Cía. Transporte', 'Compañía de Transporte', 'Medio/Empresa Transporte'],
        '',
    ).astype(str).str.strip()

    df['_puerto_embarque'] = _coalesce_cols(
        df,
        ['Puerto de Embarque', 'Lugar de Embarque', 'Ciudad de Origen', 'Origen'],
        '',
    ).astype(str).str.strip()

    df['_paso'] = _coalesce_cols(
        df,
        ['Puerto de Desembarque', 'Lugar de Desembarque', 'Paso Fronterizo', 'Aduana de Entrada'],
        '',
    ).astype(str).str.strip()

    df['_aduana'] = _coalesce_cols(
        df,
        ['Aduana', 'Aduana Ingreso', 'Aduana Registro', 'Aduana de Registro', 'Aduana Destino'],
        '',
    ).astype(str).str.strip()

    df['_mercaderia'] = _coalesce_cols(
        df,
        [
            'Mercadería', 'Mercaderia', 'Descripción', 'Descripcion',
            'Descripción Subitem', 'Descripcion Subitem',
            'Descripción de Mercadería', 'Descripcion de Mercaderia',
            'Descripción NCM', 'Producto',
        ],
        '',
    ).astype(str).str.strip()

    df['_sach'] = _coalesce_cols(
        df,
        ['Código SACH', 'Codigo SACH', 'Código NCM', 'Codigo NCM', 'NCM-SIM', 'NCM', 'Posición Arancelaria', 'Posicion Arancelaria', 'Partida', 'HS Code'],
        '',
    ).astype(str).str.strip()

    df['_item'] = _coalesce_cols(df, ['item', 'Item', 'Ítem', 'Nro Item'], '1').astype(str).str.strip()

    df['_kg'] = _coalesce_num_cols(df, ['Kgs. Brutos', 'Kilos Brutos', 'Peso Bruto', 'Peso Bruto (Kg)', 'Kgs. Netos', 'Kilos Netos', 'Peso Neto', 'Peso Neto (Kg)'])
    df['_flete'] = _coalesce_num_cols(df, ['Flete U$S', 'Flete USD', 'U$S Flete', 'Flete'])
    df['_fob'] = _coalesce_num_cols(df, ['FOB U$S', 'U$S FOB', 'FOB USD', 'Valor FOB U$S', 'Valor FOB USD', 'FOB'])
    df['_cif'] = _coalesce_num_cols(df, ['U$S CIF', 'CIF U$S', 'CIF USD', 'Valor CIF U$S', 'Valor CIF USD', 'CIF'])
    df['_fob_unit'] = _coalesce_num_cols(df, ['FOB Unitario U$S', 'U$S FOB Unitario', 'Unitario FOB', 'FOB Unit. U$S', 'U$S Unitario FOB'])
    df['_cif_unit'] = _coalesce_num_cols(df, ['U$S Unitario', 'CIF Unitario U$S', 'U$S CIF Unitario', 'CIF Unit. U$S'])
    df['_qty'] = _coalesce_num_cols(df, ['Cantidad Comercial', 'Cantidad', 'Cant. Comercial', 'Kgs. Netos', 'Kilos Netos'])
    df['_unit'] = _coalesce_cols(df, ['Unidad de Medida', 'Unidad', 'U. Medida'], 'KILOS NETOS').astype(str).str.strip().str.upper()
    df['_seguro'] = _coalesce_num_cols(df, ['Seguro U$S', 'Seguro USD', 'U$S Seguro', 'Seguro'])
    df['_adv_usd'] = _coalesce_num_cols(df, ['Valor ADV.', 'Valor ADV', 'Arancel U$S', 'Derechos U$S'])
    df['_adv_pct'] = _coalesce_num_cols(df, ['% ADV.', '% ADV', 'Arancel %'])
    df['_aladi'] = _coalesce_cols(df, ['Acuerdo ALADI', 'ALADI', 'Acuerdo', 'Acuerdo Comercial'], '')
    df['_brand'] = _coalesce_cols(df, ['Marca', 'Marca Subitem', 'Marcas'], '')
    df['_variety'] = _coalesce_cols(df, ['Variedad', 'Modelo'], '')
    df['_desc_extra'] = _coalesce_cols(df, ['Descripción Subitem', 'Descripcion Subitem', 'Descripción de Mercadería', 'Descripcion de Mercaderia', 'Descripción Comercial', 'Observaciones'], '')
    df['_agent'] = _coalesce_cols(df, ['Agente', 'Despachante', 'Despachante de Aduana'], '')
    df['_orig_country'] = _coalesce_cols(df, ['País de Origen', 'Pais de Origen', 'País Origen', 'País de Procedencia', 'Pais de Procedencia'], default_origin_country or 'Argentina')
    df['_dest_country'] = _coalesce_cols(df, ['País de Destino', 'Pais de Destino', 'País Destino'], default_destination_country or 'Chile')
    df['_cargo_type'] = _coalesce_cols(df, ['Tipo de Carga', 'Condición Carga'], 'GENERAL')
    df['_pay_terms'] = _coalesce_cols(df, ['Forma de Pago', 'Condición de Pago'], '')
    df['_fecha'] = _parse_dates_series(_coalesce_cols(df, ['Fecha', 'Fecha Oficialización', 'Fecha Oficializacion', 'Fecha Canc.', 'Fecha Despacho', 'Fecha Embarque', 'Fecha Numeración'], ''))

    doc_series = _coalesce_cols(
        df,
        ['Documento de Transporte', 'Documento', 'Despacho', 'Nro. Despacho', 'Nro Despacho', 'DUA', 'Nro Documento', 'Declaración', 'Ordinal'],
        '',
    ).astype(str).str.strip()
    if doc_series.str.lower().isin(INVALID_TEXT_VALUES).all():
        doc_series = pd.Series([f"IMPO-{i+1}" for i in range(len(df))], index=df.index)
    df['_doc'] = doc_series
    df = df[~df['_doc'].str.lower().isin(INVALID_TEXT_VALUES)].copy()

    if df.empty:
        return []

    df['_bultos'] = _coalesce_num_cols(df, ['Bultos', 'Cant. Bultos', 'Cantidad de Bultos'])
    df['_ord'] = _coalesce_cols(df, ['Ordinal', 'Despacho', 'Nro. Despacho'], '1').astype(str).str.strip()
    df['_incoterm'] = _coalesce_cols(df, ['Incoterm', 'Cláusula VTA.', 'Clausula VTA.', 'Condición Venta'], '').astype(str).str.strip().str.upper()

    # Paso 1: Agrupar por (CRT/Despacho, Importador, Ordinal) para desduplicar Bultos por DIN sin mezclar consolidados
    by_ordinal = df.groupby(['_doc', '_emp', '_ord'], as_index=False).agg(
        rut=('_rut', 'first'),
        counterparty=('_counterparty', 'first'),
        transportista=('_transportista', 'first'),
        puerto_embarque=('_puerto_embarque', 'first'),
        paso=('_paso', 'first'),
        destino_str=('_aduana', 'first'),
        bultos=('_bultos', 'first'),
        kg=('_kg', 'sum'),
        flete=('_flete', 'sum'),
        fob=('_fob', 'sum'),
        cif=('_cif', 'sum'),
        fob_unit=('_fob_unit', 'first'),
        cif_unit=('_cif_unit', 'first'),
        qty=('_qty', 'sum'),
        unit=('_unit', 'first'),
        seguro=('_seguro', 'sum'),
        adv_usd=('_adv_usd', 'sum'),
        adv_pct=('_adv_pct', 'max'),
        aladi=('_aladi', 'first'),
        brand=('_brand', 'first'),
        variety=('_variety', 'first'),
        desc_extra=('_desc_extra', 'first'),
        agent=('_agent', 'first'),
        orig_country=('_orig_country', 'first'),
        dest_country=('_dest_country', 'first'),
        via=('_via', 'first'),
        cargo_type=('_cargo_type', 'first'),
        pay_terms=('_pay_terms', 'first'),
        fecha=('_fecha', 'max'),
        mercaderia=('_mercaderia', 'first'),
        sach=('_sach', 'first'),
        item=('_item', 'first'),
        incoterm=('_incoterm', 'first'),
    )

    # Paso 2: Consolidar al nivel físico del documento de transporte (CRT/Despacho) por Importador
    docs = by_ordinal.groupby(['_doc', '_emp'], as_index=False).agg(
        rut=('rut', 'first'),
        counterparty=('counterparty', 'first'),
        transportista=('transportista', 'first'),
        puerto_embarque=('puerto_embarque', 'first'),
        paso=('paso', 'first'),
        destino_str=('destino_str', 'first'),
        bultos=('bultos', 'sum'),
        kg=('kg', 'sum'),
        flete=('flete', 'sum'),
        fob=('fob', 'sum'),
        cif=('cif', 'sum'),
        fob_unit=('fob_unit', 'first'),
        cif_unit=('cif_unit', 'first'),
        qty=('qty', 'sum'),
        unit=('unit', 'first'),
        seguro=('seguro', 'sum'),
        adv_usd=('adv_usd', 'sum'),
        adv_pct=('adv_pct', 'max'),
        aladi=('aladi', 'first'),
        brand=('brand', 'first'),
        variety=('variety', 'first'),
        desc_extra=('desc_extra', 'first'),
        agent=('agent', 'first'),
        orig_country=('orig_country', 'first'),
        dest_country=('dest_country', 'first'),
        via=('via', 'first'),
        cargo_type=('cargo_type', 'first'),
        pay_terms=('pay_terms', 'first'),
        fecha=('fecha', 'max'),
        mercaderia=('mercaderia', 'first'),
        sach=('sach', 'first'),
        item=('item', 'first'),
        incoterm=('incoterm', 'first'),
    ).rename(columns={'_doc': 'documento', '_emp': 'empresa'})

    shipments = []
    for _, row in docs.iterrows():
        kg = float(row['kg'] or 0.0)
        bultos = int(round(float(row['bultos'] or 0.0)))
        flete_total = float(row['flete'] or 0.0)
        fob_val = float(row['fob'] or 0.0)
        cif_val = float(row['cif'] or 0.0)
        qty_val = float(row['qty'] or 0.0)
        via_str = _safe_str(row['via']) or "CARRETERO-TERRESTRE"
        is_road = bool(re.search(ROAD_REGEX, via_str, re.IGNORECASE))

        orig_c_norm = normalize_country_name(row['orig_country'], default=normalize_country_name(default_origin_country, "Argentina"))
        dest_c_norm = normalize_country_name(row['dest_country'], default=normalize_country_name(default_destination_country, "Chile"))

        eval_ftl = PricingEngine.evaluate_ftl_shipment(
            gross_weight_kg=kg,
            bultos=bultos,
            freight_total_usd=flete_total,
            fuente="IMPO",
            origin_country=orig_c_norm,
            destination_country=dest_c_norm,
        ) if is_road else {"is_ftl": False, "trucks_count": 0, "raw_freight_per_truck_usd": 0.0, "stowage_type": via_str}

        if ftl_only and not eval_ftl["is_ftl"]:
            continue

        puerto_emb_str = _safe_str(row['puerto_embarque'])
        if orig_c_norm == "Argentina" and dest_c_norm == "Chile":
            origen_str = resolver_origen_impo(puerto_emb_str, "", _safe_str(row['documento']))
        else:
            origen_str = puerto_emb_str or orig_c_norm.upper()

        destino_clean = _safe_str(row['destino_str']) or dest_c_norm.upper()
        paso_clean = _safe_str(row['paso']) or (resolve_paraguay_border_crossing(destino_clean) if dest_c_norm == "Paraguay" else None)

        trucks = eval_ftl["trucks_count"] if eval_ftl["is_ftl"] else 0
        raw_cam = eval_ftl["raw_freight_per_truck_usd"] if eval_ftl["is_ftl"] else 0.0
        incoterm_str = _safe_str(row['incoterm'])
        if not incoterm_str:
            incoterm_str = "CIF" if float(row['seguro'] or 0.0) > 0 else ("CFR" if flete_total > 0 else "FOB")
        real_cam = PricingEngine.calibrate_real_freight_usd(
            raw_freight_per_truck_usd=raw_cam,
            incoterm=incoterm_str,
            origin_str=origen_str,
            fuente="IMPO",
            origin_country=orig_c_norm,
            destination_country=dest_c_norm,
        ) if eval_ftl["is_ftl"] else 0.0

        merc_raw = _safe_str(row['mercaderia'])
        variety_raw = _safe_str(row['variety'])
        desc_extra = _safe_str(row['desc_extra'])
        if desc_extra == merc_raw:
            desc_extra = ""
        full_merc_context = " ".join(x for x in (merc_raw, variety_raw, desc_extra) if x)
        cat = categorizar_mercaderia(full_merc_context or merc_raw)
        prod_clean = clean_product_name(merc_raw)
        eq_type = PricingEngine.classify_equipment(merchandise_desc=full_merc_context or merc_raw, category=cat)

        fob_unit = float(row['fob_unit'] or 0.0)
        if fob_unit <= 0 and fob_val > 0 and (qty_val > 0 or kg > 0):
            fob_unit = round(fob_val / (qty_val if qty_val > 0 else kg), 4)
        cif_unit = float(row['cif_unit'] or 0.0)
        if cif_unit <= 0 and cif_val > 0 and (qty_val > 0 or kg > 0):
            cif_unit = round(cif_val / (qty_val if qty_val > 0 else kg), 4)

        shipper_counterparty = _safe_str(row['counterparty']) or None

        shipments.append({
            "fuente": "IMPO",
            "prospect_name": _safe_str(row['empresa']),
            "prospect_tax_id": _safe_str(row['rut']) or None,
            "document_id": _safe_str(row['documento']),
            "item": _safe_str(row['item']) or None,
            "shipment_date": row['fecha'] if pd.notna(row['fecha']) else None,
            "customs_sach_code": _safe_str(row['sach']) or None,
            "customs_office": destino_clean,
            "origin_str": origen_str,
            "destination_str": destino_clean,
            "border_crossing": paso_clean,
            "carrier_name": _safe_str(row['transportista']) or None,
            "gross_weight_kg": kg,
            "bultos_count": bultos,
            "trucks_count": trucks,
            "is_ftl": bool(eval_ftl["is_ftl"]),
            "freight_usd": flete_total,
            "raw_freight_per_truck_usd": raw_cam,
            "estimated_real_freight_per_truck_usd": real_cam,
            "freight_per_truck_usd": real_cam,
            "incoterm": incoterm_str,
            "equipment_type": eq_type,
            "stowage_type": eval_ftl["stowage_type"],
            "fob_usd": fob_val,
            "cif_usd": cif_val,
            "transport_mode": via_str[:60],
            "origin_country": orig_c_norm[:80],
            "destination_country": dest_c_norm[:80],
            "brand_name": clean_brand_name(row['brand']),
            "variety_desc": (" · ".join(x for x in (variety_raw, desc_extra) if x)[:255] or None),
            "fob_unit_usd": fob_unit,
            "cif_unit_usd": cif_unit,
            "commercial_qty": qty_val,
            "commercial_unit": (_safe_str(row['unit']) or "KILOS NETOS")[:60],
            "insurance_usd": float(row['seguro'] or 0.0),
            "advalorem_usd": float(row['adv_usd'] or 0.0),
            "advalorem_pct": float(row['adv_pct'] or 0.0),
            "aladi_agreement": _safe_str(row['aladi']) or None,
            "payment_terms": normalize_payment_terms(row['pay_terms']),
            "cargo_type": (_safe_str(row['cargo_type']) or "GENERAL").upper()[:60],
            "agent_name": _safe_str(row['agent']) or None,
            "shipper_name": shipper_counterparty,
            "consignee_name": _safe_str(row['empresa']) or None,
            "merchandise_desc": merc_raw or None,
            "product_clean": prod_clean,
            "category": cat,
        })
    return shipments


def parse_softtrade_expo(
    file_path: str,
    road_only: bool = True,
    ftl_only: bool = True,
    default_origin_country: str = "Chile",
    default_destination_country: str = "Argentina",
    parse_stats: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """
    Lee y limpia archivos aduaneros EXPO (Exportaciones) de cualquier país/aduana
    (Chile, Paraguay DNIT con 'Probable Exportador/Comprador', Argentina SIM, Brasil, etc.)
    rescatando métricas FTL y columnas comerciales CrossTrade.
    """
    df = _read_customs_excel(file_path)
    raw_rows_count = len(df)
    if parse_stats is not None:
        parse_stats["raw_rows_count"] = raw_rows_count
        parse_stats["skipped_no_company"] = 0

    if df.empty:
        return []

    via_candidates = ['Vía Transporte', 'Via Transporte', 'Vía', 'Via', 'Medio Transporte', 'Medio de Transporte', 'Modo Transporte', 'Transporte']
    df['_via'] = _coalesce_cols(df, via_candidates, 'CARRETERO-TERRESTRE').astype(str).str.strip().str.upper()
    if road_only and _has_any_col(df, via_candidates):
        df = df[df['_via'].str.contains(ROAD_REGEX, regex=True, na=False)].copy()

    df['_emp'] = _coalesce_cols(
        df,
        [
            'Exportador', 'Probable Exportador', 'Probable Proveedor',
            'Empresa', 'Razón Social', 'Razon Social', 'Vendedor', 'Remitente',
        ],
        '',
    ).astype(str).str.strip()
    before_emp = len(df)
    df = df[~df['_emp'].str.lower().isin(INVALID_TEXT_VALUES) & (df['_emp'].str.len() > 2)].copy()
    if parse_stats is not None:
        parse_stats["skipped_no_company"] = max(0, before_emp - len(df))

    if df.empty:
        return []

    # Contraparte (Importador / Probable Importador / Probable Comprador) para CrossTrade Market
    df['_counterparty'] = _coalesce_cols(
        df,
        ['Importador', 'Probable Importador', 'Probable Comprador', 'Comprador', 'Consignatario'],
        '',
    ).astype(str).str.strip()

    df['_rut'] = _coalesce_cols(
        df,
        ['RUT', 'CUIT', 'RUC', 'CNPJ', 'RUT Exportador', 'CUIT Exportador', 'RUC Exportador', 'Documento Fiscal'],
        '',
    ).astype(str).str.strip()

    df['_transportista'] = _coalesce_cols(
        df,
        ['Empresa Transportista', 'Transportista', 'Cía. Transporte', 'Compañía de Transporte', 'Medio/Empresa Transporte'],
        '',
    ).astype(str).str.strip()

    df['_aduana'] = _coalesce_cols(
        df,
        ['Aduana', 'Aduana Salida', 'Aduana Registro', 'Aduana de Registro'],
        '',
    ).astype(str).str.strip()

    df['_paso'] = _coalesce_cols(
        df,
        ['Puerto de Embarque', 'Lugar de Embarque', 'Paso Fronterizo'],
        '',
    ).astype(str).str.strip()

    df['_destino_str'] = _coalesce_cols(
        df,
        ['Puerto de Desembarque', 'Lugar de Desembarque', 'Ciudad de Destino', 'Destino'],
        '',
    ).astype(str).str.strip()

    df['_mercaderia'] = _coalesce_cols(
        df,
        [
            'Mercadería', 'Mercaderia', 'Descripción', 'Descripcion',
            'Descripción Subitem', 'Descripcion Subitem',
            'Descripción de Mercadería', 'Descripcion de Mercaderia',
            'Descripción NCM', 'Producto',
        ],
        '',
    ).astype(str).str.strip()

    df['_sach'] = _coalesce_cols(
        df,
        ['Código SACH', 'Codigo SACH', 'Código NCM', 'Codigo NCM', 'NCM-SIM', 'NCM', 'Posición Arancelaria', 'Posicion Arancelaria', 'Partida', 'HS Code'],
        '',
    ).astype(str).str.strip()

    df['_item'] = _coalesce_cols(df, ['item', 'Item', 'Ítem', 'Nro Item'], '0').astype(str).str.strip()

    df['_kg'] = _coalesce_num_cols(df, ['Kgs. Brutos', 'Kilos Brutos', 'Peso Bruto', 'Peso Bruto (Kg)', 'Kgs. Netos', 'Kilos Netos', 'Peso Neto', 'Peso Neto (Kg)'])
    df['_flete'] = _coalesce_num_cols(df, ['Flete U$S', 'Flete USD', 'U$S Flete', 'Flete'])
    df['_fob'] = _coalesce_num_cols(df, ['U$S FOB', 'FOB U$S', 'FOB USD', 'Valor FOB U$S', 'Valor FOB USD', 'FOB'])
    df['_cif'] = _coalesce_num_cols(df, ['CIF U$S', 'U$S CIF', 'CIF USD', 'Valor CIF U$S', 'Valor CIF USD', 'CIF'])
    df['_unit_usd'] = _coalesce_num_cols(df, ['U$S Unitario', 'FOB Unitario U$S', 'Unitario FOB', 'U$S FOB Unitario', 'FOB Unit. U$S'])
    df['_qty'] = _coalesce_num_cols(df, ['Cantidad Comercial', 'Cantidad', 'Cant. Comercial', 'Kgs. Netos', 'Kilos Netos'])
    df['_unit'] = _coalesce_cols(df, ['Unidad de Medida', 'Unidad', 'U. Medida'], 'KILOS NETOS').astype(str).str.strip().str.upper()
    df['_seguro'] = _coalesce_num_cols(df, ['Seguro U$S', 'Seguro USD', 'U$S Seguro', 'Seguro'])
    df['_aladi'] = _coalesce_cols(df, ['Acuerdo ALADI', 'ALADI', 'Acuerdo', 'Acuerdo Comercial'], '')
    df['_brand'] = _coalesce_cols(df, ['Marca', 'Marca Subitem', 'Marcas'], '')
    df['_variety'] = _coalesce_cols(df, ['Variedad', 'Modelo'], '')
    df['_desc_extra'] = _coalesce_cols(df, ['Descripción Subitem', 'Descripcion Subitem', 'Descripción de Mercadería', 'Descripcion de Mercaderia', 'Descripción Comercial', 'Observaciones'], '')
    df['_agent'] = _coalesce_cols(df, ['Agente', 'Despachante', 'Despachante de Aduana'], '')
    df['_dest_country'] = _coalesce_cols(df, ['País de Destino', 'Pais de Destino', 'País Destino', 'Destino País'], default_destination_country or 'Argentina')
    df['_orig_country'] = _coalesce_cols(df, ['País de Origen', 'Pais de Origen', 'País Origen'], default_origin_country or 'Chile')

    doc_series = _coalesce_cols(
        df,
        ['DUA', 'Despacho', 'Nro. Despacho', 'Nro Despacho', 'Permiso Embarque', 'Permiso de Embarque', 'Documento de Transporte', 'Documento', 'Nro Documento', 'Declaración'],
        '',
    ).astype(str).str.strip()
    if doc_series.str.lower().isin(INVALID_TEXT_VALUES).all():
        doc_series = pd.Series([f"EXPO-{i+1}" for i in range(len(df))], index=df.index)
    df['_doc_col'] = doc_series
    df = df[~df['_doc_col'].str.lower().isin(INVALID_TEXT_VALUES)].copy()

    if df.empty:
        return []

    df['_cargo_type'] = _coalesce_cols(df, ['Tipo de Carga', 'Condición Carga'], 'GENERAL')
    df['_pay_terms'] = _coalesce_cols(df, ['Forma de Pago', 'Condición de Pago'], '')
    df['_fecha'] = _parse_dates_series(_coalesce_cols(df, ['Fecha', 'Fecha Oficialización', 'Fecha Oficializacion', 'Fecha Embarque', 'Fecha Despacho', 'Fecha Numeración'], ''))
    df['_incoterm'] = _coalesce_cols(df, ['Cláusula VTA.', 'Clausula VTA.', 'Incoterm', 'Condición Venta'], '').astype(str).str.strip().str.upper()

    docs = df.groupby(['_doc_col', '_emp'], as_index=False).agg(
        rut=('_rut', 'first'),
        counterparty=('_counterparty', 'first'),
        transportista=('_transportista', 'first'),
        origen_str=('_aduana', 'first'),
        paso=('_paso', 'first'),
        destino_str=('_destino_str', 'first'),
        kg=('_kg', 'sum'),
        flete=('_flete', 'sum'),
        fob=('_fob', 'sum'),
        cif=('_cif', 'sum'),
        unit_usd=('_unit_usd', 'first'),
        qty=('_qty', 'sum'),
        unit=('_unit', 'first'),
        seguro=('_seguro', 'sum'),
        aladi=('_aladi', 'first'),
        brand=('_brand', 'first'),
        variety=('_variety', 'first'),
        desc_extra=('_desc_extra', 'first'),
        agent=('_agent', 'first'),
        orig_country=('_orig_country', 'first'),
        dest_country=('_dest_country', 'first'),
        via=('_via', 'first'),
        cargo_type=('_cargo_type', 'first'),
        pay_terms=('_pay_terms', 'first'),
        fecha=('_fecha', 'max'),
        mercaderia=('_mercaderia', 'first'),
        sach=('_sach', 'first'),
        item=('_item', 'first'),
        incoterm=('_incoterm', 'first'),
    ).rename(columns={'_doc_col': 'documento', '_emp': 'empresa'})

    shipments = []
    for _, row in docs.iterrows():
        kg = float(row['kg'] or 0.0)
        flete_total = float(row['flete'] or 0.0)
        fob_val = float(row['fob'] or 0.0)
        cif_val = float(row['cif'] or 0.0)
        qty_val = float(row['qty'] or 0.0)
        via_str = _safe_str(row['via']) or "CARRETERO-TERRESTRE"
        is_road = bool(re.search(ROAD_REGEX, via_str, re.IGNORECASE))

        # En EXPO, el corredor físico siempre parte del país exportador/reportante (ej. Paraguay -> Argentina),
        # evitando que re-exportaciones o Maquila creen corredores ficticios tipo "Marruecos -> Argentina (CAMION)".
        exporting_country = normalize_country_name(default_origin_country, "") if default_origin_country else ""
        goods_origin_country = normalize_country_name(row['orig_country'], default=exporting_country or "Chile")
        orig_c_norm = exporting_country or goods_origin_country
        dest_c_norm = normalize_country_name(row['dest_country'], default=normalize_country_name(default_destination_country, "Argentina"))

        eval_ftl = PricingEngine.evaluate_ftl_shipment(
            gross_weight_kg=kg,
            bultos=0,
            freight_total_usd=flete_total,
            fuente="EXPO",
            origin_country=orig_c_norm,
            destination_country=dest_c_norm,
        ) if is_road else {"is_ftl": False, "trucks_count": 0, "raw_freight_per_truck_usd": 0.0, "stowage_type": via_str}

        if ftl_only and not eval_ftl["is_ftl"]:
            continue

        orig_clean = _safe_str(row['origen_str']) or orig_c_norm.upper()
        dest_clean = _safe_str(row['destino_str']) or dest_c_norm.upper()
        paso_clean = _safe_str(row['paso']) or (resolve_paraguay_border_crossing(orig_clean) if orig_c_norm == "Paraguay" else None)

        trucks = eval_ftl["trucks_count"] if eval_ftl["is_ftl"] else 0
        raw_cam = eval_ftl["raw_freight_per_truck_usd"] if eval_ftl["is_ftl"] else 0.0
        incoterm_str = _safe_str(row['incoterm'])
        if not incoterm_str:
            incoterm_str = "CIF" if float(row['seguro'] or 0.0) > 0 else ("CFR" if flete_total > 0 else "FOB")
        real_cam = PricingEngine.calibrate_real_freight_usd(
            raw_freight_per_truck_usd=raw_cam,
            incoterm=incoterm_str,
            origin_str=orig_clean,
            fuente="EXPO",
            origin_country=orig_c_norm,
            destination_country=dest_c_norm,
        ) if eval_ftl["is_ftl"] else 0.0

        merc_raw = _safe_str(row['mercaderia'])
        variety_raw = _safe_str(row['variety'])
        desc_extra = _safe_str(row['desc_extra'])
        if desc_extra == merc_raw:
            desc_extra = ""
        if goods_origin_country and goods_origin_country != orig_c_norm:
            origin_tag = f"Origen mercadería: {goods_origin_country}"
            variety_raw = f"{variety_raw} · {origin_tag}".strip(" ·") if variety_raw else origin_tag
        cargo_type_str = (_safe_str(row['cargo_type']) or "GENERAL").upper()
        full_merc_context = " ".join(x for x in (merc_raw, variety_raw, desc_extra) if x)
        cat = categorizar_mercaderia(full_merc_context or merc_raw)
        prod_clean = clean_product_name(merc_raw)
        eq_type = "FRIO" if "FRIGOR" in cargo_type_str else PricingEngine.classify_equipment(merchandise_desc=full_merc_context or merc_raw, category=cat)

        fob_unit = float(row['unit_usd'] or 0.0)
        if fob_unit <= 0 and fob_val > 0 and (qty_val > 0 or kg > 0):
            fob_unit = round(fob_val / (qty_val if qty_val > 0 else kg), 4)
        cif_unit = round(cif_val / (qty_val if qty_val > 0 else kg), 4) if (cif_val > 0 and (qty_val > 0 or kg > 0)) else fob_unit

        consignee_counterparty = _safe_str(row['counterparty']) or None

        shipments.append({
            "fuente": "EXPO",
            "prospect_name": _safe_str(row['empresa']),
            "prospect_tax_id": _safe_str(row['rut']) or None,
            "document_id": _safe_str(row['documento']),
            "item": _safe_str(row['item']) or None,
            "shipment_date": row['fecha'] if pd.notna(row['fecha']) else None,
            "customs_sach_code": _safe_str(row['sach']) or None,
            "customs_office": orig_clean,
            "origin_str": orig_clean,
            "destination_str": dest_clean,
            "border_crossing": paso_clean,
            "carrier_name": _safe_str(row['transportista']) or None,
            "gross_weight_kg": kg,
            "bultos_count": 0,
            "trucks_count": trucks,
            "is_ftl": bool(eval_ftl["is_ftl"]),
            "freight_usd": flete_total,
            "raw_freight_per_truck_usd": raw_cam,
            "estimated_real_freight_per_truck_usd": real_cam,
            "freight_per_truck_usd": real_cam,
            "incoterm": incoterm_str,
            "equipment_type": eq_type,
            "stowage_type": eval_ftl["stowage_type"],
            "fob_usd": fob_val,
            "cif_usd": cif_val,
            "transport_mode": via_str[:60],
            "origin_country": orig_c_norm[:80],
            "destination_country": dest_c_norm[:80],
            "brand_name": clean_brand_name(row['brand']),
            "variety_desc": (" · ".join(x for x in (variety_raw, desc_extra) if x)[:255] or None),
            "fob_unit_usd": fob_unit,
            "cif_unit_usd": cif_unit,
            "commercial_qty": qty_val,
            "commercial_unit": (_safe_str(row['unit']) or "KILOS NETOS")[:60],
            "insurance_usd": float(row['seguro'] or 0.0),
            "advalorem_usd": 0.0,
            "advalorem_pct": 0.0,
            "aladi_agreement": _safe_str(row['aladi']) or None,
            "payment_terms": normalize_payment_terms(row['pay_terms']),
            "cargo_type": cargo_type_str[:60],
            "agent_name": _safe_str(row['agent']) or None,
            "shipper_name": _safe_str(row['empresa']) or None,
            "consignee_name": consignee_counterparty,
            "merchandise_desc": merc_raw or None,
            "product_clean": prod_clean,
            "category": cat,
        })
    return shipments
