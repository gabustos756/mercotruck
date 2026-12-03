import re
import pandas as pd
import numpy as np
from datetime import datetime
from typing import List, Dict, Any, Optional
from app.domain.services.geo_service import resolver_origen_impo, get_coords
from app.domain.services.pricing_engine import PricingEngine

from app.domain.services.merchandise_service import (
    categorizar_mercaderia,
    clean_product_name,
    CATEGORIAS_DEFINICION as MERC_CATEGORIAS
)


def _safe_str(val) -> str:
    if pd.isna(val) or val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null", "no disponible", "n/d", "nd") else s


def _safe_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series.astype(str).str.replace(',', '.', regex=False), errors='coerce').fillna(0.0)


def clean_brand_name(raw_brand: Optional[str]) -> Optional[str]:
    """Limpia marcas aduaneras de Softtrade (ej. 'NESTLE ARGENTINA-F' -> 'NESTLE ARGENTINA')."""
    s = _safe_str(raw_brand).upper()
    if not s:
        return None
    s = re.sub(r'[-_\s]+F$', '', s).strip(" -_./*()")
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
    if "ACREDIT" in s or "CREDITO" in s or "CARTA" in s:
        return "ACREDITIVO / CARTA DE CRÉDITO"
    if "COBRANZA" in s and ("1 A" in s or "ANO" in s or "AÑO" in s):
        return "COBRANZA HASTA 1 AÑO"
    if "COBRANZA" in s:
        return "COBRANZA DOCUMENTARIA"
    if "SIN PAGO" in s or "SIN VALOR" in s:
        return "SIN PAGO / MUESTRA"
    return s[:110]


def _pick_col(df: pd.DataFrame, candidates: List[str], default_val: str = "") -> pd.Series:
    for c in candidates:
        if c in df.columns:
            return df[c]
    return pd.Series([default_val] * len(df), index=df.index)


