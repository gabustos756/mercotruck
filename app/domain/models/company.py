import enum
import json
from datetime import datetime
from typing import Dict, Any, List
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Enum, Text
from sqlalchemy.orm import relationship
from app.core.database import Base

class PlanTier(str, enum.Enum):
    TRIAL = "TRIAL"
    STARTER = "STARTER"
    PRO = "PRO"
    ENTERPRISE = "ENTERPRISE"

class SubscriptionStatus(str, enum.Enum):
    TRIAL = "TRIAL"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"

class Company(Base):
    """
    Entidad Tenant / Cliente en la plataforma CrossTrade.
    Cada cliente se vincula a 1 o más módulos (Market, Supply, Freight, etc.)
    y posee sus propias reglas de negocio, cartera de clientes, productos/tarifas y CRM aislado.
    """
    __tablename__ = "companies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False, index=True) # Nombre comercial (ej. Mercotruck S.R.L.)
    business_name = Column(String(255), nullable=True) # Razón social oficial
    cuit_rut = Column(String(50), nullable=True, index=True) # Identificador fiscal
    country = Column(String(100), default="Argentina", nullable=False)
    
    contact_email = Column(String(255), nullable=True)
    contact_phone = Column(String(50), nullable=True)
    
    plan_tier = Column(Enum(PlanTier), default=PlanTier.PRO, nullable=False)
    subscription_status = Column(Enum(SubscriptionStatus), default=SubscriptionStatus.ACTIVE, nullable=False)

    # Multi-Module & Multi-Tenant Architecture
    company_type = Column(String(30), default="CLIENT", nullable=False, index=True) # CLIENT | INTERNAL_PLATFORM
    enabled_modules_json = Column(Text, default='["freight"]', nullable=True) # JSON list e.g. ["market", "supply", "freight"]
    rules_json = Column(Text, default='{}', nullable=True) # JSON dict con reglas propias por módulo y data_scope
    
    max_trucks = Column(Integer, default=50)
    max_users = Column(Integer, default=5)
    
    logo_url = Column(String(500), nullable=True)
    notes = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, index=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relaciones
    users = relationship("User", back_populates="company", cascade="all, delete-orphan")
    trucks = relationship("CompanyTruck", back_populates="company", cascade="all, delete-orphan")
    tariffs = relationship("MercotruckTariff", back_populates="company")
    quotes = relationship("QuoteHistory", back_populates="company")
    portfolio_clients = relationship("TenantPortfolioClient", back_populates="company", cascade="all, delete-orphan")
    products = relationship("TenantProduct", back_populates="company", cascade="all, delete-orphan")
    crm_deals = relationship("TenantCrmDeal", back_populates="company", cascade="all, delete-orphan")

    @property
    def enabled_modules(self) -> List[str]:
        try:
            raw = json.loads(self.enabled_modules_json or "[]")
            if isinstance(raw, list):
                return [str(m).lower().strip() for m in raw if str(m).strip()]
        except Exception:
            pass
        return ["freight"]

    @enabled_modules.setter
    def enabled_modules(self, modules: List[str]):
        clean = []
        for m in (modules or []):
            k = str(m).lower().strip()
            if k and k not in clean:
                clean.append(k)
        self.enabled_modules_json = json.dumps(clean, ensure_ascii=False)

    @property
    def rules(self) -> Dict[str, Any]:
        try:
            raw = json.loads(self.rules_json or "{}")
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
        return {}

    @rules.setter
    def rules(self, data: Dict[str, Any]):
        self.rules_json = json.dumps(data or {}, ensure_ascii=False)

    def has_module(self, module_key: str) -> bool:
        return (module_key or "").lower().strip() in self.enabled_modules
