"""
CrossTrade Workspace Engine
Motor de inteligencia dedicado e independiente para los 3 productos de CrossTrade:
  1. CrossTrade Market  (Exportadores, Alimentos, Agro, Precios FOB/kg, Marcas & Compradores)
  2. CrossTrade Supply  (Importadores, Industria, Minería, Costos CIF/tn, SACH & ALADI 0%)
  3. CrossTrade Freight (Transporte Internacional FTL, Frío, IMO, Incoterms & Retornos)

Opera sobre el 100% de la base aduanera (sin reglas privadas ni filtros de cartera de ningún cliente particular).
Cachea la proyección liviana de despachos en memoria para responder filtros en < 30 ms.
"""
import math
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.prospect import Prospect
from app.domain.models.shipment import SofttradeShipment
from app.domain.services.entity_linker import normalize_incoterm_code
from app.domain.services.geo_service import get_coords, get_border_coords
from app.domain.services.crosstrade_intel import COUNTRY_FLAGS, format_corridor_badge
from app.domain.services.merchandise_service import (
    VERTICAL_1_ALIMENTOS_CATEGORIES,
    VERTICAL_2_INDUSTRIA_CATEGORIES,
    get_category_vertical,
    get_category_visual,
)

_WS_ROWS_CACHE: List[Dict[str, Any]] = []
_WS_CACHE_TIME: float = 0.0
_WS_CACHE_TTL: float = 3600.0
_WS_INGEST_VER: int = -1


def clear_crosstrade_workspace_cache():
    global _WS_ROWS_CACHE, _WS_CACHE_TIME, _WS_INGEST_VER
    _WS_ROWS_CACHE = []
    _WS_CACHE_TIME = 0.0
    _WS_INGEST_VER = -1


def _clean_mojibake(val: str) -> str:
    if not val:
        return ""
    s = str(val)
    repls = (
        ("CHAÂ¥ARAL", "CHAÑARAL"), ("Â¥", "Ñ"), ("Ã\x91", "Ñ"), ("Ã\x82", "Ñ"), ("ÃÂ", "Ñ"), ("Ã‘", "Ñ"), ("CHAÃARAL", "CHAÑARAL"),
        ("Ã±", "ñ"), ("Ã¡", "á"), ("Ã©", "é"), ("Ã\xad", "í"), ("Ã³", "ó"), ("Ãº", "ú"),
        ("Ã\x81", "Á"), ("Ã\x89", "É"), ("Ã\x8d", "Í"), ("Ã\x93", "Ó"), ("Ã\x9a", "Ú"),
    )
    for bad, good in repls:
        if bad in s:
            s = s.replace(bad, good)
    return s


def fmt_int_es(val: float) -> str:
    return f"{int(round(val or 0)):,}".replace(",", ".")


def fmt_dec_es(val: float, decimals: int = 2) -> str:
    s = f"{float(val or 0.0):,.{decimals}f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def fmt_usd_compact(val: float) -> str:
    n = max(0.0, float(val or 0.0))
    if n >= 1_000_000:
        return f"USD {n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"USD {fmt_int_es(n / 1_000.0)}K"
    return f"USD {fmt_int_es(n)}"


