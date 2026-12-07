"""
CrossTrade Intelligence Engine
Indexa en memoria las entidades reales de la base de datos Softtrade
(Empresas Comex, Marcas Comerciales, Transportistas y Agentes) para ofrecer:
  1. Búsqueda instantánea (<15 ms) en el Wizard de Diagnóstico (Paso 1).
  2. Radiografía automática de cualquier empresa/marca/transportista detectado.
  3. Catálogo dinámico de rubros, SACH, marcas, países y vías de transporte
     (crece automáticamente a medida que se ingesten nuevas sábanas de Softtrade).
"""
import time
from collections import Counter, defaultdict
from typing import Dict, Any, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.domain.models.prospect import Prospect
from app.domain.models.shipment import SofttradeShipment
from app.domain.services.merchandise_service import (
    VERTICAL_1_ALIMENTOS_CATEGORIES,
    VERTICAL_2_INDUSTRIA_CATEGORIES,
    get_category_vertical,
)

_CT_INDEX_CACHE: Dict[str, Any] = {}
_CT_INDEX_TIME: float = 0.0
_CT_INDEX_TTL: float = 3600.0
_CT_INGEST_VER: int = -1


def clear_crosstrade_index_cache():
    global _CT_INDEX_CACHE, _CT_INDEX_TIME, _CT_INGEST_VER
    _CT_INDEX_CACHE = {}
    _CT_INDEX_TIME = 0.0
    _CT_INGEST_VER = -1


def _fmt_usd_compact(val: float) -> str:
    n = max(0.0, float(val or 0.0))
    if n >= 1_000_000:
        return f"USD {n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"USD {int(round(n / 1_000)):,}K".replace(",", ".")
    return f"USD {int(round(n)):,}".replace(",", ".")


def _fmt_int_es(val: float) -> str:
    return f"{int(round(val or 0)):,}".replace(",", ".")


