"""
CrossTrade Module Registry
Registro extensible de módulos de la plataforma CrossTrade.
Permite agregar módulos futuros (ej. Marítimo, Aéreo, Mercados Brasil/Perú) sin reescribir la app.
Cada módulo declara sus capacidades aplicables para clientes (tarifas, productos/precios, cartera, CRM)
y sus reglas de negocio por defecto.
"""
from typing import Dict, Any, List


MODULES_REGISTRY: Dict[str, Dict[str, Any]] = {
    "market": {
        "key": "market",
        "name": "CrossTrade Market",
        "short_name": "Market",
        "icon": "🌾",
        "accent": "#059669",
        "audience": "Exportadores, Productores, Alimentos & Agro",
        "description": "Inteligencia de compradores en destino, precios FOB/kg, marcas líderes y condiciones de pago.",
        "workspace_url": "/crosstrade/workspace?product=market",
        "applies": {
            "products_catalog": True,
            "tariffs": False,
            "portfolio_clients": True,
            "crm": True,
        },
        "default_rules": {
            "price_unit": "USD/kg",
            "default_fuente": "TODAS",
            "exclude_own_clients": False,
            "focus_categories": [],
        },
    },
    "supply": {
        "key": "supply",
        "name": "CrossTrade Supply",
        "short_name": "Supply",
        "icon": "⚙️",
        "accent": "#2563eb",
        "audience": "Importadores, Minería, Químicos & Industria B2B",
        "description": "Benchmark de costos CIF/tn puestos en planta, posiciones SACH y auditoría arancelaria ALADI 0%.",
        "workspace_url": "/crosstrade/workspace?product=supply",
        "applies": {
            "products_catalog": True,
            "tariffs": False,
            "portfolio_clients": True,
            "crm": True,
        },
        "default_rules": {
            "price_unit": "USD/tn",
            "audit_aladi": True,
            "focus_categories": [],
            "focus_sachs": [],
        },
    },
    "freight": {
        "key": "freight",
        "name": "CrossTrade Freight",
        "short_name": "Freight",
        "icon": "🚛",
        "accent": "#d97706",
        "audience": "Transporte Internacional, Frío, IMO & Forwarders",
        "description": "Radar FTL de dadores de carga, Incoterms (quién paga el flete), retornos y cruce de tarifas.",
        "workspace_url": "/crosstrade/workspace?product=freight",
        "applies": {
            "products_catalog": False,
            "tariffs": True,
            "portfolio_clients": True,
            "crm": True,
        },
        "default_rules": {
            "price_unit": "USD/camión",
            "truck_capacity_kg": 28500,
            "exclude_active_clients": True,
            "use_custom_tariffs": True,
            "use_legacy_freight_engine": False,
            "equipment_types": ["SECO", "FRIO", "IMO"],
            "radio_exacto_km": 50,
            "radio_cercano_km": 100,
        },
    },
}


def list_modules() -> List[Dict[str, Any]]:
    return list(MODULES_REGISTRY.values())


def get_module_meta(module_key: str) -> Dict[str, Any]:
    return MODULES_REGISTRY.get((module_key or "").lower().strip(), MODULES_REGISTRY["market"])


def get_company_capabilities(enabled_modules: List[str]) -> Dict[str, bool]:
    """Determina qué recursos de gestión aplican al cliente según sus módulos contratados."""
    caps = {
        "products_catalog": False,
        "tariffs": False,
        "portfolio_clients": False,
        "crm": True,
    }
    for m in (enabled_modules or []):
        meta = MODULES_REGISTRY.get((m or "").lower().strip())
        if not meta:
            continue
        for k, v in meta["applies"].items():
            if v:
                caps[k] = True
    return caps