def _percentile(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _median(vals: List[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return _percentile(s, 0.5)


def _freight_payer_info(incoterm: str, fuente: str) -> Dict[str, str]:
    """Determina quién contrata y paga el flete internacional según el Incoterm."""
    code = normalize_incoterm_code(incoterm)
    if code in ("EXW", "FCA", "FOB", "FAS"):
        return {
            "code": code,
            "payer": "COMPRADOR",
            "label": "Paga Comprador" if fuente == "IMPO" else "Paga Comprador (Dest.)",
            "who_to_call": "Contactar al Importador / Comprador (contrata el flete)",
            "badge_cls": "ct-badge-emerald",
        }
    if code in ("CIF", "CFR", "CPT", "CIP", "DAP", "DPU", "DDP", "DAT"):
        return {
            "code": code,
            "payer": "EXPORTADOR",
            "label": "Paga Exportador" if fuente == "IMPO" else "Paga Exportador (Orig.)",
            "who_to_call": "Contactar al Exportador / Planta de Origen (paga el flete)",
            "badge_cls": "ct-badge-amber",
        }
    return {
        "code": code or "N/D",
        "payer": "VARIABLE",
        "label": "Incoterm variable",
        "who_to_call": "Validar contratación de flete con departamento de Comex",
        "badge_cls": "ct-badge-slate",
    }


async def _load_workspace_rows(db: AsyncSession, force_reload: bool = False) -> List[Dict[str, Any]]:
    global _WS_ROWS_CACHE, _WS_CACHE_TIME, _WS_INGEST_VER
    from app.etl.ingestion_service import get_latest_ingest_version
    now = time.time()
    latest_ver = await get_latest_ingest_version(db)
    if _WS_ROWS_CACHE and not force_reload and latest_ver == _WS_INGEST_VER and (now - _WS_CACHE_TIME < _WS_CACHE_TTL):
        return _WS_ROWS_CACHE

    p_res = await db.execute(select(Prospect))
    prospects = {p.id: p for p in p_res.scalars().all()}

    s_res = await db.execute(select(SofttradeShipment))
    shipments = s_res.scalars().all()

    rows: List[Dict[str, Any]] = []
    for s in shipments:
        p = prospects.get(s.prospect_id)
        if not p:
            continue
        fuente = (s.fuente or "IMPO").upper()
        cat = s.category or p.primary_category or "Otros"
        vert = get_category_vertical(cat)
        fob = float(s.fob_usd or 0.0)
        freight = float(s.freight_usd or 0.0)
        insurance = float(getattr(s, "insurance_usd", 0.0) or 0.0)
        cif = float(s.cif_usd or 0.0)
        if cif <= 0.0 and fob > 0.0:
            cif = fob + freight + insurance
        adv_usd = float(getattr(s, "advalorem_usd", 0.0) or 0.0)
        adv_pct = float(getattr(s, "advalorem_pct", 0.0) or 0.0)
        if adv_pct <= 0.0 and adv_usd > 0.0 and cif > 0.0:
            adv_pct = round((adv_usd / cif) * 100.0, 2)
        kg = float(s.gross_weight_kg or 0.0)
        raw_ftl = getattr(s, "is_ftl", None)
        is_ftl = True if raw_ftl is None else bool(raw_ftl)
        trucks = max(1, int(s.trucks_count or 1)) if is_ftl else 0
        fpt = float(s.freight_per_truck_usd or 0.0)
        if fpt <= 0.0 and trucks > 0 and freight > 0.0:
            fpt = freight / trucks

        brand = (getattr(s, "brand_name", None) or "").strip().upper()
        if brand in ("SIN MARCA", "S/M", "NO INDICA", "NO TIENE", "NAN", "NONE", "N/A", "-"):
            brand = ""
        variety = (getattr(s, "variety_desc", None) or "").strip()
        if variety.upper() in ("SIN VARIEDAD", "NO INDICA", "NAN", "NONE", "N/A", "-"):
            variety = ""
        sach = (s.customs_sach_code or "").strip()
        prod = (s.product_clean or cat).strip().upper()
        aladi = (getattr(s, "aladi_agreement", None) or "").strip()
        has_aladi = bool(aladi and aladi.upper() not in ("0", "NO DISPONIBLE", "SIN ACUERDO", "NONE", "NAN"))
        payment = (getattr(s, "payment_terms", None) or "").strip()
        cargo = (getattr(s, "cargo_type", None) or "GENERAL").strip().upper()
        equip = (s.equipment_type or "SECO").strip().upper()
        if cargo == "FRIGORIZADA" and equip == "SECO":
            equip = "FRIO"
        agent = (getattr(s, "agent_name", None) or "").strip().upper()
        if agent in ("NAN", "NONE", "NO DECLARADO", "N/D"):
            agent = ""
        carrier = (s.carrier_name or "").strip().upper()
        if carrier in ("NAN", "NONE", "NO DECLARADO", "N/D"):
            carrier = ""

        orig_city = _clean_mojibake(s.real_origin_city or s.origin_str or ("ARGENTINA" if fuente == "IMPO" else "CHILE")).strip().upper()
        dest_city = _clean_mojibake(s.real_destination_city or s.destination_str or ("SANTIAGO" if fuente == "IMPO" else "ARGENTINA")).strip().upper()
        orig_country = (getattr(s, "origin_country", None) or ("Argentina" if fuente == "IMPO" else "Chile")).strip()
        dest_country = (getattr(s, "destination_country", None) or ("Chile" if fuente == "IMPO" else "Argentina")).strip()
        incoterm = normalize_incoterm_code(s.incoterm)

        # Unit prices (clean sanity bounds to avoid customs decimal typos)
        fob_kg = 0.0
        cif_kg = 0.0
        if kg >= 100.0 and fob >= 50.0:
            u_fob = fob / kg
            if 0.02 <= u_fob <= 250.0:
                fob_kg = u_fob
                cif_kg = cif / kg if cif >= fob else (fob + freight) / kg

        corridor_str = f"{orig_country} → {dest_country}"
        search_blob = " ".join([
            (p.name or "").lower(),
            (p.trade_name or "").lower(),
            (p.tax_id or "").lower(),
            cat.lower(),
            prod.lower(),
            brand.lower(),
            variety.lower(),
            sach.lower(),
            carrier.lower(),
            agent.lower(),
            orig_city.lower(),
            dest_city.lower(),
            orig_country.lower(),
            dest_country.lower(),
        ])

        rows.append({
            "prospect_id": p.id,
            "prospect_name": p.name,
            "trade_name": p.trade_name or "",
            "tax_id": p.tax_id or "—",
            "status": p.status.value if hasattr(p.status, "value") else str(p.status or "PROSPECT"),
            "fuente": fuente,
            "date": s.shipment_date,
            "month": s.shipment_date.strftime("%Y-%m") if s.shipment_date else "",
            "category": cat,
            "vertical": vert,
            "product": prod,
            "brand": brand,
            "variety": variety,
            "sach": sach,
            "fob": fob,
            "cif": cif,
            "freight": freight,
            "insurance": insurance,
            "adv_usd": adv_usd,
            "adv_pct": adv_pct,
            "has_aladi": has_aladi,
            "aladi": aladi,
            "payment": payment,
            "cargo": cargo,
            "equipment": equip,
            "stowage": (s.stowage_type or "").strip(),
            "kg": kg,
            "is_ftl": is_ftl,
            "trucks": trucks,
            "fpt": fpt,
            "fob_kg": fob_kg,
            "cif_kg": cif_kg,
            "incoterm": incoterm,
            "carrier": carrier,
            "agent": agent,
            "orig_city": orig_city,
            "dest_city": dest_city,
            "border": (s.border_crossing or "").strip().upper(),
            "orig_country": orig_country,
            "dest_country": dest_country,
            "corridor": corridor_str,
            "search": search_blob,
        })

    _WS_ROWS_CACHE = rows
    _WS_CACHE_TIME = now
    _WS_INGEST_VER = latest_ver
    return _WS_ROWS_CACHE


def _parse_float(val: Optional[str]) -> Optional[float]:
    if val is None or str(val).strip() == "":
        return None
    try:
        v = float(str(val).strip().replace(",", "."))
        return v if v > 0 else None
    except (ValueError, TypeError):
        return None


def _build_map_payload(name: str, fuente: str, orig: str, dest: str) -> str:
    o_coords = get_coords(orig) or (-31.417, -64.183)
    d_coords = get_coords(dest) or (-33.459, -70.648)
    import json
    payload = {
        "name": name,
        "fuente": fuente,
        "origin_str": orig,
        "destination_str": dest,
        "origin_lat": o_coords[0],
        "origin_lon": o_coords[1],
        "dest_lat": d_coords[0],
        "dest_lon": d_coords[1],
    }
    return quote(json.dumps(payload, ensure_ascii=False))


def _filter_base_rows(
    rows: List[Dict[str, Any]],
    fuente: str = "TODAS",
    category: str = "TODAS",
    corridor: str = "TODOS",
    origin_country: str = "TODOS",
    destination_country: str = "TODOS",
    q: str = "",
    brand: str = "",
    sach: str = "",
    equipment: str = "TODOS",
    default_vertical: Optional[str] = None,
) -> List[Dict[str, Any]]:
    f_up = (fuente or "TODAS").upper().strip()
    cat_clean = (category or "TODAS").strip()
    corr_clean = (corridor or "TODOS").strip()
    orig_c_clean = (origin_country or "TODOS").strip()
    dest_c_clean = (destination_country or "TODOS").strip()
    q_low = (q or "").strip().lower()
    b_up = (brand or "").strip().upper()
    s_clean = (sach or "").strip()
    eq_up = (equipment or "TODOS").upper().strip()

    # Apply product's natural vertical only when no explicit category, corridor/country or search narrows it down
    apply_default_vert = bool(
        default_vertical
        and cat_clean in ("", "TODAS")
        and corr_clean in ("", "TODOS")
        and orig_c_clean in ("", "TODOS")
        and dest_c_clean in ("", "TODOS")
        and not q_low
        and not b_up
        and not s_clean
    )

    out: List[Dict[str, Any]] = []
    for r in rows:
        if f_up in ("IMPO", "EXPO") and r["fuente"] != f_up:
            continue
        if corr_clean and corr_clean.upper() != "TODOS":
            if r["corridor"].lower() != corr_clean.lower():
                continue
        if orig_c_clean and orig_c_clean.upper() != "TODOS":
            if r["orig_country"].lower() != orig_c_clean.lower():
                continue
        if dest_c_clean and dest_c_clean.upper() != "TODOS":
            if r["dest_country"].lower() != dest_c_clean.lower():
                continue
        if cat_clean and cat_clean != "TODAS":
            if r["category"].lower() != cat_clean.lower():
                continue
        elif apply_default_vert:
            if r["vertical"] != default_vertical:
                continue
        if eq_up in ("SECO", "FRIO", "IMO"):
            if r["equipment"] != eq_up:
                continue
        if b_up and r["brand"] != b_up:
            continue
        if s_clean and not r["sach"].startswith(s_clean):
            continue
        if q_low and q_low not in r["search"]:
            continue
        out.append(r)
    return out


# =============================================================================
# 1. CROSSTRADE MARKET — Exportadores, Alimentos, Agro, Precios FOB/kg & Marcas
# =============================================================================
async def build_market_workspace(
    db: AsyncSession,
    *,
    objective: str = "captar_compradores",
    category: str = "TODAS",
    corridor: str = "TODOS",
    origin_country: str = "TODOS",
    destination_country: str = "TODOS",
    q: str = "",
    brand: str = "",
    fuente: str = "TODAS",
    target_price: Optional[str] = None,
    sort_by: str = "fob_desc",
    client_name: str = "",
    page: int = 1,
    per_page: int = 35,
) -> Dict[str, Any]:
    all_rows = await _load_workspace_rows(db)
    target_val = _parse_float(target_price)

    corridor_counts: Counter = Counter()
    orig_c_counts: Counter = Counter()
    dest_c_counts: Counter = Counter()
    # All categories for selector (V1 prioritized at top)
    cat_fob: Counter = Counter()
    for r in all_rows:
        cat_fob[r["category"]] += r["fob"]
        corridor_counts[r["corridor"]] += 1
        orig_c_counts[r["orig_country"]] += 1
        dest_c_counts[r["dest_country"]] += 1
    all_categories = sorted(
        cat_fob.keys(),
        key=lambda c: (0 if c in VERTICAL_1_ALIMENTOS_CATEGORIES else 1, -cat_fob[c]),
    )
    all_corridors = [c for c, _ in corridor_counts.most_common()]
    all_orig_countries = [c for c, _ in orig_c_counts.most_common()]
    all_dest_countries = [c for c, _ in dest_c_counts.most_common()]

    filtered = _filter_base_rows(
        all_rows,
        fuente=fuente,
        category=category,
        corridor=corridor,
        origin_country=origin_country,
        destination_country=destination_country,
        q=q,
        brand=brand,
        default_vertical="V1_ALIMENTOS",
    )

    # Global niche KPIs & top brands ribbon
    niche_fob_kg: List[float] = []
    niche_cif_kg: List[float] = []
    total_fob = 0.0
    total_kg = 0.0
    brand_stats: Dict[str, Dict[str, Any]] = {}
    by_prospect: Dict[int, Dict[str, Any]] = {}

    for r in filtered:
        total_fob += r["fob"]
        total_kg += r["kg"]
        if r["fob_kg"] > 0:
            niche_fob_kg.append(r["fob_kg"])
            niche_cif_kg.append(r["cif_kg"])

        if r["brand"]:
            bs = brand_stats.setdefault(r["brand"], {
                "name": r["brand"],
                "fob": 0.0,
                "kg": 0.0,
                "ops": 0,
                "fob_kg_samples": [],
            })
            bs["fob"] += r["fob"]
            bs["kg"] += r["kg"]
            bs["ops"] += 1
            if r["fob_kg"] > 0:
                bs["fob_kg_samples"].append(r["fob_kg"])

        pa = by_prospect.setdefault(r["prospect_id"], {
            "id": r["prospect_id"],
            "name": r["prospect_name"],
            "trade_name": r["trade_name"],
            "tax_id": r["tax_id"],
            "status": r["status"],
            "fuentes": Counter(),
            "categories": Counter(),
            "products": Counter(),
            "brands": Counter(),
            "brand_prices": defaultdict(list),
            "varieties": Counter(),
            "sachs": Counter(),
            "payments": Counter(),
            "incoterms": Counter(),
            "carriers": Counter(),
            "agents": Counter(),
            "orig_countries": Counter(),
            "dest_countries": Counter(),
            "origins": Counter(),
            "dests": Counter(),
            "months": set(),
            "ops": 0,
            "fob": 0.0,
            "cif": 0.0,
            "freight": 0.0,
            "kg": 0.0,
            "fob_kg_samples": [],
            "cif_kg_samples": [],
            "last_date": None,
        })
        pa["ops"] += 1
        pa["fob"] += r["fob"]
        pa["cif"] += r["cif"]
        pa["freight"] += r["freight"]
        pa["kg"] += r["kg"]
        pa["fuentes"][r["fuente"]] += 1
        pa["orig_countries"][r["orig_country"]] += 1
        pa["dest_countries"][r["dest_country"]] += 1
        pa["categories"][r["category"]] += 1
        if r["product"] not in ("MERCADERIA GENERAL", "MERCADERÍA GENERAL"):
            pa["products"][r["product"]] += 1
        if r["brand"]:
            pa["brands"][r["brand"]] += 1
            if r["fob_kg"] > 0:
                pa["brand_prices"][r["brand"]].append(r["fob_kg"])
        if r["variety"]:
            pa["varieties"][r["variety"]] += 1
        if r["sach"]:
            pa["sachs"][r["sach"]] += 1
        if r["payment"]:
            pa["payments"][r["payment"]] += 1
        if r["incoterm"]:
            pa["incoterms"][r["incoterm"]] += 1
        if r["carrier"]:
            pa["carriers"][r["carrier"]] += 1
        if r["agent"]:
            pa["agents"][r["agent"]] += 1
        pa["origins"][r["orig_city"]] += 1
        pa["dests"][r["dest_city"]] += 1
        if r["month"]:
            pa["months"].add(r["month"])
        if r["fob_kg"] > 0:
            pa["fob_kg_samples"].append(r["fob_kg"])
            pa["cif_kg_samples"].append(r["cif_kg"])
        if r["date"] and (pa["last_date"] is None or r["date"] > pa["last_date"]):
            pa["last_date"] = r["date"]

    niche_fob_kg.sort()
    niche_cif_kg.sort()
    niche_med_fob = _percentile(niche_fob_kg, 0.5)
    niche_p25_fob = _percentile(niche_fob_kg, 0.25)
    niche_p75_fob = _percentile(niche_fob_kg, 0.75)
    niche_med_cif = _percentile(niche_cif_kg, 0.5)

    # Build top brands ribbon
    top_brands = []
    for bs in sorted(brand_stats.values(), key=lambda x: x["fob"], reverse=True)[:10]:
        med = _median(bs["fob_kg_samples"])
        top_brands.append({
            "name": bs["name"],
            "fob_str": fmt_usd_compact(bs["fob"]),
            "tons_str": fmt_int_es(bs["kg"] / 1000.0),
            "med_fob_kg": round(med, 2),
            "med_fob_kg_str": f"USD {fmt_dec_es(med, 2)}/kg" if med > 0 else "—",
            "ops": bs["ops"],
            "active": bs["name"] == (brand or "").strip().upper(),
        })

    # Finalize company rows
    items: List[Dict[str, Any]] = []
    above_target_count = 0

    for pa in by_prospect.values():
        f_samples = sorted(pa["fob_kg_samples"])
        c_samples = sorted(pa["cif_kg_samples"])
        med_fob = _percentile(f_samples, 0.5)
        p25_fob = _percentile(f_samples, 0.25)
        p75_fob = _percentile(f_samples, 0.75)
        med_cif = _percentile(c_samples, 0.5)

        delta_pct = None
        delta_cls = ""
        delta_label = ""
        if target_val and med_fob > 0:
            delta_pct = round(((med_fob - target_val) / target_val) * 100.0, 1)
            if delta_pct >= 5.0:
                above_target_count += 1
                delta_cls = "ct-delta-pos"
                delta_label = f"+{fmt_dec_es(delta_pct, 1)}% sobre tu precio · Margen alto"
            elif delta_pct >= -5.0:
                above_target_count += 1
                delta_cls = "ct-delta-eq"
                delta_label = f"{'+' if delta_pct > 0 else ''}{fmt_dec_es(delta_pct, 1)}% en línea con mercado"
            else:
                delta_cls = "ct-delta-neg"
                delta_label = f"{fmt_dec_es(delta_pct, 1)}% por debajo de tu precio"

        top_fuente = pa["fuentes"].most_common(1)[0][0]
        top_cat = pa["categories"].most_common(1)[0][0]
        top_prod = pa["products"].most_common(1)[0][0] if pa["products"] else top_cat.upper()
        top_orig = pa["origins"].most_common(1)[0][0]
        top_dest = pa["dests"].most_common(1)[0][0]
        top_pay = pa["payments"].most_common(1)[0][0] if pa["payments"] else "No declarado (Aduana destino)"
        top_inc = pa["incoterms"].most_common(1)[0][0] if pa["incoterms"] else "N/D"
        freight_pct = round((pa["freight"] / pa["fob"]) * 100.0, 1) if pa["fob"] > 0 and pa["freight"] > 0 else 0.0
        active_months = max(1, len(pa["months"]))
        tons = pa["kg"] / 1000.0

        brand_breakdown = []
        for b_name, cnt in pa["brands"].most_common(5):
            b_med = _median(pa["brand_prices"].get(b_name, []))
            brand_breakdown.append({
                "name": b_name,
                "ops": cnt,
                "med_fob_kg_str": f"USD {fmt_dec_es(b_med, 2)}/kg" if b_med > 0 else "—",
            })

        # Bar positioning for visual price band (relative to niche P25..P75)
        band_min_ref = max(0.01, niche_p25_fob * 0.5) if niche_p25_fob > 0 else 0.1
        band_max_ref = max(band_min_ref + 0.5, niche_p75_fob * 1.6) if niche_p75_fob > 0 else 5.0
        pos_pct = max(4, min(96, int(((med_fob - band_min_ref) / (band_max_ref - band_min_ref)) * 100))) if med_fob > 0 else 0

        top_orig_c = pa["orig_countries"].most_common(1)[0][0] if pa["orig_countries"] else "Argentina"
        top_dest_c = pa["dest_countries"].most_common(1)[0][0] if pa["dest_countries"] else "Chile"
        f_orig = COUNTRY_FLAGS.get(top_orig_c, "🌎")
        f_dest = COUNTRY_FLAGS.get(top_dest_c, "🌎")

        items.append({
            "id": pa["id"],
            "name": pa["name"],
            "trade_name": pa["trade_name"],
            "tax_id": pa["tax_id"],
            "fuente": top_fuente,
            "origin_country": top_orig_c,
            "destination_country": top_dest_c,
            "corridor_badge": f"{f_orig}→{f_dest} {top_orig_c} → {top_dest_c}",
            "role_badge": f"{f_dest} Importador {top_dest_c}" if top_fuente == "IMPO" else f"{f_orig} Exportador {top_orig_c}",
            "category": top_cat,
            "primary_product": top_prod,
            "top_products": [x[0] for x in pa["products"].most_common(4)],
            "top_brands": [x[0] for x in pa["brands"].most_common(3)],
            "brand_breakdown": brand_breakdown,
            "top_varieties": [x[0] for x in pa["varieties"].most_common(3)],
            "top_sachs": [x[0] for x in pa["sachs"].most_common(4)],
            "ops": pa["ops"],
            "ops_per_month": round(pa["ops"] / active_months, 1),
            "fob": pa["fob"],
            "fob_str": fmt_usd_compact(pa["fob"]),
            "tons": tons,
            "tons_str": fmt_int_es(tons),
            "med_fob_kg": round(med_fob, 2),
            "med_fob_kg_str": f"USD {fmt_dec_es(med_fob, 2)}" if med_fob > 0 else "—",
            "min_fob_kg_str": f"{fmt_dec_es(p25_fob, 2)}" if p25_fob > 0 else "—",
            "max_fob_kg_str": f"{fmt_dec_es(p75_fob, 2)}" if p75_fob > 0 else "—",
            "med_cif_kg_str": f"USD {fmt_dec_es(med_cif, 2)}/kg CIF" if med_cif > 0 else "CIF N/D",
            "band_pos_pct": pos_pct,
            "delta_pct": delta_pct,
            "delta_cls": delta_cls,
            "delta_label": delta_label,
            "payment": top_pay,
            "incoterm": top_inc,
            "freight_pct": freight_pct,
            "freight_str": fmt_usd_compact(pa["freight"]),
            "top_carriers": [x[0] for x in pa["carriers"].most_common(4)],
            "top_agents": [x[0] for x in pa["agents"].most_common(3)],
            "origin": top_orig,
            "dest": top_dest,
            "last_date_obj": pa["last_date"],
            "last_date": pa["last_date"].strftime("%d/%m/%Y") if pa["last_date"] else "—",
            "web_url": f"https://www.google.com/search?q={quote(pa['name'] + ' ' + top_cat + ' contacto compras')}",
            "gmaps_url": f"https://www.google.com/maps/search/?api=1&query={quote(pa['name'] + ' ' + top_dest)}",
            "map_payload": _build_map_payload(pa["name"], top_fuente, top_orig, top_dest),
        })

    # Sort according to objective or explicit sort
    if sort_by == "price_desc" or (sort_by == "fob_desc" and objective == "espiar_precios" and target_val):
        items.sort(key=lambda x: (x["med_fob_kg"], x["fob"]), reverse=True)
    elif sort_by == "price_asc":
        items.sort(key=lambda x: (x["med_fob_kg"] if x["med_fob_kg"] > 0 else 999999, -x["fob"]))
    elif sort_by == "tons_desc":
        items.sort(key=lambda x: x["tons"], reverse=True)
    elif sort_by == "recent":
        items.sort(key=lambda x: (x["last_date_obj"].toordinal() if x["last_date_obj"] else 0, x["fob"]), reverse=True)
    else:
        items.sort(key=lambda x: x["fob"], reverse=True)

    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / per_page))
    page = max(1, min(page, total_pages))
    paged_items = items[(page - 1) * per_page : page * per_page]

    objective_labels = {
        "captar_compradores": "Captar Compradores en Destino",
        "espiar_precios": "Espiar Precios y Marcas (USD/kg)",
        "condiciones_pago": "Analizar Plazos de Pago y Fletes",
    }

    return {
        "product": "market",
        "product_title": "CrossTrade Market",
        "objective": objective,
        "objective_label": objective_labels.get(objective, "Inteligencia de Mercado & Precios"),
        "client_name": client_name,
        "rows": paged_items,
        "total_items": total_items,
        "page": page,
        "total_pages": total_pages,
        "top_brands": top_brands,
        "categories": all_categories,
        "corridors": all_corridors,
        "origin_countries": all_orig_countries,
        "destination_countries": all_dest_countries,
        "filters": {
            "category": category or "TODAS",
            "corridor": corridor or "TODOS",
            "origin_country": origin_country or "TODOS",
            "destination_country": destination_country or "TODOS",
            "q": q or "",
            "brand": brand or "",
            "fuente": fuente or "TODAS",
            "target_price": target_price or "",
            "target_val": target_val,
            "sort_by": sort_by,
        },
        "kpis": {
            "total_fob_str": fmt_usd_compact(total_fob),
            "total_ops_str": fmt_int_es(len(filtered)),
            "med_fob_kg_str": f"USD {fmt_dec_es(niche_med_fob, 2)}/kg" if niche_med_fob > 0 else "—",
            "range_fob_kg_str": f"P25: USD {fmt_dec_es(niche_p25_fob, 2)} · P75: USD {fmt_dec_es(niche_p75_fob, 2)}" if niche_p75_fob > 0 else "Sin rango unitario",
            "med_cif_kg_str": f"CIF Med: USD {fmt_dec_es(niche_med_cif, 2)}/kg" if niche_med_cif > 0 else "",
            "total_companies_str": fmt_int_es(total_items),
            "total_tons_str": f"{fmt_int_es(total_kg / 1000.0)} tn",
            "brands_count_str": fmt_int_es(len(brand_stats)),
            "above_target_count": above_target_count,
            "target_val_str": f"USD {fmt_dec_es(target_val, 2)}/kg" if target_val else "",
        },
    }


# =============================================================================
# 2. CROSSTRADE SUPPLY — Importadores, Minería, Químicos, Costos CIF/tn & ALADI
# =============================================================================
async def build_supply_workspace(
    db: AsyncSession,
    *,
    objective: str = "bajar_costos",
    category: str = "TODAS",
    corridor: str = "TODOS",
    origin_country: str = "TODOS",
    destination_country: str = "TODOS",
    q: str = "",
    sach: str = "",
    fuente: str = "TODAS",
    equipment: str = "TODOS",
    aladi_filter: str = "TODOS",
    target_price: Optional[str] = None,
    sort_by: str = "cif_desc",
    client_name: str = "",
    page: int = 1,
    per_page: int = 35,
) -> Dict[str, Any]:
    all_rows = await _load_workspace_rows(db)
    target_val = _parse_float(target_price)  # USD / ton CIF

    corridor_counts: Counter = Counter()
    orig_c_counts: Counter = Counter()
    dest_c_counts: Counter = Counter()
    cat_fob: Counter = Counter()
    for r in all_rows:
        cat_fob[r["category"]] += r["fob"]
        corridor_counts[r["corridor"]] += 1
        orig_c_counts[r["orig_country"]] += 1
        dest_c_counts[r["dest_country"]] += 1
    all_categories = sorted(
        cat_fob.keys(),
        key=lambda c: (0 if c in VERTICAL_2_INDUSTRIA_CATEGORIES else 1, -cat_fob[c]),
    )
    all_corridors = [c for c, _ in corridor_counts.most_common()]
    all_orig_countries = [c for c, _ in orig_c_counts.most_common()]
    all_dest_countries = [c for c, _ in dest_c_counts.most_common()]

    filtered = _filter_base_rows(
        all_rows,
        fuente=fuente,
        category=category,
        corridor=corridor,
        origin_country=origin_country,
        destination_country=destination_country,
        q=q,
        sach=sach,
        equipment=equipment,
        default_vertical="V2_INDUSTRIA",
    )

    if aladi_filter == "CON_ALADI":
        filtered = [r for r in filtered if r["has_aladi"]]
    elif aladi_filter == "CON_ARANCEL":
        filtered = [r for r in filtered if r["adv_usd"] > 0]

    niche_cif_tn: List[float] = []
    niche_fob_tn: List[float] = []
    total_cif = 0.0
    total_kg = 0.0
    aladi_ops = 0
    adv_paid_ops = 0
    sach_stats: Dict[str, Dict[str, Any]] = {}
    by_prospect: Dict[int, Dict[str, Any]] = {}

    for r in filtered:
        total_cif += r["cif"]
        total_kg += r["kg"]
        if r["has_aladi"]:
            aladi_ops += 1
        if r["adv_usd"] > 0:
            adv_paid_ops += 1

        cif_tn = r["cif_kg"] * 1000.0 if r["cif_kg"] > 0 else 0.0
        fob_tn = r["fob_kg"] * 1000.0 if r["fob_kg"] > 0 else 0.0
        if cif_tn > 0:
            niche_cif_tn.append(cif_tn)
            niche_fob_tn.append(fob_tn)

        if r["sach"]:
            ss = sach_stats.setdefault(r["sach"], {
                "code": r["sach"],
                "cif": 0.0,
                "ops": 0,
                "aladi_ops": 0,
                "cif_tn_samples": [],
                "products": Counter(),
            })
            ss["cif"] += r["cif"]
            ss["ops"] += 1
            if r["has_aladi"]:
                ss["aladi_ops"] += 1
            if cif_tn > 0:
                ss["cif_tn_samples"].append(cif_tn)
            ss["products"][r["product"]] += 1

        pa = by_prospect.setdefault(r["prospect_id"], {
            "id": r["prospect_id"],
            "name": r["prospect_name"],
            "trade_name": r["trade_name"],
            "tax_id": r["tax_id"],
            "fuentes": Counter(),
            "orig_countries": Counter(),
            "dest_countries": Counter(),
            "categories": Counter(),
            "products": Counter(),
            "brands": Counter(),
            "sachs": Counter(),
            "sach_prices": defaultdict(list),
            "sach_products": {},
            "cargos": Counter(),
            "equips": Counter(),
            "carriers": Counter(),
            "agents": Counter(),
            "orig_countries": Counter(),
            "dest_countries": Counter(),
            "origins": Counter(),
            "dests": Counter(),
            "ops": 0,
            "aladi_ops": 0,
            "adv_usd": 0.0,
            "adv_pcts": [],
            "fob": 0.0,
            "cif": 0.0,
            "freight": 0.0,
            "insurance": 0.0,
            "kg": 0.0,
            "cif_tn_samples": [],
            "fob_tn_samples": [],
            "last_date": None,
        })
        pa["ops"] += 1
        pa["fob"] += r["fob"]
        pa["cif"] += r["cif"]
        pa["freight"] += r["freight"]
        pa["insurance"] += r["insurance"]
        pa["adv_usd"] += r["adv_usd"]
        if r["adv_pct"] > 0:
            pa["adv_pcts"].append(r["adv_pct"])
        if r["has_aladi"]:
            pa["aladi_ops"] += 1
        pa["kg"] += r["kg"]
        pa["fuentes"][r["fuente"]] += 1
        pa["orig_countries"][r["orig_country"]] += 1
        pa["dest_countries"][r["dest_country"]] += 1
        pa["categories"][r["category"]] += 1
        if r["product"] not in ("MERCADERIA GENERAL", "MERCADERÍA GENERAL"):
            pa["products"][r["product"]] += 1
        if r["brand"]:
            pa["brands"][r["brand"]] += 1
        if r["sach"]:
            pa["sachs"][r["sach"]] += 1
            pa["sach_products"].setdefault(r["sach"], r["product"])
            if cif_tn > 0:
                pa["sach_prices"][r["sach"]].append(cif_tn)
        pa["cargos"][r["cargo"]] += 1
        pa["equips"][r["equipment"]] += 1
        if r["carrier"]:
            pa["carriers"][r["carrier"]] += 1
        if r["agent"]:
            pa["agents"][r["agent"]] += 1
        pa["origins"][r["orig_city"]] += 1
        pa["dests"][r["dest_city"]] += 1
        if cif_tn > 0:
            pa["cif_tn_samples"].append(cif_tn)
            pa["fob_tn_samples"].append(fob_tn)
        if r["date"] and (pa["last_date"] is None or r["date"] > pa["last_date"]):
            pa["last_date"] = r["date"]

    niche_cif_tn.sort()
    niche_fob_tn.sort()
    med_cif_tn = _percentile(niche_cif_tn, 0.5)
    p25_cif_tn = _percentile(niche_cif_tn, 0.25)
    p75_cif_tn = _percentile(niche_cif_tn, 0.75)
    med_fob_tn = _percentile(niche_fob_tn, 0.5)

    top_sachs = []
    for ss in sorted(sach_stats.values(), key=lambda x: x["cif"], reverse=True)[:10]:
        s_med = _median(ss["cif_tn_samples"])
        s_aladi_pct = round((ss["aladi_ops"] / max(1, ss["ops"])) * 100)
        s_prod = ss["products"].most_common(1)[0][0] if ss["products"] else ""
        top_sachs.append({
            "code": ss["code"],
            "product": s_prod[:30],
            "med_cif_tn_str": f"USD {fmt_int_es(s_med)}/tn" if s_med > 0 else "—",
            "aladi_pct": s_aladi_pct,
            "ops": ss["ops"],
            "active": ss["code"] == (sach or "").strip(),
        })

    items: List[Dict[str, Any]] = []
    cheaper_count = 0
    best_saving_per_tn = 0.0

    for pa in by_prospect.values():
        med_cif = _median(pa["cif_tn_samples"])
        med_fob = _median(pa["fob_tn_samples"])
        tons = pa["kg"] / 1000.0
        aladi_pct = round((pa["aladi_ops"] / max(1, pa["ops"])) * 100)
        avg_adv_pct = round(sum(pa["adv_pcts"]) / len(pa["adv_pcts"]), 1) if pa["adv_pcts"] else 0.0

        # Landed cost structure %
        landed_total = max(1.0, pa["fob"] + pa["freight"] + pa["insurance"] + pa["adv_usd"])
        fob_share = round((pa["fob"] / landed_total) * 100.0, 1)
        freight_share = round((pa["freight"] / landed_total) * 100.0, 1)
        ins_share = round((pa["insurance"] / landed_total) * 100.0, 1)
        adv_share = round((pa["adv_usd"] / landed_total) * 100.0, 1)

        delta_usd = None
        delta_pct = None
        delta_cls = ""
        delta_label = ""
        if target_val and med_cif > 0:
            delta_usd = round(med_cif - target_val, 0)
            delta_pct = round(((med_cif - target_val) / target_val) * 100.0, 1)
            if delta_usd <= -10:
                cheaper_count += 1
                best_saving_per_tn = max(best_saving_per_tn, abs(delta_usd))
                delta_cls = "ct-delta-pos"
                delta_label = f"-USD {fmt_int_es(abs(delta_usd))}/tn ({fmt_dec_es(delta_pct, 1)}%) más barato"
            elif delta_usd <= target_val * 0.05:
                delta_cls = "ct-delta-eq"
                delta_label = "En línea con tu costo actual"
            else:
                delta_cls = "ct-delta-neg"
                delta_label = f"+USD {fmt_int_es(delta_usd)}/tn por encima"

        top_fuente = pa["fuentes"].most_common(1)[0][0]
        top_cat = pa["categories"].most_common(1)[0][0]
        top_prod = pa["products"].most_common(1)[0][0] if pa["products"] else top_cat.upper()
        top_sach = pa["sachs"].most_common(1)[0][0] if pa["sachs"] else "—"
        top_cargo = pa["cargos"].most_common(1)[0][0]
        top_equip = pa["equips"].most_common(1)[0][0]
        top_orig = pa["origins"].most_common(1)[0][0]
        top_dest = pa["dests"].most_common(1)[0][0]

        sach_breakdown = []
        for s_code, s_cnt in pa["sachs"].most_common(5):
            s_m = _median(pa["sach_prices"].get(s_code, []))
            sach_breakdown.append({
                "code": s_code,
                "product": pa["sach_products"].get(s_code, "")[:42],
                "ops": s_cnt,
                "med_cif_tn_str": f"USD {fmt_int_es(s_m)}/tn" if s_m > 0 else "—",
            })

        top_orig_c = pa["orig_countries"].most_common(1)[0][0] if pa.get("orig_countries") else "Argentina"
        top_dest_c = pa["dest_countries"].most_common(1)[0][0] if pa.get("dest_countries") else "Chile"
        f_orig = COUNTRY_FLAGS.get(top_orig_c, "🌎")
        f_dest = COUNTRY_FLAGS.get(top_dest_c, "🌎")

        items.append({
            "id": pa["id"],
            "name": pa["name"],
            "trade_name": pa["trade_name"],
            "tax_id": pa["tax_id"],
            "fuente": top_fuente,
            "corridor_badge": f"{f_orig}→{f_dest} {top_orig_c} → {top_dest_c}",
            "category": top_cat,
            "primary_product": top_prod,
            "primary_sach": top_sach,
            "sach_breakdown": sach_breakdown,
            "top_brands": [x[0] for x in pa["brands"].most_common(4)],
            "ops": pa["ops"],
            "tons": tons,
            "tons_str": fmt_int_es(tons),
            "cif": pa["cif"],
            "cif_str": fmt_usd_compact(pa["cif"]),
            "med_cif_tn": round(med_cif, 0),
            "med_cif_tn_str": f"USD {fmt_int_es(med_cif)}" if med_cif > 0 else "—",
            "med_fob_tn_str": f"FOB: USD {fmt_int_es(med_fob)}/tn" if med_fob > 0 else "FOB N/D",
            "freight_per_tn_str": f"Flete: USD {fmt_int_es(pa['freight'] / tons)}/tn" if tons > 0 and pa["freight"] > 0 else "",
            "delta_usd": delta_usd,
            "delta_cls": delta_cls,
            "delta_label": delta_label,
            "aladi_pct": aladi_pct,
            "adv_usd": pa["adv_usd"],
            "adv_usd_str": fmt_usd_compact(pa["adv_usd"]),
            "avg_adv_pct": avg_adv_pct,
            "fob_share": fob_share,
            "freight_share": freight_share,
            "ins_share": ins_share,
            "adv_share": adv_share,
            "cargo_type": top_cargo,
            "equipment": top_equip,
            "top_carriers": [x[0] for x in pa["carriers"].most_common(4)],
            "top_agents": [x[0] for x in pa["agents"].most_common(3)],
            "origin": top_orig,
            "dest": top_dest,
            "last_date_obj": pa["last_date"],
            "last_date": pa["last_date"].strftime("%d/%m/%Y") if pa["last_date"] else "—",
            "web_url": f"https://www.google.com/search?q={quote(pa['name'] + ' ' + top_cat + ' compras abastecimiento')}",
            "gmaps_url": f"https://www.google.com/maps/search/?api=1&query={quote(pa['name'] + ' ' + top_dest)}",
            "map_payload": _build_map_payload(pa["name"], top_fuente, top_orig, top_dest),
        })

    if sort_by == "cif_tn_asc" or (sort_by == "cif_desc" and objective == "bajar_costos" and target_val):
        items.sort(key=lambda x: (x["med_cif_tn"] if x["med_cif_tn"] > 0 else 9999999, -x["cif"]))
    elif sort_by == "cif_tn_desc":
        items.sort(key=lambda x: x["med_cif_tn"], reverse=True)
    elif sort_by == "adv_desc":
        items.sort(key=lambda x: (x["adv_usd"], x["cif"]), reverse=True)
    elif sort_by == "tons_desc":
        items.sort(key=lambda x: x["tons"], reverse=True)
    else:
        items.sort(key=lambda x: x["cif"], reverse=True)

    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / per_page))
    page = max(1, min(page, total_pages))
    paged_items = items[(page - 1) * per_page : page * per_page]

    objective_labels = {
        "bajar_costos": "Benchmark de Costos (USD/tn CIF)",
        "auditar_aladi": "Auditoría de Aranceles y ALADI 0%",
        "logistica_especial": "Transportistas IMO / Frío / Granel",
    }

    aladi_global_pct = round((aladi_ops / max(1, len(filtered))) * 100)

    return {
        "product": "supply",
        "product_title": "CrossTrade Supply",
        "objective": objective,
        "objective_label": objective_labels.get(objective, "Compras Industriales & Benchmark CIF"),
        "client_name": client_name,
        "rows": paged_items,
        "total_items": total_items,
        "page": page,
        "total_pages": total_pages,
        "top_sachs": top_sachs,
        "categories": all_categories,
        "corridors": all_corridors,
        "origin_countries": all_orig_countries,
        "destination_countries": all_dest_countries,
        "filters": {
            "category": category or "TODAS",
            "corridor": corridor or "TODOS",
            "origin_country": origin_country or "TODOS",
            "destination_country": destination_country or "TODOS",
            "q": q or "",
            "sach": sach or "",
            "fuente": fuente or "TODAS",
            "equipment": equipment or "TODOS",
            "aladi_filter": aladi_filter or "TODOS",
            "target_price": target_price or "",
            "target_val": target_val,
            "sort_by": sort_by,
        },
        "kpis": {
            "med_cif_tn_str": f"USD {fmt_int_es(med_cif_tn)}/tn" if med_cif_tn > 0 else "—",
            "med_fob_tn_str": f"FOB base: USD {fmt_int_es(med_fob_tn)}/tn" if med_fob_tn > 0 else "—",
            "spread_str": f"P25: USD {fmt_int_es(p25_cif_tn)} · P75: USD {fmt_int_es(p75_cif_tn)}/tn" if p75_cif_tn > 0 else "Sin rango unitario",
            "aladi_pct_str": f"{aladi_global_pct}%",
            "adv_paid_ops_str": fmt_int_es(adv_paid_ops),
            "total_companies_str": fmt_int_es(total_items),
            "total_cif_str": fmt_usd_compact(total_cif),
            "total_tons_str": f"{fmt_int_es(total_kg / 1000.0)} tn",
            "sach_count_str": fmt_int_es(len(sach_stats)),
            "cheaper_count": cheaper_count,
            "best_saving_str": f"-USD {fmt_int_es(best_saving_per_tn)}/tn" if best_saving_per_tn > 0 else "—",
            "target_val_str": f"USD {fmt_int_es(target_val)}/tn" if target_val else "",
        },
    }


