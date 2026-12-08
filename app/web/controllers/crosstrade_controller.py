from typing import Optional
from fastapi import APIRouter, Request, Depends, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.auth import (
    get_current_user_web,
    get_current_user,
    can_access_crosstrade_verticals,
    can_access_module,
    is_legacy_freight_client,
    get_user_landing_url,
)
from app.domain.models.user import User
from app.domain.services.crosstrade_intel import (
    get_crosstrade_index,
    search_crosstrade_entities,
)
from app.domain.services.crosstrade_workspace import (
    build_market_workspace,
    build_supply_workspace,
    build_freight_workspace,
    build_map_routes_payload,
)
from app.web.jinja import templates

router = APIRouter(tags=["CrossTrade Wizard & Workspaces"])


@router.get("/radar/setup", response_class=HTMLResponse)
async def crosstrade_wizard_page(
    request: Request,
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    """
    Wizard interactivo de 3 pasos de CrossTrade para Superadmin y Asesores Comerciales.
    Los clientes privados de un solo producto (ej. Mercotruck) son redirigidos a su dashboard.
    """
    if not can_access_crosstrade_verticals(current_user):
        return RedirectResponse(url=get_user_landing_url(current_user), status_code=status.HTTP_303_SEE_OTHER)

    idx = await get_crosstrade_index(db)

    return templates.TemplateResponse(
        request=request,
        name="crosstrade_wizard.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "can_see_verticals": True,
            "summary": idx["summary"],
            "categories_catalog": idx["categories_catalog"],
            "google_maps_api_key": settings.GOOGLE_MAPS_API_KEY,
        },
    )


