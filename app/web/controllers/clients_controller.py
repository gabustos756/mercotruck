"""
CrossTrade Multi-Tenant Clients & Self-Service Admin Controller
  - Superadmin:
      GET  /admin/clientes                     -> Lista global de clientes (Tenants) filtrable por módulo
      POST /admin/clientes/create              -> Alta rápida de nuevo cliente + módulos + usuario Admin inicial
      GET  /admin/clientes/{company_id}        -> Ficha completa del cliente (Módulos, Reglas, Cartera, Tarifas/Productos, Usuarios)
  - Client Admin (autoservicio para su propia empresa):
      GET  /mi-empresa                         -> Misma ficha de gestión, estrictamente aislada a current_user.company_id
  - Acciones de gestión (protegidas por can_manage_company):
      POST /admin/clientes/{company_id}/settings
      POST /admin/clientes/{company_id}/portfolio/add
      POST /admin/clientes/{company_id}/portfolio/{item_id}/delete
      POST /admin/clientes/{company_id}/products/add
      POST /admin/clientes/{company_id}/products/{item_id}/delete
      POST /admin/clientes/{company_id}/tariffs/add
      POST /admin/clientes/{company_id}/tariffs/{item_id}/delete
      POST /admin/clientes/{company_id}/users/add
"""
from typing import Optional, List
from fastapi import APIRouter, Request, Depends, Form, Query, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.core.database import get_db
from app.core.auth import (
    get_current_user_web,
    get_current_superadmin_web,
    is_superadmin,
    can_manage_company,
)
from app.core.security import get_password_hash
from app.domain.models.company import Company, PlanTier, SubscriptionStatus
from app.domain.models.user import User, UserRole
from app.domain.models.tariff import MercotruckTariff
from app.domain.models.tenant_entities import TenantPortfolioClient, TenantProduct, TenantCrmDeal
from app.domain.models.shipment import SofttradeShipment
from app.domain.services.crosstrade_intel import COUNTRY_FLAGS
from app.domain.services.module_registry import (
    MODULES_REGISTRY,
    list_modules,
    get_company_capabilities,
)
from app.web.jinja import templates

router = APIRouter(tags=["CrossTrade Multi-Tenant Clients"])


def _client_preview_url(company: Company) -> str:
    rules = company.rules or {}
    if rules.get("freight", {}).get("use_legacy_freight_engine"):
        return "/dashboard"
    mods = company.enabled_modules
    first_mod = mods[0] if mods else "market"
    return f"/crosstrade/workspace?product={first_mod}&tenant_id={company.id}"