# =============================================================================
# 3. CROSSTRADE FREIGHT — Transporte Internacional FTL, Frío, IMO & Retornos
# =============================================================================
async def build_freight_workspace(
    db: AsyncSession,
    *,
    objective: str = "dadores_ftl",
    category: str = "TODAS",
    corridor: str = "TODOS",
    origin_country: str = "TODOS",
    destination_country: str = "TODOS",
    q: str = "",
    fuente: str = "TODAS",
    equipment: str = "TODOS",
    payer_filter: str = "TODOS",
    lane: str = "",
    target_price: Optional[str] = None,
    sort_by: str = "trucks_desc",
    client_name: str = "",
    page: int = 1,
    per_page: int = 35,
) -> Dict[str, Any]:
    all_rows = await _load_workspace_rows(db)
    target_val = _parse_float(target_price)  # USD / truck

    corridor_counts: Counter = Counter()
    orig_c_counts: Counter = Counter()
    dest_c_counts: Counter = Counter()
    cat_trucks: Counter = Counter()
    for r in all_rows:
        if r["is_ftl"]:
            cat_trucks[r["category"]] += r["trucks"]
            corridor_counts[r["corridor"]] += r["trucks"]
            orig_c_counts[r["orig_country"]] += r["trucks"]
            dest_c_counts[r["dest_country"]] += r["trucks"]
    all_categories = [c for c, _ in cat_trucks.most_common()]
    all_corridors = [c for c, _ in corridor_counts.most_common()]
    all_orig_countries = [c for c, _ in orig_c_counts.most_common()]
    all_dest_countries = [c for c, _ in dest_c_counts.most_common()]

    # Only FTL road freight rows for CrossTrade Freight
    ftl_rows = [r for r in all_rows if r["is_ftl"] and r["trucks"] > 0]
    filtered = _filter_base_rows(
        ftl_rows,
        fuente=fuente,
        category=category,
        corridor=corridor,
        origin_country=origin_country,
        destination_country=destination_country,
        q=q,
        equipment=equipment,
        default_vertical=None,
    )

    if lane:
        lane_up = lane.strip().upper()
        filtered = [r for r in filtered if f"{r['orig_city']} → {r['dest_city']}" == lane_up]

    if payer_filter in ("COMPRADOR", "EXPORTADOR"):
        filtered = [
            r for r in filtered
            if _freight_payer_info(r["incoterm"], r["fuente"])["payer"] == payer_filter
        ]

    all_fpt: List[float] = []
    total_trucks = 0
    total_freight = 0.0
    backhaul_trucks = 0
    equip_trucks: Counter = Counter()
    lane_stats: Dict[str, Dict[str, Any]] = {}
    carrier_stats: Dict[str, Dict[str, Any]] = {}
    by_prospect: Dict[int, Dict[str, Any]] = {}

    _CARRIER_SKIP = {"", "-", "—", "N/D", "NO DECLARADO", "NO DISPONIBLE", "SIN INFORMACION", "SIN INFORMACIÓN", "DESCONOCIDO", "OTROS"}

    for r in filtered:
        total_trucks += r["trucks"]
        total_freight += r["freight"]
        if r["fuente"] == "EXPO":
            backhaul_trucks += r["trucks"]
        equip_trucks[r["equipment"]] += r["trucks"]
        if 350.0 <= r["fpt"] <= 15000.0:
            all_fpt.append(r["fpt"])

        lane_key = f"{r['orig_city']} → {r['dest_city']}"
        ls = lane_stats.setdefault(lane_key, {
            "lane": lane_key,
            "trucks": 0,
            "fpt_samples": [],
            "fuente": r["fuente"],
        })
        ls["trucks"] += r["trucks"]
        if 350.0 <= r["fpt"] <= 15000.0:
            ls["fpt_samples"].append(r["fpt"])

        c_name_clean = (r["carrier"] or "").strip()
        if c_name_clean and c_name_clean.upper() not in _CARRIER_SKIP:
            cs = carrier_stats.setdefault(c_name_clean, {
                "name": c_name_clean,
                "trucks": 0,
                "clients": set(),
                "fpt_samples": [],
            })
            cs["trucks"] += r["trucks"]
            cs["clients"].add(r["prospect_id"])
            if 350.0 <= r["fpt"] <= 15000.0:
                cs["fpt_samples"].append(r["fpt"])

        pa = by_prospect.setdefault(r["prospect_id"], {
            "id": r["prospect_id"],
            "name": r["prospect_name"],
            "trade_name": r["trade_name"],
            "tax_id": r["tax_id"],
            "fuentes": Counter(),
            "orig_countries": Counter(),
            "dest_countries": Counter(),
            "categories": Counter(),
            "products": Counter(),
            "equips": Counter(),
            "stowages": Counter(),
            "incoterms": Counter(),
            "lanes": Counter(),
            "lane_fpt": defaultdict(list),
            "borders": Counter(),
            "carriers": Counter(),
            "origins": Counter(),
            "dests": Counter(),
            "months": set(),
            "ops": 0,
            "trucks": 0,
            "freight": 0.0,
            "kg": 0.0,
            "fpt_samples": [],
            "last_date": None,
        })
        pa["ops"] += 1
        pa["trucks"] += r["trucks"]
        pa["freight"] += r["freight"]
        pa["kg"] += r["kg"]
        pa["fuentes"][r["fuente"]] += 1
        pa["orig_countries"][r["orig_country"]] += 1
        pa["dest_countries"][r["dest_country"]] += 1
        pa["categories"][r["category"]] += 1
        if r["product"] not in ("MERCADERIA GENERAL", "MERCADERÍA GENERAL"):
            pa["products"][r["product"]] += 1
        pa["equips"][r["equipment"]] += r["trucks"]
        if r["stowage"]:
            pa["stowages"][r["stowage"]] += 1
        if r["incoterm"]:
            pa["incoterms"][r["incoterm"]] += 1
        pa["lanes"][lane_key] += r["trucks"]
        if 350.0 <= r["fpt"] <= 15000.0:
            pa["fpt_samples"].append(r["fpt"])
            pa["lane_fpt"][lane_key].append(r["fpt"])
        if r["border"]:
            pa["borders"][r["border"]] += 1
        if r["carrier"]:
            pa["carriers"][r["carrier"]] += r["trucks"]
        pa["origins"][r["orig_city"]] += 1
        pa["dests"][r["dest_city"]] += 1
        if r["month"]:
            pa["months"].add(r["month"])
        if r["date"] and (pa["last_date"] is None or r["date"] > pa["last_date"]):
            pa["last_date"] = r["date"]

    all_fpt.sort()
    med_fpt = _percentile(all_fpt, 0.5)
    p25_fpt = _percentile(all_fpt, 0.25)
    p75_fpt = _percentile(all_fpt, 0.75)

    top_lanes = []
    for ls in sorted(lane_stats.values(), key=lambda x: x["trucks"], reverse=True)[:8]:
        l_med = _median(ls["fpt_samples"])
        top_lanes.append({
            "lane": ls["lane"],
            "trucks_str": fmt_int_es(ls["trucks"]),
            "med_fpt_str": f"USD {fmt_int_es(l_med)}/cam" if l_med > 0 else "—",
            "fuente": ls["fuente"],
            "active": ls["lane"] == (lane or "").strip().upper(),
        })

    q_clean_up = (q or "").strip().upper()
    top_carriers = []
    for cs in sorted(carrier_stats.values(), key=lambda x: (x["trucks"], len(x["clients"])), reverse=True)[:8]:
        c_med = _median(cs["fpt_samples"])
        top_carriers.append({
            "name": cs["name"],
            "trucks_str": fmt_int_es(cs["trucks"]),
            "clients_count": len(cs["clients"]),
            "med_fpt_str": f"USD {fmt_int_es(c_med)}/cam" if c_med > 0 else "—",
            "share_pct": round((cs["trucks"] / max(1, total_trucks)) * 100, 1),
            "active": bool(q_clean_up and q_clean_up == cs["name"].upper()),
        })

    items: List[Dict[str, Any]] = []
    competitive_count = 0

    for pa in by_prospect.values():
        f_sorted = sorted(pa["fpt_samples"])
        p_med = _percentile(f_sorted, 0.5)
        p_p25 = _percentile(f_sorted, 0.25)
        p_p75 = _percentile(f_sorted, 0.75)

        delta_usd = None
        delta_cls = ""
        delta_label = ""
        if target_val and p_med > 0:
            delta_usd = round(p_med - target_val, 0)
            if delta_usd >= 0:
                competitive_count += 1
                delta_cls = "ct-delta-pos"
                delta_label = f"+USD {fmt_int_es(delta_usd)}/cam sobre tu tarifa · Ganable"
            elif delta_usd >= -(target_val * 0.1):
                delta_cls = "ct-delta-eq"
                delta_label = f"-USD {fmt_int_es(abs(delta_usd))}/cam · Negociable"
            else:
                delta_cls = "ct-delta-neg"
                delta_label = f"-USD {fmt_int_es(abs(delta_usd))}/cam debajo de tu tarifa"

        top_fuente = pa["fuentes"].most_common(1)[0][0]
        top_cat = pa["categories"].most_common(1)[0][0]
        top_equip = pa["equips"].most_common(1)[0][0]
        top_inc = pa["incoterms"].most_common(1)[0][0] if pa["incoterms"] else "N/D"
        payer = _freight_payer_info(top_inc, top_fuente)
        top_orig = pa["origins"].most_common(1)[0][0]
        top_dest = pa["dests"].most_common(1)[0][0]
        top_border = pa["borders"].most_common(1)[0][0] if pa["borders"] else "—"
        active_months = max(1, len(pa["months"]))

        # Carrier share breakdown (100% carriers)
        total_c_trucks = sum(pa["carriers"].values()) or 1
        carrier_breakdown = [
            {
                "name": cname,
                "trucks": cnt,
                "share_pct": round((cnt / total_c_trucks) * 100),
            }
            for cname, cnt in pa["carriers"].most_common(8)
        ]

        lane_breakdown = []
        for l_name, l_cnt in pa["lanes"].most_common(5):
            lm = _median(pa["lane_fpt"].get(l_name, []))
            lane_breakdown.append({
                "lane": l_name,
                "trucks": l_cnt,
                "med_fpt_str": f"USD {fmt_int_es(lm)}/cam" if lm > 0 else "—",
            })

        top_orig_c = pa["orig_countries"].most_common(1)[0][0] if pa.get("orig_countries") else "Argentina"
        top_dest_c = pa["dest_countries"].most_common(1)[0][0] if pa.get("dest_countries") else "Chile"
        f_orig = COUNTRY_FLAGS.get(top_orig_c, "🌎")
        f_dest = COUNTRY_FLAGS.get(top_dest_c, "🌎")

        items.append({
            "id": pa["id"],
            "name": pa["name"],
            "trade_name": pa["trade_name"],
            "tax_id": pa["tax_id"],
            "fuente": top_fuente,
            "direction_badge": f"{f_orig}→{f_dest} {top_orig_c} → {top_dest_c}",
            "category": top_cat,
            "equipment": top_equip,
            "stowage": pa["stowages"].most_common(1)[0][0] if pa["stowages"] else "Estándar",
            "origin": top_orig,
            "dest": top_dest,
            "border": top_border,
            "payer": payer,
            "trucks": pa["trucks"],
            "trucks_str": fmt_int_es(pa["trucks"]),
            "trucks_per_month": round(pa["trucks"] / active_months, 1),
            "tons_str": fmt_int_es(pa["kg"] / 1000.0),
            "freight_total": pa["freight"],
            "freight_total_str": fmt_usd_compact(pa["freight"]),
            "med_fpt": round(p_med, 0),
            "med_fpt_str": f"USD {fmt_int_es(p_med)}" if p_med > 0 else "—",
            "range_fpt_str": f"USD {fmt_int_es(p_p25)} – {fmt_int_es(p_p75)}" if p_p75 > 0 else "—",
            "delta_usd": delta_usd,
            "delta_cls": delta_cls,
            "delta_label": delta_label,
            "carriers_count": len(pa["carriers"]),
            "carrier_breakdown": carrier_breakdown,
            "lane_breakdown": lane_breakdown,
            "last_date_obj": pa["last_date"],
            "last_date": pa["last_date"].strftime("%d/%m/%Y") if pa["last_date"] else "—",
            "web_url": f"https://www.google.com/search?q={quote(pa['name'] + ' logistica comercio exterior contacto')}",
            "gmaps_url": f"https://www.google.com/maps/search/?api=1&query={quote(pa['name'] + ' ' + top_dest)}",
            "map_payload": _build_map_payload(pa["name"], top_fuente, top_orig, top_dest),
        })

    if sort_by == "fpt_desc":
        items.sort(key=lambda x: (x["med_fpt"], x["trucks"]), reverse=True)
    elif sort_by == "trucks_desc" and target_val:
        # Prioriza dadores donde tu tarifa es ganable (flete >= target_val) ordenados por mayor volumen de camiones
        items.sort(
            key=lambda x: (
                1 if (x["med_fpt"] >= target_val) else 0,
                x["trucks"],
                x["med_fpt"],
            ),
            reverse=True,
        )
    elif sort_by == "freight_desc":
        items.sort(key=lambda x: x["freight_total"], reverse=True)
    elif sort_by == "recent":
        items.sort(key=lambda x: (x["last_date_obj"].toordinal() if x["last_date_obj"] else 0, x["trucks"]), reverse=True)
    else:
        items.sort(key=lambda x: (x["trucks"], x["freight_total"]), reverse=True)

    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / per_page))
    page = max(1, min(page, total_pages))
    paged_items = items[(page - 1) * per_page : page * per_page]

    objective_labels = {
        "abrir_mercado": "Abrir Nuevo Mercado & Auditar Competencia",
        "dadores_ftl": "Captar Dadores de Carga FTL",
        "retornos_backhaul": "Conseguir Cargas de Retorno (EXPO)",
        "cargas_especiales": "Flota Especializada (Frío / IMO)",
    }

    return {
        "product": "freight",
        "product_title": "CrossTrade Freight",
        "objective": objective,
        "objective_label": objective_labels.get(objective, "Radar Logístico & Tarifas FTL"),
        "client_name": client_name,
        "rows": paged_items,
        "total_items": total_items,
        "page": page,
        "total_pages": total_pages,
        "top_lanes": top_lanes,
        "top_carriers": top_carriers,
        "categories": all_categories,
        "corridors": all_corridors,
        "origin_countries": all_orig_countries,
        "destination_countries": all_dest_countries,
        "filters": {
            "category": category or "TODAS",
            "corridor": corridor or "TODOS",
            "origin_country": origin_country or "TODOS",
            "destination_country": destination_country or "TODOS",
            "q": q or "",
            "fuente": fuente or "TODAS",
            "equipment": equipment or "TODOS",
            "payer_filter": payer_filter or "TODOS",
            "lane": lane or "",
            "target_price": target_price or "",
            "target_val": target_val,
            "sort_by": sort_by,
        },
        "kpis": {
            "total_companies_str": fmt_int_es(total_items),
            "total_carriers_int": len(carrier_stats),
            "total_carriers_str": fmt_int_es(len(carrier_stats)),
            "total_trucks_str": fmt_int_es(total_trucks),
            "med_fpt_str": f"USD {fmt_int_es(med_fpt)}/cam" if med_fpt > 0 else "—",
            "range_fpt_str": f"P25: USD {fmt_int_es(p25_fpt)} · P75: USD {fmt_int_es(p75_fpt)}" if p75_fpt > 0 else "—",
            "total_freight_str": fmt_usd_compact(total_freight),
            "backhaul_trucks_str": fmt_int_es(backhaul_trucks),
            "frio_trucks_str": fmt_int_es(equip_trucks.get("FRIO", 0)),
            "imo_trucks_str": fmt_int_es(equip_trucks.get("IMO", 0)),
            "seco_trucks_str": fmt_int_es(equip_trucks.get("SECO", 0)),
            "competitive_count": competitive_count,
            "target_val_str": f"USD {fmt_int_es(target_val)}/cam" if target_val else "",
        },
    }


