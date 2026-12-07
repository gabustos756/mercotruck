"""
CrossTrade Multi-Country & Multi-Customs Ingestion Controller (Superadmin)
Permite ingestar archivos Excel de comercio exterior para cualquier país y aduana
(Argentina, Chile, Brasil, Paraguay, Uruguay, Perú, Bolivia, etc.), vía de transporte
(Terrestre, Marítimo, Aéreo) y tipo de carga (FTL / todas las cargas).

Características clave:
  - Auto-inspección rápida de la hoja `Parámetros` (`POST /admin/ingestas/inspect`)
  - Procesamiento asíncrono en background thread (`POST /admin/ingestas/upload`) para evitar 504 Gateway Timeout
  - Progreso persistido en PostgreSQL (`ingest_jobs`), compatible con 2+ workers Uvicorn
  - Polling en vivo (`GET /admin/ingestas/jobs/{job_id}`) e historial auditable de cargas Web + CLI
"""
import asyncio
import os
import tempfile
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_superadmin_web
from app.core.database import SyncSessionLocal, get_db
from app.domain.models.ingest_job import IngestJob
from app.domain.models.prospect import Prospect
from app.domain.models.shipment import SofttradeShipment
from app.domain.models.user import User
from app.etl.ingestion_service import create_ingest_job, execute_ingest_on_session, start_ingest_job_background
from app.etl.parsers.softtrade_parser import detect_softtrade_metadata, normalize_country_name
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