@router.get("/admin/clientes", response_class=HTMLResponse)
async def admin_clients_list(
    request: Request,
    module: Optional[str] = Query("TODOS"),
    q: Optional[str] = Query(""),
    msg: Optional[str] = Query(None),
    err: Optional[str] = Query(None),
    current_user: User = Depends(get_current_superadmin_web),
    db: AsyncSession = Depends(get_db),
):
    """Dashboard principal de Superadmin: Lista de clientes de CrossTrade por módulo."""
    res = await db.execute(
        select(Company)
        .where(Company.company_type != "INTERNAL_PLATFORM")
        .order_by(Company.id.asc())
    )
    all_clients = res.scalars().all()

    # Conteos agregados por company_id en una sola pasada por tabla
    u_counts = dict((await db.execute(select(User.company_id, func.count(User.id)).group_by(User.company_id))).all())
    t_counts = dict((await db.execute(select(MercotruckTariff.company_id, func.count(MercotruckTariff.id)).where(MercotruckTariff.is_active == True).group_by(MercotruckTariff.company_id))).all())
    p_counts = dict((await db.execute(select(TenantProduct.company_id, func.count(TenantProduct.id)).where(TenantProduct.is_active == True).group_by(TenantProduct.company_id))).all())
    c_counts = dict((await db.execute(select(TenantPortfolioClient.company_id, func.count(TenantPortfolioClient.id)).group_by(TenantPortfolioClient.company_id))).all())
    d_counts = dict((await db.execute(select(TenantCrmDeal.company_id, func.count(TenantCrmDeal.id)).group_by(TenantCrmDeal.company_id))).all())

    mod_filter = (module or "TODOS").lower().strip()
    q_low = (q or "").strip().lower()

    client_cards = []
    mod_totals = {k: 0 for k in MODULES_REGISTRY.keys()}

    for comp in all_clients:
        mods = comp.enabled_modules
        for m in mods:
            if m in mod_totals:
                mod_totals[m] += 1

        if mod_filter != "todos" and mod_filter not in mods:
            continue
        if q_low and q_low not in f"{comp.name} {comp.business_name or ''} {comp.cuit_rut or ''} {comp.contact_email or ''}".lower():
            continue

        caps = get_company_capabilities(mods)
        client_cards.append({
            "id": comp.id,
            "name": comp.name,
            "business_name": comp.business_name or comp.name,
            "cuit_rut": comp.cuit_rut or "—",
            "country": comp.country or "Argentina",
            "contact_email": comp.contact_email or "—",
            "logo_url": comp.logo_url,
            "plan_tier": comp.plan_tier.value if hasattr(comp.plan_tier, "value") else str(comp.plan_tier),
            "subscription_status": comp.subscription_status.value if hasattr(comp.subscription_status, "value") else str(comp.subscription_status),
            "enabled_modules": mods,
            "modules_meta": [MODULES_REGISTRY[m] for m in mods if m in MODULES_REGISTRY],
            "caps": caps,
            "rules": comp.rules,
            "users_count": int(u_counts.get(comp.id, 0)),
            "tariffs_count": int(t_counts.get(comp.id, 0)),
            "products_count": int(p_counts.get(comp.id, 0)),
            "portfolio_count": int(c_counts.get(comp.id, 0)),
            "crm_count": int(d_counts.get(comp.id, 0)),
            "preview_url": _client_preview_url(comp),
        })

    return templates.TemplateResponse(
        request=request,
        name="admin_clients.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "clients": client_cards,
            "all_modules": list_modules(),
            "mod_totals": mod_totals,
            "total_clients": len(all_clients),
            "total_users": sum(int(u_counts.get(c.id, 0)) for c in all_clients),
            "total_tariffs": sum(int(t_counts.get(c.id, 0)) for c in all_clients),
            "total_products": sum(int(p_counts.get(c.id, 0)) for c in all_clients),
            "active_module_filter": mod_filter,
            "q": q or "",
            "msg": msg,
            "err": err,
        },
    )


