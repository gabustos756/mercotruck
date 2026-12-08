import asyncio
import os
import tempfile
import time
import zipfile
import openpyxl
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import delete, select

from main import app
from app.core.auth import COOKIE_AUTH_NAME
from app.core.database import SyncSessionLocal
from app.domain.models.ingest_job import IngestJob
from app.domain.models.prospect import Prospect
from app.domain.models.shipment import SofttradeShipment
from app.etl.parsers.softtrade_parser import (
    detect_softtrade_metadata,
    parse_softtrade_expo,
    parse_softtrade_impo,
)


def _corrupt_dimension_to_a1(xlsx_path: str) -> None:
    """Simula el bug real de Softtrade donde sheet1.xml declara <dimension ref='A1'/>."""
    tmp_zip = xlsx_path + ".patched.zip"
    with zipfile.ZipFile(xlsx_path, "r") as zin, zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("xl/worksheets/sheet") and item.filename.endswith(".xml"):
                txt = data.decode("utf-8")
                import re
                txt = re.sub(r'<dimension ref="[^"]+"/>', '<dimension ref="A1"/>', txt)
                data = txt.encode("utf-8")
            zout.writestr(item, data)
    os.replace(tmp_zip, xlsx_path)


def _build_workbook(path: str, detail_headers, detail_rows, params_rows=None, corrupt_dim: bool = False):
    wb = openpyxl.Workbook()
    ws_d = wb.active
    ws_d.title = "Detalle"
    ws_d.append(detail_headers)
    for r in detail_rows:
        ws_d.append(r)
    if params_rows:
        ws_p = wb.create_sheet("Parámetros")
        for pr in params_rows:
            ws_p.append(pr)
    wb.save(path)
    wb.close()
    if corrupt_dim:
        _corrupt_dimension_to_a1(path)