# =============================================================================
# 4. CROSSTRADE CORRIDOR ATLAS — MAPA INTERACTIVO DE RUTAS, PASOS & MERCADERÍAS
# =============================================================================
CORRIDOR_COLORS: Dict[str, str] = {
    "Argentina → Chile": "#0D9488",      # Petrol Teal
    "Chile → Argentina": "#D97706",      # Warm Amber
    "Argentina → Paraguay": "#2563EB",   # Cobalt Blue
    "Paraguay → Argentina": "#E11D48",   # Coral Rose
    "Argentina → Brasil": "#059669",     # Emerald
    "Brasil → Argentina": "#7C3AED",     # Royal Violet
    "Argentina → Uruguay": "#0284C7",    # Sky Blue
    "Uruguay → Argentina": "#EA580C",    # Burnt Orange
}


def _corridor_color(corridor: str) -> str:
    if corridor in CORRIDOR_COLORS:
        return CORRIDOR_COLORS[corridor]
    palette = ("#0D9488", "#2563EB", "#D97706", "#E11D48", "#059669", "#7C3AED")
    return palette[abs(hash(corridor)) % len(palette)]


def _normalize_map_city(city: str, country: str) -> str:
    """Normaliza prefijos redundantes ('CLP - SANTIAGO' -> 'SANTIAGO', 'BS.AS. CAPITAL' -> 'BUENOS AIRES') para agrupar nodos limpios en el mapa."""
    c = (city or "").strip().upper()
    if not c or c in ("NO DISPONIBLE", "DESCONOCIDO", "N/D", "NAN"):
        return (country or "ARGENTINA").upper()
    for pref in ("CLP - ", "CL - ", "AR - ", "PY - ", "BRA - ", "UY - "):
        if c.startswith(pref):
            c = c[len(pref):].strip()
    if "BS.AS" in c or c.startswith("BUENOS AIRES - ") or c == "OTROS ARGENTINA":
        return "BUENOS AIRES"
    if c.startswith("SANTA FE - ROSARIO"):
        return "ROSARIO"
    if c.startswith("CORDOBA - ") or c == "CÓRDOBA":
        return "CORDOBA"
    if c == "TUCUMÁN":
        return "TUCUMAN"
    if c == "BAHÍA BLANCA":
        return "BAHIA BLANCA"
    if c == "SAN NICOLÁS":
        return "SAN NICOLAS"
    if c == "PARANÁ":
        return "PARANA"
    if c == "NEUQUÉN":
        return "NEUQUEN"
    if c == "ENCARNACIÓN":
        return "ENCARNACION"
    if c == "ASUNCIÓN":
        return "ASUNCION"
    return c