@router.get("/api/v1/crosstrade/lookup", response_class=JSONResponse)
async def crosstrade_entity_lookup(
    q: str = Query("", min_length=0),
    corridor: str = Query("TODOS"),
    limit: int = Query(12, ge=1, le=25),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Buscador en vivo (<15ms) sobre Empresas Comex, Marcas y Transportistas filtrable por país/corredor."""
    if not can_access_crosstrade_verticals(current_user):
        return JSONResponse(status_code=403, content={"detail": "Acceso restringido a CrossTrade."})

    results = await search_crosstrade_entities(db, q=q, limit=limit, corridor=corridor)
    return {"query": q, "corridor": corridor, "count": len(results), "results": results}


@router.get("/api/v1/crosstrade/map-routes", response_class=JSONResponse)
async def crosstrade_map_routes(
    corridor: str = Query("TODOS"),
    origin_country: str = Query("TODOS"),
    destination_country: str = Query("TODOS"),
    fuente: str = Query("TODAS"),
    category: str = Query("TODAS"),
    equipment: str = Query("TODOS"),
    q: str = Query(""),
    ftl_only: bool = Query(False),
    limit: int = Query(42, ge=5, le=80),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Devuelve las rutas georreferenciadas reales (Origen -> Paso Fronterizo -> Destino),
    volumen FTL/FOB, flete mediano y mercadería predominante con ícono/color para el Mapa Interactivo.
    Respeta automáticamente el alcance de países (`data_scope.countries`) para clientes privados.
    """
    allowed_countries = None
    if not can_access_crosstrade_verticals(current_user):
        comp = getattr(current_user, "company", None)
        comp_rules = (comp.rules if comp else {}) or {}
        allowed_countries = comp_rules.get("data_scope", {}).get("countries") or ["Argentina", "Chile", "Paraguay"]

    payload = await build_map_routes_payload(
        db,
        corridor=corridor,
        origin_country=origin_country,
        destination_country=destination_country,
        fuente=fuente,
        category=category,
        equipment=equipment,
        q=q,
        ftl_only=ftl_only,
        allowed_countries=allowed_countries,
        limit=limit,
    )
    return payload


@router.get("/crosstrade/workspace", response_class=HTMLResponse)
async def crosstrade_workspace_view(
    request: Request,
    product: str = Query("market"),
    objective: Optional[str] = Query(None),
    category: Optional[str] = Query("TODAS"),
    corridor: Optional[str] = Query("TODOS"),
    origin_country: Optional[str] = Query("TODOS"),
    destination_country: Optional[str] = Query("TODOS"),
    q: Optional[str] = Query(""),
    sach: Optional[str] = Query(""),
    brand: Optional[str] = Query(""),
    fuente: Optional[str] = Query("TODAS"),
    equipment: Optional[str] = Query("TODOS"),
    aladi_filter: Optional[str] = Query("TODOS"),
    payer_filter: Optional[str] = Query("TODOS"),
    lane: Optional[str] = Query(""),
    target_price: Optional[str] = Query(None),
    sort_by: Optional[str] = Query(None),
    client_name: Optional[str] = Query(""),
    page: int = Query(1, ge=1),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    """
    Despacha hacia 3 layouts y motores 100% independientes:
      - market  -> crosstrade_market.html  (Exportadores, Alimentos, Precios FOB/kg & Marcas)
      - supply  -> crosstrade_supply.html  (Importadores, Industria, Costos CIF/tn, SACH & ALADI)
      - freight -> crosstrade_freight.html (Transporte FTL, Frío, IMO, Incoterms & Retornos)
    """
    prod_key = (product or "market").lower().strip()
    if prod_key not in ("market", "supply", "freight"):
        prod_key = "market"

    can_use_wizard = can_access_crosstrade_verticals(current_user)
    if is_legacy_freight_client(current_user) and not can_use_wizard:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    if not can_access_module(current_user, prod_key):
        return RedirectResponse(url=get_user_landing_url(current_user), status_code=status.HTTP_303_SEE_OTHER)

    comp = getattr(current_user, "company", None)
    allowed_modules = ["market", "supply", "freight"] if can_use_wizard else (comp.enabled_modules if comp else [prod_key])

    if prod_key == "supply":
        ws = await build_supply_workspace(
            db,
            objective=objective or "bajar_costos",
            category=category or "TODAS",
            corridor=corridor or "TODOS",
            origin_country=origin_country or "TODOS",
            destination_country=destination_country or "TODOS",
            q=q or "",
            sach=sach or "",
            fuente=fuente or "TODAS",
            equipment=equipment or "TODOS",
            aladi_filter=aladi_filter or "TODOS",
            target_price=target_price,
            sort_by=sort_by or "cif_desc",
            client_name=client_name or "",
            page=page,
        )
        template_name = "crosstrade_supply.html"
    elif prod_key == "freight":
        ws = await build_freight_workspace(
            db,
            objective=objective or "dadores_ftl",
            category=category or "TODAS",
            corridor=corridor or "TODOS",
            origin_country=origin_country or "TODOS",
            destination_country=destination_country or "TODOS",
            q=q or "",
            fuente=fuente or "TODAS",
            equipment=equipment or "TODOS",
            payer_filter=payer_filter or "TODOS",
            lane=lane or "",
            target_price=target_price,
            sort_by=sort_by or "trucks_desc",
            client_name=client_name or "",
            page=page,
        )
        template_name = "crosstrade_freight.html"
    else:
        ws = await build_market_workspace(
            db,
            objective=objective or "captar_compradores",
            category=category or "TODAS",
            corridor=corridor or "TODOS",
            origin_country=origin_country or "TODOS",
            destination_country=destination_country or "TODOS",
            q=q or "",
            brand=brand or "",
            fuente=fuente or "TODAS",
            target_price=target_price,
            sort_by=sort_by or "fob_desc",
            client_name=client_name or "",
            page=page,
        )
        template_name = "crosstrade_market.html"

    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context={
            "user": current_user,
            "current_user": current_user,
            "can_see_verticals": can_use_wizard,
            "can_use_wizard": can_use_wizard,
            "allowed_modules": allowed_modules,
            "ws": ws,
            "active_product": ws["product"],
            "google_maps_api_key": settings.GOOGLE_MAPS_API_KEY,
        },
    )