async def get_crosstrade_index(db: AsyncSession, force_reload: bool = False) -> Dict[str, Any]:
    """Construye y cachea el índice comercial CrossTrade desde softtrade_shipments + prospects."""
    global _CT_INDEX_CACHE, _CT_INDEX_TIME, _CT_INGEST_VER
    from app.etl.ingestion_service import get_latest_ingest_version
    now = time.time()
    latest_ver = await get_latest_ingest_version(db)
    if _CT_INDEX_CACHE and not force_reload and latest_ver == _CT_INGEST_VER and (now - _CT_INDEX_TIME < _CT_INDEX_TTL):
        return _CT_INDEX_CACHE

    p_res = await db.execute(select(Prospect))
    prospects = {p.id: p for p in p_res.scalars().all()}

    s_res = await db.execute(select(SofttradeShipment))
    shipments = s_res.scalars().all()

    by_prospect: Dict[int, Dict[str, Any]] = {}
    by_brand: Dict[str, Dict[str, Any]] = {}
    by_carrier: Dict[str, Dict[str, Any]] = {}
    by_category: Dict[str, Dict[str, Any]] = {}
    by_country_pair: Counter = Counter()
    by_transport_mode: Counter = Counter()

    for s in shipments:
        p = prospects.get(s.prospect_id)
        if not p:
            continue
        fuente = (s.fuente or "IMPO").upper()
        cat = s.category or p.primary_category or "Otros"
        fob = float(s.fob_usd or 0.0)
        cif = float(s.cif_usd or 0.0) or (fob + float(s.freight_usd or 0.0))
        kg = float(s.gross_weight_kg or 0.0)
        flete = float(s.freight_usd or 0.0)
        raw_ftl = getattr(s, "is_ftl", None)
        is_ftl = True if raw_ftl is None else bool(raw_ftl)
        trucks = max(1, int(s.trucks_count or 1)) if is_ftl else 0
        brand = (getattr(s, "brand_name", None) or "").strip().upper()
        sach = (s.customs_sach_code or "").strip()
        prod = (s.product_clean or cat).strip().upper()
        pay = (getattr(s, "payment_terms", None) or "").strip()
        aladi = (getattr(s, "aladi_agreement", None) or "").strip()
        cargo = (getattr(s, "cargo_type", None) or "GENERAL").strip().upper()
        carrier = (s.carrier_name or "").strip().upper()
        orig_c = (getattr(s, "origin_country", None) or ("Argentina" if fuente == "IMPO" else "Chile")).strip()
        dest_c = (getattr(s, "destination_country", None) or ("Chile" if fuente == "IMPO" else "Argentina")).strip()
        via = (getattr(s, "transport_mode", None) or "CARRETERO-TERRESTRE").strip().upper()

        by_country_pair[f"{orig_c} → {dest_c}"] += 1
        by_transport_mode[via] += 1

        # Category aggregate
        c_agg = by_category.setdefault(cat, {
            "name": cat,
            "vertical": get_category_vertical(cat),
            "shipments": 0,
            "fob_usd": 0.0,
            "kg": 0.0,
            "prospect_ids": set(),
            "brands": Counter(),
            "sachs": Counter(),
        })
        c_agg["shipments"] += 1
        c_agg["fob_usd"] += fob
        c_agg["kg"] += kg
        c_agg["prospect_ids"].add(p.id)
        if brand:
            c_agg["brands"][brand] += 1
        if sach:
            c_agg["sachs"][sach] += 1

        # Prospect aggregate
        pa = by_prospect.setdefault(p.id, {
            "id": p.id,
            "name": p.name,
            "trade_name": p.trade_name or "",
            "tax_id": p.tax_id or "—",
            "fuente": fuente,
            "shipments": 0,
            "trucks": 0,
            "fob_usd": 0.0,
            "cif_usd": 0.0,
            "freight_usd": 0.0,
            "kg": 0.0,
            "fob_kg_samples": [],
            "cif_kg_samples": [],
            "categories": Counter(),
            "products": Counter(),
            "brands": Counter(),
            "sachs": Counter(),
            "payments": Counter(),
            "carriers": Counter(),
            "aladi_count": 0,
            "cargo_types": Counter(),
            "origins": Counter(),
            "dests": Counter(),
            "last_date": None,
        })
        pa["shipments"] += 1
        pa["trucks"] += trucks
        pa["fob_usd"] += fob
        pa["cif_usd"] += cif
        pa["freight_usd"] += flete
        pa["kg"] += kg
        if kg >= 100.0 and fob >= 50.0:
            u_fob = fob / kg
            if 0.02 <= u_fob <= 250.0:
                pa["fob_kg_samples"].append(u_fob)
                pa["cif_kg_samples"].append(cif / kg if cif >= fob else (fob + flete) / kg)
        pa["categories"][cat] += 1
        if prod and prod not in ("MERCADERIA GENERAL", "MERCADERÍA GENERAL"):
            pa["products"][prod] += 1
        if brand:
            pa["brands"][brand] += 1
        if sach:
            pa["sachs"][sach] += 1
        if pay:
            pa["payments"][pay] += 1
        if carrier and carrier not in ("NAN", "NONE", "NO DECLARADO", "N/D"):
            pa["carriers"][carrier] += 1
        if aladi and aladi not in ("0", "NO DISPONIBLE"):
            pa["aladi_count"] += 1
        pa["cargo_types"][cargo] += 1
        if s.real_origin_city or s.origin_str:
            pa["origins"][(s.real_origin_city or s.origin_str).strip().upper()] += 1
        if s.real_destination_city or s.destination_str:
            pa["dests"][(s.real_destination_city or s.destination_str).strip().upper()] += 1
        if s.shipment_date and (pa["last_date"] is None or s.shipment_date > pa["last_date"]):
            pa["last_date"] = s.shipment_date

        # Brand aggregate
        if brand and len(brand) >= 2:
            ba = by_brand.setdefault(brand, {
                "brand": brand,
                "shipments": 0,
                "fob_usd": 0.0,
                "kg": 0.0,
                "categories": Counter(),
                "products": Counter(),
                "sachs": Counter(),
                "companies": Counter(),
                "fuentes": Counter(),
            })
            ba["shipments"] += 1
            ba["fob_usd"] += fob
            ba["kg"] += kg
            ba["categories"][cat] += 1
            ba["products"][prod] += 1
            if sach:
                ba["sachs"][sach] += 1
            ba["companies"][p.name] += 1
            ba["fuentes"][fuente] += 1

        # Carrier aggregate
        if carrier and len(carrier) >= 3 and carrier not in ("NAN", "NONE", "NO DECLARADO", "N/D"):
            ca = by_carrier.setdefault(carrier, {
                "carrier": carrier,
                "shipments": 0,
                "trucks": 0,
                "freight_usd": 0.0,
                "clients": set(),
                "categories": Counter(),
                "fuentes": Counter(),
                "equipments": Counter(),
            })
            ca["shipments"] += 1
            ca["trucks"] += trucks
            ca["freight_usd"] += flete
            ca["clients"].add(p.name)
            ca["categories"][cat] += 1
            ca["fuentes"][fuente] += 1
            ca["equipments"][(s.equipment_type or "SECO").upper()] += 1

    # Finalize compact records for ultra-fast lookup
    entities_list: List[Dict[str, Any]] = []
    prospect_cards: Dict[str, Dict[str, Any]] = {}

    for pid, pa in by_prospect.items():
        top_cat = pa["categories"].most_common(1)[0][0] if pa["categories"] else "Otros"
        vert = get_category_vertical(top_cat)
        # Recommend product based on direction & vertical
        if pa["fuente"] == "EXPO":
            rec_product = "market"
            role_label = "Exportador"
        else:
            rec_product = "supply" if vert == "V2_INDUSTRIA" else "market"
            role_label = "Importador"

        fob_kg_med = 0.0
        if pa["fob_kg_samples"]:
            sf = sorted(pa["fob_kg_samples"])
            fob_kg_med = round(sf[len(sf) // 2], 2)
        cif_kg_med = 0.0
        if pa["cif_kg_samples"]:
            sc = sorted(pa["cif_kg_samples"])
            cif_kg_med = round(sc[len(sc) // 2], 2)

        aladi_pct = round((pa["aladi_count"] / max(1, pa["shipments"])) * 100)
        cat_peers = len(by_category.get(top_cat, {}).get("prospect_ids", set()))
        card = {
            "kind": "COMPANY",
            "key": str(pid),
            "title": pa["name"],
            "subtitle": f"{role_label} · {top_cat} · {pa['tax_id']}",
            "trade_name": pa["trade_name"],
            "tax_id": pa["tax_id"],
            "fuente": pa["fuente"],
            "role_label": role_label,
            "recommended_product": rec_product,
            "primary_category": top_cat,
            "vertical": vert,
            "shipments": pa["shipments"],
            "trucks": pa["trucks"],
            "tons": round(pa["kg"] / 1000.0, 1),
            "tons_str": _fmt_int_es(pa["kg"] / 1000.0),
            "fob_usd": round(pa["fob_usd"], 0),
            "fob_str": _fmt_usd_compact(pa["fob_usd"]),
            "freight_str": _fmt_usd_compact(pa["freight_usd"]),
            "fob_per_kg": fob_kg_med,
            "cif_per_kg": cif_kg_med,
            "fob_per_ton": round(fob_kg_med * 1000.0, 0),
            "cif_per_ton": round(cif_kg_med * 1000.0, 0),
            "top_products": [x[0] for x in pa["products"].most_common(4)],
            "top_brands": [x[0] for x in pa["brands"].most_common(4)],
            "top_sachs": [x[0] for x in pa["sachs"].most_common(4)],
            "top_carriers": [x[0] for x in pa["carriers"].most_common(4)],
            "primary_payment": pa["payments"].most_common(1)[0][0] if pa["payments"] else "No especificado",
            "primary_cargo": pa["cargo_types"].most_common(1)[0][0] if pa["cargo_types"] else "GENERAL",
            "aladi_pct": aladi_pct,
            "primary_origin": pa["origins"].most_common(1)[0][0] if pa["origins"] else "—",
            "primary_dest": pa["dests"].most_common(1)[0][0] if pa["dests"] else "—",
            "last_date": pa["last_date"].strftime("%d/%m/%Y") if pa["last_date"] else "—",
            "peers_in_category": max(0, cat_peers - 1),
            "_search": " ".join([
                (pa["name"] or "").lower(),
                (pa["trade_name"] or "").lower(),
                (pa["tax_id"] or "").lower(),
                (top_cat or "").lower(),
                " ".join((x[0] or "").lower() for x in pa["brands"].most_common(5)),
                " ".join((x[0] or "").lower() for x in pa["sachs"].most_common(3)),
            ]),
        }
        prospect_cards[str(pid)] = card
        entities_list.append(card)

    brand_cards: Dict[str, Dict[str, Any]] = {}
    for b_name, ba in by_brand.items():
        if ba["shipments"] < 2:
            continue
        top_cat = ba["categories"].most_common(1)[0][0] if ba["categories"] else "Otros"
        vert = get_category_vertical(top_cat)
        fob_kg = round(ba["fob_usd"] / ba["kg"], 2) if ba["kg"] > 0 else 0.0
        cat_peers = len(by_category.get(top_cat, {}).get("prospect_ids", set()))
        b_card = {
            "kind": "BRAND",
            "key": b_name,
            "title": b_name,
            "subtitle": f"Marca Comercial · {top_cat} · {len(ba['companies'])} empresas",
            "fuente": ba["fuentes"].most_common(1)[0][0] if ba["fuentes"] else "IMPO",
            "role_label": "Marca Detectada",
            "recommended_product": "market" if vert == "V1_ALIMENTOS" else "supply",
            "primary_category": top_cat,
            "vertical": vert,
            "shipments": ba["shipments"],
            "trucks": 0,
            "tons": round(ba["kg"] / 1000.0, 1),
            "tons_str": _fmt_int_es(ba["kg"] / 1000.0),
            "fob_usd": round(ba["fob_usd"], 0),
            "fob_str": _fmt_usd_compact(ba["fob_usd"]),
            "freight_str": "—",
            "fob_per_kg": fob_kg,
            "cif_per_kg": fob_kg,
            "fob_per_ton": round(fob_kg * 1000.0, 0),
            "cif_per_ton": round(fob_kg * 1000.0, 0),
            "top_products": [x[0] for x in ba["products"].most_common(4)],
            "top_brands": [b_name],
            "top_sachs": [x[0] for x in ba["sachs"].most_common(4)],
            "top_carriers": [x[0] for x in ba["companies"].most_common(4)],
            "primary_payment": "Variable según comprador",
            "primary_cargo": "GENERAL",
            "aladi_pct": 0,
            "primary_origin": "Multi-origen",
            "primary_dest": "Multi-destino",
            "last_date": "Activo",
            "peers_in_category": cat_peers,
            "_search": f"{b_name.lower()} {top_cat.lower()} " + " ".join(x[0].lower() for x in ba["products"].most_common(3)),
        }
        brand_cards[b_name] = b_card

    carrier_cards: Dict[str, Dict[str, Any]] = {}
    for c_name, ca in by_carrier.items():
        if ca["shipments"] < 2:
            continue
        top_cat = ca["categories"].most_common(1)[0][0] if ca["categories"] else "Otros"
        top_eq = ca["equipments"].most_common(1)[0][0] if ca["equipments"] else "SECO"
        c_card = {
            "kind": "CARRIER",
            "key": c_name,
            "title": c_name,
            "subtitle": f"Empresa de Transporte · {ca['trucks']} camiones · {len(ca['clients'])} clientes",
            "fuente": ca["fuentes"].most_common(1)[0][0] if ca["fuentes"] else "TODAS",
            "role_label": "Transportista / Logística",
            "recommended_product": "freight",
            "primary_category": top_cat,
            "vertical": "V3_TRANSPORTE",
            "equipment_type": top_eq,
            "shipments": ca["shipments"],
            "trucks": ca["trucks"],
            "tons": round(ca["trucks"] * 26.5, 1),
            "tons_str": _fmt_int_es(ca["trucks"] * 26.5),
            "fob_usd": round(ca["freight_usd"], 0),
            "fob_str": _fmt_usd_compact(ca["freight_usd"]),
            "freight_str": _fmt_usd_compact(ca["freight_usd"]),
            "fob_per_kg": 0.0,
            "cif_per_kg": 0.0,
            "fob_per_ton": 0.0,
            "cif_per_ton": 0.0,
            "top_products": [x[0] for x in ca["categories"].most_common(4)],
            "top_brands": [],
            "top_sachs": [],
            "top_carriers": list(ca["clients"])[:4],
            "primary_payment": f"Flota principal: {top_eq}",
            "primary_cargo": top_eq,
            "aladi_pct": 0,
            "primary_origin": "Corredor Internacional",
            "primary_dest": f"{len(ca['clients'])} dadores actuales",
            "last_date": "Activo",
            "peers_in_category": len(prospect_cards),
            "_search": f"{c_name.lower()} transporte logistica {top_cat.lower()}",
        }
        carrier_cards[c_name] = c_card

    categories_catalog = []
    for cname, ca in sorted(by_category.items(), key=lambda kv: kv[1]["fob_usd"], reverse=True):
        categories_catalog.append({
            "name": cname,
            "vertical": ca["vertical"],
            "shipments": ca["shipments"],
            "companies_count": len(ca["prospect_ids"]),
            "fob_usd": round(ca["fob_usd"], 0),
            "fob_str": _fmt_usd_compact(ca["fob_usd"]),
            "tons_str": _fmt_int_es(ca["kg"] / 1000.0),
            "top_brands": [x[0] for x in ca["brands"].most_common(5)],
            "top_sachs": [x[0] for x in ca["sachs"].most_common(5)],
        })

    _CT_INDEX_CACHE = {
        "prospect_cards": prospect_cards,
        "brand_cards": brand_cards,
        "carrier_cards": carrier_cards,
        "categories_catalog": categories_catalog,
        "summary": {
            "total_shipments": _fmt_int_es(len(shipments)),
            "total_companies": _fmt_int_es(len(prospect_cards)),
            "total_brands": _fmt_int_es(len(by_brand)),
            "total_carriers": _fmt_int_es(len(by_carrier)),
            "country_pairs": [k for k, _ in by_country_pair.most_common(6)],
            "transport_modes": [k for k, _ in by_transport_mode.most_common(5)],
        },
    }
    _CT_INDEX_TIME = now
    _CT_INGEST_VER = latest_ver
    return _CT_INDEX_CACHE


async def search_crosstrade_entities(db: AsyncSession, q: str, limit: int = 12) -> List[Dict[str, Any]]:
    """Busca en vivo Empresas Comex, Marcas Comerciales y Empresas de Transporte."""
    idx = await get_crosstrade_index(db)
    term = (q or "").strip().lower()
    if len(term) < 2:
        return []

    matches: List[Dict[str, Any]] = []

    # 1. Empresas (Importadores / Exportadores)
    for card in idx["prospect_cards"].values():
        if term in card["_search"]:
            score = 100 if card["title"].lower().startswith(term) else (80 if term in card["title"].lower() else 50)
            matches.append((score, card["fob_usd"], card))

    # 2. Marcas comerciales
    for card in idx["brand_cards"].values():
        if term in card["title"].lower():
            score = 95 if card["title"].lower().startswith(term) else 70
            matches.append((score, card["fob_usd"], card))

    # 3. Empresas de transporte
    for card in idx["carrier_cards"].values():
        if term in card["title"].lower():
            score = 90 if card["title"].lower().startswith(term) else 65
            matches.append((score, card["fob_usd"], card))

    matches.sort(key=lambda x: (-x[0], -x[1]))

    results = []
    for _, _, c in matches[:limit]:
        out = {k: v for k, v in c.items() if not k.startswith("_")}
        results.append(out)
    return results
