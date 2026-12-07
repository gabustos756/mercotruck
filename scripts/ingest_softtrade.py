#!/usr/bin/env python3
"""
CLI oficial de ingesta multi-país CrossTrade / Mercotruck.
Comparte exactamente la misma lógica de parser, desduplicación, enriquecimiento y
registro en `ingest_jobs` que el panel web `/admin/ingestas`.

Ejemplos de uso:
  PYTHONPATH=. /tmp/ct-venv/bin/python scripts/ingest_softtrade.py docs/excels/chile/ --dry-run
  PYTHONPATH=. /tmp/ct-venv/bin/python scripts/ingest_softtrade.py docs/excels/chile/
  PYTHONPATH=. /tmp/ct-venv/bin/python scripts/ingest_softtrade.py docs/excels/paraguay/ --all-modes
  PYTHONPATH=. /tmp/ct-venv/bin/python scripts/ingest_softtrade.py archivo.xlsx --fuente IMPO --origin Brasil --destination Argentina
"""
import argparse
import os
import sys
from typing import List

# Asegurar que el repo raíz esté en sys.path incluso si no se pasa PYTHONPATH=.
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from app.core.database import SyncSessionLocal
from app.etl.ingestion_service import create_ingest_job, execute_ingest_on_session
from app.etl.parsers.softtrade_parser import detect_softtrade_metadata
from app.etl.pipeline import init_db_tables


def collect_excel_files(paths: List[str]) -> List[str]:
    files: List[str] = []
    for p in paths:
        if os.path.isdir(p):
            for root, _, filenames in os.walk(p):
                for fn in sorted(filenames):
                    if fn.startswith("~$") or fn.startswith("."):
                        continue
                    if fn.lower().endswith((".xlsx", ".xlsm")):
                        files.append(os.path.join(root, fn))
        elif os.path.isfile(p) and p.lower().endswith((".xlsx", ".xlsm")):
            files.append(p)
        else:
            print(f"⚠️  Ruta ignorada (no existe o no es .xlsx): {p}", file=sys.stderr)
    return sorted(files)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ingesta idempotente multi-país de Excels aduaneros (Softtrade) hacia PostgreSQL."
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="Uno o más archivos .xlsx/.xlsm o carpetas (ej. docs/excels/chile/ docs/excels/paraguay/)",
    )
    parser.add_argument("--fuente", choices=["IMPO", "EXPO"], default=None, help="Forzar IMPO o EXPO (por defecto autodetecta desde Parámetros)")
    parser.add_argument("--origin", default=None, help="Forzar país origen por defecto")
    parser.add_argument("--destination", default=None, help="Forzar país destino por defecto")
    parser.add_argument("--road-only", action="store_true", help="Filtrar solo vía terrestre/carretero")
    parser.add_argument("--ftl-only", action="store_true", help="Filtrar solo camión completo FTL (por defecto ingesta FTL + LTL marcando is_ftl)")
    parser.add_argument("--dry-run", action="store_true", help="Auditar archivos y duplicados sin escribir en la base de datos")
    args = parser.parse_args()

    files = collect_excel_files(args.paths)
    if not files:
        print("❌ No se encontraron archivos Excel (.xlsx/.xlsm) en las rutas indicadas.")
        return 1

    # Asegurar tablas e índices compuestos antes de ingestar
    init_db_tables()

    print(f"📦 Archivos a procesar: {len(files)} ({'DRY-RUN' if args.dry_run else 'ESCRITURA EN DB'})")
    print("-" * 92)

    totals = {"inserted": 0, "dups": 0, "new_prospects": 0, "raw_rows": 0, "no_company": 0}
    had_error = False

    db = SyncSessionLocal()
    try:
        for fpath in files:
            fname = os.path.basename(fpath)
            meta = detect_softtrade_metadata(fpath, original_filename=fname)
            fuente = args.fuente or meta.get("fuente") or "IMPO"
            orig_c = args.origin or meta.get("origin_country") or ("Argentina" if fuente == "IMPO" else "Chile")
            dest_c = args.destination or meta.get("destination_country") or ("Chile" if fuente == "IMPO" else "Argentina")

            print(
                f"📄 {fname}\n"
                f"   Parámetros: {fuente} | {orig_c} → {dest_c} | Período: {meta.get('period_label') or 'N/D'} "
                f"| Vía: {meta.get('transport_filter') or 'Todas'} | Esquema: {meta.get('schema_hint')}"
            )

            job = None
            if not args.dry_run:
                job = create_ingest_job(
                    db,
                    filename=fname,
                    fuente=fuente,
                    origin_country=orig_c,
                    destination_country=dest_c,
                    road_only=args.road_only,
                    ftl_only=args.ftl_only,
                    period_label=meta.get("period_label"),
                    transport_filter=meta.get("transport_filter"),
                    source="CLI",
                    created_by_email="cli@crosstrade.local",
                )

            res = execute_ingest_on_session(
                db,
                fpath,
                fuente=fuente,
                origin_country=orig_c,
                destination_country=dest_c,
                road_only=args.road_only,
                ftl_only=args.ftl_only,
                job=job,
                dry_run=args.dry_run,
            )

            if res["status"] == "FAILED":
                had_error = True
                print(f"   ❌ ERROR: {res.get('error')}")
            else:
                totals["raw_rows"] += res["raw_rows_count"]
                totals["no_company"] += res["skipped_no_company"]
                totals["inserted"] += res["inserted_shipments"]
                totals["dups"] += res["skipped_duplicates"]
                totals["new_prospects"] += res["new_prospects"]
                print(
                    f"   ✅ {res['status']}: filas_raw={res['raw_rows_count']:,} | sin_empresa={res['skipped_no_company']:,} | "
                    f"consolidados={res['parsed_shipments']:,} | nuevos={res['inserted_shipments']:,} "
                    f"(FTL={res.get('ftl_inserted', 0):,}, LTL/otros={res.get('ltl_inserted', 0):,}) | "
                    f"duplicados={res['skipped_duplicates']:,} | empresas_nuevas={res['new_prospects']:,}"
                )
    finally:
        db.close()

    print("-" * 92)
    print(
        f"🏁 RESUMEN TOTAL: filas_raw={totals['raw_rows']:,} | sin_empresa={totals['no_company']:,} | "
        f"insertados={totals['inserted']:,} | duplicados_omitidos={totals['dups']:,} | empresas_nuevas={totals['new_prospects']:,}"
    )
    return 1 if had_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