def _serialize_job(job: IngestJob) -> dict:
    return {
        "id": job.id,
        "source": job.source,
        "filename": job.filename,
        "fuente": job.fuente,
        "origin_country": job.origin_country or "—",
        "destination_country": job.destination_country or "—",
        "period_label": job.period_label or "—",
        "transport_filter": job.transport_filter or "Todas",
        "road_only": bool(job.road_only),
        "ftl_only": bool(job.ftl_only),
        "status": job.status,
        "progress_pct": int(job.progress_pct or 0),
        "stage_message": job.stage_message or "",
        "raw_rows_count": int(job.raw_rows_count or 0),
        "parsed_shipments": int(job.parsed_shipments or 0),
        "inserted_shipments": int(job.inserted_shipments or 0),
        "skipped_duplicates": int(job.skipped_duplicates or 0),
        "skipped_no_company": int(job.skipped_no_company or 0),
        "new_prospects": int(job.new_prospects or 0),
        "updated_prospects": int(job.updated_prospects or 0),
        "error_message": job.error_message,
        "created_by_email": job.created_by_email or "—",
        "created_at_str": job.created_at.strftime("%d/%m/%Y %H:%M") if job.created_at else "—",
        "finished_at_str": job.finished_at.strftime("%d/%m/%Y %H:%M") if job.finished_at else "—",
    }


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def admin_ingest_page(
    request: Request,
    msg: Optional[str] = Query(None),
    err: Optional[str] = Query(None),
    job_id: Optional[int] = Query(None),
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

    recent_jobs_rows = (
        await db.execute(select(IngestJob).order_by(desc(IngestJob.id)).limit(15))
    ).scalars().all()
    recent_jobs = [_serialize_job(j) for j in recent_jobs_rows]

    active_job = None
    if job_id:
        for j in recent_jobs:
            if j["id"] == job_id:
                active_job = j
                break
    else:
        for j in recent_jobs:
            if j["status"] in ("QUEUED", "PARSING", "INGESTING"):
                active_job = j
                break

    return templates.TemplateResponse(
        request=request,
        name="admin_ingest.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "corridors": corridors,
            "recent_jobs": recent_jobs,
            "active_job": active_job,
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


@router.post("/inspect")
async def admin_ingest_inspect(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_superadmin_web),
):
    """Inspecciona la hoja Parámetros y encabezados de un Excel en <50ms para autocompletar el formulario."""
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="El archivo debe ser Excel (.xlsx o .xlsm)")

    tmp_path = None
    try:
        raw_bytes = await file.read()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            tmp.write(raw_bytes)
            tmp_path = tmp.name

        meta = await asyncio.to_thread(detect_softtrade_metadata, tmp_path, file.filename)
        return JSONResponse({
            "ok": True,
            "filename": file.filename,
            "detected": meta.get("detected", False),
            "fuente": meta.get("fuente") or "IMPO",
            "origin_country": meta.get("origin_country") or "Argentina",
            "destination_country": meta.get("destination_country") or "Chile",
            "period_label": meta.get("period_label"),
            "transport_filter": meta.get("transport_filter"),
            "road_suggested": bool(meta.get("road_suggested", False)),
            "schema_hint": meta.get("schema_hint", "GENERIC"),
            "has_probable_entities": bool(meta.get("has_probable_entities", False)),
            "columns_count": len(meta.get("columns") or []),
            "params_lines": meta.get("params_lines") or [],
        })
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"No se pudo leer el Excel: {str(exc)[:140]}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@router.post("/upload")
async def admin_ingest_upload(
    request: Request,
    file: UploadFile = File(...),
    fuente: Optional[str] = Form(None),
    origin_country: Optional[str] = Form(None),
    destination_country: Optional[str] = Form(None),
    road_only: Optional[str] = Form(None),
    ftl_only: Optional[str] = Form(None),
    current_user: User = Depends(get_current_superadmin_web),
):
    """
    Recibe el Excel aduanero, crea un IngestJob persistente en PostgreSQL y dispara el procesamiento
    asíncrono en un hilo dedicado para responder inmediato (<1s) sin riesgo de 504 Gateway Timeout.
    """
    wants_json = "application/json" in (request.headers.get("accept") or "").lower() or (
        request.headers.get("x-requested-with") == "fetch"
    )

    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xlsm")):
        if wants_json:
            return JSONResponse({"ok": False, "error": "El archivo debe ser Excel (.xlsx o .xlsm)"}, status_code=400)
        return RedirectResponse(url="/admin/ingestas?err=El+archivo+debe+ser+Excel+(.xlsx)", status_code=303)

    tmp_path = None
    try:
        raw_bytes = await file.read()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            tmp.write(raw_bytes)
            tmp_path = tmp.name

        # Autodetección desde hoja Parámetros si el usuario dejó valores en AUTO / vacíos
        meta = await asyncio.to_thread(detect_softtrade_metadata, tmp_path, file.filename)

        fuente_val = (fuente or "").strip().upper()
        if fuente_val not in ("IMPO", "EXPO"):
            fuente_val = meta.get("fuente") or "IMPO"

        orig_val = (origin_country or "").strip()
        if not orig_val or orig_val.upper() == "AUTO":
            orig_val = meta.get("origin_country") or ("Argentina" if fuente_val == "IMPO" else "Chile")
        else:
            orig_val = normalize_country_name(orig_val, "Argentina")

        dest_val = (destination_country or "").strip()
        if not dest_val or dest_val.upper() == "AUTO":
            dest_val = meta.get("destination_country") or ("Chile" if fuente_val == "IMPO" else "Argentina")
        else:
            dest_val = normalize_country_name(dest_val, "Chile")

        only_road = road_only == "on"
        only_ftl = ftl_only == "on"

        sync_db = SyncSessionLocal()
        try:
            job = create_ingest_job(
                sync_db,
                filename=file.filename,
                fuente=fuente_val,
                origin_country=orig_val,
                destination_country=dest_val,
                road_only=only_road,
                ftl_only=only_ftl,
                period_label=meta.get("period_label"),
                transport_filter=meta.get("transport_filter"),
                source="WEB",
                created_by_email=current_user.email,
            )
            job_payload = _serialize_job(job)
        finally:
            sync_db.close()

        # En peticiones JS (fetch / Accept: application/json) o archivos grandes (>2 MB),
        # siempre ejecuta en background thread para evitar 504 Gateway Timeout en Nginx/VPS.
        if wants_json or len(raw_bytes) > 2_000_000:
            start_ingest_job_background(job.id, tmp_path, delete_file_after=True)
            tmp_path = None

            if wants_json:
                return JSONResponse({
                    "ok": True,
                    "job": job_payload,
                    "status_url": f"/admin/ingestas/jobs/{job_payload['id']}",
                }, status_code=202)

            return RedirectResponse(url=f"/admin/ingestas?job_id={job_payload['id']}", status_code=303)

        # Fallback síncrono rápido en thread para formularios HTML clásicos pequeños (compatibilidad retroactiva)
        def _run_sync_small() -> dict:
            sdb = SyncSessionLocal()
            try:
                j_row = sdb.query(IngestJob).filter(IngestJob.id == job_payload["id"]).first()
                return execute_ingest_on_session(
                    sdb,
                    tmp_path,
                    fuente=fuente_val,
                    origin_country=orig_val,
                    destination_country=dest_val,
                    road_only=only_road,
                    ftl_only=only_ftl,
                    job=j_row,
                    dry_run=False,
                )
            finally:
                sdb.close()

        res = await asyncio.to_thread(_run_sync_small)
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            tmp_path = None

        if res.get("status") == "FAILED":
            return RedirectResponse(url=f"/admin/ingestas?err={quote(res.get('error') or 'Error al procesar Excel')}", status_code=303)

        msg_txt = quote(
            f"Ingesta {orig_val} → {dest_val} ({fuente_val}) completada: {res['inserted_shipments']} despachos nuevos, "
            f"{res['new_prospects']} empresas nuevas ({res['skipped_duplicates']} duplicados omitidos)."
        )
        return RedirectResponse(url=f"/admin/ingestas?job_id={job_payload['id']}&msg={msg_txt}", status_code=303)
    except Exception as e:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        if wants_json:
            return JSONResponse({"ok": False, "error": f"Error al iniciar ingesta: {str(e)[:160]}"}, status_code=500)
        return RedirectResponse(url=f"/admin/ingestas?err={quote('Error al iniciar ingesta: ' + str(e)[:140])}", status_code=303)


@router.get("/jobs/{job_id}")
async def admin_ingest_job_status(
    job_id: int,
    current_user: User = Depends(get_current_superadmin_web),
    db: AsyncSession = Depends(get_db),
):
    """Devuelve el estado y progreso en vivo de un IngestJob desde PostgreSQL (multi-worker safe)."""
    res = await db.execute(select(IngestJob).where(IngestJob.id == job_id))
    job = res.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Job de ingesta no encontrado")
    return JSONResponse({"ok": True, "job": _serialize_job(job)})