async def build_map_routes_payload(
    db: AsyncSession,
    *,
    corridor: str = "TODOS",
    origin_country: str = "TODOS",
    destination_country: str = "TODOS",
    fuente: str = "TODAS",
    category: str = "TODAS",
    equipment: str = "TODOS",
    q: str = "",
    ftl_only: bool = False,
    allowed_countries: Optional[List[str]] = None,
    limit: int = 42,
) -> Dict[str, Any]:
    """
    Agrega rutas georreferenciadas reales (Origen → Paso Fronterizo → Destino) con volumen,
    flete mediano, top mercaderías con ícono/color y top empresas para el Mapa Interactivo Leaflet.
    """
    all_rows = await _load_workspace_rows(db)

    # Restricción multi-tenant por países habilitados (ej. Mercotruck)
    if allowed_countries:
        allowed_set = {c.strip().lower() for c in allowed_countries if c and c.strip()}
        scoped_rows = [
            r for r in all_rows
            if r["orig_country"].lower() in allowed_set and r["dest_country"].lower() in allowed_set
        ]
    else:
        scoped_rows = all_rows

    if ftl_only:
        scoped_rows = [r for r in scoped_rows if r["is_ftl"] and r["trucks"] > 0]

    # Catálogo completo de corredores disponibles para el selector de colores del mapa
    corr_summary_map: Dict[str, Dict[str, Any]] = {}
    for r in scoped_rows:
        ck = r["corridor"]
        cs = corr_summary_map.setdefault(ck, {
            "corridor": ck,
            "origin_country": r["orig_country"],
            "destination_country": r["dest_country"],
            "fuentes": Counter(),
            "color": _corridor_color(ck),
            "flag_label": format_corridor_badge(r["orig_country"], r["dest_country"]),
            "ops": 0,
            "trucks": 0,
            "fob": 0.0,
            "routes_set": set(),
        })
        cs["ops"] += 1
        cs["trucks"] += r["trucks"]
        cs["fob"] += r["fob"]
        cs["fuentes"][r["fuente"]] += 1

    filtered = _filter_base_rows(
        scoped_rows,
        fuente=fuente,
        category=category,
        corridor=corridor,
        origin_country=origin_country,
        destination_country=destination_country,
        q=q,
        equipment=equipment,
        default_vertical=None,
    )

    routes_agg: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    borders_agg: Dict[str, Dict[str, Any]] = {}
    global_cats: Counter = Counter()
    total_ops = 0
    total_trucks = 0
    total_fob = 0.0

    for r in filtered:
        total_ops += 1
        total_trucks += r["trucks"]
        total_fob += r["fob"]
        global_cats[r["category"]] += 1

        orig_c = r["orig_country"]
        dest_c = r["dest_country"]
        o_node = _normalize_map_city(r["orig_city"], orig_c)
        d_node = _normalize_map_city(r["dest_city"], dest_c)
        b_node = (r["border"] or ("CLORINDA / JOSÉ FALCÓN" if "Paraguay" in (orig_c, dest_c) else "LOS LIBERTADORES")).strip().upper()
        if "PINO HACHADO" in b_node:
            b_node = "PINO HACHADO"
        elif "SAMORE" in b_node or "SAMORÉ" in b_node:
            b_node = "CARDENAL SAMORE"
        elif "LIBERTADORES" in b_node:
            b_node = "LOS LIBERTADORES"

        r_key = (r["corridor"], o_node, d_node, b_node)
        if r["corridor"] in corr_summary_map:
            corr_summary_map[r["corridor"]]["routes_set"].add((o_node, d_node))

        ra = routes_agg.setdefault(r_key, {
            "corridor": r["corridor"],
            "origin_country": orig_c,
            "destination_country": dest_c,
            "fuentes": Counter(),
            "origin_city": o_node,
            "dest_city": d_node,
            "raw_origins": Counter(),
            "raw_dests": Counter(),
            "border_crossing": b_node,
            "ops": 0,
            "trucks": 0,
            "fob": 0.0,
            "kg": 0.0,
            "fpt_samples": [],
            "categories": Counter(),
            "products": Counter(),
            "brands": Counter(),
            "companies": Counter(),
            "equipments": Counter(),
        })
        ra["ops"] += 1
        ra["trucks"] += r["trucks"]
        ra["fob"] += r["fob"]
        ra["kg"] += r["kg"]
        ra["fuentes"][r["fuente"]] += 1
        ra["raw_origins"][r["orig_city"]] += 1
        ra["raw_dests"][r["dest_city"]] += 1
        if 350.0 <= r["fpt"] <= 15000.0:
            ra["fpt_samples"].append(r["fpt"])
        ra["categories"][r["category"]] += 1
        if r["product"] and r["product"] not in ("MERCADERIA GENERAL", "MERCADERÍA GENERAL"):
            ra["products"][r["product"]] += 1
        if r["brand"]:
            ra["brands"][r["brand"]] += 1
        ra["companies"][r["prospect_name"]] += 1
        ra["equipments"][r["equipment"]] += max(1, r["trucks"])

        ba = borders_agg.setdefault(b_node, {
            "name": b_node,
            "ops": 0,
            "trucks": 0,
            "fob": 0.0,
            "corridors": Counter(),
            "categories": Counter(),
        })
        ba["ops"] += 1
        ba["trucks"] += r["trucks"]
        ba["fob"] += r["fob"]
        ba["corridors"][r["corridor"]] += 1
        ba["categories"][r["category"]] += 1

    # Serializar rutas con coordenadas verificadas
    routes_out: List[Dict[str, Any]] = []
    sorted_routes = sorted(
        routes_agg.values(),
        key=lambda x: (x["trucks"] if ftl_only else x["ops"], x["fob"]),
        reverse=True,
    )

    def _valid_coords(c) -> Optional[Tuple[float, float]]:
        if c and len(c) == 2 and c[0] is not None and c[1] is not None:
            return (float(c[0]), float(c[1]))
        return None

    for idx_r, ra in enumerate(sorted_routes):
        o_coords = _valid_coords(get_coords(ra["origin_city"])) or _valid_coords(get_coords(ra["origin_country"]))
        d_coords = _valid_coords(get_coords(ra["dest_city"])) or _valid_coords(get_coords(ra["destination_country"]))
        if not o_coords or not d_coords:
            continue
        # Evitar arcos degenerados de 0 km si origen y destino colapsan al mismo punto
        if abs(o_coords[0] - d_coords[0]) < 0.03 and abs(o_coords[1] - d_coords[1]) < 0.03:
            continue

        b_coords = _valid_coords(get_border_coords(ra["border_crossing"]))
        med_fpt = _median(ra["fpt_samples"])
        top_fuente = ra["fuentes"].most_common(1)[0][0] if ra["fuentes"] else "IMPO"
        raw_o = ra["raw_origins"].most_common(1)[0][0]
        raw_d = ra["raw_dests"].most_common(1)[0][0]

        top_cats = []
        specific_cats = [(k, v) for k, v in ra["categories"].most_common() if k != "Otros"]
        ordered_cats = specific_cats[:3]
        if len(ordered_cats) < 3 and "Otros" in ra["categories"]:
            ordered_cats.append(("Otros", ra["categories"]["Otros"]))
        for c_name, c_cnt in ordered_cats:
            vis = get_category_visual(c_name)
            top_cats.append({
                "name": c_name,
                "icon": vis["icon"],
                "bg": vis["bg"],
                "fg": vis["fg"],
                "border": vis["border"],
                "ops": c_cnt,
                "share_pct": round((c_cnt / max(1, ra["ops"])) * 100),
            })

        routes_out.append({
            "id": f"rt-{idx_r + 1}",
            "corridor": ra["corridor"],
            "corridor_color": _corridor_color(ra["corridor"]),
            "corridor_flag": format_corridor_badge(ra["origin_country"], ra["destination_country"]),
            "origin_country": ra["origin_country"],
            "destination_country": ra["destination_country"],
            "fuente": top_fuente,
            "origin_city": ra["origin_city"],
            "dest_city": ra["dest_city"],
            "raw_lane": f"{raw_o} → {raw_d}",
            "border_crossing": ra["border_crossing"],
            "origin_coords": [round(float(o_coords[0]), 4), round(float(o_coords[1]), 4)],
            "border_coords": [round(float(b_coords[0]), 4), round(float(b_coords[1]), 4)] if b_coords else None,
            "dest_coords": [round(float(d_coords[0]), 4), round(float(d_coords[1]), 4)],
            "ops": ra["ops"],
            "ops_str": fmt_int_es(ra["ops"]),
            "trucks": ra["trucks"],
            "trucks_str": fmt_int_es(ra["trucks"]),
            "fob_usd": round(ra["fob"], 0),
            "fob_str": fmt_usd_compact(ra["fob"]),
            "tons_str": f"{fmt_int_es(ra['kg'] / 1000.0)} tn",
            "med_fpt": round(med_fpt, 0),
            "med_fpt_str": f"USD {fmt_int_es(med_fpt)}/cam" if med_fpt > 0 else "FOB / N/D",
            "top_categories": top_cats,
            "top_products": [x[0] for x in ra["products"].most_common(3)],
            "top_brands": [x[0] for x in ra["brands"].most_common(3)],
            "top_companies": [x[0] for x in ra["companies"].most_common(3)],
            "equipments": {
                "SECO": ra["equipments"].get("SECO", 0),
                "FRIO": ra["equipments"].get("FRIO", 0),
                "IMO": ra["equipments"].get("IMO", 0),
            },
        })
        if len(routes_out) >= limit:
            break

    borders_out = []
    for ba in sorted(borders_agg.values(), key=lambda x: x["ops"], reverse=True)[:12]:
        bc = _valid_coords(get_border_coords(ba["name"]))
        if not bc:
            continue
        top_bcats = []
        b_specific = [(k, v) for k, v in ba["categories"].most_common() if k != "Otros"]
        b_ordered = b_specific[:3]
        if len(b_ordered) < 3 and "Otros" in ba["categories"]:
            b_ordered.append(("Otros", ba["categories"]["Otros"]))
        for c_name, c_cnt in b_ordered:
            vis = get_category_visual(c_name)
            top_bcats.append({"name": c_name, "icon": vis["icon"], "bg": vis["bg"], "fg": vis["fg"], "ops": c_cnt})
        borders_out.append({
            "name": ba["name"],
            "coords": [round(float(bc[0]), 4), round(float(bc[1]), 4)],
            "ops": ba["ops"],
            "ops_str": fmt_int_es(ba["ops"]),
            "trucks": ba["trucks"],
            "trucks_str": fmt_int_es(ba["trucks"]),
            "fob_str": fmt_usd_compact(ba["fob"]),
            "corridors": [k for k, _ in ba["corridors"].most_common(3)],
            "top_categories": top_bcats,
        })

    corridors_out = []
    for cs in sorted(corr_summary_map.values(), key=lambda x: x["ops"], reverse=True):
        corridors_out.append({
            "corridor": cs["corridor"],
            "origin_country": cs["origin_country"],
            "destination_country": cs["destination_country"],
            "fuente": cs["fuentes"].most_common(1)[0][0] if cs["fuentes"] else "IMPO",
            "color": cs["color"],
            "flag_label": cs["flag_label"],
            "ops": cs["ops"],
            "ops_str": fmt_int_es(cs["ops"]),
            "trucks": cs["trucks"],
            "trucks_str": fmt_int_es(cs["trucks"]),
            "fob_str": fmt_usd_compact(cs["fob"]),
            "routes_count": len(cs["routes_set"]),
        })

    top_global_cats = []
    for c_name, c_cnt in global_cats.most_common(6):
        vis = get_category_visual(c_name)
        top_global_cats.append({
            "name": c_name,
            "icon": vis["icon"],
            "bg": vis["bg"],
            "fg": vis["fg"],
            "border": vis["border"],
            "ops": c_cnt,
            "ops_str": fmt_int_es(c_cnt),
        })

    return {
        "routes": routes_out,
        "borders": borders_out,
        "corridors": corridors_out,
        "summary": {
            "total_routes": len(routes_out),
            "total_ops": total_ops,
            "total_ops_str": fmt_int_es(total_ops),
            "total_trucks": total_trucks,
            "total_trucks_str": fmt_int_es(total_trucks),
            "total_fob_str": fmt_usd_compact(total_fob),
            "top_categories": top_global_cats,
        },
    }
