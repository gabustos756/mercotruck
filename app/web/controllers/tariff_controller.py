import os
import tempfile
from datetime import date, datetime
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Request, Depends, UploadFile, File, Form, Query, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update

from app.core.database import get_db
from app.core.auth import get_current_user_web, is_superadmin, can_manage_company
from app.domain.models.user import User
from app.domain.models.tariff import MercotruckTariff, TariffVersionBatch
from app.domain.models.tenant_entities import TenantPortfolioClient
from app.etl.parsers.tarifario_activo_parser import parse_uploaded_tariff_excel
from app.web.jinja import templates

router = APIRouter(prefix="/tarifas", tags=["Web Tariffs ABM"])


def _resolve_company_id(current_user: User, company_id: Optional[int]) -> int:
    if is_superadmin(current_user) and company_id:
        return int(company_id)
    return int(current_user.company_id or 1)


@router.get("/", response_class=HTMLResponse)
async def render_tariffs_abm(
    request: Request,
    batch_id: Optional[int] = Query(None),
    company_id: Optional[int] = Query(None),
    msg: Optional[str] = Query(None),
    err: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    """Renders the versioned ABM Tarifario Propio management page (isolated by company_id)."""
    target_cid = _resolve_company_id(current_user, company_id)
    if not can_manage_company(current_user, target_cid) and current_user.company_id != target_cid:
        raise HTTPException(status_code=403, detail="No tenés acceso al tarifario de esta empresa.")

    batches_res = await db.execute(
        select(TariffVersionBatch)
        .where(TariffVersionBatch.company_id == target_cid)
        .order_by(TariffVersionBatch.is_current.desc(), TariffVersionBatch.valid_from.desc(), TariffVersionBatch.id.desc())
    )
    batches = batches_res.scalars().all()

    selected_batch = None
    if batch_id:
        selected_batch = next((b for b in batches if b.id == batch_id), None)
    if not selected_batch and batches:
        selected_batch = next((b for b in batches if b.is_current), batches[0])

    query = select(MercotruckTariff).where(
        (MercotruckTariff.company_id == target_cid) | (MercotruckTariff.company_id.is_(None) if target_cid == 1 else False)
    )
    if selected_batch:
        query = query.where(MercotruckTariff.version_batch_id == selected_batch.id)
    else:
        query = query.where(MercotruckTariff.is_current == True)

    query = query.order_by(
        MercotruckTariff.origin.asc(),
        MercotruckTariff.destination.asc(),
        MercotruckTariff.equipment_type.asc(),
    )
    res = await db.execute(query)
    tariffs = res.scalars().all()

    today = date.today()
    iso_y, iso_w, _ = today.isocalendar()

    return templates.TemplateResponse(
        request=request,
        name="tariffs.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "tariffs": tariffs,
            "batches": batches,
            "selected_batch": selected_batch,
            "target_company_id": target_cid,
            "can_edit_tariffs": can_manage_company(current_user, target_cid),
            "today_iso": today.isoformat(),
            "current_iso_week": iso_w,
            "current_iso_year": iso_y,
            "msg": msg,
            "err": err,
        },
    )


