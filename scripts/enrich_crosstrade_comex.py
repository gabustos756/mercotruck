"""
Script de enriquecimiento rápido (sin perder datos de CRM, contactos ni tarifas)
para poblar las nuevas columnas comerciales de CrossTrade (Marca, Variedad,
Precio Unitario FOB/CIF, Unidad de Medida, ALADI, Arancel ADV, Forma de Pago,
Tipo de Carga, Agente, País Origen/Destino y Vía) en la tabla softtrade_shipments
a partir de los archivos Excel de Softtrade presentes en docs/.
"""
import os
import glob
import logging
from sqlalchemy import text
from app.core.database import SyncSessionLocal
from app.domain.models.shipment import SofttradeShipment
from app.etl.pipeline import init_db_tables
from app.etl.parsers.softtrade_parser import parse_softtrade_impo, parse_softtrade_expo

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("CrossTradeEnrich")


def enrich_existing_shipments(data_folder: str = "docs"):
    init_db_tables()

    parsed_by_key = {}

    impo_files = []
    expo_files = []
    base_impo = os.path.join(data_folder, "SOFTTRADE_IMPO.xlsx")
    base_expo = os.path.join(data_folder, "SOFTTRADE_EXPO.xlsx")
    if os.path.exists(base_impo):
        impo_files.append(base_impo)
    if os.path.exists(base_expo):
        expo_files.append(base_expo)

    softrade_dir = os.path.join(data_folder, "softrade")
    if os.path.exists(softrade_dir):
        for fpath in sorted(glob.glob(os.path.join(softrade_dir, "*.xlsx"))):
            fname = os.path.basename(fpath).upper()
            if "~$" in fname:
                continue
            if "ARG - CHILE" in fname or "IMPO" in fname:
                impo_files.append(fpath)
            elif "CHILE - ARG" in fname or "EXPO" in fname:
                expo_files.append(fpath)

    for fp in impo_files:
        try:
            rows = parse_softtrade_impo(fp, road_only=True, ftl_only=True)
            for r in rows:
                k = ("IMPO", str(r["document_id"]).strip().upper())
                if k not in parsed_by_key:
                    parsed_by_key[k] = r
            logger.info(f"Parsed IMPO {os.path.basename(fp)}: {len(rows)} docs")
        except Exception as e:
            logger.warning(f"Skip IMPO {os.path.basename(fp)}: {e}")

    for fp in expo_files:
        try:
            rows = parse_softtrade_expo(fp, road_only=True, ftl_only=True)
            for r in rows:
                k = ("EXPO", str(r["document_id"]).strip().upper())
                if k not in parsed_by_key:
                    parsed_by_key[k] = r
            logger.info(f"Parsed EXPO {os.path.basename(fp)}: {len(rows)} docs")
        except Exception as e:
            logger.warning(f"Skip EXPO {os.path.basename(fp)}: {e}")

    db = SyncSessionLocal()
    try:
        shipments = db.query(SofttradeShipment).all()
        updated = 0
        for s in shipments:
            k = ((s.fuente or "").strip().upper(), str(s.document_id or "").strip().upper())
            src = parsed_by_key.get(k)
            if not src:
                continue
            s.brand_name = src.get("brand_name")
            s.variety_desc = src.get("variety_desc")
            s.fob_unit_usd = src.get("fob_unit_usd") or 0.0
            s.cif_unit_usd = src.get("cif_unit_usd") or 0.0
            s.commercial_qty = src.get("commercial_qty") or 0.0
            s.commercial_unit = src.get("commercial_unit")
            s.insurance_usd = src.get("insurance_usd") or 0.0
            s.advalorem_usd = src.get("advalorem_usd") or 0.0
            s.advalorem_pct = src.get("advalorem_pct") or 0.0
            s.aladi_agreement = src.get("aladi_agreement")
            s.payment_terms = src.get("payment_terms")
            s.cargo_type = src.get("cargo_type")
            s.agent_name = src.get("agent_name")
            s.origin_country = src.get("origin_country")
            s.destination_country = src.get("destination_country")
            s.transport_mode = src.get("transport_mode") or "CARRETERO-TERRESTRE"
            s.is_ftl = True
            updated += 1
            if updated % 5000 == 0:
                db.commit()
                logger.info(f"Enriched {updated} shipments...")
        db.commit()
        logger.info(f"✅ Enriquecimiento CrossTrade completado: {updated} despachos actualizados con Marca, FOB/CIF Unitario, ALADI, Pago y Agente.")
    finally:
        db.close()


if __name__ == "__main__":
    enrich_existing_shipments()
