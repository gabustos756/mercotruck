from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, Text, ForeignKey
from sqlalchemy.orm import relationship
from app.core.database import Base


class TariffVersionBatch(Base):
    """
    Lote / Versión histórica de un Tarifario cargado por período o semana del año (S1-S53).
    Permite subir nuevos Excels y sobreescribir el tarifario vigente sin perder el historial
    para contrastar temporadas (invierno vs verano) o semanas específicas.
    """
    __tablename__ = "tariff_version_batches"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    period_label = Column(String(120), nullable=False)
    valid_from = Column(Date, nullable=False, index=True)
    valid_to = Column(Date, nullable=True, index=True)
    iso_week = Column(Integer, nullable=True, index=True)  # 1..53
    iso_year = Column(Integer, nullable=True, index=True)
    source_filename = Column(String(255), nullable=True)
    tariffs_count = Column(Integer, default=0)
    is_current = Column(Boolean, default=True, nullable=False, index=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class MercotruckTariff(Base):
    """
    Tarifario Maestro de Servicios Propios por Empresa (aislado por company_id y versionado por período/semana).
    """
    __tablename__ = "mercotruck_tariffs"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=True, index=True)
    version_batch_id = Column(Integer, ForeignKey("tariff_version_batches.id", ondelete="SET NULL"), nullable=True, index=True)
    origin = Column(String(150), index=True, nullable=False)
    destination = Column(String(150), index=True, nullable=False)
    border_crossing = Column(String(150), index=True, nullable=True)
    category = Column(String(100), index=True, nullable=True)
    truck_type = Column(String(100), default="General", nullable=False)
    equipment_type = Column(String(30), default="SECO", index=True)
    tariff_source = Column(String(40), default="MANUAL", index=True)

    # Vigencia temporal por período / semana (52-53 semanas del año)
    valid_from = Column(Date, nullable=True, index=True)
    valid_to = Column(Date, nullable=True, index=True)
    iso_week = Column(Integer, nullable=True, index=True)
    period_label = Column(String(120), nullable=True)
    is_current = Column(Boolean, default=True, nullable=False, index=True)

    sale_price_usd = Column(Float, nullable=False)
    estimated_carrier_cost_usd = Column(Float, nullable=False)

    is_active = Column(Boolean, default=True, index=True)

    origin_lat = Column(Float, nullable=True)
    origin_lon = Column(Float, nullable=True)
    dest_lat = Column(Float, nullable=True)
    dest_lon = Column(Float, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relación
    company = relationship("Company", back_populates="tariffs")