def test_detect_metadata_and_dimension_a1_bug():
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        path = tf.name
    try:
        _build_workbook(
            path,
            detail_headers=[
                "Ordinal", "item", "Fecha", "Código SACH", "Importador", "RUT",
                "Aduana", "Vía Transporte", "País de Origen", "FOB U$S", "Flete U$S",
                "U$S CIF", "Kgs. Brutos", "Bultos", "Mercadería", "Documento de Transporte", "Incoterm",
            ],
            detail_rows=[
                ["1", "1", "2026-09-15", "07132000", "ALIMENTOS ANDINOS S.A.", "76123456-7",
                 "LOS ANDES", "CARRETERO-TERRESTRE", "ARGENTINA", "42000", "3200",
                 "45200", "25000", "24", "GARBANZOS", "052CRT2026TEST01", "CFR"],
                ["2", "1", "2026-09-16", "07132000", "No disponible", "30123426-1",
                 "LOS ANDES", "CARRETERO-TERRESTRE", "ARGENTINA", "12000", "1500",
                 "13500", "20000", "20", "GARBANZOS", "052CRT2026TEST02", "CFR"],
            ],
            params_rows=[
                ["Chile - Importaciones"],
                ["Período: 09/2026 - 09/2026"],
                ["País de Origen: Argentina"],
                ["Transporte: Carretero-Terrestre"],
            ],
            corrupt_dim=True,
        )
        meta = detect_softtrade_metadata(path)
        assert meta["detected"] is True
        assert meta["fuente"] == "IMPO"
        assert meta["origin_country"] == "Argentina"
        assert meta["destination_country"] == "Chile"
        assert meta["period_label"] == "09/2026 - 09/2026"
        assert meta["road_suggested"] is True
        assert meta["schema_hint"] == "CHILE_SACH"

        stats = {}
        rows = parse_softtrade_impo(path, road_only=True, ftl_only=False, parse_stats=stats)
        assert stats["raw_rows_count"] == 2
        assert stats["skipped_no_company"] == 1
        assert len(rows) == 1
        assert rows[0]["prospect_name"] == "ALIMENTOS ANDINOS S.A."
        assert rows[0]["origin_country"] == "Argentina"
        assert rows[0]["destination_country"] == "Chile"
        assert rows[0]["is_ftl"] is True
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_parse_paraguay_dnit_probable_columns():
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        path = tf.name
    try:
        _build_workbook(
            path,
            detail_headers=[
                "Despacho", "Fecha", "Código NCM", "Importador", "Probable Importador",
                "Probable Exportador", "Probable Proveedor", "RUC", "Aduana",
                "Vía Transporte", "País de Origen", "FOB U$S", "Flete U$S",
                "U$S CIF", "Kgs. Brutos", "Mercadería",
            ],
            detail_rows=[
                ["26001IC04000123A", "15/10/2026", "1905.31.00", "No disponible", "DISTRIBUIDORA GUARANI S.A.",
                 "ARCOR S.A.I.C.", "ARCOR ARGENTINA", "80012345-6", "FALCON",
                 "CARRETERO", "ARGENTINA", "38500", "2400", "40900", "24500", "GALLETITAS DULCES"],
            ],
            params_rows=[
                ["Paraguay - Importaciones"],
                ["Período: 10/2026 - 11/2026"],
                ["País de Origen: Argentina"],
                ["Transporte: Carretero"],
            ],
        )
        meta = detect_softtrade_metadata(path)
        assert meta["fuente"] == "IMPO"
        assert meta["origin_country"] == "Argentina"
        assert meta["destination_country"] == "Paraguay"
        assert meta["has_probable_entities"] is True
        assert meta["schema_hint"] == "PARAGUAY_DNIT"

        rows = parse_softtrade_impo(
            path,
            road_only=False,
            ftl_only=False,
            default_origin_country=meta["origin_country"],
            default_destination_country=meta["destination_country"],
        )
        assert len(rows) == 1
        r = rows[0]
        assert r["prospect_name"] == "DISTRIBUIDORA GUARANI S.A."
        assert r["shipper_name"] == "ARCOR S.A.I.C."
        assert r["customs_sach_code"] == "1905.31.00"
        assert r["document_id"] == "26001IC04000123A"
        assert r["prospect_tax_id"] == "80012345-6"
        assert r["origin_country"] == "Argentina"
        assert r["destination_country"] == "Paraguay"
        assert str(r["shipment_date"]) == "2026-10-15"
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_parse_argentina_brasil_ncm_sim_and_net_weight_fallback():
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        path = tf.name
    try:
        _build_workbook(
            path,
            detail_headers=[
                "Despacho", "Fecha Oficialización", "NCM-SIM", "Importador", "CUIT",
                "Aduana", "Vía Transporte", "País de Origen", "FOB U$S", "Flete U$S",
                "CIF U$S", "Kgs. Netos", "Mercadería", "Marca",
            ],
            detail_rows=[
                ["26052IC04998877X", "2026-10-20", "3901.10.92.100B", "PLASTICOS DEL LITORAL S.A.", "30-70112233-4",
                 "PASO DE LOS LIBRES", "RODOVIARIO", "BRASIL", "54000", "2900",
                 "56900", "26000", "POLIETILENO BAJA DENSIDAD", "BRASKEM"],
            ],
            params_rows=[
                ["Argentina - Importaciones"],
                ["Período: 09/2026 - 10/2026"],
                ["País de Origen: Brasil"],
                ["Transporte: Carretero"],
            ],
        )
        meta = detect_softtrade_metadata(path)
        assert meta["fuente"] == "IMPO"
        assert meta["origin_country"] == "Brasil"
        assert meta["destination_country"] == "Argentina"
        assert meta["schema_hint"] == "ARGENTINA_SIM"

        rows = parse_softtrade_impo(
            path,
            road_only=True,
            ftl_only=False,
            default_origin_country=meta["origin_country"],
            default_destination_country=meta["destination_country"],
        )
        assert len(rows) == 1
        r = rows[0]
        assert r["prospect_name"] == "PLASTICOS DEL LITORAL S.A."
        assert r["customs_sach_code"] == "3901.10.92.100B"
        assert r["gross_weight_kg"] == 26000.0
        assert r["origin_country"] == "Brasil"
        assert r["destination_country"] == "Argentina"
        assert r["brand_name"] == "BRASKEM"
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_paraguay_subitems_enrichment_expo_corridor_and_ftl_calibration():
    """Verifica cruce Detalle+SubItems sin duplicar kg/FOB, corredor físico EXPO y FTL Mercosur vs Chile."""
    from app.domain.services.pricing_engine import PricingEngine

    # 1. PricingEngine mantiene Chile intacto pero calibra Mercosur (Paraguay)
    cl_low = PricingEngine.evaluate_ftl_shipment(24000, 0, 850.0, fuente="IMPO", origin_country="Argentina", destination_country="Chile")
    assert cl_low["is_ftl"] is False
    py_short = PricingEngine.evaluate_ftl_shipment(24000, 0, 850.0, fuente="IMPO", origin_country="Argentina", destination_country="Paraguay")
    assert py_short["is_ftl"] is True
    assert py_short["trucks_count"] == 1
    py_expo_fob = PricingEngine.evaluate_ftl_shipment(25200, 0, 0.0, fuente="EXPO", origin_country="Paraguay", destination_country="Argentina")
    assert py_expo_fob["is_ftl"] is True
    assert py_expo_fob["trucks_count"] == 1

    # 2. Workbook con Detalle + SubItems + re-exportación desde Marruecos (Maquila)
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        path = tf.name
    try:
        wb = openpyxl.Workbook()
        ws_d = wb.active
        ws_d.title = "Detalle"
        ws_d.append([
            "Despacho", "Item", "Fecha", "Código NCM", "Probable Exportador", "RUC",
            "Probable Comprador", "País de Destino", "País de Origen", "Aduana",
            "Transporte", "U$S CIF", "U$S FOB", "Cantidad", "Unidad",
            "Kgs. Brutos", "Kgs. Netos", "Flete", "Seguro", "Acuerdo", "Producto", "Descripción",
        ])
        ws_d.append([
            "26DA000000999001", 1, "2026-09-10", "85443000000Z", "YAZAKI TEST PY S.R.L.", "800791452",
            "TOYOTA ARGENTINA S.A.", "Argentina", "Marruecos", "PUERTO SECO BOREAL",
            "CAMION", 95000, 95000, 15000, "KILOGRAMO",
            16500, 15000, 0, 0, "MERCOSUR", "CAPITULO 85 GENERICO", "MAZO DE CABLES AUTOMOTRIZ",
        ])
        ws_s = wb.create_sheet("SubItems")
        ws_s.append(["Despacho", "Item", "Subitem", "Marca Subitem", "Descripción Subitem", "Unitario FOB"])
        ws_s.append(["26DA000000999001", 1, 1, "TOYOTA", "MAZO DE CABLES HILUX CABINA DOBLE", 6.3333])
        ws_s.append(["26DA000000999001", 1, 2, "TOYOTA", "MAZO DE CABLES SEGUNDO SUBITEM", 6.3333])

        ws_p = wb.create_sheet("Parámetros")
        ws_p.append(["Paraguay - Exportaciones"])
        ws_p.append(["Período: 09/2026 - 09/2026"])
        ws_p.append(["País de Destino: Argentina"])
        ws_p.append(["Transporte: CAMION"])
        wb.save(path)
        wb.close()

        meta = detect_softtrade_metadata(path)
        assert meta["fuente"] == "EXPO"
        assert meta["origin_country"] == "Paraguay"
        assert meta["destination_country"] == "Argentina"

        rows = parse_softtrade_expo(
            path,
            road_only=True,
            ftl_only=False,
            default_origin_country=meta["origin_country"],
            default_destination_country=meta["destination_country"],
        )
        assert len(rows) == 1
        r = rows[0]
        # Corredor físico debe ser Paraguay -> Argentina (NO Marruecos -> Argentina)
        assert r["origin_country"] == "Paraguay"
        assert r["destination_country"] == "Argentina"
        assert "Marruecos" in (r["variety_desc"] or "")
        # Peso NO se duplicó por tener 2 subitems
        assert r["gross_weight_kg"] == 16500.0
        assert r["brand_name"] == "TOYOTA"
        assert r["aladi_agreement"] == "MERCOSUR"
        assert r["consignee_name"] == "TOYOTA ARGENTINA S.A."
        assert r["border_crossing"] == "CLORINDA / JOSÉ FALCÓN"
        assert r["is_ftl"] is True
        assert r["trucks_count"] == 1
        assert r["incoterm"] == "FOB"
    finally:
        if os.path.exists(path):
            os.remove(path)


