from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from typing import List

from app.core.database import get_db
from app.core.auth import require_admin, get_current_user, is_superadmin
from app.domain.models.user import User
from app.domain.models.tariff import MercotruckTariff, TariffVersionBatch
from app.domain.schemas.tariff import TariffCreate, TariffUpdate, TariffResponse
from app.domain.services.geo_service import get_coords

router = APIRouter(prefix="/tariffs", tags=["Tariffs ABM"])

@router.get("/", response_model=List[TariffResponse])
async def list_tariffs(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Obtiene el listado de tarifas vigentes de la empresa del usuario."""
    query = select(MercotruckTariff).where(MercotruckTariff.is_current == True)
    if not is_superadmin(current_user) and current_user.company_id:
        query = query.where(MercotruckTariff.company_id == current_user.company_id)
    query = query.order_by(MercotruckTariff.updated_at.desc())
    res = await db.execute(query)
    return res.scalars().all()

@router.post("/", response_model=TariffResponse)
async def create_tariff(
    req: TariffCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Crea una nueva tarifa propia en el Tarifario Maestro."""
    co = get_coords(req.origin)
    cd = get_coords(req.destination)
    eq = (req.equipment_type or "SECO").strip().upper()
    truck_labels = {
        "FRIO": "Furgón Refrigerado",
        "IMO": "Semirremolque IMO",
        "SECO": "Semirremolque Seco",
    }
    t_type = req.truck_type if req.truck_type and req.truck_type != "General" else truck_labels.get(eq, "Semirremolque Seco")
    
    target_cid = int(current_user.company_id or 1)
    curr_batch = (
        await db.execute(
            select(TariffVersionBatch)
            .where(TariffVersionBatch.company_id == target_cid, TariffVersionBatch.is_current == True)
            .order_by(TariffVersionBatch.id.desc())
        )
    ).scalar_one_or_none()

    tariff = MercotruckTariff(
        company_id=target_cid,
        version_batch_id=curr_batch.id if curr_batch else None,
        valid_from=curr_batch.valid_from if curr_batch else None,
        iso_week=curr_batch.iso_week if curr_batch else None,
        period_label=curr_batch.period_label if curr_batch else None,
        is_current=True,
        origin=req.origin,
        destination=req.destination,
        border_crossing=req.border_crossing,
        category=req.category or "Todas",
        truck_type=t_type,
        equipment_type=eq,
        tariff_source="MANUAL",
        sale_price_usd=req.sale_price_usd,
        estimated_carrier_cost_usd=req.estimated_carrier_cost_usd,
        is_active=req.is_active,
        origin_lat=co[0],
        origin_lon=co[1],
        dest_lat=cd[0],
        dest_lon=cd[1]
    )
    
    db.add(tariff)
    await db.commit()
    await db.refresh(tariff)
    try:
        from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
        clear_evaluated_prospects_cache()
    except Exception:
        pass
    return tariff

@router.put("/{tariff_id}", response_model=TariffResponse)
async def update_tariff(
    tariff_id: int,
    req: TariffUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Actualiza una tarifa propia existente."""
    query = select(MercotruckTariff).where(MercotruckTariff.id == tariff_id)
    res = await db.execute(query)
    tariff = res.scalar_one_or_none()
    
    if not tariff:
        raise HTTPException(status_code=404, detail="Tarifa no encontrada")
        
    data = req.dict(exclude_unset=True)
    for key, val in data.items():
        setattr(tariff, key, val)
    tariff.tariff_source = "MANUAL"
    if "equipment_type" in data and "truck_type" not in data:
        eq_u = (tariff.equipment_type or "SECO").strip().upper()
        tariff.equipment_type = eq_u
        tariff.truck_type = {
            "FRIO": "Furgón Refrigerado",
            "IMO": "Semirremolque IMO",
            "SECO": "Semirremolque Seco",
        }.get(eq_u, "Semirremolque Seco")
        
    if "origin" in data or "destination" in data:
        co = get_coords(tariff.origin)
        cd = get_coords(tariff.destination)
        tariff.origin_lat = co[0]
        tariff.origin_lon = co[1]
        tariff.dest_lat = cd[0]
        tariff.dest_lon = cd[1]
        
    await db.commit()
    await db.refresh(tariff)
    try:
        from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
        clear_evaluated_prospects_cache()
    except Exception:
        pass
    return tariff

@router.delete("/{tariff_id}", response_model=dict)
async def delete_tariff(
    tariff_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Elimina una tarifa propia."""
    query = select(MercotruckTariff).where(MercotruckTariff.id == tariff_id)
    res = await db.execute(query)
    tariff = res.scalar_one_or_none()
    
    if not tariff:
        raise HTTPException(status_code=404, detail="Tarifa no encontrada")
        
    await db.delete(tariff)
    await db.commit()
    try:
        from app.web.controllers.dashboard_controller import clear_evaluated_prospects_cache
        clear_evaluated_prospects_cache()
    except Exception:
        pass
    return {"status": "success", "message": "Tarifa eliminada correctamente"}
