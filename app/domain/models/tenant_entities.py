"""
Modelos Multi-Tenant por Cliente en CrossTrade:
  - TenantPortfolioClient: Cartera propia de cada cliente (clientes activos a no pisar, proveedores o competidores).
  - TenantProduct: Catálogo de productos / insumos propios del cliente con SACH y precio objetivo (Market / Supply).
  - TenantCrmDeal: Pipeline CRM 100% aislado por company_id (cada cliente lleva sus propios estados y seguimientos).
"""
from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Date, Text, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from app.core.database import Base


class TenantPortfolioClient(Base):
    """
    Cartera privada de cuentas de un Tenant (ej. clientes actuales a proteger en Freight/Market,
    proveedores en Supply o competidores a monitorear).
    """
    __tablename__ = "tenant_portfolio_clients"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    prospect_id = Column(Integer, ForeignKey("prospects.id", ondelete="SET NULL"), nullable=True, index=True)

    client_name = Column(String(255), nullable=False, index=True)
    tax_id = Column(String(60), nullable=True)
    relationship_type = Column(String(30), default="ACTIVE_CLIENT", nullable=False, index=True)  # ACTIVE_CLIENT, SUPPLIER, COMPETITOR, WATCHLIST
    exclude_from_prospecting = Column(Boolean, default=True, nullable=False)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    company = relationship("Company", back_populates="portfolio_clients")


class TenantProduct(Base):
    """
    Productos o insumos clave que un cliente comercializa (Market) o compra (Supply),
    con su posición arancelaria SACH y precio/costo objetivo para benchmark en vivo.
    """
    __tablename__ = "tenant_products"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    module_key = Column(String(30), default="market", nullable=False, index=True)  # market, supply, freight

    name = Column(String(200), nullable=False, index=True)
    category = Column(String(100), nullable=True)
    sach_code = Column(String(50), nullable=True, index=True)
    brand_name = Column(String(160), nullable=True)
    target_unit_price_usd = Column(Float, nullable=True)
    price_unit = Column(String(30), default="USD/kg", nullable=False)  # USD/kg, USD/tn, USD/camion
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    company = relationship("Company", back_populates="products")


class TenantCrmDeal(Base):
    """
    Pipeline CRM aislado por Tenant (company_id + prospect_id).
    Evita colisiones entre clientes que prospectan la misma empresa de la base aduanera.
    """
    __tablename__ = "tenant_crm_deals"
    __table_args__ = (
        UniqueConstraint("company_id", "prospect_id", name="uq_tenant_crm_company_prospect"),
    )

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    prospect_id = Column(Integer, ForeignKey("prospects.id", ondelete="CASCADE"), nullable=False, index=True)
    module_key = Column(String(30), default="market", nullable=False)

    stage = Column(String(40), default="PROSPECT", nullable=False, index=True)  # PROSPECT, CONTACTED, IN_NEGOTIATION, WON, LOST, DISCARDED
    assigned_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    estimated_value_usd = Column(Float, default=0.0)
    next_action_date = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    company = relationship("Company", back_populates="crm_deals")
