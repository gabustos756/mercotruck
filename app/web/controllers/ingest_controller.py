"""
CrossTrade Multi-Country & Multi-Customs Ingestion Controller (Superadmin)
Permite ingestar archivos Excel de comercio exterior para cualquier país y aduana
(Argentina, Chile, Brasil, Paraguay, Uruguay, Perú, Bolivia, etc.), vía de transporte
(Terrestre, Marítimo, Aéreo) y tipo de carga (FTL / todas las cargas), con desduplicación
idempotente por (fuente, document_id) y actualización inmediata de cachés.
"""
import os
import tempfile
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Request, Depends, UploadFile, File, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.core.database import get_db
from app.core.auth import get_current_superadmin_web
from app.domain.models.user import User
from app.domain.models.prospect import Prospect, ProspectFuente
from app.domain.models.shipment import SofttradeShipment
from app.etl.parsers.softtrade_parser import parse_softtrade_impo, parse_softtrade_expo
from app.web.jinja import templates

router = APIRouter(prefix="/admin/ingestas", tags=["CrossTrade Multi-Country Ingestion"])

COUNTRIES_CATALOG = [
    "Argentina",
    "Chile",
    "Brasil",
    "Paraguay",
    "Uruguay",
    "Perú",
    "Bolivia",
    "Colombia",
    "Ecuador",
    "México",
]


def _fmt_int(val: float) -> str:
    return f"{int(round(val or 0)):,}".replace(",", ".")


def _fmt_usd(val: float) -> str:
    n = max(0.0, float(val or 0.0))
    if n >= 1_000_000:
        return f"USD {n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"USD {_fmt_int(n / 1000.0)}K"
    return f"USD {_fmt_int(n)}"


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def admin_ingest_page(
    request: Request,
    msg: Optional[str] = Query(None),
    err: Optional[str] = Query(None),
    current_user: User = Depends(get_current_superadmin_web),
    db: AsyncSession = Depends(get_db),
):
    """Panel Superadmin para auditar cobertura por país/aduana e ingestar nuevas sábanas Excel."""
    corridor_q = (
        select(
            func.coalesce(SofttradeShipment.origin_country, "Argentina").label("orig_c"),
            func.coalesce(SofttradeShipment.destination_country, "Chile").label("dest_c"),
            SofttradeShipment.fuente,
            func.coalesce(SofttradeShipment.transport_mode, "CARRETERO-TERRESTRE").label("via"),
            func.count(SofttradeShipment.id).label("ops"),
            func.coalesce(func.sum(SofttradeShipment.fob_usd), 0.0).label("fob"),
            func.min(SofttradeShipment.shipment_date).label("min_dt"),
            func.max(SofttradeShipment.shipment_date).label("max_dt"),
        )
        .group_by("orig_c", "dest_c", SofttradeShipment.fuente, "via")
        .order_by(func.count(SofttradeShipment.id).desc())
    )
    corridors_raw = (await db.execute(corridor_q)).all()

    corridors = []
    total_ops = 0
    total_fob = 0.0
    max_dt_global = None
    distinct_countries = set()

    for r in corridors_raw:
        total_ops += int(r.ops or 0)
        total_fob += float(r.fob or 0.0)
        distinct_countries.add(r.orig_c)
        distinct_countries.add(r.dest_c)
        if r.max_dt and (max_dt_global is None or r.max_dt > max_dt_global):
            max_dt_global = r.max_dt
        corridors.append({
            "origin_country": r.orig_c,
            "destination_country": r.dest_c,
            "fuente": r.fuente,
            "via": r.via,
            "ops": _fmt_int(r.ops),
            "fob_str": _fmt_usd(r.fob),
            "min_dt": r.min_dt.strftime("%d/%m/%Y") if r.min_dt else "—",
            "max_dt": r.max_dt.strftime("%d/%m/%Y") if r.max_dt else "—",
        })

    total_prospects = (await db.execute(select(func.count(Prospect.id)))).scalar_one()

    return templates.TemplateResponse(
        request=request,
        name="admin_ingest.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "corridors": corridors,
            "countries_catalog": COUNTRIES_CATALOG,
            "summary": {
                "total_ops": _fmt_int(total_ops),
                "total_fob": _fmt_usd(total_fob),
                "total_prospects": _fmt_int(total_prospects),
                "countries_count": len(distinct_countries),
                "max_date_str": max_dt_global.strftime("%d/%m/%Y") if max_dt_global else "—",
            },
            "msg": msg,
            "err": err,
        },
    )


