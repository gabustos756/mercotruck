"""
CrossTrade Shared Customs Ingestion Service
Lógica única compartida entre:
  - Panel Superadmin `/admin/ingestas` (ejecución asíncrona en background thread con progreso persistido en PostgreSQL)
  - CLI `scripts/ingest_softtrade.py` (cargas masivas por carpeta o archivo individual)

Características:
  - Auto-lectura de la hoja `Parámetros` de Softtrade (IMPO/EXPO, origen, destino, período, transporte)
  - Desduplicación idempotente por (fuente, UPPER(document_id), UPPER(prospect_name))
  - Enriquecimiento geográfico de 5 niveles para corredor Argentina <-> Chile (preservando contrapartes en otros corredores)
  - Inserción en lotes (`bulk_save_objects`) para alta velocidad sin bloquear Uvicorn
  - Registro persistente en `ingest_jobs` (seguro para despliegues con 2+ workers Uvicorn)
"""
import logging
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.database import SyncSessionLocal
from app.domain.models.client_master_profile import ClientMasterProfile
from app.domain.models.ingest_job import IngestJob
from app.domain.models.prospect import Prospect, ProspectFuente
from app.domain.models.route import MercotruckRoute
from app.domain.models.shipment import SofttradeShipment
from app.domain.services.entity_linker import (
    clean_company_name,
    clean_tax_id,
    infer_shipment_route,
    is_chilean_city,
)
from app.domain.services.pricing_engine import PricingEngine
from app.etl.parsers.softtrade_parser import (
    detect_softtrade_metadata,
    normalize_country_name,
    parse_softtrade_expo,
    parse_softtrade_impo,
)

logger = logging.getLogger("CrossTradeIngest")


async def get_latest_ingest_version(db: AsyncSession) -> int:
    """Devuelve el último IngestJob DONE en PostgreSQL (<1ms) para sincronizar cachés entre workers Uvicorn."""
    try:
        res = await db.execute(
            select(func.coalesce(func.max(IngestJob.id), 0)).where(IngestJob.status == "DONE")
        )
        return int(res.scalar_one() or 0)
    except Exception:
        return 0


def invalidate_all_caches() -> None:
    """Refresca todas las cachés en memoria de este proceso Uvicorn."""
    try:
        from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
        clear_evaluated_prospects_cache()
    except Exception:
        pass
    try:
        from app.domain.services.crosstrade_intel import clear_crosstrade_index_cache
        clear_crosstrade_index_cache()
    except Exception:
        pass
    try:
        from app.domain.services.crosstrade_workspace import clear_crosstrade_workspace_cache
        clear_crosstrade_workspace_cache()
    except Exception:
        pass


def _load_enrichment_maps(db: Session) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    """Carga Padrón Fijo (ClientMasterProfile) e Histórico Mercotruck para enriquecer corredor Arg <-> Chile."""
    master_profile_map: Dict[str, Dict[str, Any]] = {}
    for prof in db.query(ClientMasterProfile).all():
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
            "notes": prof.notes,
        }
        master_profile_map[prof.normalized_key] = d
        clean_r = clean_tax_id(prof.tax_id or "")
        if clean_r:
            master_profile_map[f"RUT:{clean_r}"] = d

    hist_routes: List[Dict[str, Any]] = []
    historic_entity_map: Dict[str, Dict[str, Any]] = {}
    for r in db.query(MercotruckRoute).all():
        rd = {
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
            "origin_lat": r.origin_lat,
            "origin_lon": r.origin_lon,
            "dest_lat": r.dest_lat,
            "dest_lon": r.dest_lon,
        }
        hist_routes.append(rd)
        client_c = clean_company_name(r.client_name or "")
        customer_c = clean_company_name(r.customer_name or "")
        r_dir = "EXPO" if is_chilean_city(r.origin or "") else "IMPO"
        data_dict = {
            "origin": r.origin,
            "destination": r.destination,
            "shipper": r.shipper_name or r.client_name,
            "customer": r.customer_name or r.client_name,
            "trade_name": r.client_name,
            "equipment_type": rd["equipment_type"],
        }
        if client_c and len(client_c) > 2:
            historic_entity_map[f"{client_c}:{r_dir}"] = data_dict
            historic_entity_map.setdefault(client_c, data_dict)
        if customer_c and len(customer_c) > 2:
            historic_entity_map[f"{customer_c}:{r_dir}"] = data_dict
            historic_entity_map.setdefault(customer_c, data_dict)

    return master_profile_map, historic_entity_map, hist_routes