@pytest.mark.anyio
async def test_crosstrade_corridor_filter_and_mercotruck_isolation():
    """Verifica Wizard + Workspaces multi-país y control dinámico de países en Mercotruck (/dashboard)."""
    from app.domain.models.company import Company

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Superadmin / CrossTrade: Wizard + Lookup + Workspaces con Paraguay
        sa_login = await ac.post(
            "/login",
            data={"email": "admin@crosstrade.com", "password": "ggsolutions123"},
            follow_redirects=False,
        )
        ac.cookies.set(COOKIE_AUTH_NAME, sa_login.cookies[COOKIE_AUTH_NAME])

        wiz = await ac.get("/radar/setup")
        assert wiz.status_code == 200
        assert 'name="origin_country"' in wiz.text
        assert 'name="destination_country"' in wiz.text
        assert "Arg ↔ Chile" not in wiz.text

        lk = await ac.get("/api/v1/crosstrade/lookup", params={"q": "", "corridor": "Argentina → Paraguay", "limit": 5})
        assert lk.status_code == 200
        assert lk.json()["count"] > 0

        for prod, params in [
            ("market", {"corridor": "Argentina → Paraguay"}),
            ("supply", {"origin_country": "Paraguay", "destination_country": "Argentina"}),
            ("freight", {"corridor": "Argentina → Paraguay"}),
        ]:
            res = await ac.get("/crosstrade/workspace", params={"product": prod, **params})
            assert res.status_code == 200
            assert "🇵🇾" in res.text
            assert "Comprador Chile" not in res.text
            assert "Arg a Chile" not in res.text

        # 2. Mercotruck (Matías) con Paraguay habilitado en data_scope -> ve camiones FTL de Paraguay
        m_login = await ac.post(
            "/login",
            data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
            follow_redirects=False,
        )
        ac.cookies.set(COOKIE_AUTH_NAME, m_login.cookies[COOKIE_AUTH_NAME])

        dash_py = await ac.get("/dashboard", params={"corridor": "Argentina → Paraguay", "search": "PARAGUAY REFRESCOS"})
        assert dash_py.status_code == 200
        assert "PARAGUAY REFRESCOS SA" in dash_py.text
        assert "🇵🇾" in dash_py.text

        # 3. Si Superadmin quita Paraguay del data_scope de Mercotruck, deja de verlo de inmediato
        sync_db = SyncSessionLocal()
        orig_countries = None
        try:
            comp1 = sync_db.query(Company).filter(Company.id == 1).first()
            orig_countries = list((comp1.rules or {}).get("data_scope", {}).get("countries", ["Argentina", "Chile", "Paraguay"]))
            r_tmp = dict(comp1.rules or {})
            r_tmp["data_scope"] = {"countries": ["Argentina", "Chile"], "transport_modes": ["CARRETERO-TERRESTRE"]}
            comp1.rules = r_tmp
            sync_db.commit()

            dash_no_py = await ac.get("/dashboard", params={"search": "PARAGUAY REFRESCOS"})
            assert dash_no_py.status_code == 200
            assert "PARAGUAY REFRESCOS SA" not in dash_no_py.text
        finally:
            comp1 = sync_db.query(Company).filter(Company.id == 1).first()
            if comp1 and orig_countries is not None:
                r_rest = dict(comp1.rules or {})
                r_rest["data_scope"] = {"countries": orig_countries, "transport_modes": ["CARRETERO-TERRESTRE"]}
                comp1.rules = r_rest
                sync_db.commit()
            sync_db.close()