@router.post("/upload")
async def admin_ingest_upload(
    file: UploadFile = File(...),
    fuente: str = Form("IMPO"),
    origin_country: str = Form("Argentina"),
    destination_country: str = Form("Brasil"),
    road_only: Optional[str] = Form(None),
    ftl_only: Optional[str] = Form(None),
    current_user: User = Depends(get_current_superadmin_web),
    db: AsyncSession = Depends(get_db),
):
    """Ingesta idempotente de un archivo Excel aduanero para cualquier país/aduana y actualiza las cachés."""
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xlsm")):
        return RedirectResponse(url="/admin/ingestas?err=El+archivo+debe+ser+Excel+(.xlsx)", status_code=303)

    fuente_clean = "EXPO" if (fuente or "").upper().strip() == "EXPO" else "IMPO"
    orig_c = (origin_country or "Argentina").strip()
    dest_c = (destination_country or "Brasil").strip()
    only_road = road_only == "on"
    only_ftl = ftl_only == "on"

    tmp_path = None
    try:
        raw_bytes = await file.read()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            tmp.write(raw_bytes)
            tmp_path = tmp.name

        if fuente_clean == "EXPO":
            parsed_rows = parse_softtrade_expo(
                tmp_path,
                road_only=only_road,
                ftl_only=only_ftl,
                default_origin_country=orig_c,
                default_destination_country=dest_c,
            )
        else:
            parsed_rows = parse_softtrade_impo(
                tmp_path,
                road_only=only_road,
                ftl_only=only_ftl,
                default_origin_country=orig_c,
                default_destination_country=dest_c,
            )

        if not parsed_rows:
            return RedirectResponse(
                url="/admin/ingestas?err=No+se+encontraron+despachos+v%C3%A1lidos+con+esos+filtros.+Prob%C3%A1+destildar+Solo+FTL+o+Solo+Terrestre.",
                status_code=303,
            )

        # Desduplicación por (fuente, document_id)
        existing_docs = {
            (r[0] or "").upper()
            for r in (
                await db.execute(
                    select(SofttradeShipment.document_id).where(SofttradeShipment.fuente == fuente_clean)
                )
            ).all()
        }

        # Mapa de prospects existentes por nombre normalizado + fuente
        existing_prospects_rows = (await db.execute(select(Prospect))).scalars().all()
        prospect_map = {}
        for p in existing_prospects_rows:
            pf = p.fuente.value if hasattr(p.fuente, "value") else str(p.fuente)
            prospect_map[(p.name.strip().upper(), pf.upper())] = p

        inserted_shipments = 0
        skipped_dups = 0
        new_prospects = 0
        touched_prospects = set()

        for row in parsed_rows:
            doc_id = (row.get("document_id") or "").strip()
            if not doc_id:
                continue
            if doc_id.upper() in existing_docs:
                skipped_dups += 1
                continue

            emp_name = (row.get("prospect_name") or "").strip()
            if not emp_name:
                continue

            p_key = (emp_name.upper(), fuente_clean)
            prospect = prospect_map.get(p_key)
            if not prospect:
                prospect = Prospect(
                    name=emp_name,
                    tax_id=row.get("prospect_tax_id"),
                    fuente=ProspectFuente.EXPO if fuente_clean == "EXPO" else ProspectFuente.IMPO,
                    primary_category=row.get("category") or "Otros",
                    equipment_type=row.get("equipment_type") or "SECO",
                    total_shipments=0,
                    total_trucks=0,
                    total_freight_usd=0.0,
                    avg_freight_per_truck_usd=0.0,
                )
                db.add(prospect)
                await db.flush()
                prospect_map[p_key] = prospect
                new_prospects += 1

            s = SofttradeShipment(
                prospect_id=prospect.id,
                fuente=fuente_clean,
                document_id=doc_id,
                item=row.get("item"),
                shipment_date=row.get("shipment_date"),
                customs_sach_code=row.get("customs_sach_code"),
                customs_office=row.get("customs_office"),
                origin_str=row.get("origin_str") or orig_c.upper(),
                destination_str=row.get("destination_str") or dest_c.upper(),
                border_crossing=row.get("border_crossing"),
                carrier_name=row.get("carrier_name"),
                gross_weight_kg=float(row.get("gross_weight_kg") or 0.0),
                bultos_count=int(row.get("bultos_count") or 0),
                trucks_count=int(row.get("trucks_count") or 0),
                is_ftl=bool(row.get("is_ftl", True)),
                freight_usd=float(row.get("freight_usd") or 0.0),
                freight_per_truck_usd=float(row.get("freight_per_truck_usd") or 0.0),
                raw_freight_per_truck_usd=float(row.get("raw_freight_per_truck_usd") or 0.0),
                estimated_real_freight_per_truck_usd=float(row.get("estimated_real_freight_per_truck_usd") or 0.0),
                incoterm=row.get("incoterm"),
                equipment_type=row.get("equipment_type") or "SECO",
                stowage_type=row.get("stowage_type"),
                fob_usd=float(row.get("fob_usd") or 0.0),
                cif_usd=float(row.get("cif_usd") or 0.0),
                transport_mode=row.get("transport_mode") or "CARRETERO-TERRESTRE",
                origin_country=row.get("origin_country") or orig_c,
                destination_country=row.get("destination_country") or dest_c,
                brand_name=row.get("brand_name"),
                variety_desc=row.get("variety_desc"),
                fob_unit_usd=float(row.get("fob_unit_usd") or 0.0),
                cif_unit_usd=float(row.get("cif_unit_usd") or 0.0),
                commercial_qty=float(row.get("commercial_qty") or 0.0),
                commercial_unit=row.get("commercial_unit"),
                insurance_usd=float(row.get("insurance_usd") or 0.0),
                advalorem_usd=float(row.get("advalorem_usd") or 0.0),
                advalorem_pct=float(row.get("advalorem_pct") or 0.0),
                aladi_agreement=row.get("aladi_agreement"),
                payment_terms=row.get("payment_terms"),
                cargo_type=row.get("cargo_type") or "GENERAL",
                agent_name=row.get("agent_name"),
                merchandise_desc=row.get("merchandise_desc"),
                product_clean=row.get("product_clean"),
                category=row.get("category") or "Otros",
            )
            db.add(s)
            existing_docs.add(doc_id.upper())
            inserted_shipments += 1

            prospect.total_shipments = int(prospect.total_shipments or 0) + 1
            prospect.total_trucks = int(prospect.total_trucks or 0) + int(s.trucks_count or 0)
            prospect.total_freight_usd = float(prospect.total_freight_usd or 0.0) + float(s.freight_usd or 0.0)
            if prospect.total_trucks > 0 and prospect.total_freight_usd > 0:
                prospect.avg_freight_per_truck_usd = round(prospect.total_freight_usd / prospect.total_trucks, 2)
            if s.shipment_date and (not prospect.last_shipment_date or s.shipment_date > prospect.last_shipment_date):
                prospect.last_shipment_date = s.shipment_date
            touched_prospects.add(prospect.id)

        await db.commit()

        # Refrescar todas las cachés en memoria al instante
        try:
            from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
            from app.domain.services.crosstrade_intel import clear_crosstrade_index_cache
            from app.domain.services.crosstrade_workspace import clear_crosstrade_workspace_cache
            clear_evaluated_prospects_cache()
            clear_crosstrade_index_cache()
            clear_crosstrade_workspace_cache()
        except Exception:
            pass

        msg_txt = quote(
            f"Ingesta {orig_c} → {dest_c} ({fuente_clean}) completada: {inserted_shipments} despachos nuevos, "
            f"{new_prospects} empresas nuevas ({skipped_dups} duplicados omitidos)."
        )
        return RedirectResponse(url=f"/admin/ingestas?msg={msg_txt}", status_code=303)
    except Exception as e:
        await db.rollback()
        return RedirectResponse(url=f"/admin/ingestas?err={quote('Error al procesar Excel: ' + str(e)[:140])}", status_code=303)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
