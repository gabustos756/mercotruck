from typing import Optional
from fastapi import Request, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import decode_access_token
from app.domain.models.user import User, UserRole

COOKIE_AUTH_NAME = "access_token"

async def extract_token_from_request(request: Request) -> Optional[str]:
    """Extrae el token de acceso desde la cookie HTTP-Only o del header Authorization Bearer."""
    # 1. Buscar en cookie
    token = request.cookies.get(COOKIE_AUTH_NAME)
    if token:
        return token
    
    # 2. Buscar en Authorization header
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    
    return None

async def get_current_user_optional(
    request: Request,
    db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """Devuelve el usuario actual si la sesión es válida, o None si es anónimo."""
    token = await extract_token_from_request(request)
    if not token:
        return None
    
    payload = decode_access_token(token)
    if not payload or not payload.get("sub"):
        return None
    
    user_id = payload.get("sub")
    try:
        query = (
            select(User)
            .options(selectinload(User.company))
            .where(User.id == int(user_id), User.is_active == True)
        )
        res = await db.execute(query)
        return res.scalar_one_or_none()
    except Exception:
        return None

async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db)
) -> User:
    """Dependencia para APIs REST. Lanza 401 si no está autenticado."""
    user = await get_current_user_optional(request, db)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No autenticado o sesión expirada.",
            headers={"WWW-Authenticate": "Bearer"}
        )
    return user

async def get_current_user_web(
    request: Request,
    db: AsyncSession = Depends(get_db)
) -> User:
    """
    Dependencia para controladores Web.
    Si no hay sesión activa, redirige inmediatamente a /login?next=<url>.
    """
    user = await get_current_user_optional(request, db)
    if not user:
        # Guardar URL solicitada para redirección posterior
        next_url = request.url.path
        if request.url.query:
            next_url += f"?{request.url.query}"
        
        # Redirección HTTP 303 See Other
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": f"/login?next={next_url}"}
        )
    return user

def require_role(*allowed_roles: UserRole):
    """Verifica que el usuario pertenezca a uno de los roles autorizados."""
    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permisos suficientes para realizar esta acción."
            )
        return current_user
    return role_checker

require_admin = require_role(UserRole.SUPERADMIN, UserRole.ADMIN)
require_superadmin = require_role(UserRole.SUPERADMIN)

async def get_current_superadmin_web(
    request: Request,
    current_user: User = Depends(get_current_user_web)
) -> User:
    """Valida que el usuario web autenticado sea SUPERADMIN."""
    if current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso restringido a administradores del sistema."
        )
    return current_user


def _user_role_str(user: Optional[User]) -> str:
    if not user:
        return ""
    return str(user.role.value if hasattr(user.role, "value") else user.role).upper()


def is_superadmin(user: Optional[User]) -> bool:
    return _user_role_str(user) == "SUPERADMIN"


def is_internal_platform_user(user: Optional[User]) -> bool:
    """True para SUPERADMIN o equipo comercial interno de CrossTrade (company_type == INTERNAL_PLATFORM)."""
    if not user:
        return False
    if is_superadmin(user):
        return True
    comp = getattr(user, "company", None)
    if comp is not None and getattr(comp, "company_type", None) == "INTERNAL_PLATFORM":
        return True
    return getattr(user, "company_id", None) == 2


def can_access_crosstrade_verticals(user: Optional[User]) -> bool:
    """
    Control estricto de acceso al Wizard multi-módulo / modo demo comercial:
      - SUPERADMIN: acceso total.
      - Equipo CrossTrade interno (INTERNAL_PLATFORM): acceso a todos los módulos para prospección y demos.
      - Clientes individuales (CLIENT): acceden únicamente a sus módulos contratados vía can_access_module().
    """
    if not user:
        return False
    if is_superadmin(user):
        return True
    if is_internal_platform_user(user) and _user_role_str(user) in ("COMMERCIAL", "ADMIN", "SUPERADMIN"):
        return True
    return False


def can_access_module(user: Optional[User], module_key: str) -> bool:
    """Verifica si el usuario puede abrir un módulo específico (market / supply / freight / etc.)."""
    if not user:
        return False
    if can_access_crosstrade_verticals(user):
        return True
    comp = getattr(user, "company", None)
    if comp is not None:
        return comp.has_module(module_key)
    return False


def can_manage_company(user: Optional[User], company_id: int) -> bool:
    """SUPERADMIN puede gestionar cualquier cliente; un ADMIN de cliente solo su propia empresa."""
    if not user:
        return False
    if is_superadmin(user):
        return True
    return _user_role_str(user) == "ADMIN" and getattr(user, "company_id", None) == company_id


def is_legacy_freight_client(user: Optional[User]) -> bool:
    """Indica si el cliente utiliza el motor Freight histórico con tarifario activo (ej. Mercotruck)."""
    if not user:
        return False
    comp = getattr(user, "company", None)
    if comp is not None:
        return bool((comp.rules or {}).get("freight", {}).get("use_legacy_freight_engine", False))
    return getattr(user, "company_id", None) == 1 and not is_superadmin(user)


def get_user_landing_url(user: Optional[User]) -> str:
    """Determina la pantalla de aterrizaje natural según rol, tipo de tenant y módulos contratados."""
    if not user:
        return "/login"
    if is_superadmin(user):
        return "/admin/clientes"
    if is_internal_platform_user(user):
        return "/radar/setup"
    if is_legacy_freight_client(user):
        return "/dashboard"
    comp = getattr(user, "company", None)
    mods = comp.enabled_modules if comp is not None else ["market"]
    first_mod = mods[0] if mods else "market"
    return f"/crosstrade/workspace?product={first_mod}"


def is_mercotruck_private_scope(user: Optional[User]) -> bool:
    """Indica si el usuario pertenece al entorno privado de Mercotruck (company_id == 1) o es SUPERADMIN."""
    if not user:
        return False
    if is_superadmin(user):
        return True
    return getattr(user, "company_id", 1) == 1
