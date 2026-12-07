from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text
from app.core.database import Base


class IngestJob(Base):
    """Registro persistente de jobs de ingesta aduanera (multi-worker safe en PostgreSQL)."""
    __tablename__ = "ingest_jobs"

    id = Column(Integer, primary_key=True, index=True)
    source = Column(String(20), nullable=False, default="WEB")  # WEB | CLI
    filename = Column(String(255), nullable=False)
    fuente = Column(String(10), nullable=False, default="IMPO")  # IMPO | EXPO
    origin_country = Column(String(80), nullable=True)
    destination_country = Column(String(80), nullable=True)
    period_label = Column(String(120), nullable=True)
    transport_filter = Column(String(100), nullable=True)
    road_only = Column(Boolean, default=False)
    ftl_only = Column(Boolean, default=False)

    # Estado del job: QUEUED | PARSING | INGESTING | DONE | FAILED
    status = Column(String(20), nullable=False, default="QUEUED", index=True)
    progress_pct = Column(Integer, nullable=False, default=0)
    stage_message = Column(String(255), nullable=True)

    # Métricas de auditoría
    raw_rows_count = Column(Integer, default=0)
    parsed_shipments = Column(Integer, default=0)
    inserted_shipments = Column(Integer, default=0)
    skipped_duplicates = Column(Integer, default=0)
    skipped_no_company = Column(Integer, default=0)
    new_prospects = Column(Integer, default=0)
    updated_prospects = Column(Integer, default=0)

    error_message = Column(Text, nullable=True)
    created_by_email = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