@router.post("/admin/clientes/create")
async def admin_create_client(
    name: str = Form(...),
    business_name: Optional[str] = Form(None),
    cuit_rut: Optional[str] = Form(None),
    country: str = Form("Argentina"),
    contact_email: Optional[str] = Form(None),
    plan_tier: str = Form("PRO"),
    logo_url: Optional[str] = Form(None),
    modules: List[str] = Form(default=[]),
    admin_full_name: Optional[str] = Form(None),
    admin_email: Optional[str] = Form(None),
    admin_password: Optional[str] = Form(None),
    current_user: User = Depends(get_current_superadmin_web),
    db: AsyncSession = Depends(get_db),
):
    """Da de alta un nuevo cliente (Tenant), sus módulos contratados, reglas base y su usuario Admin inicial."""
    clean_name = name.strip()
    if not clean_name:
        return RedirectResponse(url="/admin/clientes?err=Nombre+requerido", status_code=303)

    selected_mods = [m.lower().strip() for m in modules if m.lower().strip() in MODULES_REGISTRY]
    if not selected_mods:
        selected_mods = ["market"]

    try:
        tier_enum = PlanTier[plan_tier.upper().strip()]
    except Exception:
        tier_enum = PlanTier.PRO

    default_rules = {
        "data_scope": {"countries": ["Argentina", "Chile"], "transport_modes": ["CARRETERO-TERRESTRE"]},
    }
    for m in selected_mods:
        default_rules[m] = dict(MODULES_REGISTRY[m]["default_rules"])

    comp = Company(
        name=clean_name,
        business_name=(business_name or clean_name).strip(),
        cuit_rut=(cuit_rut or "").strip() or None,
        country=(country or "Argentina").strip(),
        contact_email=(contact_email or admin_email or "").strip() or None,
        plan_tier=tier_enum,
        subscription_status=SubscriptionStatus.ACTIVE,
        company_type="CLIENT",
        logo_url=(logo_url or "").strip() or None,
        max_users=10,
        max_trucks=50,
    )
    comp.enabled_modules = selected_mods
    comp.rules = default_rules
    db.add(comp)
    await db.flush()

    if admin_email and admin_email.strip() and admin_password and admin_password.strip():
        clean_email = admin_email.strip().lower()
        exists = (await db.execute(select(User).where(User.email == clean_email))).scalar_one_or_none()
        if not exists:
            u = User(
                company_id=comp.id,
                email=clean_email,
                full_name=(admin_full_name or f"Admin {clean_name}").strip(),
                hashed_password=get_password_hash(admin_password.strip()),
                role=UserRole.ADMIN,
                is_active=True,
            )
            db.add(u)

    await db.commit()
    return RedirectResponse(
        url=f"/admin/clientes/{comp.id}?msg=Cliente+creado+correctamente",
        status_code=status.HTTP_303_SEE_OTHER,
    )


async def _render_client_detail(
    request: Request,
    company_id: int,
    tab: str,
    msg: Optional[str],
    err: Optional[str],
    current_user: User,
    db: AsyncSession,
    is_self_service: bool = False,
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="No tenés permisos para administrar esta empresa.")

    comp = (await db.execute(select(Company).where(Company.id == company_id))).scalar_one_or_none()
    if not comp:
        raise HTTPException(status_code=404, detail="Cliente no encontrado.")

    mods = comp.enabled_modules
    caps = get_company_capabilities(mods)

    users = (await db.execute(select(User).where(User.company_id == company_id).order_by(User.id.asc()))).scalars().all()
    portfolio = (await db.execute(
        select(TenantPortfolioClient)
        .where(TenantPortfolioClient.company_id == company_id)
        .order_by(TenantPortfolioClient.created_at.desc())
    )).scalars().all()
    products = (await db.execute(
        select(TenantProduct)
        .where(TenantProduct.company_id == company_id)
        .order_by(TenantProduct.created_at.desc())
    )).scalars().all()
    tariffs = (await db.execute(
        select(MercotruckTariff)
        .where(MercotruckTariff.company_id == company_id, MercotruckTariff.is_active == True)
        .order_by(MercotruckTariff.origin.asc())
    )).scalars().all()
    crm_count = (await db.execute(
        select(func.count(TenantCrmDeal.id)).where(TenantCrmDeal.company_id == company_id)
    )).scalar_one()

    # Conteo de despachos por país en DB para mostrar checkboxes informativos de alcance
    orig_counts = dict((await db.execute(
        select(SofttradeShipment.origin_country, func.count(SofttradeShipment.id))
        .where(SofttradeShipment.origin_country.isnot(None))
        .group_by(SofttradeShipment.origin_country)
    )).all())
    dest_counts = dict((await db.execute(
        select(SofttradeShipment.destination_country, func.count(SofttradeShipment.id))
        .where(SofttradeShipment.destination_country.isnot(None))
        .group_by(SofttradeShipment.destination_country)
    )).all())
    base_countries = ["Argentina", "Chile", "Paraguay", "Brasil", "Uruguay", "Perú", "Bolivia"]
    for c_k in list(orig_counts.keys()) + list(dest_counts.keys()):
        if c_k and c_k not in base_countries:
            base_countries.append(c_k)
    countries_catalog = [
        {
            "name": c_name,
            "flag": COUNTRY_FLAGS.get(c_name, "🌎"),
            "ops_count": int(orig_counts.get(c_name, 0)) + int(dest_counts.get(c_name, 0)),
        }
        for c_name in base_countries
    ]

    valid_tabs = ["reglas", "cartera", "usuarios"]
    if caps["tariffs"]:
        valid_tabs.append("tarifas")
    if caps["products_catalog"]:
        valid_tabs.append("productos")
    active_tab = tab if tab in valid_tabs else "reglas"

    base_action_url = f"/admin/clientes/{company_id}"
    return_url = "/mi-empresa" if is_self_service else f"/admin/clientes/{company_id}"

    return templates.TemplateResponse(
        request=request,
        name="admin_client_detail.html",
        context={
            "user": current_user,
            "current_user": current_user,
            "company": comp,
            "enabled_modules": mods,
            "modules_meta": [MODULES_REGISTRY[m] for m in mods if m in MODULES_REGISTRY],
            "all_modules": list_modules(),
            "countries_catalog": countries_catalog,
            "caps": caps,
            "rules": comp.rules,
            "users": users,
            "portfolio": portfolio,
            "products": products,
            "tariffs": tariffs,
            "crm_count": crm_count,
            "active_tab": active_tab,
            "is_superadmin_mode": is_superadmin(current_user),
            "is_self_service": is_self_service,
            "base_action_url": base_action_url,
            "return_url": return_url,
            "preview_url": _client_preview_url(comp),
            "msg": msg,
            "err": err,
        },
    )


