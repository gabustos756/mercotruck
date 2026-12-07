import time
import json
from datetime import date, datetime
from urllib.parse import quote
from fastapi import APIRouter, Request, Depends, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import Optional, List, Dict, Any

from app.core.database import get_db
from app.core.auth import (
    get_current_user_web,
    can_access_crosstrade_verticals,
    is_mercotruck_private_scope,
)
from app.domain.models.user import User
from app.domain.models.prospect import Prospect
from app.domain.models.shipment import SofttradeShipment
from app.domain.models.route import MercotruckRoute
from app.domain.models.tariff import MercotruckTariff, TariffVersionBatch
from app.domain.models.client_master_profile import ClientMasterProfile
from app.domain.services.matching_engine import MatchingEngine
from app.domain.services.crosstrade_intel import COUNTRY_FLAGS
from app.domain.services.pricing_engine import PricingEngine
from app.domain.services.geo_service import get_coords
from app.domain.services.entity_linker import (
    clean_company_name,
    clean_tax_id,
    infer_shipment_route,
    is_chilean_city,
    normalize_city_display,
    normalize_incoterm_code,
)
from app.domain.services.merchandise_service import (
    clean_product_name,
    get_category_vertical,
    extract_brand_from_raw_desc,
    VERTICAL_1_ALIMENTOS_CATEGORIES,
    VERTICAL_2_INDUSTRIA_CATEGORIES,
)
from app.etl.parsers.tarifario_activo_parser import get_active_client_matcher
from app.web.jinja import templates

router = APIRouter(tags=["Web Dashboard"])

_CACHE_TTL = 86400  # 24 hours (invalidated automatically on ETL or Master Profile updates)
_ROUTES_CACHE: List[Dict[str, Any]] = []
_TARIFFS_CACHE: List[Dict[str, Any]] = []
_LAST_CACHE_TIME: float = 0.0

_EVALUATED_PROSPECTS_CACHE: List[Dict[str, Any]] = []
_LAST_EVAL_CACHE_TIME: float = 0.0
_EVAL_INGEST_VER: int = -1


def format_int_es(val: float) -> str:
    """Formatea enteros con punto para miles (ej. 73.131)."""
    return f"{int(round(val or 0)):,}".replace(",", ".")


def format_compact_usd(val: float) -> str:
    """Formatea montos grandes de forma ejecutiva (ej. 22.4M USD, 500 mil USD, 8.400 USD)."""
    n = max(0.0, float(val or 0.0))
    if n >= 1_000_000:
        m = round(n / 1_000_000.0, 1)
        if m.is_integer():
            return f"{int(m)}M USD"
        return f"{m:.1f}M USD"
    if n >= 10_000:
        k = int(round(n / 1_000.0))
        return f"{format_int_es(k)} mil USD"
    return f"{format_int_es(n)} USD"


def clear_evaluated_prospects_cache():
    global _EVALUATED_PROSPECTS_CACHE, _LAST_EVAL_CACHE_TIME, _ROUTES_CACHE, _TARIFFS_CACHE, _LAST_CACHE_TIME, _EVAL_INGEST_VER
    _EVALUATED_PROSPECTS_CACHE.clear()
    _LAST_EVAL_CACHE_TIME = 0.0
    _EVAL_INGEST_VER = -1
    _ROUTES_CACHE.clear()
    _TARIFFS_CACHE.clear()
    _LAST_CACHE_TIME = 0.0


async def warmup_dashboard_cache():
    """Pre-calcula en background la evaluación de prospectos para que el primer usuario reciba respuesta inmediata."""
    import logging
    logger = logging.getLogger("mercotruck.cache")
    logger.info("🔥 [Cache Warmup] Iniciando precalentamiento en background del Dashboard...")
    t0 = time.perf_counter()
    try:
        from app.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            await get_all_evaluated_prospects_cache(db, force_reload=True)
        t1 = time.perf_counter()
        logger.info(f"✅ [Cache Warmup] Dashboard precalentado exitosamente en {(t1-t0)*1000:.1f}ms. Consultas subsecuentes responderán en <10ms.")
    except Exception as e:
        logger.error(f"❌ [Cache Warmup] Error al precalentar caché: {e}", exc_info=True)


async def get_cached_routes_and_tariffs(db: AsyncSession):
    global _ROUTES_CACHE, _TARIFFS_CACHE, _LAST_CACHE_TIME
    now = time.time()
    if not _ROUTES_CACHE or (now - _LAST_CACHE_TIME > _CACHE_TTL):
        routes_res = await db.execute(select(MercotruckRoute))
        _ROUTES_CACHE = [
            {
                "id": r.id,
                "origin": r.origin,
                "destination": r.destination,
                "border_crossing": r.border_crossing,
                "client_name": r.client_name,
                "customer_name": r.customer_name,
                "shipper_name": r.shipper_name,
                "merchandise": r.merchandise,
                "equipment_type": getattr(r, "equipment_type", None) or "SECO",
                "sale_price_usd": r.sale_price_usd,
                "cost_price_usd": r.cost_price_usd,
                "trip_date": r.trip_date,
                "origin_lat": r.origin_lat,
                "origin_lon": r.origin_lon,
                "dest_lat": r.dest_lat,
                "dest_lon": r.dest_lon,
            }
            for r in routes_res.scalars().all()
        ]

        tariffs_res = await db.execute(
            select(MercotruckTariff).where(
                MercotruckTariff.is_active == True,
                (MercotruckTariff.is_current == True) | (MercotruckTariff.is_current.is_(None)),
            )
        )
        _TARIFFS_CACHE = [
            {
                "id": t.id,
                "origin": t.origin,
                "destination": t.destination,
                "border_crossing": t.border_crossing,
                "category": t.category,
                "equipment_type": getattr(t, "equipment_type", None) or "SECO",
                "sale_price_usd": t.sale_price_usd,
                "estimated_carrier_cost_usd": t.estimated_carrier_cost_usd,
                "origin_lat": t.origin_lat,
                "origin_lon": t.origin_lon,
                "dest_lat": t.dest_lat,
                "dest_lon": t.dest_lon,
            }
            for t in tariffs_res.scalars().all()
        ]
        _LAST_CACHE_TIME = now
    return _ROUTES_CACHE, _TARIFFS_CACHE


