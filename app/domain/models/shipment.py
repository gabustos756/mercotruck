from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, ForeignKey, Text, Index
from sqlalchemy.orm import relationship
from app.core.database import Base

class SofttradeShipment(Base):
    __tablename__ = "softtrade_shipments"
    __table_args__ = (
        Index("idx_shipments_corridor_date", "origin_country", "destination_country", "shipment_date"),
        Index("idx_shipments_fuente_doc", "fuente", "document_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    prospect_id = Column(Integer, ForeignKey("prospects.id", ondelete="CASCADE"), nullable=False, index=True)
    fuente = Column(String(10), nullable=False, index=True) # IMPO or EXPO
    document_id = Column(String(100), index=True, nullable=False) # Documento / DUA
    item = Column(String(50), nullable=True)
    shipment_date = Column(Date, index=True, nullable=True)
    
    customs_sach_code = Column(String(50), index=True, nullable=True)
    customs_office = Column(String(100), index=True, nullable=True) # Aduana
    origin_str = Column(String(150), index=True, nullable=True)
    destination_str = Column(String(150), index=True, nullable=True)
    border_crossing = Column(String(150), index=True, nullable=True) # Puerto Embarque/Desembarque
    
    carrier_name = Column(String(255), index=True, nullable=True)
    gross_weight_kg = Column(Float, default=0.0)
    bultos_count = Column(Integer, default=0)
    trucks_count = Column(Integer, default=1)
    is_ftl = Column(Boolean, default=True, index=True) # True = FTL camión completo; False = carga parcial/consolidada/otra vía
    
    freight_usd = Column(Float, default=0.0)
    freight_per_truck_usd = Column(Float, default=0.0)
    raw_freight_per_truck_usd = Column(Float, default=0.0)
    estimated_real_freight_per_truck_usd = Column(Float, default=0.0)
    incoterm = Column(String(30), nullable=True)
    equipment_type = Column(String(30), default="SECO", index=True)
    stowage_type = Column(String(100), nullable=True)
    fob_usd = Column(Float, default=0.0)
    cif_usd = Column(Float, default=0.0)

    # CrossTrade Universal Comex Fields (para ingestas multi-país, multi-vía y productos Market/Supply)
    transport_mode = Column(String(60), default="CARRETERO-TERRESTRE", index=True)
    origin_country = Column(String(80), nullable=True, index=True)
    destination_country = Column(String(80), nullable=True, index=True)
    brand_name = Column(String(160), nullable=True, index=True)
    variety_desc = Column(String(255), nullable=True)
    fob_unit_usd = Column(Float, default=0.0)
    cif_unit_usd = Column(Float, default=0.0)
    commercial_qty = Column(Float, default=0.0)
    commercial_unit = Column(String(60), nullable=True)
    insurance_usd = Column(Float, default=0.0)
    advalorem_usd = Column(Float, default=0.0)
    advalorem_pct = Column(Float, default=0.0)
    aladi_agreement = Column(String(60), nullable=True)
    payment_terms = Column(String(120), nullable=True)
    cargo_type = Column(String(60), nullable=True, index=True)
    agent_name = Column(String(255), nullable=True, index=True)
    
    merchandise_desc = Column(Text, nullable=True)
    product_clean = Column(String(200), index=True, nullable=True)
    category = Column(String(100), index=True, nullable=True)
    
    # Enriched Route Inference & Commercial Entity Fields
    real_origin_city = Column(String(150), index=True, nullable=True)
    real_destination_city = Column(String(150), index=True, nullable=True)
    customs_office_code = Column(String(100), nullable=True)
    shipper_name = Column(String(255), index=True, nullable=True)
    consignee_name = Column(String(255), index=True, nullable=True)
    geo_inference_level = Column(String(50), nullable=True) # HISTORIC_MATCH, MERCHANDISE_RULE, GOOGLE_INTEL, RAW_CUSTOMS

    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    prospect = relationship("Prospect", back_populates="shipments")