@router.get("/admin/clientes/{company_id}", response_class=HTMLResponse)
async def admin_client_detail_page(
    request: Request,
    company_id: int,
    tab: str = Query("reglas"),
    msg: Optional[str] = Query(None),
    err: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    return await _render_client_detail(
        request=request,
        company_id=company_id,
        tab=tab,
        msg=msg,
        err=err,
        current_user=current_user,
        db=db,
        is_self_service=False,
    )


@router.get("/mi-empresa", response_class=HTMLResponse)
async def client_self_service_page(
    request: Request,
    tab: str = Query("reglas"),
    msg: Optional[str] = Query(None),
    err: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    """Panel de administración propio para el Admin de cada cliente (sus reglas, cartera, tarifas/productos y usuarios)."""
    if is_superadmin(current_user):
        return RedirectResponse(url="/admin/clientes", status_code=303)
    if not current_user.company_id or not can_manage_company(current_user, current_user.company_id):
        raise HTTPException(status_code=403, detail="Solo el Administrador de la empresa puede acceder a Mi Empresa.")

    return await _render_client_detail(
        request=request,
        company_id=current_user.company_id,
        tab=tab,
        msg=msg,
        err=err,
        current_user=current_user,
        db=db,
        is_self_service=True,
    )


@router.post("/admin/clientes/{company_id}/settings")
async def update_client_settings(
    company_id: int,
    name: Optional[str] = Form(None),
    cuit_rut: Optional[str] = Form(None),
    contact_email: Optional[str] = Form(None),
    logo_url: Optional[str] = Form(None),
    plan_tier: Optional[str] = Form(None),
    subscription_status: Optional[str] = Form(None),
    modules: List[str] = Form(default=[]),
    truck_capacity_kg: Optional[str] = Form(None),
    exclude_active_clients: Optional[str] = Form(None),
    use_custom_tariffs: Optional[str] = Form(None),
    use_legacy_freight_engine: Optional[str] = Form(None),
    audit_aladi: Optional[str] = Form(None),
    countries_list: List[str] = Form(default=[]),
    countries: Optional[str] = Form(None),
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")

    comp = (await db.execute(select(Company).where(Company.id == company_id))).scalar_one_or_none()
    if not comp:
        raise HTTPException(status_code=404, detail="Cliente no encontrado.")

    if name and name.strip():
        comp.name = name.strip()
    if cuit_rut is not None:
        comp.cuit_rut = cuit_rut.strip() or None
    if contact_email is not None:
        comp.contact_email = contact_email.strip() or None
    if logo_url is not None:
        comp.logo_url = logo_url.strip() or None

    # Solo Superadmin puede modificar plan, suscripción y módulos contratados
    if is_superadmin(current_user):
        if plan_tier:
            try:
                comp.plan_tier = PlanTier[plan_tier.upper().strip()]
            except Exception:
                pass
        if subscription_status:
            try:
                comp.subscription_status = SubscriptionStatus[subscription_status.upper().strip()]
            except Exception:
                pass
        selected_mods = [m.lower().strip() for m in modules if m.lower().strip() in MODULES_REGISTRY]
        if selected_mods:
            comp.enabled_modules = selected_mods

    rules = comp.rules or {}
    if "freight" in comp.enabled_modules:
        fr = dict(rules.get("freight", MODULES_REGISTRY["freight"]["default_rules"]))
        if truck_capacity_kg:
            try:
                val = float(truck_capacity_kg)
                if val > 1000:
                    fr["truck_capacity_kg"] = val
            except ValueError:
                pass
        fr["exclude_active_clients"] = exclude_active_clients == "on"
        fr["use_custom_tariffs"] = use_custom_tariffs == "on"
        if is_superadmin(current_user):
            fr["use_legacy_freight_engine"] = use_legacy_freight_engine == "on"
        rules["freight"] = fr

    if "supply" in comp.enabled_modules:
        sp = dict(rules.get("supply", MODULES_REGISTRY["supply"]["default_rules"]))
        sp["audit_aladi"] = audit_aladi == "on"
        rules["supply"] = sp

    if is_superadmin(current_user) and (countries_list or countries is not None):
        if countries_list:
            c_list = [c.strip() for c in countries_list if c.strip()]
        else:
            c_list = [c.strip() for c in (countries or "").split(",") if c.strip()]
        rules["data_scope"] = {
            "countries": c_list or ["Argentina", "Chile"],
            "transport_modes": rules.get("data_scope", {}).get("transport_modes", ["CARRETERO-TERRESTRE"]),
        }

    comp.rules = rules
    await db.commit()

    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=reglas&msg=Reglas+actualizadas", status_code=303)


@router.post("/admin/clientes/{company_id}/portfolio/add")
async def add_portfolio_client(
    company_id: int,
    client_name: str = Form(...),
    tax_id: Optional[str] = Form(None),
    relationship_type: str = Form("ACTIVE_CLIENT"),
    exclude_from_prospecting: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")

    db.add(TenantPortfolioClient(
        company_id=company_id,
        client_name=client_name.strip().upper(),
        tax_id=(tax_id or "").strip() or None,
        relationship_type=relationship_type.strip().upper(),
        exclude_from_prospecting=(exclude_from_prospecting == "on"),
        notes=(notes or "").strip() or None,
    ))
    await db.commit()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=cartera&msg=Cuenta+agregada+a+la+cartera", status_code=303)


@router.post("/admin/clientes/{company_id}/portfolio/{item_id}/delete")
async def delete_portfolio_client(
    company_id: int,
    item_id: int,
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")
    row = (await db.execute(
        select(TenantPortfolioClient).where(
            TenantPortfolioClient.id == item_id,
            TenantPortfolioClient.company_id == company_id,
        )
    )).scalar_one_or_none()
    if row:
        await db.delete(row)
        await db.commit()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=cartera&msg=Cuenta+eliminada", status_code=303)


@router.post("/admin/clientes/{company_id}/products/add")
async def add_tenant_product(
    company_id: int,
    module_key: str = Form("market"),
    name: str = Form(...),
    category: Optional[str] = Form(None),
    sach_code: Optional[str] = Form(None),
    brand_name: Optional[str] = Form(None),
    target_unit_price_usd: Optional[str] = Form(None),
    price_unit: str = Form("USD/kg"),
    notes: Optional[str] = Form(None),
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")

    price_val = None
    if target_unit_price_usd and target_unit_price_usd.strip():
        try:
            price_val = float(target_unit_price_usd.strip().replace(",", "."))
        except ValueError:
            price_val = None

    db.add(TenantProduct(
        company_id=company_id,
        module_key=module_key.lower().strip(),
        name=name.strip(),
        category=(category or "").strip() or None,
        sach_code=(sach_code or "").strip() or None,
        brand_name=(brand_name or "").strip().upper() or None,
        target_unit_price_usd=price_val,
        price_unit=price_unit.strip(),
        notes=(notes or "").strip() or None,
    ))
    await db.commit()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=productos&msg=Producto+guardado", status_code=303)


@router.post("/admin/clientes/{company_id}/products/{item_id}/delete")
async def delete_tenant_product(
    company_id: int,
    item_id: int,
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")
    row = (await db.execute(
        select(TenantProduct).where(
            TenantProduct.id == item_id,
            TenantProduct.company_id == company_id,
        )
    )).scalar_one_or_none()
    if row:
        await db.delete(row)
        await db.commit()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=productos&msg=Producto+eliminado", status_code=303)


@router.post("/admin/clientes/{company_id}/tariffs/add")
async def add_tenant_tariff(
    company_id: int,
    origin: str = Form(...),
    destination: str = Form(...),
    equipment_type: str = Form("SECO"),
    sale_price_usd: float = Form(...),
    estimated_carrier_cost_usd: float = Form(0.0),
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")

    cost_val = estimated_carrier_cost_usd if estimated_carrier_cost_usd > 0 else round(sale_price_usd * 0.78, 2)
    db.add(MercotruckTariff(
        company_id=company_id,
        origin=origin.strip().upper(),
        destination=destination.strip().upper(),
        equipment_type=equipment_type.strip().upper(),
        truck_type=equipment_type.strip().upper(),
        tariff_source="MANUAL",
        sale_price_usd=sale_price_usd,
        estimated_carrier_cost_usd=cost_val,
        is_active=True,
    ))
    await db.commit()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=tarifas&msg=Tarifa+agregada", status_code=303)


@router.post("/admin/clientes/{company_id}/tariffs/{item_id}/delete")
async def delete_tenant_tariff(
    company_id: int,
    item_id: int,
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")
    row = (await db.execute(
        select(MercotruckTariff).where(
            MercotruckTariff.id == item_id,
            MercotruckTariff.company_id == company_id,
        )
    )).scalar_one_or_none()
    if row:
        row.is_active = False
        await db.commit()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    return RedirectResponse(url=f"{dest}?tab=tarifas&msg=Tarifa+desactivada", status_code=303)


@router.post("/admin/clientes/{company_id}/users/add")
async def add_tenant_user(
    company_id: int,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form("COMMERCIAL"),
    return_to: str = Form(""),
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    if not can_manage_company(current_user, company_id):
        raise HTTPException(status_code=403, detail="Sin permisos.")

    clean_email = email.strip().lower()
    exists = (await db.execute(select(User).where(User.email == clean_email))).scalar_one_or_none()
    dest = return_to if return_to.startswith("/") else f"/admin/clientes/{company_id}"
    if exists:
        return RedirectResponse(url=f"{dest}?tab=usuarios&err=Ese+correo+ya+existe", status_code=303)

    role_enum = UserRole.ADMIN if role.upper().strip() == "ADMIN" else UserRole.COMMERCIAL
    db.add(User(
        company_id=company_id,
        full_name=full_name.strip(),
        email=clean_email,
        hashed_password=get_password_hash(password.strip()),
        role=role_enum,
        is_active=True,
    ))
    await db.commit()
    return RedirectResponse(url=f"{dest}?tab=usuarios&msg=Usuario+creado", status_code=303)