async def get_all_evaluated_prospects_cache(db: AsyncSession, force_reload: bool = False):
    global _EVALUATED_PROSPECTS_CACHE, _LAST_EVAL_CACHE_TIME, _EVAL_INGEST_VER
    from app.etl.ingestion_service import get_latest_ingest_version
    now = time.time()
    latest_ver = await get_latest_ingest_version(db)
    if not _EVALUATED_PROSPECTS_CACHE or force_reload or latest_ver != _EVAL_INGEST_VER or (now - _LAST_EVAL_CACHE_TIME > _CACHE_TTL):
        routes, tariffs = await get_cached_routes_and_tariffs(db)

        # Cargar Padrón Fijo ClientMasterProfile
        master_profile_map: Dict[str, Dict[str, Any]] = {}
        try:
            mp_res = await db.execute(select(ClientMasterProfile))
            for prof in mp_res.scalars().all():
                d = {
                    "id": prof.id,
                    "normalized_key": prof.normalized_key,
                    "tax_id": prof.tax_id,
                    "legal_name": prof.legal_name,
                    "trade_name": prof.trade_name,
                    "shipper_plant_name": prof.shipper_plant_name,
                    "verified_origin_city": prof.verified_origin_city,
                    "verified_dest_city": prof.verified_dest_city,
                    "default_equipment": prof.default_equipment,
                    "pallet_mode": prof.pallet_mode,
                    "is_human_verified": prof.is_human_verified,
                }
                master_profile_map[prof.normalized_key] = d
                clean_r = clean_tax_id(prof.tax_id or "")
                if clean_r:
                    master_profile_map[f"RUT:{clean_r}"] = d
        except Exception:
            master_profile_map = {}

        # Build Historic Entity Map con datos reales del histórico Mercotruck (separando sentido IMPO vs EXPO)
        historic_entity_map = {}
        for r in routes:
            client_c = clean_company_name(r.get("client_name") or "")
            customer_c = clean_company_name(r.get("customer_name") or "")
            r_dir = "EXPO" if is_chilean_city(r.get("origin") or "") else "IMPO"
            trade_candidate = r.get("client_name")
            if trade_candidate and customer_c and clean_company_name(trade_candidate) == customer_c and r.get("shipper_name"):
                trade_candidate = r.get("shipper_name")
            data_dict = {
                "origin": r.get("origin"),
                "destination": r.get("destination"),
                "shipper": r.get("shipper_name") or r.get("client_name"),
                "customer": r.get("customer_name") or r.get("client_name"),
                "trade_name": trade_candidate,
                "equipment_type": r.get("equipment_type", "SECO"),
            }
            if client_c and len(client_c) > 2:
                historic_entity_map[f"{client_c}:{r_dir}"] = data_dict
                historic_entity_map.setdefault(client_c, data_dict)
            if customer_c and len(customer_c) > 2:
                historic_entity_map[f"{customer_c}:{r_dir}"] = data_dict
                historic_entity_map.setdefault(customer_c, data_dict)

        prospects_res = await db.execute(select(Prospect).order_by(Prospect.total_trucks.desc()))
        prospects = prospects_res.scalars().all()

        # Cargar el 100% de los despachos FTL (multi-país); el aislamiento por país se aplica
        # dinámicamente según rules['data_scope']['countries'] del tenant logueado.
        ship_res = await db.execute(
            select(SofttradeShipment)
            .where(
                (SofttradeShipment.is_ftl == True) | (SofttradeShipment.is_ftl.is_(None)),
            )
            .order_by(SofttradeShipment.shipment_date.desc())
        )
        all_shipments = ship_res.scalars().all()

        prospect_shipments = {}
        for s in all_shipments:
            if s.prospect_id not in prospect_shipments:
                prospect_shipments[s.prospect_id] = []
            prospect_shipments[s.prospect_id].append(s)

        items = []
        today = date.today()
        match_eval_cache = {}
        coords_cache = {}
        active_client_matcher = get_active_client_matcher()

        def get_coords_cached(city_name: str):
            if not city_name:
                return (None, None)
            if city_name not in coords_cache:
                coords_cache[city_name] = get_coords(city_name)
            return coords_cache[city_name]

        eq_labels = {
            "FRIO": "❄️ Frío",
            "IMO": "☣️ IMO",
            "SECO": "🚛 Seco",
        }

        for p in prospects:
            comp_price = p.avg_freight_per_truck_usd or 0.0
            ships = prospect_shipments.get(p.id, [])
            if not ships:
                continue
            first_ship = ships[0]
            fuente_val = p.fuente.value if hasattr(p.fuente, "value") else str(p.fuente)

            orig_name = "ROSARIO"
            dest_name = "SANTIAGO"
            paso_name = "LIBERTADORES"
            carrier_name = "Competencia Directa"
            mercaderias_set = set()
            raw_mercaderias_set = set()
            orig_coords = (-32.890, -68.845)
            dest_coords = (-33.459, -70.648)

            docs_list = []
            calc_cards = []
            ship_dicts_for_corridor = []
            prod_stats: Dict[str, Dict[str, Any]] = {}
            carrier_stats: Dict[str, Dict[str, Any]] = {}
            incoterm_counts: Dict[str, int] = {}
            sach_counts: Dict[str, int] = {}
            brands_counts: Dict[str, int] = {}
            orig_country_counts: Dict[str, int] = {}
            dest_country_counts: Dict[str, int] = {}
            fob_kg_samples: List[float] = []
            cif_kg_samples: List[float] = []
            total_fob_usd = 0.0
            total_cif_usd = 0.0
            total_gross_kg = 0.0
            ship_dates_list: List[date] = []
            period_buckets: List[tuple] = []
            last_date = p.last_shipment_date
            recalc_total_trucks = 0

            for idx_s, s in enumerate(ships):
                p_clean = getattr(s, "product_clean", None) or (clean_product_name(s.merchandise_desc) if s.merchandise_desc else None)
                if p_clean and p_clean.strip().upper() in ("SIN-CODIGO", "SIN CODIGO", "S/COD", "N/A"):
                    p_clean = clean_product_name(s.merchandise_desc) if s.merchandise_desc else None
                    if p_clean and p_clean.strip().upper() in ("SIN-CODIGO", "SIN CODIGO", "MERCADERIA GENERAL"):
                        p_clean = None
                prod_label = (p_clean or s.category or "MERCADERÍA GENERAL").strip().upper()
                if p_clean and p_clean not in ("MERCADERIA GENERAL", "MERCADERÍA GENERAL"):
                    mercaderias_set.add(p_clean.strip().upper())
                if s.merchandise_desc:
                    raw_mercaderias_set.add(s.merchandise_desc.strip().lower())
                if idx_s == 0 and s.carrier_name and s.carrier_name.strip():
                    carrier_name = s.carrier_name.strip()
                elif carrier_name == "Competencia Directa" and s.carrier_name and s.carrier_name.strip():
                    carrier_name = s.carrier_name.strip()
                if s.shipment_date:
                    ship_dates_list.append(s.shipment_date)
                    if not last_date or s.shipment_date > last_date:
                        last_date = s.shipment_date

                kg = s.gross_weight_kg or 0.0
                bultos = getattr(s, "bultos_count", 0) or 0
                flete = s.freight_usd or 0.0
                s_fob = float(getattr(s, "fob_usd", 0.0) or 0.0)
                s_cif = float(getattr(s, "cif_usd", 0.0) or 0.0)
                if s_cif <= 0 and s_fob > 0:
                    s_cif = s_fob + flete
                total_fob_usd += s_fob
                total_cif_usd += s_cif
                total_gross_kg += kg
                if kg >= 100.0 and s_fob >= 50.0:
                    u_fob_kg = s_fob / kg
                    if 0.02 <= u_fob_kg <= 250.0:
                        fob_kg_samples.append(u_fob_kg)
                        u_cif_kg = (s_cif / kg) if s_cif >= s_fob else ((s_fob + flete) / kg)
                        cif_kg_samples.append(u_cif_kg)
                s_sach = (getattr(s, "customs_sach_code", None) or "").strip()
                if s_sach and s_sach.upper() not in ("NAN", "NONE", "N/D", "0", ""):
                    sach_counts[s_sach] = sach_counts.get(s_sach, 0) + 1
                s_oc = (getattr(s, "origin_country", None) or ("Argentina" if fuente_val == "IMPO" else "Chile")).strip()
                s_dc = (getattr(s, "destination_country", None) or ("Chile" if fuente_val == "IMPO" else "Argentina")).strip()
                orig_country_counts[s_oc] = orig_country_counts.get(s_oc, 0) + 1
                dest_country_counts[s_dc] = dest_country_counts.get(s_dc, 0) + 1
                s_brand = (getattr(s, "brand_name", None) or "").strip().upper() or extract_brand_from_raw_desc(s.merchandise_desc)
                if s_brand:
                    brands_counts[s_brand] = brands_counts.get(s_brand, 0) + 1
                incoterm_s = normalize_incoterm_code(getattr(s, "incoterm", None) or "CFR")

                # Recalcular camiones respetando el tope estricto de 28.500 kg brutos con pallets incluidos (~27.000 kg netos)
                cam = max(1, PricingEngine.calculate_trucks(kg, 28500.0, bultos=bultos))
                recalc_total_trucks += cam
                if s.shipment_date:
                    s_ym = s.shipment_date.strftime("%Y-%m")
                    s_iw = s.shipment_date.isocalendar()[1]
                    s_season = "INVIERNO" if s.shipment_date.month in (5, 6, 7, 8, 9) else "VERANO"
                    s_fpt = float(s.freight_per_truck_usd or 0.0)
                    if s_fpt <= 0 and flete > 0:
                        s_fpt = flete / cam
                    period_buckets.append((s.shipment_date.isoformat(), s_ym, s_iw, s_season, cam, s_fpt))
                raw_cam = round(flete / cam, 2) if (cam > 0 and flete > 0) else (getattr(s, "raw_freight_per_truck_usd", None) or 0.0)
                s_orig = normalize_city_display(s.real_origin_city or s.origin_str or ("SANTIAGO" if fuente_val == "EXPO" else "ROSARIO"))
                s_dest = normalize_city_display(s.real_destination_city or s.destination_str or ("MENDOZA" if fuente_val == "EXPO" else "SANTIAGO"))
                if fuente_val == "EXPO" and s_dest in ("OTROS ARGENTINA", "ARGENTINA", "DESCONOCIDO", ""):
                    paso_s = (s.border_crossing or "").upper()
                    if any(k in paso_s for k in ("SAMORE", "SAMORÉ", "PINO HACHADO", "MAMUIL")):
                        s_dest = "NEUQUEN"
                    elif "JAMA" in paso_s or "SICO" in paso_s:
                        s_dest = "SALTA"
                    else:
                        s_dest = "BUENOS AIRES" if raw_cam >= 2100.0 else "MENDOZA"
                if fuente_val == "EXPO" and s.origin_str:
                    raw_cl_orig = normalize_city_display(s.origin_str)
                    if raw_cl_orig and raw_cl_orig not in ("LOS ANDES", "OTROS CHILE", "CHILE", "DESCONOCIDO"):
                        c_r = get_coords_cached(raw_cl_orig)
                        c_s = get_coords_cached(s_orig)
                        if c_r[0] and c_s[0] and MatchingEngine.haversine_km(c_r[0], c_r[1], c_s[0], c_s[1]) > 180.0:
                            s_orig = raw_cl_orig

                flete_cam = PricingEngine.calibrate_real_freight_usd(
                    raw_freight_per_truck_usd=raw_cam,
                    incoterm=incoterm_s,
                    origin_str=s_orig,
                    fuente=fuente_val,
                ) or getattr(s, "estimated_real_freight_per_truck_usd", None) or s.freight_per_truck_usd or raw_cam
                stowage = getattr(s, "stowage_type", None) or ""
                s_eq = (getattr(s, "equipment_type", None) or getattr(p, "equipment_type", None) or "SECO").upper()
                incoterm_counts[incoterm_s] = incoterm_counts.get(incoterm_s, 0) + cam

                c_lbl = (s.carrier_name or "").strip()
                if c_lbl and c_lbl.upper() not in ("NAN", "NONE", "NO DECLARADO", "N/D", ""):
                    c_entry = carrier_stats.setdefault(c_lbl, {
                        "name": c_lbl,
                        "trucks": 0,
                        "docs": 0,
                        "prices": [],
                    })
                    c_entry["trucks"] += cam
                    c_entry["docs"] += 1
                    if flete_cam > 0:
                        c_entry["prices"].append(flete_cam)

                is_bulk = (bultos <= 0) or ((kg / bultos) > PricingEngine.MAX_PALLET_UNIT_KG)
                is_expo_no_bultos = (fuente_val == "EXPO" and bultos <= 0)
                if is_bulk:
                    kg_cam = round(kg / cam)
                    if is_expo_no_bultos and s.category not in ("Aceites y grasas", "Combustibles y gas", "Minerales y fertilizantes"):
                        estiba_corta = f"FTL por peso (~{kg_cam:,.0f} kg/cam)"
                        estiba_familia = "Equipo completo (28,5 tn)"
                        phys_log = (
                            f"{kg:,.0f} kg FTL retorno → <span class='cr'>1 cam</span>"
                            if cam == 1
                            else f"{kg:,.0f} kg ÷ 28,5 tn → <span class='cr'>{cam} cam</span> (~{kg_cam:,.0f} kg/cam)"
                        )
                    else:
                        estiba_corta = "Granel / Cisterna"
                        estiba_familia = "Granel / Cisterna"
                        phys_log = (
                            f"{kg:,.0f} kg granel/cisterna → <span class='cr'>1 cam</span>"
                            if cam == 1
                            else f"{kg:,.0f} kg granel/cisterna ÷ 28,5 tn → <span class='cr'>{cam} cam</span> (~{kg_cam:,.0f} kg/cam)"
                        )
                else:
                    kpp = kg / bultos
                    if cam == 1:
                        if bultos <= 30:
                            estiba_corta = f"{bultos} plts a piso ({kpp:,.0f} kg/plt)"
                            estiba_familia = "Pallets a piso"
                            phys_log = f"{kg:,.0f} kg · {bultos} plts a piso ({kpp:,.0f} kg/plt) → <span class='cr'>1 cam</span>"
                        elif bultos <= 56:
                            estiba_corta = f"{bultos} plts remont. ({kpp:,.0f} kg/plt)"
                            estiba_familia = "Pallets remontados"
                            phys_log = f"{kg:,.0f} kg · {bultos} plts remontados (≤56) → <span class='cr'>1 cam</span>"
                        else:
                            estiba_corta = f"{bultos:,} cajas a piso ({kpp:.1f} kg/bto)"
                            estiba_familia = "Cajas sueltas a piso"
                            phys_log = f"{kg:,.0f} kg · {bultos:,} cajas a piso ({kpp:.1f} kg/bto) → <span class='cr'>1 cam</span>"
                    else:
                        if kpp < 350.0:
                            estiba_corta = f"{bultos:,} cajas ({kpp:.1f} kg/bto)"
                            estiba_familia = "Cajas sueltas"
                            phys_log = f"{kg:,.0f} kg ({bultos:,} cajas de {kpp:.1f} kg) ÷ 28,5 tn → <span class='cr'>{cam} cam</span>"
                        else:
                            plts_c = round(bultos / cam, 1)
                            modo_lbl = "remont." if plts_c > 30 else "a piso"
                            estiba_corta = f"{bultos} plts (~{plts_c:g}/cam {modo_lbl})"
                            estiba_familia = "Pallets remontados" if plts_c > 30 else "Pallets a piso"
                            phys_log = f"{kg:,.0f} kg · {bultos} plts ({kpp:,.0f} kg/plt) → <span class='cr'>{cam} cam</span> (~{plts_c:g} plts/cam)"

                was_calibrated = abs(flete_cam - raw_cam) >= 1.0
                if cam > 1:
                    price_log = f"U$S {flete:,.0f} total ÷ {cam} cam = <strong class='cr'>U$S {raw_cam:,.0f}/cam</strong>"
                else:
                    price_log = f"Flete CRT: <strong class='cr'>U$S {raw_cam:,.0f}/cam</strong>"
                if was_calibrated:
                    price_log += f" <span style='color:#9A6000; font-weight:700;'>→ U$S {flete_cam:,.0f}/cam (ajuste {incoterm_s})</span>"

                ship_dicts_for_corridor.append({
                    "_obj": s,
                    "shipment_date": s.shipment_date,
                    "trucks_count": cam,
                    "real_origin_city": s_orig,
                    "real_destination_city": s_dest,
                    "customs_office_code": getattr(s, "customs_office_code", None) or (
                        f"ADUANA CHILE {s_orig} · PASO {(s.border_crossing or 'LIBERTADORES').strip().upper()}"
                        if fuente_val == "EXPO"
                        else f"ADUANA {s_orig}"
                    ),
                    "border_crossing": (s.border_crossing or "LIBERTADORES").strip().upper(),
                    "estimated_real_freight_per_truck_usd": flete_cam,
                    "freight_per_truck_usd": flete_cam,
                    "product_clean": prod_label,
                    "category": s.category,
                })

                p_stat = prod_stats.setdefault(prod_label, {
                    "name": prod_label,
                    "raw_desc": (s.merchandise_desc or prod_label)[:90],
                    "trucks": 0,
                    "docs": 0,
                    "fob_usd": 0.0,
                    "kg": 0.0,
                    "sach": s_sach or "—",
                    "brand": s_brand or "",
                    "estiba": estiba_familia,
                    "eq_label": eq_labels.get(s_eq, "🚛 Seco"),
                })
                p_stat["trucks"] += cam
                p_stat["docs"] += 1
                p_stat["fob_usd"] += s_fob
                p_stat["kg"] += kg
                if p_stat["sach"] == "—" and s_sach:
                    p_stat["sach"] = s_sach
                if not p_stat["brand"] and s_brand:
                    p_stat["brand"] = s_brand

                if idx_s < 5:
                    calc_cards.append({
                        "id": s.document_id,
                        "fecha": s.shipment_date.strftime("%d/%m/%Y") if s.shipment_date else "—",
                        "tag": f"{prod_label[:26]} · {estiba_familia.upper()}",
                        "log": f"{phys_log}<br><span style='color:var(--text-muted); font-size:0.74rem;'>💵 {price_log}</span>",
                    })

                if idx_s < 10:
                    doc_fob_kg = round(s_fob / kg, 2) if (kg > 0 and s_fob > 0) else 0.0
                    docs_list.append({
                        "id": s.document_id,
                        "fecha": s.shipment_date.strftime("%d/%m/%Y") if s.shipment_date else "—",
                        "mercaderia": prod_label,
                        "mercaderia_raw": (s.merchandise_desc or prod_label),
                        "sach": s_sach or "—",
                        "brand": s_brand or "—",
                        "fob_usd": round(s_fob, 0),
                        "cif_usd": round(s_cif, 0),
                        "fob_kg": doc_fob_kg,
                        "estiba_corta": estiba_corta,
                        "ruta_corta": f"{s_orig} → {s_dest}",
                        "carrier": (s.carrier_name or "No declarado").strip(),
                        "kg": kg,
                        "bultos": 0 if is_bulk else bultos,
                        "is_bulk": is_bulk and not is_expo_no_bultos,
                        "cam": cam,
                        "flete": flete,
                        "raw_cam": raw_cam,
                        "flete_cam": flete_cam,
                        "incoterm": incoterm_s,
                        "was_calibrated": was_calibrated,
                        "stowage": stowage,
                    })

            merchandise_breakdown = sorted(prod_stats.values(), key=lambda x: x["trucks"], reverse=True)[:5]
            mercaterias_list = [m["name"] for m in merchandise_breakdown[:3]] if merchandise_breakdown else (
                [first_ship.category.upper()] if (first_ship and first_ship.category) else ["MERCADERÍA GENERAL"]
            )

            eff_total_trucks = recalc_total_trucks if recalc_total_trucks > 0 else (p.total_trucks or 1)

            # Desglose completo del 100% de los transportistas del cliente (sin recortes)
            carriers_breakdown = []
            for c_data in sorted(carrier_stats.values(), key=lambda x: x["trucks"], reverse=True):
                c_med_val = round(float(sum(c_data["prices"]) / len(c_data["prices"])), 0) if c_data["prices"] else 0.0
                if len(c_data["prices"]) >= 3:
                    s_prices = sorted(c_data["prices"])
                    c_med_val = round(float(s_prices[len(s_prices) // 2]), 0)
                c_share = max(1, round((c_data["trucks"] / max(1, eff_total_trucks)) * 100))
                carriers_breakdown.append({
                    "name": c_data["name"],
                    "trucks": c_data["trucks"],
                    "docs": c_data["docs"],
                    "share_pct": c_share,
                    "median_usd": c_med_val,
                })
            if carriers_breakdown:
                carrier_name = carriers_breakdown[0]["name"]
            carriers_extra_count = max(0, len(carriers_breakdown) - 1)

            # Ventanas temporales explícitas de los datos (histórica total y ventana de mediana 180d)
            meses_es = ("", "Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")
            if ship_dates_list:
                min_d = min(ship_dates_list)
                max_d = max(ship_dates_list)
                months_span = max(1, (max_d.year - min_d.year) * 12 + (max_d.month - min_d.month) + 1)
                if (min_d.year, min_d.month) == (max_d.year, max_d.month):
                    period_short = f"{meses_es[max_d.month]} {max_d.year}"
                    period_label = f"{meses_es[max_d.month]} {max_d.year} (1 mes)"
                else:
                    period_short = f"{meses_es[min_d.month]} {str(min_d.year)[2:]}–{meses_es[max_d.month]} {str(max_d.year)[2:]}"
                    period_label = f"{meses_es[min_d.month]} {min_d.year} – {meses_es[max_d.month]} {max_d.year} ({months_span}m)"
                rec_dates = [d for d in ship_dates_list if (max_d - d).days <= 180]
                min_rec = min(rec_dates) if rec_dates else min_d
                if (min_rec.year, min_rec.month) == (max_d.year, max_d.month):
                    median_window_short = f"{meses_es[max_d.month]} {max_d.year}"
                else:
                    median_window_short = f"{meses_es[min_rec.month]}–{meses_es[max_d.month]} {max_d.year}"
            else:
                months_span = 6
                period_short = "2025"
                period_label = "Período 2025"
                median_window_short = "Últ. 180d"

            trucks_per_month = round(eff_total_trucks / max(1, months_span), 1)
            primary_incoterm = max(incoterm_counts.items(), key=lambda kv: kv[1])[0] if incoterm_counts else "CFR"
            primary_sach_code = max(sach_counts.items(), key=lambda kv: kv[1])[0] if sach_counts else "—"
            detected_brands = [b for b, _ in sorted(brands_counts.items(), key=lambda kv: kv[1], reverse=True)[:3]]

            total_tons = round(total_gross_kg / 1000.0, 1) if total_gross_kg > 0 else round(eff_total_trucks * 26.5, 1)
            tons_per_month = round(total_tons / max(1, months_span), 1)
            if fob_kg_samples:
                s_fob_kg = sorted(fob_kg_samples)
                fob_per_kg_usd = round(float(s_fob_kg[len(s_fob_kg) // 2]), 2)
                fob_kg_min_usd = round(float(s_fob_kg[0]), 2)
                fob_kg_max_usd = round(float(s_fob_kg[-1]), 2)
            elif total_gross_kg > 0 and total_fob_usd > 0:
                fob_per_kg_usd = round(total_fob_usd / total_gross_kg, 2)
                fob_kg_min_usd = fob_per_kg_usd
                fob_kg_max_usd = fob_per_kg_usd
            else:
                fob_per_kg_usd = 0.0
                fob_kg_min_usd = 0.0
                fob_kg_max_usd = 0.0

            if cif_kg_samples:
                s_cif_kg = sorted(cif_kg_samples)
                cif_per_kg_usd = round(float(s_cif_kg[len(s_cif_kg) // 2]), 2)
            elif fob_per_kg_usd > 0:
                cif_per_kg_usd = round(fob_per_kg_usd + ((comp_price or 1800.0) / 26500.0), 2)
            else:
                cif_per_kg_usd = 0.0

            fob_per_ton_usd = round(fob_per_kg_usd * 1000.0, 0)
            cif_per_ton_usd = round(cif_per_kg_usd * 1000.0, 0)
            vertical_code = get_category_vertical(p.primary_category or "Otros")

            corridor_info = PricingEngine.select_primary_corridor_and_price(ship_dicts_for_corridor)
            corridors_breakdown = corridor_info["corridors"][:6]
            if corridor_info["corridor_median_usd"] > 0:
                comp_price = corridor_info["corridor_median_usd"]
            corridor_min_usd = corridors_breakdown[0]["min_usd"] if corridors_breakdown else comp_price
            corridor_max_usd = corridors_breakdown[0]["max_usd"] if corridors_breakdown else comp_price

            # Elegir el despacho representativo del Corredor Principal (no un viaje aislado secundario)
            rep_ship = first_ship
            if corridor_info["primary_origin"] and ship_dicts_for_corridor:
                for sd in ship_dicts_for_corridor:
                    if (
                        sd["real_origin_city"] == corridor_info["primary_origin"]
                        and sd["real_destination_city"] == corridor_info["primary_destination"]
                    ):
                        rep_ship = sd["_obj"]
                        break

            real_origin_city = orig_name
            real_destination_city = dest_name
            customs_office_code = "038 - MENDOZA"
            shipper_name = "EXPORTADOR NO DECLARADO"
            consignee_name = p.name
            trade_name = getattr(p, "trade_name", None)
            eq_type = (getattr(p, "equipment_type", None) or "SECO").upper()
            pallet_mode = "AUTO"
            is_human_verified = False
            certainty_badge = "⚪ Origen Declarado Aduana"

            p_orig_country = max(orig_country_counts.items(), key=lambda kv: kv[1])[0] if orig_country_counts else ("Argentina" if fuente_val == "IMPO" else "Chile")
            p_dest_country = max(dest_country_counts.items(), key=lambda kv: kv[1])[0] if dest_country_counts else ("Chile" if fuente_val == "IMPO" else "Argentina")
            p_corridor = f"{p_orig_country} → {p_dest_country}"
            p_corridor_badge = f"{COUNTRY_FLAGS.get(p_orig_country, '🌎')}→{COUNTRY_FLAGS.get(p_dest_country, '🌎')} {p_orig_country} → {p_dest_country}"
            is_ar_cl_prospect = {p_orig_country, p_dest_country} <= {"Argentina", "Chile"}

            if rep_ship:
                orig_name = rep_ship.origin_str or (p_orig_country.upper() if not is_ar_cl_prospect else "ROSARIO")
                dest_name = rep_ship.destination_str or (p_dest_country.upper() if not is_ar_cl_prospect else "SANTIAGO")
                if rep_ship.border_crossing and rep_ship.border_crossing.strip():
                    paso_name = rep_ship.border_crossing.strip()
                elif not is_ar_cl_prospect:
                    paso_name = "FRONTERA"
                if rep_ship.carrier_name and rep_ship.carrier_name.strip():
                    carrier_name = rep_ship.carrier_name.strip()

                if is_ar_cl_prospect:
                    infer_res = infer_shipment_route(
                        {
                            "fuente": fuente_val,
                            "prospect_name": p.name,
                            "prospect_tax_id": p.tax_id,
                            "origin_str": orig_name,
                            "destination_str": dest_name,
                            "border_crossing": paso_name,
                            "category": rep_ship.category or "Otros",
                            "merchandise_desc": rep_ship.merchandise_desc or "",
                            "document_id": rep_ship.document_id or "",
                            "freight_per_truck_usd": getattr(rep_ship, "estimated_real_freight_per_truck_usd", None) or rep_ship.freight_per_truck_usd,
                        },
                        historic_entity_map=historic_entity_map,
                        routes_cache=routes,
                        master_profile_map=master_profile_map,
                    )
                    real_origin_city = normalize_city_display(rep_ship.real_origin_city or infer_res["real_origin_city"])
                    real_destination_city = normalize_city_display(rep_ship.real_destination_city or infer_res["real_destination_city"])
                else:
                    infer_res = {
                        "real_origin_city": rep_ship.real_origin_city or orig_name,
                        "real_destination_city": rep_ship.real_destination_city or dest_name,
                        "customs_office_code": rep_ship.customs_office_code or f"ADUANA {rep_ship.customs_office or dest_name}",
                        "shipper_name": rep_ship.shipper_name or "EXPORTADOR NO DECLARADO",
                        "consignee_name": rep_ship.consignee_name or p.name,
                        "trade_name": getattr(p, "trade_name", None),
                        "override_equipment": None,
                        "pallet_mode": "AUTO",
                        "is_human_verified": False,
                        "certainty_badge": f"🌎 Aduana {p_dest_country if fuente_val == 'IMPO' else p_orig_country}",
                    }
                    real_origin_city = normalize_city_display(infer_res["real_origin_city"])
                    real_destination_city = normalize_city_display(infer_res["real_destination_city"])
                if corridor_info["primary_origin"]:
                    real_origin_city = corridor_info["primary_origin"]
                if corridor_info["primary_destination"]:
                    real_destination_city = corridor_info["primary_destination"]
                customs_office_code = infer_res["customs_office_code"] or rep_ship.customs_office_code
                shipper_name = rep_ship.shipper_name or infer_res["shipper_name"]
                consignee_name = rep_ship.consignee_name or infer_res["consignee_name"]
                certainty_badge = infer_res["certainty_badge"]
                if infer_res.get("trade_name"):
                    trade_name = infer_res["trade_name"]
                if infer_res.get("override_equipment"):
                    eq_type = infer_res["override_equipment"]
                elif getattr(rep_ship, "equipment_type", None) and eq_type == "SECO":
                    eq_type = rep_ship.equipment_type
                pallet_mode = infer_res.get("pallet_mode") or "AUTO"
                is_human_verified = bool(infer_res.get("is_human_verified"))

                co = get_coords_cached(real_origin_city)
                cd = get_coords_cached(real_destination_city)
                if co[0]:
                    orig_coords = co
                if cd[0]:
                    dest_coords = cd

                cat_str = rep_ship.category or "Otros"
                match_key = (co[0], co[1], cd[0], cd[1], paso_name, cat_str, eq_type)
                if match_key in match_eval_cache:
                    match_res = match_eval_cache[match_key]
                else:
                    match_res = MatchingEngine.match_shipment_to_routes_and_tariffs(
                        shipment_origin_lat=co[0],
                        shipment_origin_lon=co[1],
                        shipment_dest_lat=cd[0],
                        shipment_dest_lon=cd[1],
                        shipment_border_crossing=paso_name,
                        shipment_category=cat_str,
                        routes=routes,
                        tariffs=tariffs,
                        shipment_equipment=eq_type,
                    )
                    match_eval_cache[match_key] = match_res
            else:
                match_res = {
                    "source": "SIN_MATCH", "is_recent_90d": False, "match_type": "CERCANO",
                    "score": 2, "score_dots": [False] * 7,
                    "sale_price_usd": None, "cost_price_usd": None,
                    "ruta_orig": "—", "ruta_dest": "—",
                    "ruta_paso": paso_name, "ruta_merc": mercaterias_list[0],
                    "equipment_type": eq_type,
                }

            mercotruck_price = match_res.get("sale_price_usd")
            raw_cost = match_res.get("cost_price_usd") or 0.0
            match_source = match_res.get("source", "SIN_MATCH")
            if match_source == "TARIFARIO_PROPIO":
                match_source_label = "Tarifario Activo Oficial (Prioridad #1)"
            elif match_source == "RECIENTE_90D":
                match_source_label = "Histórico Confirmado (Últ. 90 días)"
            elif match_source == "HISTORICO_GENERAL":
                match_source_label = "Histórico Confirmado (Respaldo)"
            else:
                match_source_label = "Sin tarifa cargada"

            if mercotruck_price and mercotruck_price > 0:
                if raw_cost > 0 and mercotruck_price > raw_cost:
                    unit_profit_usd = mercotruck_price - raw_cost
                else:
                    unit_profit_usd = mercotruck_price * 0.12
            else:
                unit_profit_usd = 0.0

            is_recent = match_res.get("is_recent_90d", False)
            match_type = match_res.get("match_type", "CERCANO")

            if comp_price > 0 and mercotruck_price and mercotruck_price > 0:
                diff_usd = comp_price - mercotruck_price
                diff_pct = round((diff_usd / comp_price) * 100)
            else:
                diff_usd = 0.0
                diff_pct = None

            monthly_savings = max(0, int(diff_usd * eff_total_trucks)) if diff_usd > 0 else 0
            estimated_profit = max(0, int(round(unit_profit_usd * eff_total_trucks)))
            opportunity_score = int(eff_total_trucks * (diff_pct if (diff_pct and diff_pct > 0) else 2))

            dias_inactivo = (today - last_date).days if last_date else 30
            if dias_inactivo <= 60:
                recency_color = "var(--green-tx)"
            elif dias_inactivo <= 120:
                recency_color = "#9A6000"
            else:
                recency_color = "var(--red)"

            fuente_val = p.fuente.value if hasattr(p.fuente, "value") else str(p.fuente)
            status_val = p.status.value if hasattr(p.status, "value") else str(p.status)

            display_client = trade_name if (trade_name and clean_company_name(trade_name) != clean_company_name(p.name)) else None
            first_word = display_client or p.name.split()[0]
            eq_pitch = "en furgón refrigerado" if eq_type == "FRIO" else ("con habilitación IMO" if eq_type == "IMO" else "en equipo completo")
            if mercotruck_price and diff_pct is not None and diff_pct > 0:
                script = (
                    f'"Buenos días, le contacto de Mercotruck. Detectamos que {first_word} opera {p.total_trucks} camiones '
                    f'{eq_pitch} desde {real_origin_city} hacia {real_destination_city} (vía {paso_name}). '
                    f'Podemos ofrecerles U$S {mercotruck_price:,.0f}/cam — un {abs(diff_pct)}% debajo del mercado actual — '
                    f'con seguimiento satelital, disponibilidad garantizada y coordinación aduanera incluida. '
                    f'¿Tienen 15 minutos esta semana para conversar?"'
                )
            elif mercotruck_price:
                script = (
                    f'"Buenos días, le contacto de Mercotruck. Vemos que {first_word} opera {p.total_trucks} camiones '
                    f'{eq_pitch} en el corredor {real_origin_city} → {real_destination_city} (vía {paso_name}). '
                    f'Contamos con flota dedicada a U$S {mercotruck_price:,.0f}/cam, seguimiento satelital y respaldo operativo en cordillera. '
                    f'¿Podemos agendar 15 minutos esta semana para cotizar su próxima programación?"'
                )
            else:
                script = (
                    f'"Buenos días, le contacto de Mercotruck. Detectamos su flujo regular de {p.total_trucks} camiones '
                    f'{eq_pitch} desde {real_origin_city} hacia {real_destination_city}. '
                    f'Nos gustaría acercarles una propuesta dedicada para este corredor. ¿Tienen 15 minutos esta semana?"'
                )

            country_code = "CHILE"
            d_upper = dest_name.upper()
            if "BRASIL" in d_upper or "PORTO ALEGRE" in d_upper or "SAO PAULO" in d_upper or "CURITIBA" in d_upper:
                country_code = "BRASIL"
            elif "URUGUAY" in d_upper or "MONTEVIDEO" in d_upper or "FRAY BENTOS" in d_upper:
                country_code = "URUGUAY"
            elif "PARAGUAY" in d_upper or "ASUNCION" in d_upper or "CLORINDA" in d_upper:
                country_code = "PARAGUAY"

            active_client_hit = active_client_matcher.match_entity(
                prospect_name=p.name,
                trade_name=trade_name,
                shipper_name=shipper_name if shipper_name != "EXPORTADOR NO DECLARADO" else None,
            )
            if not active_client_hit and getattr(p, "is_existing_client", False):
                active_client_hit = getattr(p, "active_client_alias", None) or p.name

            p_dict = {
                "id": p.id,
                "name": p.name,
                "trade_name": display_client,
                "is_mercotruck_client": bool(active_client_hit),
                "mercotruck_client_name": active_client_hit,
                "tax_id": p.tax_id or "—",
                "fuente": fuente_val,
                "category": p.primary_category or "Otros",
                "vertical_code": vertical_code,
                "primary_sach_code": primary_sach_code,
                "detected_brands": detected_brands,
                "total_fob_usd": round(total_fob_usd, 0),
                "total_fob_str": format_compact_usd(total_fob_usd),
                "total_cif_usd": round(total_cif_usd, 0),
                "total_cif_str": format_compact_usd(total_cif_usd),
                "total_tons": total_tons,
                "total_tons_str": format_int_es(total_tons),
                "tons_per_month": tons_per_month,
                "fob_per_kg_usd": fob_per_kg_usd,
                "cif_per_kg_usd": cif_per_kg_usd,
                "fob_per_ton_usd": fob_per_ton_usd,
                "cif_per_ton_usd": cif_per_ton_usd,
                "fob_kg_min_usd": fob_kg_min_usd,
                "fob_kg_max_usd": fob_kg_max_usd,
                "equipment_type": eq_type,
                "equipment_label": eq_labels.get(eq_type, "🚛 Seco"),
                "pallet_mode": pallet_mode,
                "is_human_verified": is_human_verified,
                "total_trucks": eff_total_trucks,
                "trucks_per_month": trucks_per_month,
                "period_short": period_short,
                "period_label": period_label,
                "median_window_short": median_window_short,
                "primary_incoterm": primary_incoterm,
                "corridor_min_usd": corridor_min_usd,
                "corridor_max_usd": corridor_max_usd,
                "avg_freight_per_truck_usd": comp_price,
                "mercotruck_price_usd": mercotruck_price,
                "mercotruck_cost_usd": round(raw_cost, 0) if raw_cost else 0,
                "unit_profit_usd": round(unit_profit_usd, 0) if unit_profit_usd else 0,
                "match_source": match_source,
                "match_source_label": match_source_label,
                "diff_pct": diff_pct,
                "diff_usd": diff_usd,
                "monthly_savings": monthly_savings,
                "estimated_profit": estimated_profit,
                "opportunity_score": opportunity_score,
                "is_recent_90d": is_recent,
                "status": status_val,
                "origin_str": real_origin_city,
                "destination_str": real_destination_city,
                "raw_origin_str": orig_name,
                "raw_dest_str": dest_name,
                "border_crossing": paso_name,
                "customs_office_code": customs_office_code,
                "shipper_name": shipper_name,
                "consignee_name": consignee_name,
                "certainty_badge": certainty_badge,
                "carrier_name": carrier_name,
                "carriers_breakdown": carriers_breakdown,
                "carriers_extra_count": carriers_extra_count,
                "mercaderias": mercaterias_list,
                "raw_mercaderias": list(raw_mercaderias_set),
                "country": country_code,
                "origin_country": p_orig_country,
                "destination_country": p_dest_country,
                "corridor": p_corridor,
                "corridor_badge": p_corridor_badge,
                "match_type": match_type,
                "score": match_res.get("score", 2),
                "score_dots": match_res.get("score_dots", [False] * 7),
                "ruta_orig": match_res.get("ruta_orig", "—"),
                "ruta_dest": match_res.get("ruta_dest", "—"),
                "ruta_paso": match_res.get("ruta_paso", paso_name),
                "ruta_merc": match_res.get("ruta_merc", mercaterias_list[0]),
                "dias_inactivo": dias_inactivo,
                "last_date_str": last_date.strftime("%d/%m/%Y") if last_date else "—",
                "last_date_iso": last_date.isoformat() if last_date else "",
                "period_buckets": period_buckets,
                "recency_color": recency_color,
                "docs": docs_list[:10],
                "docs_count": p.total_shipments or len(docs_list),
                "docs_shown_count": len(docs_list[:10]),
                "docs_shown_trucks": sum(d["cam"] for d in docs_list[:10]),
                "merchandise_breakdown": merchandise_breakdown,
                "corridors_breakdown": corridors_breakdown,
                "calc_cards": calc_cards[:4],
                "script": script,
                "origin_lat": orig_coords[0],
                "origin_lon": orig_coords[1],
                "dest_lat": dest_coords[0],
                "dest_lon": dest_coords[1],
            }
            p_dict["encoded_json"] = quote(json.dumps({
                "id": p.id,
                "name": p.name,
                "trade_name": display_client or "",
                "shipper_name": shipper_name if shipper_name != "EXPORTADOR NO DECLARADO" else "",
                "tax_id": p.tax_id,
                "fuente": fuente_val,
                "equipment_type": eq_type,
                "pallet_mode": pallet_mode,
                "is_human_verified": is_human_verified,
                "total_trucks": p.total_trucks,
                "avg_freight_per_truck_usd": comp_price,
                "origin_str": real_origin_city,
                "destination_str": real_destination_city,
                "origin_lat": orig_coords[0],
                "origin_lon": orig_coords[1],
                "dest_lat": dest_coords[0],
                "dest_lon": dest_coords[1],
                "border_crossing": paso_name,
                "certainty_badge": certainty_badge,
            }))
            items.append(p_dict)

        items.sort(key=lambda x: (0 if x["match_type"] == "EXACTO" else 1, -x["opportunity_score"], -x["total_trucks"]))

        _EVALUATED_PROSPECTS_CACHE = items
        _LAST_EVAL_CACHE_TIME = now
        _EVAL_INGEST_VER = latest_ver

    return _EVALUATED_PROSPECTS_CACHE


@router.get("/dashboard", response_class=HTMLResponse)
@router.get("/app", response_class=HTMLResponse)
async def render_dashboard(
    request: Request,
    search: Optional[str] = Query(None),
    origin: Optional[str] = Query(None),
    destination: Optional[str] = Query(None),
    product: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    equipment: Optional[str] = Query(None),
    fuente: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    country: Optional[str] = Query(None),
    corridor: Optional[str] = Query("TODOS"),
    origin_country: Optional[str] = Query("TODOS"),
    destination_country: Optional[str] = Query("TODOS"),
    match: Optional[str] = Query(None),
    vertical: Optional[str] = Query(None),
    client_filter: Optional[str] = Query(None),
    season: Optional[str] = Query("TODAS"),
    period_month: Optional[str] = Query("TODOS"),
    iso_week: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    tariff_batch_id: Optional[str] = Query(None),
    min_trucks: int = Query(1, ge=1),
    truck_capacity_kg: float = Query(28500.0, gt=0),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    can_see_verticals = can_access_crosstrade_verticals(current_user)
    show_mercotruck_shield = is_mercotruck_private_scope(current_user)

    # Asesores Comerciales CrossTrade (company_id=2, sin scope Mercotruck) operan
    # exclusivamente en el Wizard / Workspaces dedicados y nunca ven la cuenta privada Mercotruck
    if can_see_verticals and not show_mercotruck_shield:
        v_map = {"V1_ALIMENTOS": "market", "V2_INDUSTRIA": "supply", "V3_TRANSPORTE": "freight"}
        if vertical and vertical.upper().strip() in v_map:
            return RedirectResponse(
                url=f"/crosstrade/workspace?product={v_map[vertical.upper().strip()]}",
                status_code=303,
            )
        return RedirectResponse(url="/radar/setup", status_code=303)

    all_evaluated_raw = await get_all_evaluated_prospects_cache(db)
    # Aplicar dinámicamente el alcance de países configurado en el cliente (data_scope.countries)
    comp_rules = (getattr(current_user, "company", None).rules if getattr(current_user, "company", None) else {}) or {}
    allowed_countries_raw = comp_rules.get("data_scope", {}).get("countries") or ["Argentina", "Chile", "Paraguay"]
    allowed_countries_set = {c.strip().lower() for c in allowed_countries_raw if c and c.strip()}
    all_evaluated = [
        x for x in all_evaluated_raw
        if (x.get("origin_country", "Argentina").lower() in allowed_countries_set)
        and (x.get("destination_country", "Chile").lower() in allowed_countries_set)
    ]

    is_crosstrade_user = False
    brand_name = "Mercotruck"
    # /dashboard es exclusivamente el producto privado cliente Mercotruck (V3 FTL + Tarifario)
    s_vertical = "V3_TRANSPORTE"

    s_search = search.lower().strip() if isinstance(search, str) and search.strip() else None
    s_origin = origin.lower().strip() if isinstance(origin, str) and origin.strip() else None
    s_dest = destination.lower().strip() if isinstance(destination, str) and destination.strip() else None
    s_prod = product.lower().strip() if isinstance(product, str) and product.strip() else None
    s_cat = category.strip() if isinstance(category, str) and category.strip() and category != "TODAS" else None
    s_eq = equipment.upper().strip() if isinstance(equipment, str) and equipment.strip() and equipment.upper() != "TODOS" else None
    s_fuente = fuente.strip() if isinstance(fuente, str) and fuente.strip() and fuente != "TODAS" else None
    s_status = status.strip() if isinstance(status, str) and status.strip() and status != "TODOS" else None
    s_country = country.upper().strip() if isinstance(country, str) and country.strip() and country.upper() != "TODOS" else None
    s_corridor = corridor.strip() if isinstance(corridor, str) and corridor.strip() and corridor.upper() != "TODOS" else None
    s_orig_country = origin_country.strip() if isinstance(origin_country, str) and origin_country.strip() and origin_country.upper() != "TODOS" else None
    s_dest_country = destination_country.strip() if isinstance(destination_country, str) and destination_country.strip() and destination_country.upper() != "TODOS" else None
    s_match = match.upper().strip() if isinstance(match, str) and match.strip() and match.upper() != "TODOS" else None
    s_season = (season or "TODAS").upper().strip()
    if s_season not in ("TODAS", "INVIERNO", "VERANO"):
        s_season = "TODAS"
    s_month = (period_month or "TODOS").strip()
    if s_month == "TODOS":
        s_month = ""
    s_iso_week = None
    if iso_week and str(iso_week).strip().isdigit():
        wk_val = int(str(iso_week).strip())
        if 1 <= wk_val <= 53:
            s_iso_week = wk_val
    s_date_from = (date_from or "").strip()
    s_date_to = (date_to or "").strip()
    has_temporal_filter = bool(s_season != "TODAS" or s_month or s_iso_week or s_date_from or s_date_to)

    # Cargar versiones históricas de tarifarios del cliente para selector comparativo
    target_cid = int(current_user.company_id or 1)
    batches_res = await db.execute(
        select(TariffVersionBatch)
        .where(TariffVersionBatch.company_id == target_cid)
        .order_by(TariffVersionBatch.is_current.desc(), TariffVersionBatch.valid_from.desc(), TariffVersionBatch.id.desc())
    )
    tariff_batches = batches_res.scalars().all()

    selected_batch_tariffs = None
    s_batch_id_int = None
    if tariff_batch_id and str(tariff_batch_id).strip().isdigit():
        s_batch_id_int = int(str(tariff_batch_id).strip())
        b_tariffs_res = await db.execute(
            select(MercotruckTariff).where(
                MercotruckTariff.version_batch_id == s_batch_id_int,
                MercotruckTariff.is_active == True,
            )
        )
        selected_batch_tariffs = [
            {
                "id": t.id,
                "origin": t.origin,
                "destination": t.destination,
                "border_crossing": t.border_crossing,
                "category": t.category,
                "equipment_type": getattr(t, "equipment_type", None) or "SECO",
                "sale_price_usd": t.sale_price_usd,
                "estimated_carrier_cost_usd": t.estimated_carrier_cost_usd,
                "origin_lat": t.origin_lat,
                "origin_lon": t.origin_lon,
                "dest_lat": t.dest_lat,
                "dest_lon": t.dest_lon,
            }
            for t in b_tariffs_res.scalars().all()
        ]
    routes_for_batch = _ROUTES_CACHE if selected_batch_tariffs is not None else []

    # Fecha máxima de datos aduaneros y meses disponibles (transparencia desfase ~60 días)
    all_months_set = set()
    max_data_iso = ""
    for x in all_evaluated:
        for b_iso, b_ym, _, _, _, _ in x.get("period_buckets", []):
            all_months_set.add(b_ym)
            if b_iso > max_data_iso:
                max_data_iso = b_iso
    available_months = sorted(all_months_set, reverse=True)
    max_data_date_str = "—"
    if max_data_iso:
        try:
            max_data_date_str = date.fromisoformat(max_data_iso).strftime("%d/%m/%Y")
        except ValueError:
            max_data_date_str = max_data_iso

    if not show_mercotruck_shield:
        # Asesor comercial CrossTrade ve el 100% del mercado sin exponer ni filtrar clientes privados de Mercotruck
        s_client_filter = "TODOS"
    else:
        s_client_filter = (client_filter or "NO_CLIENTES").upper().strip()
        if s_client_filter not in ("NO_CLIENTES", "SOLO_CLIENTES", "TODOS"):
            s_client_filter = "NO_CLIENTES"

    excluded_clients_count = sum(1 for x in all_evaluated if x.get("is_mercotruck_client"))
    scope_evaluated = [
        x for x in all_evaluated
        if (
            (s_client_filter == "NO_CLIENTES" and not x.get("is_mercotruck_client"))
            or (s_client_filter == "SOLO_CLIENTES" and x.get("is_mercotruck_client"))
            or s_client_filter == "TODOS"
        )
    ]

    v1_count = sum(1 for x in scope_evaluated if x.get("vertical_code") == "V1_ALIMENTOS")
    v1_fob_total = sum(x.get("total_fob_usd", 0.0) for x in scope_evaluated if x.get("vertical_code") == "V1_ALIMENTOS")
    v2_count = sum(1 for x in scope_evaluated if x.get("vertical_code") == "V2_INDUSTRIA")
    v2_fob_total = sum(x.get("total_fob_usd", 0.0) for x in scope_evaluated if x.get("vertical_code") == "V2_INDUSTRIA")
    v3_count = len(scope_evaluated)

    if s_vertical == "V1_ALIMENTOS":
        vertical_scoped = [x for x in scope_evaluated if x.get("vertical_code") == "V1_ALIMENTOS"]
    elif s_vertical == "V2_INDUSTRIA":
        vertical_scoped = [x for x in scope_evaluated if x.get("vertical_code") == "V2_INDUSTRIA"]
    else:
        vertical_scoped = scope_evaluated

    impo_scope_count = sum(1 for x in vertical_scoped if x.get("fuente") == "IMPO")
    expo_scope_count = sum(1 for x in vertical_scoped if x.get("fuente") == "EXPO")

    filtered = []
    exact_count = 0
    near_count = 0
    total_savings_usd = 0
    total_profit_usd = 0
    total_trucks_all = 0
    total_freight_all = 0.0
    total_fob_all = 0.0
    total_tons_all = 0.0

    for item in vertical_scoped:
        if s_country and item["country"] != s_country:
            continue
        if s_corridor and item.get("corridor", "").lower() != s_corridor.lower():
            continue
        if s_orig_country and item.get("origin_country", "").lower() != s_orig_country.lower():
            continue
        if s_dest_country and item.get("destination_country", "").lower() != s_dest_country.lower():
            continue
        if s_match and item["match_type"] != s_match:
            continue
        if s_eq and item.get("equipment_type") != s_eq:
            continue
        if min_trucks > 1 and item["total_trucks"] < min_trucks:
            continue
        if s_fuente and item["fuente"] != s_fuente:
            continue
        if s_status and item["status"] != s_status:
            continue
        if s_cat and item["category"] != s_cat:
            continue

        if s_search:
            haystack = " ".join([
                item["name"].lower(),
                item["tax_id"].lower(),
                (item.get("trade_name") or "").lower(),
                (item.get("shipper_name") or "").lower(),
                (item.get("primary_sach_code") or "").lower(),
                " ".join(b.lower() for b in item.get("detected_brands", [])),
            ])
            if s_search not in haystack:
                continue
        if s_origin and s_origin not in item["origin_str"].lower():
            continue
        if s_dest and s_dest not in item["destination_str"].lower():
            continue
        if s_prod and not (
            any(s_prod in m.lower() for m in item["mercaderias"])
            or any(s_prod in r.lower() for r in item.get("raw_mercaderias", []))
            or s_prod in item["category"].lower()
            or s_prod in (item.get("primary_sach_code") or "").lower()
            or any(s_prod in b.lower() for b in item.get("detected_brands", []))
        ):
            continue

        row_item = item
        if has_temporal_filter or selected_batch_tariffs is not None:
            row_item = dict(item)
            if has_temporal_filter:
                matched_cams = 0
                matched_fpts = []
                for b_iso, b_ym, b_iw, b_sea, b_cam, b_fpt in item.get("period_buckets", []):
                    if s_season != "TODAS" and b_sea != s_season:
                        continue
                    if s_month and b_ym != s_month:
                        continue
                    if s_iso_week and b_iw != s_iso_week:
                        continue
                    if s_date_from and b_iso < s_date_from:
                        continue
                    if s_date_to and b_iso > s_date_to:
                        continue
                    matched_cams += b_cam
                    if 350.0 <= b_fpt <= 15000.0:
                        matched_fpts.append(b_fpt)
                if matched_cams < min_trucks:
                    continue
                row_item["total_trucks"] = matched_cams
                if matched_fpts:
                    sf = sorted(matched_fpts)
                    med_fpt = round(sf[len(sf) // 2], 0)
                    row_item["avg_freight_per_truck_usd"] = med_fpt
                    row_item["comp_price_str"] = f"U$S {format_int_es(med_fpt)}"
            if selected_batch_tariffs is not None:
                m_alt = MatchingEngine.match_shipment_to_routes_and_tariffs(
                    shipment_origin_lat=row_item.get("origin_lat"),
                    shipment_origin_lon=row_item.get("origin_lon"),
                    shipment_dest_lat=row_item.get("dest_lat"),
                    shipment_dest_lon=row_item.get("dest_lon"),
                    shipment_border_crossing=row_item.get("border_crossing"),
                    shipment_category=row_item.get("category"),
                    routes=routes_for_batch,
                    tariffs=selected_batch_tariffs,
                    shipment_equipment=row_item.get("equipment_type", "SECO"),
                )
                row_item["mercotruck_price"] = round(m_alt.get("mercotruck_price", row_item.get("mercotruck_price", 0)) or 0, 0)
                row_item["mercotruck_cost"] = round(m_alt.get("mercotruck_cost", row_item.get("mercotruck_cost", 0)) or 0, 0)
                row_item["match_type"] = m_alt.get("match_type", row_item["match_type"])
            # Recalcular margen y ahorro para la ventana / versión elegida
            unit_profit = max(0.0, float(row_item.get("mercotruck_price", 0) or 0) - float(row_item.get("mercotruck_cost", 0) or 0))
            row_item["estimated_profit"] = round(unit_profit * row_item["total_trucks"], 0)
            unit_sav = max(0.0, float(row_item.get("avg_freight_per_truck_usd", 0) or 0) - float(row_item.get("mercotruck_price", 0) or 0))
            row_item["monthly_savings"] = round(unit_sav * row_item["total_trucks"], 0)

        filtered.append(row_item)
        if row_item["match_type"] == "EXACTO":
            exact_count += 1
        else:
            near_count += 1
        total_savings_usd += row_item["monthly_savings"]
        total_profit_usd += row_item.get("estimated_profit", 0)
        total_trucks_all += row_item["total_trucks"]
        total_freight_all += row_item["avg_freight_per_truck_usd"] * row_item["total_trucks"]
        total_fob_all += row_item.get("total_fob_usd", 0.0)
        total_tons_all += row_item.get("total_tons", 0.0)

    if s_vertical in ("V1_ALIMENTOS", "V2_INDUSTRIA"):
        filtered.sort(key=lambda x: (-x.get("total_fob_usd", 0.0), -x["total_trucks"]))
    else:
        filtered.sort(key=lambda x: (0 if x["match_type"] == "EXACTO" else 1, -x["opportunity_score"], -x["total_trucks"]))

    total_filtered = len(filtered)
    tot_pages = (total_filtered + page_size - 1) // page_size if total_filtered > 0 else 1
    offset = (page - 1) * page_size
    page_items = filtered[offset:offset + page_size]

    categories = sorted(list(set(x["category"] for x in vertical_scoped if x.get("category"))))
    available_corridors = sorted(list(set(x["corridor"] for x in vertical_scoped if x.get("corridor"))))
    available_origin_countries = sorted(list(set(x["origin_country"] for x in vertical_scoped if x.get("origin_country"))))
    available_dest_countries = sorted(list(set(x["destination_country"] for x in vertical_scoped if x.get("destination_country"))))
    distinct_origins = sorted(list(set(x["origin_str"] for x in vertical_scoped if x.get("origin_str"))))
    distinct_destinations = sorted(list(set(x["destination_str"] for x in vertical_scoped if x.get("destination_str"))))
    distinct_products = sorted(list(set(
        m for x in vertical_scoped for m in x.get("mercaderias", [])
        if m and m not in ("MERCADERÍA GENERAL", "MERCADERIA GENERAL")
    )))
    distinct_companies = sorted(list(set(
        [x["name"] for x in vertical_scoped if x.get("name")]
        + [x["trade_name"] for x in vertical_scoped if x.get("trade_name")]
    )))

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "is_crosstrade_user": is_crosstrade_user,
            "can_see_verticals": can_see_verticals,
            "show_mercotruck_shield": show_mercotruck_shield,
            "brand_name": brand_name,
            "active_vertical": s_vertical,
            "prospects": page_items,
            "total": total_filtered,
            "page": page,
            "page_size": page_size,
            "total_pages": tot_pages,
            "stats": {
                "total_prospects": format_int_es(total_filtered),
                "exact_count": format_int_es(exact_count),
                "near_count": format_int_es(near_count),
                "total_trucks": format_int_es(total_trucks_all),
                "total_profit_usd": format_compact_usd(total_profit_usd),
                "total_profit_exact": f"U$S {format_int_es(total_profit_usd)}",
                "total_savings_usd": format_compact_usd(total_savings_usd),
                "total_freight_usd": format_compact_usd(total_freight_all),
                "total_fob_usd": format_compact_usd(total_fob_all),
                "total_tons": format_int_es(total_tons_all),
                "excluded_clients_count": excluded_clients_count,
                "impo_count": impo_scope_count,
                "expo_count": expo_scope_count,
                "v1_count": format_int_es(v1_count),
                "v1_fob_str": format_compact_usd(v1_fob_total),
                "v2_count": format_int_es(v2_count),
                "v2_fob_str": format_compact_usd(v2_fob_total),
                "v3_count": format_int_es(v3_count),
                "max_data_date_str": max_data_date_str,
            },
            "categories": categories,
            "available_corridors": available_corridors,
            "available_origin_countries": available_origin_countries,
            "available_dest_countries": available_dest_countries,
            "distinct_origins": distinct_origins,
            "distinct_destinations": distinct_destinations,
            "distinct_products": distinct_products,
            "distinct_companies": distinct_companies,
            "available_months": available_months,
            "tariff_batches": tariff_batches,
            "filters": {
                "search": search or "",
                "origin": origin or "",
                "destination": destination or "",
                "product": product or "",
                "category": category or "TODAS",
                "equipment": equipment or "TODOS",
                "fuente": fuente or "TODAS",
                "status": status or "TODOS",
                "country": country or "TODOS",
                "corridor": corridor or "TODOS",
                "origin_country": origin_country or "TODOS",
                "destination_country": destination_country or "TODOS",
                "match": match or "TODOS",
                "vertical": s_vertical,
                "client_filter": s_client_filter,
                "season": s_season,
                "period_month": period_month or "TODOS",
                "iso_week": str(s_iso_week) if s_iso_week else "",
                "date_from": s_date_from,
                "date_to": s_date_to,
                "tariff_batch_id": str(s_batch_id_int) if s_batch_id_int else "",
                "min_trucks": min_trucks,
                "truck_capacity_kg": 28500.0,
            },
        },
    )