@router.post("/upload-excel")
async def upload_tariff_excel(
    file: UploadFile = File(...),
    valid_from: str = Form(...),
    valid_to: Optional[str] = Form(None),
    period_label: Optional[str] = Form(None),
    replace_current: Optional[str] = Form(None),
    sync_clients: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    company_id: Optional[int] = Form(None),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    """
    Carga un nuevo Excel de tarifas para un período o semana específica (S1–S53).
    Preserva 100% del historial de versiones anteriores marcándolas como históricas (is_current=False)
    y activa la nueva versión si replace_current está tildado.
    """
    target_cid = _resolve_company_id(current_user, company_id)
    if not can_manage_company(current_user, target_cid):
        raise HTTPException(status_code=403, detail="Solo el Administrador puede cargar nuevos tarifarios.")

    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xlsm")):
        return RedirectResponse(url="/tarifas/?err=El+archivo+debe+ser+Excel+(.xlsx)", status_code=303)

    try:
        dt_from = date.fromisoformat(valid_from.strip())
    except ValueError:
        return RedirectResponse(url="/tarifas/?err=Fecha+de+vigencia+inv%C3%A1lida", status_code=303)

    dt_to = None
    if valid_to and valid_to.strip():
        try:
            dt_to = date.fromisoformat(valid_to.strip())
        except ValueError:
            dt_to = None

    iso_year, iso_week, _ = dt_from.isocalendar()
    label = (period_label or "").strip()
    if not label:
        end_txt = f" al {dt_to.strftime('%d/%m/%Y')}" if dt_to else ""
        label = f"Semana {iso_week:02d}/{iso_year} · Desde {dt_from.strftime('%d/%m/%Y')}{end_txt}"

    tmp_path = None
    try:
        content = await file.read()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            tmp.write(content)
            tmp_path = tmp.name

        parsed = parse_uploaded_tariff_excel(tmp_path, company_id=target_cid)
        parsed_tariffs = parsed.get("tariffs", [])
        if not parsed_tariffs:
            return RedirectResponse(
                url="/tarifas/?err=No+se+detectaron+tarifas+v%C3%A1lidas.+Verific%C3%A1+columnas+Origen,+Destino+y+Tarifa+USD.",
                status_code=303,
            )

        make_current = replace_current == "on"
        if make_current:
            # Archivar las versiones previas sin borrarlas (conservando todo el historial!)
            await db.execute(
                update(TariffVersionBatch)
                .where(TariffVersionBatch.company_id == target_cid, TariffVersionBatch.is_current == True)
                .values(is_current=False)
            )
            await db.execute(
                update(MercotruckTariff)
                .where(MercotruckTariff.company_id == target_cid, MercotruckTariff.is_current == True)
                .values(is_current=False)
            )

        batch = TariffVersionBatch(
            company_id=target_cid,
            period_label=label,
            valid_from=dt_from,
            valid_to=dt_to,
            iso_week=iso_week,
            iso_year=iso_year,
            source_filename=file.filename,
            tariffs_count=len(parsed_tariffs),
            is_current=make_current,
            notes=(notes or "").strip() or None,
        )
        db.add(batch)
        await db.flush()

        for item in parsed_tariffs:
            db.add(MercotruckTariff(
                company_id=target_cid,
                version_batch_id=batch.id,
                origin=item["origin"],
                destination=item["destination"],
                border_crossing=item["border_crossing"],
                category=item["category"],
                truck_type=item["truck_type"],
                equipment_type=item["equipment_type"],
                tariff_source="TARIFARIO_ACTIVO",
                valid_from=dt_from,
                valid_to=dt_to,
                iso_week=iso_week,
                period_label=label,
                is_current=make_current,
                sale_price_usd=item["sale_price_usd"],
                estimated_carrier_cost_usd=item["estimated_carrier_cost_usd"],
                is_active=True,
                origin_lat=item.get("origin_lat"),
                origin_lon=item.get("origin_lon"),
                dest_lat=item.get("dest_lat"),
                dest_lon=item.get("dest_lon"),
            ))

        # Opcional: sincronizar nuevos clientes activos detectados en el Excel a la cartera de la empresa
        added_clients = 0
        if sync_clients == "on" and parsed.get("active_clients"):
            existing_names = {
                r[0].upper()
                for r in (
                    await db.execute(
                        select(TenantPortfolioClient.client_name).where(TenantPortfolioClient.company_id == target_cid)
                    )
                ).all()
                if r[0]
            }
            for cname in parsed["active_clients"]:
                c_up = cname.strip().upper()
                if c_up and c_up not in existing_names:
                    db.add(TenantPortfolioClient(
                        company_id=target_cid,
                        client_name=c_up,
                        relationship_type="ACTIVE_CLIENT",
                        exclude_from_prospecting=True,
                        notes=f"Cargado desde Excel {label}",
                    ))
                    existing_names.add(c_up)
                    added_clients += 1

        await db.commit()

        try:
            from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
            clear_evaluated_prospects_cache()
        except Exception:
            pass

        extra = f"+y+{added_clients}+clientes+en+cartera" if added_clients else ""
        msg_txt = quote(f"Tarifario '{label}' cargado: {len(parsed_tariffs)} rutas guardadas (S{iso_week:02d}/{iso_year})")
        return RedirectResponse(url=f"/tarifas/?batch_id={batch.id}&msg={msg_txt}{extra}", status_code=303)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@router.post("/batches/{batch_id}/activate")
async def activate_tariff_batch(
    batch_id: int,
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    """Activa un período histórico guardado como el Tarifario Vigente del cliente."""
    batch = (await db.execute(select(TariffVersionBatch).where(TariffVersionBatch.id == batch_id))).scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Versión de tarifario no encontrada.")
    if not can_manage_company(current_user, batch.company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")

    await db.execute(
        update(TariffVersionBatch)
        .where(TariffVersionBatch.company_id == batch.company_id)
        .values(is_current=False)
    )
    await db.execute(
        update(MercotruckTariff)
        .where(MercotruckTariff.company_id == batch.company_id)
        .values(is_current=False)
    )
    batch.is_current = True
    await db.execute(
        update(MercotruckTariff)
        .where(MercotruckTariff.version_batch_id == batch.id)
        .values(is_current=True)
    )
    await db.commit()

    try:
        from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
        clear_evaluated_prospects_cache()
    except Exception:
        pass

    return RedirectResponse(
        url=f"/tarifas/?batch_id={batch.id}&msg={quote('Versión activada como tarifario vigente: ' + batch.period_label)}",
        status_code=303,
    )