def _read_customs_excel(file_path: str) -> pd.DataFrame:
    """Lee la hoja 'Detalle' si existe, o cae a la primera hoja del Excel (multi-país / multi-aduana)."""
    xl = pd.ExcelFile(file_path, engine='openpyxl')
    target_sheet = 'Detalle' if 'Detalle' in xl.sheet_names else xl.sheet_names[0]
    df = pd.read_excel(xl, sheet_name=target_sheet, dtype=str)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def parse_softtrade_impo(
    file_path: str,
    road_only: bool = True,
    ftl_only: bool = True,
    default_origin_country: str = "Argentina",
    default_destination_country: str = "Chile",
) -> List[Dict[str, Any]]:
    """
    Lee y limpia archivos aduaneros IMPO (Importaciones) de cualquier país/aduana rescatando
    métricas FTL y columnas comerciales CrossTrade (Marca, Variedad, FOB/CIF Unitario,
    Unidad de Medida, Seguro, Arancel ADV, Acuerdo ALADI, Agente, País Origen/Destino y Vía).
    """
    df = _read_customs_excel(file_path)

    df['_via'] = _pick_col(df, ['Vía Transporte', 'Via Transporte', 'Via', 'Medio Transporte', 'Modo Transporte'], 'CARRETERO-TERRESTRE').astype(str).str.strip().str.upper()
    if road_only and any(c in df.columns for c in ('Vía Transporte', 'Via Transporte', 'Via', 'Medio Transporte', 'Modo Transporte')):
        df = df[df['_via'].str.contains('CARRETERO|TERRESTRE|CAMION|RODOVIARIO|TRUCK', regex=True, na=False)].copy()

    df['_emp'] = _pick_col(df, ['Importador', 'Consignatario', 'Empresa', 'Razón Social', 'Razon Social', 'Comprador'], '').astype(str).str.strip()
    invalidos = {'', 'nan', 'none', 'no disponible', 'no determinado', 'nd', 'n/d'}
    df = df[~df['_emp'].str.lower().isin(invalidos) & (df['_emp'].str.len() > 2)].copy()

    df['_kg'] = _safe_num(_pick_col(df, ['Kgs. Brutos', 'Kilos Brutos'], '0'))
    df['_flete'] = _safe_num(_pick_col(df, ['Flete U$S', 'Flete USD'], '0'))
    df['_fob'] = _safe_num(_pick_col(df, ['FOB U$S', 'U$S FOB', 'FOB USD'], '0'))
    df['_cif'] = _safe_num(_pick_col(df, ['U$S CIF', 'CIF U$S', 'CIF USD'], '0'))
    df['_fob_unit'] = _safe_num(_pick_col(df, ['FOB Unitario U$S', 'U$S FOB Unitario'], '0'))
    df['_cif_unit'] = _safe_num(_pick_col(df, ['U$S Unitario', 'CIF Unitario U$S'], '0'))
    df['_qty'] = _safe_num(_pick_col(df, ['Cantidad Comercial', 'Cantidad'], '0'))
    df['_unit'] = _pick_col(df, ['Unidad de Medida', 'Unidad'], 'KILOS NETOS').astype(str).str.strip().str.upper()
    df['_seguro'] = _safe_num(_pick_col(df, ['Seguro U$S', 'Seguro USD'], '0'))
    df['_adv_usd'] = _safe_num(_pick_col(df, ['Valor ADV.', 'Valor ADV'], '0'))
    df['_adv_pct'] = _safe_num(_pick_col(df, ['% ADV.', '% ADV'], '0'))
    df['_aladi'] = _pick_col(df, ['Acuerdo ALADI', 'ALADI'], '')
    df['_brand'] = _pick_col(df, ['Marca'], '')
    df['_variety'] = _pick_col(df, ['Variedad'], '')
    df['_desc_extra'] = _pick_col(df, ['Descripción de Mercadería', 'Descripcion de Mercaderia'], '')
    df['_agent'] = _pick_col(df, ['Agente', 'Despachante'], '')
    df['_orig_country'] = _pick_col(df, ['País de Origen', 'Pais de Origen', 'País Origen'], default_origin_country or 'Argentina')
    df['_dest_country'] = _pick_col(df, ['País de Destino', 'Pais de Destino', 'País Destino'], default_destination_country or 'Chile')
    df['_cargo_type'] = _pick_col(df, ['Tipo de Carga'], 'GENERAL')
    df['_pay_terms'] = _pick_col(df, ['Forma de Pago'], '')
    df['_fecha'] = pd.to_datetime(_pick_col(df, ['Fecha', 'Fecha Oficialización', 'Fecha Embarque'], ''), errors='coerce').dt.date

    doc_series = _pick_col(df, ['Documento de Transporte', 'Documento', 'DUA', 'Despacho', 'Nro Documento', 'Ordinal'], '').astype(str).str.strip()
    if doc_series.str.lower().isin(invalidos).all():
        doc_series = pd.Series([f"IMPO-{i+1}" for i in range(len(df))], index=df.index)
    df['_doc'] = doc_series
    df = df[~df['_doc'].str.lower().isin(invalidos)].copy()

    df['_bultos'] = _safe_num(_pick_col(df, ['Bultos'], '0'))
    df['_ord'] = _pick_col(df, ['Ordinal'], '1').astype(str).str.strip()
    df['_incoterm'] = _pick_col(df, ['Incoterm', 'Cláusula VTA.'], 'CYS').astype(str).str.strip().str.upper()

    # Paso 1: Agrupar por (CRT, Importador, Ordinal) para desduplicar Bultos por DIN sin mezclar consolidados
    by_ordinal = df.groupby(['_doc', '_emp', '_ord'], as_index=False).agg(
        rut=('RUT', 'first') if 'RUT' in df.columns else ('_emp', lambda _: ''),
        transportista=('Transportista', 'first') if 'Transportista' in df.columns else ('_emp', lambda _: ''),
        puerto_embarque=('Puerto de Embarque', 'first') if 'Puerto de Embarque' in df.columns else ('_emp', lambda _: ''),
        paso=('Puerto de Desembarque', 'first') if 'Puerto de Desembarque' in df.columns else ('_emp', lambda _: ''),
        destino_str=('Aduana', 'first') if 'Aduana' in df.columns else ('_emp', lambda _: ''),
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
        mercaderia=('Mercadería', 'first') if 'Mercadería' in df.columns else ('_emp', lambda _: ''),
        sach=('Código SACH', 'first') if 'Código SACH' in df.columns else ('_emp', lambda _: ''),
        item=('item', 'first') if 'item' in df.columns else ('_emp', lambda _: '1'),
        incoterm=('_incoterm', 'first'),
    )

    # Paso 2: Consolidar al nivel físico del documento de transporte (CRT) por Importador
    docs = by_ordinal.groupby(['_doc', '_emp'], as_index=False).agg(
        rut=('rut', 'first'),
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
        is_road = any(k in via_str for k in ("CARRETERO", "TERRESTRE", "CAMION"))

        eval_ftl = PricingEngine.evaluate_ftl_shipment(
            gross_weight_kg=kg,
            bultos=bultos,
            freight_total_usd=flete_total,
            fuente="IMPO",
        ) if is_road else {"is_ftl": False, "trucks_count": 0, "raw_freight_per_truck_usd": 0.0, "stowage_type": via_str}

        if ftl_only and not eval_ftl["is_ftl"]:
            continue

        origen_str = resolver_origen_impo(_safe_str(row['puerto_embarque']), "", _safe_str(row['documento']))
        trucks = eval_ftl["trucks_count"] if eval_ftl["is_ftl"] else 0
        raw_cam = eval_ftl["raw_freight_per_truck_usd"] if eval_ftl["is_ftl"] else 0.0
        incoterm_str = _safe_str(row['incoterm']) or "CYS"
        real_cam = PricingEngine.calibrate_real_freight_usd(
            raw_freight_per_truck_usd=raw_cam,
            incoterm=incoterm_str,
            origin_str=origen_str,
            fuente="IMPO",
        ) if eval_ftl["is_ftl"] else 0.0

        merc_raw = _safe_str(row['mercaderia'])
        variety_raw = _safe_str(row['variety'])
        desc_extra = _safe_str(row['desc_extra'])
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

        shipments.append({
            "fuente": "IMPO",
            "prospect_name": _safe_str(row['empresa']),
            "prospect_tax_id": _safe_str(row['rut']) or None,
            "document_id": _safe_str(row['documento']),
            "item": _safe_str(row['item']) or None,
            "shipment_date": row['fecha'] if pd.notna(row['fecha']) else None,
            "customs_sach_code": _safe_str(row['sach']) or None,
            "customs_office": _safe_str(row['destino_str']),
            "origin_str": origen_str,
            "destination_str": _safe_str(row['destino_str']),
            "border_crossing": _safe_str(row['paso']) or None,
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
            "origin_country": (_safe_str(row['orig_country']) or default_origin_country or "Argentina")[:80],
            "destination_country": (_safe_str(row['dest_country']) or default_destination_country or "Chile")[:80],
            "brand_name": clean_brand_name(row['brand']),
            "variety_desc": (" · ".join(x for x in (variety_raw, desc_extra) if x) or None),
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
) -> List[Dict[str, Any]]:
    """
    Lee y limpia archivos aduaneros EXPO (Exportaciones) de cualquier país/aduana rescatando
    métricas FTL y columnas comerciales CrossTrade (Marca, Variedad, Forma de Pago, Tipo de Carga,
    FOB/CIF Unitario, Unidad de Medida, País Origen/Destino y Vía).
    """
    df = _read_customs_excel(file_path)

    df['_via'] = _pick_col(df, ['Vía Transporte', 'Via Transporte', 'Via', 'Medio Transporte', 'Modo Transporte'], 'CARRETERO-TERRESTRE').astype(str).str.strip().str.upper()
    if road_only and any(c in df.columns for c in ('Vía Transporte', 'Via Transporte', 'Via', 'Medio Transporte', 'Modo Transporte')):
        df = df[df['_via'].str.contains('CARRETERO|TERRESTRE|CAMION|RODOVIARIO|TRUCK', regex=True, na=False)].copy()

    df['_emp'] = _pick_col(df, ['Exportador', 'Empresa', 'Razón Social', 'Razon Social', 'Vendedor'], '').astype(str).str.strip()
    invalidos = {'', 'nan', 'none', 'no disponible', 'no determinado', 'nd', 'n/d'}
    df = df[~df['_emp'].str.lower().isin(invalidos) & (df['_emp'].str.len() > 2)].copy()

    df['_kg'] = _safe_num(_pick_col(df, ['Kgs. Brutos', 'Kilos Brutos'], '0'))
    df['_flete'] = _safe_num(_pick_col(df, ['Flete U$S', 'Flete USD'], '0'))
    df['_fob'] = _safe_num(_pick_col(df, ['U$S FOB', 'FOB U$S', 'FOB USD'], '0'))
    df['_cif'] = _safe_num(_pick_col(df, ['CIF U$S', 'U$S CIF', 'CIF USD'], '0'))
    df['_unit_usd'] = _safe_num(_pick_col(df, ['U$S Unitario', 'FOB Unitario U$S'], '0'))
    df['_qty'] = _safe_num(_pick_col(df, ['Cantidad Comercial', 'Cantidad'], '0'))
    df['_unit'] = _pick_col(df, ['Unidad de Medida', 'Unidad'], 'KILOS NETOS').astype(str).str.strip().str.upper()
    df['_seguro'] = _safe_num(_pick_col(df, ['Seguro U$S', 'Seguro USD'], '0'))
    df['_aladi'] = _pick_col(df, ['Acuerdo ALADI', 'ALADI'], '')
    df['_brand'] = _pick_col(df, ['Marca'], '')
    df['_variety'] = _pick_col(df, ['Variedad'], '')
    df['_desc_extra'] = _pick_col(df, ['Descripción de Mercadería', 'Descripcion de Mercaderia'], '')
    df['_dest_country'] = _pick_col(df, ['País de Destino', 'Pais de Destino', 'País Destino', 'Destino País'], default_destination_country or 'Argentina')
    df['_orig_country'] = _pick_col(df, ['País de Origen', 'Pais de Origen', 'País Origen'], default_origin_country or 'Chile')
    df['_doc_col'] = _pick_col(df, ['DUA', 'Documento', 'Nro Documento', 'Despacho', 'Permiso Embarque'], '')
    if df['_doc_col'].eq('').all():
        df['_doc_col'] = [f"EXPO-{i+1}" for i in range(len(df))]
    df['_cargo_type'] = _pick_col(df, ['Tipo de Carga'], 'GENERAL')
    df['_pay_terms'] = _pick_col(df, ['Forma de Pago'], '')
    df['_fecha'] = pd.to_datetime(_pick_col(df, ['Fecha', 'Fecha Oficialización', 'Fecha Embarque'], ''), errors='coerce').dt.date
    df['_incoterm'] = _pick_col(df, ['Cláusula VTA.', 'Clausula VTA.', 'Incoterm'], 'CFR').astype(str).str.strip().str.upper()

    docs = df.groupby('_doc_col', as_index=False).agg(
        empresa=('_emp', 'first'),
        transportista=('Empresa Transportista', 'first') if 'Empresa Transportista' in df.columns else ('_emp', lambda _: ''),
        origen_str=('Aduana', 'first') if 'Aduana' in df.columns else ('_emp', lambda _: ''),
        paso=('Puerto de Embarque', 'first') if 'Puerto de Embarque' in df.columns else ('_emp', lambda _: ''),
        destino_str=('Puerto de Desembarque', 'first') if 'Puerto de Desembarque' in df.columns else ('_emp', lambda _: ''),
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
        orig_country=('_orig_country', 'first'),
        dest_country=('_dest_country', 'first'),
        via=('_via', 'first'),
        cargo_type=('_cargo_type', 'first'),
        pay_terms=('_pay_terms', 'first'),
        fecha=('_fecha', 'max'),
        mercaderia=('Mercadería', 'first') if 'Mercadería' in df.columns else ('_emp', lambda _: ''),
        sach=('Código SACH', 'first') if 'Código SACH' in df.columns else ('NCM', 'first') if 'NCM' in df.columns else ('_emp', lambda _: ''),
        item=('item', 'first') if 'item' in df.columns else ('_emp', lambda _: '0'),
        incoterm=('_incoterm', 'first'),
    ).rename(columns={'_doc_col': 'documento'})

    shipments = []
    for _, row in docs.iterrows():
        kg = float(row['kg'] or 0.0)
        flete_total = float(row['flete'] or 0.0)
        fob_val = float(row['fob'] or 0.0)
        cif_val = float(row['cif'] or 0.0)
        qty_val = float(row['qty'] or 0.0)
        via_str = _safe_str(row['via']) or "CARRETERO-TERRESTRE"
        is_road = any(k in via_str for k in ("CARRETERO", "TERRESTRE", "CAMION"))

        eval_ftl = PricingEngine.evaluate_ftl_shipment(
            gross_weight_kg=kg,
            bultos=0,
            freight_total_usd=flete_total,
            fuente="EXPO",
        ) if is_road else {"is_ftl": False, "trucks_count": 0, "raw_freight_per_truck_usd": 0.0, "stowage_type": via_str}

        if ftl_only and not eval_ftl["is_ftl"]:
            continue

        trucks = eval_ftl["trucks_count"] if eval_ftl["is_ftl"] else 0
        raw_cam = eval_ftl["raw_freight_per_truck_usd"] if eval_ftl["is_ftl"] else 0.0
        incoterm_str = _safe_str(row['incoterm']) or "CFR"
        real_cam = PricingEngine.calibrate_real_freight_usd(
            raw_freight_per_truck_usd=raw_cam,
            incoterm=incoterm_str,
            origin_str=_safe_str(row['origen_str']),
            fuente="EXPO",
        ) if eval_ftl["is_ftl"] else 0.0

        merc_raw = _safe_str(row['mercaderia'])
        variety_raw = _safe_str(row['variety'])
        desc_extra = _safe_str(row['desc_extra'])
        cargo_type_str = (_safe_str(row['cargo_type']) or "GENERAL").upper()
        full_merc_context = " ".join(x for x in (merc_raw, variety_raw, desc_extra) if x)
        cat = categorizar_mercaderia(full_merc_context or merc_raw)
        prod_clean = clean_product_name(merc_raw)
        eq_type = "FRIO" if "FRIGOR" in cargo_type_str else PricingEngine.classify_equipment(merchandise_desc=full_merc_context or merc_raw, category=cat)

        fob_unit = float(row['unit_usd'] or 0.0)
        if fob_unit <= 0 and fob_val > 0 and (qty_val > 0 or kg > 0):
            fob_unit = round(fob_val / (qty_val if qty_val > 0 else kg), 4)
        cif_unit = round(cif_val / (qty_val if qty_val > 0 else kg), 4) if (cif_val > 0 and (qty_val > 0 or kg > 0)) else fob_unit

        shipments.append({
            "fuente": "EXPO",
            "prospect_name": _safe_str(row['empresa']),
            "prospect_tax_id": None,
            "document_id": _safe_str(row['documento']),
            "item": _safe_str(row['item']) or None,
            "shipment_date": row['fecha'] if pd.notna(row['fecha']) else None,
            "customs_sach_code": _safe_str(row['sach']) or None,
            "customs_office": _safe_str(row['origen_str']),
            "origin_str": _safe_str(row['origen_str']),
            "destination_str": _safe_str(row['destino_str']),
            "border_crossing": _safe_str(row['paso']) or None,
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
            "origin_country": (_safe_str(row['orig_country']) or default_origin_country or "Chile")[:80],
            "destination_country": (_safe_str(row['dest_country']) or default_destination_country or "Argentina")[:80],
            "brand_name": clean_brand_name(row['brand']),
            "variety_desc": (" · ".join(x for x in (variety_raw, desc_extra) if x) or None),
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
            "agent_name": None,
            "merchandise_desc": merc_raw or None,
            "product_clean": prod_clean,
            "category": cat,
        })
    return shipments