def _update_job(
    db: Session,
    job: Optional[IngestJob],
    *,
    status: Optional[str] = None,
    progress_pct: Optional[int] = None,
    stage_message: Optional[str] = None,
    **kwargs: Any,
) -> None:
    if job is None:
        return
    if status is not None:
        job.status = status
    if progress_pct is not None:
        job.progress_pct = max(0, min(100, int(progress_pct)))
    if stage_message is not None:
        job.stage_message = stage_message[:255]
    for k, v in kwargs.items():
        if hasattr(job, k):
            setattr(job, k, v)
    db.commit()


def create_ingest_job(
    db: Session,
    *,
    filename: str,
    fuente: str,
    origin_country: str,
    destination_country: str,
    road_only: bool = False,
    ftl_only: bool = False,
    period_label: Optional[str] = None,
    transport_filter: Optional[str] = None,
    source: str = "WEB",
    created_by_email: Optional[str] = None,
) -> IngestJob:
    job = IngestJob(
        source=source,
        filename=filename[:255],
        fuente="EXPO" if (fuente or "").upper().strip() == "EXPO" else "IMPO",
        origin_country=normalize_country_name(origin_country, "Argentina")[:80],
        destination_country=normalize_country_name(destination_country, "Chile")[:80],
        period_label=(period_label or "")[:120] or None,
        transport_filter=(transport_filter or "")[:100] or None,
        road_only=bool(road_only),
        ftl_only=bool(ftl_only),
        status="QUEUED",
        progress_pct=5,
        stage_message="Archivo recibido. En cola para lectura...",
        created_by_email=created_by_email,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def execute_ingest_on_session(
    db: Session,
    file_path: str,
    *,
    fuente: Optional[str] = None,
    origin_country: Optional[str] = None,
    destination_country: Optional[str] = None,
    road_only: bool = False,
    ftl_only: bool = False,
    job: Optional[IngestJob] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Ejecuta la ingesta completa de un archivo Excel aduanero sobre una sesión síncrona de PostgreSQL.
    Retorna un diccionario de auditoría con todas las métricas.
    """
    meta = detect_softtrade_metadata(file_path, original_filename=(job.filename if job else os.path.basename(file_path)))
    fuente_clean = "EXPO" if (fuente or meta.get("fuente") or "IMPO").upper().strip() == "EXPO" else "IMPO"
    orig_c = normalize_country_name(origin_country or meta.get("origin_country"), "Argentina" if fuente_clean == "IMPO" else "Chile")
    dest_c = normalize_country_name(destination_country or meta.get("destination_country"), "Chile" if fuente_clean == "IMPO" else "Argentina")

    _update_job(
        db,
        job,
        status="PARSING",
        progress_pct=12,
        stage_message=f"Leyendo Excel {os.path.basename(file_path)} ({fuente_clean} {orig_c} → {dest_c})...",
        fuente=fuente_clean,
        origin_country=orig_c,
        destination_country=dest_c,
        period_label=(job.period_label if job and job.period_label else meta.get("period_label")),
        transport_filter=(job.transport_filter if job and job.transport_filter else meta.get("transport_filter")),
        started_at=datetime.utcnow(),
    )

    parse_stats: Dict[str, int] = {}
    if fuente_clean == "EXPO":
        parsed_rows = parse_softtrade_expo(
            file_path,
            road_only=road_only,
            ftl_only=ftl_only,
            default_origin_country=orig_c,
            default_destination_country=dest_c,
            parse_stats=parse_stats,
        )
    else:
        parsed_rows = parse_softtrade_impo(
            file_path,
            road_only=road_only,
            ftl_only=ftl_only,
            default_origin_country=orig_c,
            default_destination_country=dest_c,
            parse_stats=parse_stats,
        )

    raw_rows_count = int(parse_stats.get("raw_rows_count", 0))
    skipped_no_company = int(parse_stats.get("skipped_no_company", 0))

    if not parsed_rows:
        msg = "No se encontraron despachos válidos con esos filtros (probá destildar Solo FTL o Solo Terrestre)."
        _update_job(
            db,
            job,
            status="FAILED",
            progress_pct=100,
            stage_message=msg,
            raw_rows_count=raw_rows_count,
            skipped_no_company=skipped_no_company,
            parsed_shipments=0,
            error_message=msg,
            finished_at=datetime.utcnow(),
        )
        return {
            "status": "FAILED",
            "error": msg,
            "meta": meta,
            "fuente": fuente_clean,
            "origin_country": orig_c,
            "destination_country": dest_c,
            "raw_rows_count": raw_rows_count,
            "skipped_no_company": skipped_no_company,
            "parsed_shipments": 0,
            "inserted_shipments": 0,
            "skipped_duplicates": 0,
            "new_prospects": 0,
            "updated_prospects": 0,
        }

    _update_job(
        db,
        job,
        status="INGESTING",
        progress_pct=35,
        stage_message=f"Consolidados {len(parsed_rows):,} despachos. Verificando duplicados y empresas...",
        raw_rows_count=raw_rows_count,
        skipped_no_company=skipped_no_company,
        parsed_shipments=len(parsed_rows),
    )

    # Desduplicación idempotente por (fuente, UPPER(document_id), UPPER(prospect_name))
    existing_doc_keys = {
        (
            (doc_id or "").strip().upper(),
            (p_name or "").strip().upper(),
        )
        for doc_id, p_name in (
            db.query(SofttradeShipment.document_id, Prospect.name)
            .join(Prospect, SofttradeShipment.prospect_id == Prospect.id)
            .filter(SofttradeShipment.fuente == fuente_clean)
            .all()
        )
    }

    existing_prospects_rows = db.query(Prospect).all()
    prospect_map: Dict[Tuple[str, str], Prospect] = {}
    for p in existing_prospects_rows:
        pf = p.fuente.value if hasattr(p.fuente, "value") else str(p.fuente)
        prospect_map[(p.name.strip().upper(), pf.upper())] = p

    # Cargar mapas de enriquecimiento geográfico si alguna fila corresponde a Arg <-> Chile
    has_ar_cl = any(
        {row.get("origin_country"), row.get("destination_country")} <= {"Argentina", "Chile"}
        for row in parsed_rows
    )
    master_profile_map: Dict[str, Dict[str, Any]] = {}
    historic_entity_map: Dict[str, Dict[str, Any]] = {}
    hist_routes: List[Dict[str, Any]] = []
    if has_ar_cl:
        master_profile_map, historic_entity_map, hist_routes = _load_enrichment_maps(db)

    _update_job(
        db,
        job,
        progress_pct=50,
        stage_message="Enriqueciendo rutas y preparando inserción en lotes...",
    )

    skipped_dups = 0
    new_prospects_count = 0
    touched_prospect_ids = set()
    to_insert: List[SofttradeShipment] = []
    new_prospect_keys_dry = set()

    for row in parsed_rows:
        doc_id = (row.get("document_id") or "").strip()
        emp_name = (row.get("prospect_name") or "").strip()
        if not doc_id or not emp_name:
            continue

        dedup_key = (doc_id.upper(), emp_name.upper())
        if dedup_key in existing_doc_keys:
            skipped_dups += 1
            continue
        existing_doc_keys.add(dedup_key)

        row_orig_c = row.get("origin_country") or orig_c
        row_dest_c = row.get("destination_country") or dest_c
        is_ar_cl_row = {row_orig_c, row_dest_c} <= {"Argentina", "Chile"}

        # Enriquecimiento de 5 niveles para Argentina <-> Chile; preserva contrapartes explícitas en Paraguay/Brasil
        real_orig_city = row.get("origin_str") or row_orig_c.upper()
        real_dest_city = row.get("destination_str") or row_dest_c.upper()
        customs_office_code = f"ADUANA {row.get('customs_office') or real_dest_city}"
        shipper_name = row.get("shipper_name")
        consignee_name = row.get("consignee_name") or emp_name
        geo_level = "RAW_CUSTOMS"
        trade_name_inferred = None

        if is_ar_cl_row:
            infer_res = infer_shipment_route(
                {
                    "fuente": fuente_clean,
                    "prospect_name": emp_name,
                    "prospect_tax_id": row.get("prospect_tax_id") or "",
                    "origin_str": row.get("origin_str"),
                    "destination_str": row.get("destination_str"),
                    "border_crossing": row.get("border_crossing"),
                    "category": row.get("category"),
                    "merchandise_desc": row.get("merchandise_desc"),
                    "document_id": doc_id,
                    "freight_per_truck_usd": row.get("estimated_real_freight_per_truck_usd") or row.get("freight_per_truck_usd"),
                },
                historic_entity_map=historic_entity_map,
                routes_cache=hist_routes,
                master_profile_map=master_profile_map,
            )
            p_mode = infer_res.get("pallet_mode") or "AUTO"
            if p_mode != "AUTO" and row.get("is_ftl"):
                re_eval = PricingEngine.evaluate_ftl_shipment(
                    gross_weight_kg=float(row.get("gross_weight_kg") or 0.0),
                    bultos=int(row.get("bultos_count") or 0),
                    freight_total_usd=float(row.get("freight_usd") or 0.0),
                    fuente=fuente_clean,
                    pallet_mode=p_mode,
                )
                if re_eval["is_ftl"] and re_eval["trucks_count"] > 0:
                    row["trucks_count"] = re_eval["trucks_count"]
                    row["raw_freight_per_truck_usd"] = re_eval["raw_freight_per_truck_usd"]
                    real_cam = PricingEngine.calibrate_real_freight_usd(
                        raw_freight_per_truck_usd=re_eval["raw_freight_per_truck_usd"],
                        incoterm=row.get("incoterm") or "",
                        origin_str=infer_res["real_origin_city"],
                        fuente=fuente_clean,
                    )
                    row["estimated_real_freight_per_truck_usd"] = real_cam
                    row["freight_per_truck_usd"] = real_cam
                    row["stowage_type"] = re_eval["stowage_type"]

            if infer_res.get("override_equipment"):
                row["equipment_type"] = infer_res["override_equipment"]

            real_orig_city = infer_res["real_origin_city"]
            real_dest_city = infer_res["real_destination_city"]
            customs_office_code = infer_res["customs_office_code"]
            shipper_name = shipper_name or infer_res["shipper_name"]
            consignee_name = infer_res["consignee_name"] or consignee_name
            geo_level = infer_res["geo_inference_level"]
            trade_name_inferred = infer_res.get("trade_name")

        p_key = (emp_name.upper(), fuente_clean)
        if dry_run:
            if p_key not in prospect_map and p_key not in new_prospect_keys_dry:
                new_prospect_keys_dry.add(p_key)
                new_prospects_count += 1
            to_insert.append(SofttradeShipment(document_id=doc_id, fuente=fuente_clean, is_ftl=bool(row.get("is_ftl", True))))
            continue

        prospect = prospect_map.get(p_key)
        if not prospect:
            prospect = Prospect(
                name=emp_name,
                trade_name=trade_name_inferred,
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
            db.flush()
            prospect_map[p_key] = prospect
            new_prospects_count += 1
        else:
            if not prospect.tax_id and row.get("prospect_tax_id"):
                prospect.tax_id = row.get("prospect_tax_id")
            if not prospect.trade_name and trade_name_inferred:
                prospect.trade_name = trade_name_inferred

        s_obj = SofttradeShipment(
            prospect_id=prospect.id,
            fuente=fuente_clean,
            document_id=doc_id[:100],
            item=(row.get("item") or "")[:50] or None,
            shipment_date=row.get("shipment_date"),
            customs_sach_code=(row.get("customs_sach_code") or "")[:50] or None,
            customs_office=(row.get("customs_office") or "")[:100] or None,
            origin_str=(row.get("origin_str") or row_orig_c.upper())[:150],
            destination_str=(row.get("destination_str") or row_dest_c.upper())[:150],
            border_crossing=(row.get("border_crossing") or "")[:150] or None,
            carrier_name=(row.get("carrier_name") or "")[:255] or None,
            gross_weight_kg=float(row.get("gross_weight_kg") or 0.0),
            bultos_count=int(row.get("bultos_count") or 0),
            trucks_count=int(row.get("trucks_count") or 0),
            is_ftl=bool(row.get("is_ftl", True)),
            freight_usd=float(row.get("freight_usd") or 0.0),
            freight_per_truck_usd=float(row.get("freight_per_truck_usd") or 0.0),
            raw_freight_per_truck_usd=float(row.get("raw_freight_per_truck_usd") or 0.0),
            estimated_real_freight_per_truck_usd=float(row.get("estimated_real_freight_per_truck_usd") or 0.0),
            incoterm=(row.get("incoterm") or "")[:30] or None,
            equipment_type=(row.get("equipment_type") or "SECO")[:30],
            stowage_type=(row.get("stowage_type") or "")[:100] or None,
            fob_usd=float(row.get("fob_usd") or 0.0),
            cif_usd=float(row.get("cif_usd") or 0.0),
            transport_mode=(row.get("transport_mode") or "CARRETERO-TERRESTRE")[:60],
            origin_country=row_orig_c[:80],
            destination_country=row_dest_c[:80],
            brand_name=(row.get("brand_name") or "")[:160] or None,
            variety_desc=(row.get("variety_desc") or "")[:255] or None,
            fob_unit_usd=float(row.get("fob_unit_usd") or 0.0),
            cif_unit_usd=float(row.get("cif_unit_usd") or 0.0),
            commercial_qty=float(row.get("commercial_qty") or 0.0),
            commercial_unit=(row.get("commercial_unit") or "")[:60] or None,
            insurance_usd=float(row.get("insurance_usd") or 0.0),
            advalorem_usd=float(row.get("advalorem_usd") or 0.0),
            advalorem_pct=float(row.get("advalorem_pct") or 0.0),
            aladi_agreement=(row.get("aladi_agreement") or "")[:60] or None,
            payment_terms=(row.get("payment_terms") or "")[:120] or None,
            cargo_type=(row.get("cargo_type") or "GENERAL")[:60],
            agent_name=(row.get("agent_name") or "")[:255] or None,
            merchandise_desc=row.get("merchandise_desc"),
            product_clean=(row.get("product_clean") or "")[:200] or None,
            category=(row.get("category") or "Otros")[:100],
            real_origin_city=(real_orig_city or "")[:150] or None,
            real_destination_city=(real_dest_city or "")[:150] or None,
            customs_office_code=(customs_office_code or "")[:100] or None,
            shipper_name=(shipper_name or "")[:255] or None,
            consignee_name=(consignee_name or "")[:255] or None,
            geo_inference_level=geo_level[:50],
        )
        to_insert.append(s_obj)

        prospect.total_shipments = int(prospect.total_shipments or 0) + 1
        if s_obj.is_ftl and s_obj.trucks_count > 0:
            prospect.total_trucks = int(prospect.total_trucks or 0) + int(s_obj.trucks_count)
            prospect.total_freight_usd = float(prospect.total_freight_usd or 0.0) + float(s_obj.freight_usd or 0.0)
            if prospect.total_trucks > 0 and prospect.total_freight_usd > 0:
                prospect.avg_freight_per_truck_usd = round(prospect.total_freight_usd / prospect.total_trucks, 2)
        if s_obj.shipment_date and (not prospect.last_shipment_date or s_obj.shipment_date > prospect.last_shipment_date):
            prospect.last_shipment_date = s_obj.shipment_date
        touched_prospect_ids.add(prospect.id)

    inserted_count = len(to_insert)
    ftl_inserted = sum(1 for x in to_insert if x.is_ftl)

    if dry_run:
        return {
            "status": "DRY_RUN",
            "meta": meta,
            "fuente": fuente_clean,
            "origin_country": orig_c,
            "destination_country": dest_c,
            "raw_rows_count": raw_rows_count,
            "skipped_no_company": skipped_no_company,
            "parsed_shipments": len(parsed_rows),
            "inserted_shipments": inserted_count,
            "ftl_inserted": ftl_inserted,
            "ltl_inserted": inserted_count - ftl_inserted,
            "skipped_duplicates": skipped_dups,
            "new_prospects": new_prospects_count,
            "updated_prospects": 0,
        }

    # Inserción en lotes de 1.000 filas con progreso en vivo
    chunk_size = 1000
    total_chunks = max(1, (inserted_count + chunk_size - 1) // chunk_size)
    for idx_chunk in range(total_chunks):
        chunk = to_insert[idx_chunk * chunk_size : (idx_chunk + 1) * chunk_size]
        if chunk:
            db.bulk_save_objects(chunk)
            db.flush()
        pct = 55 + int(40 * (idx_chunk + 1) / total_chunks)
        _update_job(
            db,
            job,
            progress_pct=pct,
            stage_message=f"Insertando lote {idx_chunk + 1}/{total_chunks} ({min((idx_chunk + 1) * chunk_size, inserted_count):,}/{inserted_count:,} despachos)...",
        )

    db.commit()
    invalidate_all_caches()

    updated_prospects_count = max(0, len(touched_prospect_ids) - new_prospects_count)
    done_msg = (
        f"Completado ({orig_c} → {dest_c} · {fuente_clean}): "
        f"{inserted_count:,} despachos nuevos ({ftl_inserted:,} FTL), "
        f"{new_prospects_count:,} empresas nuevas, {skipped_dups:,} duplicados omitidos."
    )
    _update_job(
        db,
        job,
        status="DONE",
        progress_pct=100,
        stage_message=done_msg,
        inserted_shipments=inserted_count,
        skipped_duplicates=skipped_dups,
        new_prospects=new_prospects_count,
        updated_prospects=updated_prospects_count,
        finished_at=datetime.utcnow(),
    )

    return {
        "status": "DONE",
        "job_id": job.id if job else None,
        "meta": meta,
        "fuente": fuente_clean,
        "origin_country": orig_c,
        "destination_country": dest_c,
        "raw_rows_count": raw_rows_count,
        "skipped_no_company": skipped_no_company,
        "parsed_shipments": len(parsed_rows),
        "inserted_shipments": inserted_count,
        "ftl_inserted": ftl_inserted,
        "ltl_inserted": inserted_count - ftl_inserted,
        "skipped_duplicates": skipped_dups,
        "new_prospects": new_prospects_count,
        "updated_prospects": updated_prospects_count,
    }


def run_ingest_job_worker(job_id: int, file_path: str, delete_file_after: bool = True) -> None:
    """Ejecuta un IngestJob persistido en un hilo background con sesión propia."""
    db = SyncSessionLocal()
    try:
        job = db.query(IngestJob).filter(IngestJob.id == job_id).first()
        if not job:
            return
        execute_ingest_on_session(
            db,
            file_path,
            fuente=job.fuente,
            origin_country=job.origin_country,
            destination_country=job.destination_country,
            road_only=bool(job.road_only),
            ftl_only=bool(job.ftl_only),
            job=job,
            dry_run=False,
        )
    except Exception as exc:
        logger.error(f"Error en IngestJob #{job_id}: {exc}", exc_info=True)
        db.rollback()
        try:
            job = db.query(IngestJob).filter(IngestJob.id == job_id).first()
            if job:
                _update_job(
                    db,
                    job,
                    status="FAILED",
                    progress_pct=100,
                    stage_message=f"Error al procesar Excel: {str(exc)[:200]}",
                    error_message=str(exc)[:1000],
                    finished_at=datetime.utcnow(),
                )
        except Exception:
            db.rollback()
    finally:
        db.close()
        if delete_file_after and file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass


def start_ingest_job_background(job_id: int, file_path: str, delete_file_after: bool = True) -> threading.Thread:
    """Lanza el procesamiento pesado en un hilo daemon sin bloquear el event loop de FastAPI."""
    t = threading.Thread(
        target=run_ingest_job_worker,
        args=(job_id, file_path, delete_file_after),
        daemon=True,
        name=f"ingest-job-{job_id}",
    )
    t.start()
    return t