@pytest.mark.anyio
async def test_admin_ingest_inspect_and_async_upload_flow():
    test_company = "QA TEST PARAGUAY IMPORTADORA S.A."
    test_doc = "QA-TEST-PY-2026-99991"
    created_job_ids = []

    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        xlsx_path = tf.name

    try:
        _build_workbook(
            xlsx_path,
            detail_headers=[
                "Despacho", "Fecha", "Código NCM", "Probable Importador", "Probable Exportador",
                "Aduana", "Vía Transporte", "País de Origen", "FOB U$S", "Flete U$S",
                "U$S CIF", "Kgs. Brutos", "Mercadería",
            ],
            detail_rows=[
                [test_doc, "2026-11-10", "2204.21.00", test_company, "BODEGA QA MENDOZA S.A.",
                 "FALCON", "CARRETERO-TERRESTRE", "ARGENTINA", "31000", "2200",
                 "33200", "24000", "VINO MALBEC EMBOTELLADO"],
            ],
            params_rows=[
                ["Paraguay - Importaciones"],
                ["Período: 11/2026 - 11/2026"],
                ["País de Origen: Argentina"],
                ["Transporte: Carretero-Terrestre"],
            ],
            corrupt_dim=True,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            # Login como Superadmin CrossTrade
            login_res = await ac.post(
                "/login",
                data={"email": "admin@crosstrade.com", "password": "ggsolutions123"},
                follow_redirects=False,
            )
            assert login_res.status_code in (302, 303)
            ac.cookies.set(COOKIE_AUTH_NAME, login_res.cookies[COOKIE_AUTH_NAME])

            # 1. GET /admin/ingestas
            page_res = await ac.get("/admin/ingestas")
            assert page_res.status_code == 200
            assert "Historial de Ingestas Recientes" in page_res.text

            # 2. POST /admin/ingestas/inspect
            with open(xlsx_path, "rb") as fh:
                inspect_res = await ac.post(
                    "/admin/ingestas/inspect",
                    files={"file": ("paraguay_impo_11_2026.xlsx", fh, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                )
            assert inspect_res.status_code == 200
            idata = inspect_res.json()
            assert idata["ok"] is True
            assert idata["fuente"] == "IMPO"
            assert idata["origin_country"] == "Argentina"
            assert idata["destination_country"] == "Paraguay"
            assert idata["has_probable_entities"] is True

            # 3. POST /admin/ingestas/upload (asíncrono JSON 202)
            with open(xlsx_path, "rb") as fh:
                up_res = await ac.post(
                    "/admin/ingestas/upload",
                    data={"fuente": "AUTO", "origin_country": "AUTO", "destination_country": "AUTO"},
                    files={"file": ("paraguay_impo_11_2026.xlsx", fh, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                    headers={"Accept": "application/json"},
                )
            assert up_res.status_code == 202
            up_data = up_res.json()
            assert up_data["ok"] is True
            job_id = up_data["job"]["id"]
            created_job_ids.append(job_id)

            # 4. Polling hasta DONE
            final_job = None
            for _ in range(40):
                st_res = await ac.get(f"/admin/ingestas/jobs/{job_id}")
                assert st_res.status_code == 200
                j = st_res.json()["job"]
                if j["status"] in ("DONE", "FAILED"):
                    final_job = j
                    break
                await asyncio.sleep(0.15)

            assert final_job is not None
            assert final_job["status"] == "DONE"
            assert final_job["inserted_shipments"] == 1
            assert final_job["skipped_duplicates"] == 0
            assert final_job["new_prospects"] == 1

            # 5. Re-upload idempotente -> 0 nuevos, 1 duplicado
            with open(xlsx_path, "rb") as fh:
                up_res2 = await ac.post(
                    "/admin/ingestas/upload",
                    data={"fuente": "AUTO", "origin_country": "AUTO", "destination_country": "AUTO"},
                    files={"file": ("paraguay_impo_11_2026.xlsx", fh, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                    headers={"Accept": "application/json"},
                )
            assert up_res2.status_code == 202
            job_id2 = up_res2.json()["job"]["id"]
            created_job_ids.append(job_id2)

            final_job2 = None
            for _ in range(40):
                st_res2 = await ac.get(f"/admin/ingestas/jobs/{job_id2}")
                j2 = st_res2.json()["job"]
                if j2["status"] in ("DONE", "FAILED"):
                    final_job2 = j2
                    break
                await asyncio.sleep(0.15)

            assert final_job2 is not None
            assert final_job2["status"] == "DONE"
            assert final_job2["inserted_shipments"] == 0
            assert final_job2["skipped_duplicates"] == 1
    finally:
        if os.path.exists(xlsx_path):
            os.remove(xlsx_path)
        # Limpiar registros sintéticos de QA de la base local
        sync_db = SyncSessionLocal()
        try:
            sync_db.execute(delete(SofttradeShipment).where(SofttradeShipment.document_id == test_doc))
            sync_db.execute(delete(Prospect).where(Prospect.name == test_company))
            if created_job_ids:
                sync_db.execute(delete(IngestJob).where(IngestJob.id.in_(created_job_ids)))
            sync_db.commit()
        finally:
            sync_db.close()


@pytest.mark.anyio
async def test_corridor_map_routes_api_and_embedded_atlas():
    """Verifica el endpoint /api/v1/crosstrade/map-routes (Chile + Paraguay, mercaderías visuales y fronteras) y el atlas en las vistas."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Superadmin: mapa completo multi-país + filtro Paraguay
        sa_login = await ac.post(
            "/login",
            data={"email": "admin@crosstrade.com", "password": "ggsolutions123"},
            follow_redirects=False,
        )
        ac.cookies.set(COOKIE_AUTH_NAME, sa_login.cookies[COOKIE_AUTH_NAME])

        map_all = await ac.get("/api/v1/crosstrade/map-routes")
        assert map_all.status_code == 200
        mdata = map_all.json()
        assert len(mdata["routes"]) >= 10
        assert len(mdata["borders"]) >= 2
        corr_names = {c["corridor"] for c in mdata["corridors"]}
        assert "Argentina → Chile" in corr_names
        assert "Argentina → Paraguay" in corr_names
        # Cada ruta debe traer coordenadas válidas y mercaderías con ícono + color
        sample_r = mdata["routes"][0]
        assert len(sample_r["origin_coords"]) == 2
        assert len(sample_r["dest_coords"]) == 2
        assert sample_r["corridor_color"].startswith("#")
        assert len(sample_r["top_categories"]) >= 1
        assert sample_r["top_categories"][0]["icon"]

        map_py = await ac.get("/api/v1/crosstrade/map-routes", params={"corridor": "Argentina → Paraguay", "ftl_only": "true"})
        assert map_py.status_code == 200
        py_data = map_py.json()
        assert len(py_data["routes"]) >= 1
        assert all(r["corridor"] == "Argentina → Paraguay" for r in py_data["routes"])

        # Mapa desactivado temporalmente de las vistas hasta v2; chips visuales de mercadería activos
        wiz = await ac.get("/radar/setup")
        assert wiz.status_code == 200
        assert "wizAtlasShell" not in wiz.text
        assert "corridor_map.js" not in wiz.text

        frt = await ac.get("/crosstrade/workspace?product=freight&corridor=Argentina+%E2%86%92+Paraguay")
        assert frt.status_code == 200
        assert "frtAtlasShell" not in frt.text
        assert "ct-merc-chip" in frt.text

        # 2. Cliente Mercotruck también accede al API FTL respetando su alcance y ve chips de mercadería
        m_login = await ac.post(
            "/login",
            data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
            follow_redirects=False,
        )
        ac.cookies.set(COOKIE_AUTH_NAME, m_login.cookies[COOKIE_AUTH_NAME])
        dash = await ac.get("/dashboard")
        assert dash.status_code == 200
        assert "dashAtlasShell" not in dash.text
        assert "ct-merc-chip" in dash.text

        map_merco = await ac.get("/api/v1/crosstrade/map-routes", params={"ftl_only": "true"})
        assert map_merco.status_code == 200
        assert len(map_merco.json()["routes"]) >= 5
