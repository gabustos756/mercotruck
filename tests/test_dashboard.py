import pytest
from httpx import AsyncClient, ASGITransport
from main import app
from app.core.security import create_access_token
from app.core.auth import COOKIE_AUTH_NAME

@pytest.mark.anyio
async def test_render_dashboard():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Root without session -> 303 Redirect to /login (no public landing)
        res_root_anon = await ac.get("/", follow_redirects=False)
        assert res_root_anon.status_code in (302, 303, 307)
        assert res_root_anon.headers.get("location") == "/login"

        # 2. Unauthenticated dashboard -> 303 Redirect to login
        res_anon = await ac.get("/dashboard", follow_redirects=False)
        assert res_anon.status_code in (302, 303, 307)
        assert "/login" in res_anon.headers.get("location", "")

        # 3. /superadmin is removed -> 404
        res_sa = await ac.get("/superadmin", follow_redirects=False)
        assert res_sa.status_code == 404

        # 4. Authenticated as SUPERADMIN -> 200 OK
        super_login = await ac.post(
            "/login",
            data={"email": "superadmin@mercotruck.com", "password": "ggsolutions123"},
            follow_redirects=False
        )
        assert super_login.status_code in (302, 303)
        ac.cookies.set(COOKIE_AUTH_NAME, super_login.cookies[COOKIE_AUTH_NAME])
        response = await ac.get("/dashboard")
        assert response.status_code == 200
        assert "Mercotruck" in response.text
        assert "Radar" in response.text
        assert "crossTruck" not in response.text
        assert "Softtrade" not in response.text

        # Root with active session -> 303 Redirect to /dashboard
        res_root_auth = await ac.get("/", follow_redirects=False)
        assert res_root_auth.status_code in (302, 303, 307)
        assert res_root_auth.headers.get("location") == "/dashboard"

        # 5. SUPERADMIN can access /presentacion
        pres_super = await ac.get("/presentacion", follow_redirects=False)
        assert pres_super.status_code == 200
        assert "Pitch Comercial" in pres_super.text

@pytest.mark.anyio
async def test_client_cannot_see_or_access_pitch_comercial():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Unauthenticated /presentacion redirects to /login
        anon_pres = await ac.get("/presentacion", follow_redirects=False)
        assert anon_pres.status_code in (302, 303, 307)
        assert "/login" in anon_pres.headers.get("location", "")

        # Login as Matías Palomino (mpalomino@mercotruck.com)
        login_res = await ac.post(
            "/login",
            data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
            follow_redirects=False
        )
        assert login_res.status_code in (302, 303)
        assert login_res.headers.get("location") == "/dashboard"
        ac.cookies.set(COOKIE_AUTH_NAME, login_res.cookies[COOKIE_AUTH_NAME])

        # Client dashboard hides Pitch Comercial, crossTruck, Softtrade & role badges
        dash_res = await ac.get("/dashboard")
        assert dash_res.status_code == 200
        assert "Matías Palomino" in dash_res.text
        assert "USERROLE" not in dash_res.text.upper()
        assert "user-role-badge" not in dash_res.text
        assert "/static/images/mercotruck_logo_petrol.png" in dash_res.text
        assert "Pitch Comercial" not in dash_res.text
        assert "/presentacion" not in dash_res.text
        assert "Softtrade" not in dash_res.text
        assert "crossTruck" not in dash_res.text
        assert "Ganancia Total Estimada" in dash_res.text
        assert 'action="/dashboard"' in dash_res.text

        # Official brand logo assets are served cleanly
        logo_res = await ac.get("/static/images/mercotruck_logo_petrol.png")
        assert logo_res.status_code == 200
        logo_white_res = await ac.get("/static/images/mercotruck_logo_white.png")
        assert logo_white_res.status_code == 200

        # Cached browser hitting /?search=... redirects to /dashboard?search=...
        search_from_root = await ac.get("/?search=MOLINOS", follow_redirects=False)
        assert search_from_root.status_code == 302
        assert search_from_root.headers.get("location") == "/dashboard?search=MOLINOS"

        # Filtering on /dashboard stays on /dashboard and formats KPI cleanly
        filtered_res = await ac.get("/dashboard?search=MOLINOS")
        assert filtered_res.status_code == 200
        assert "USD" in filtered_res.text

        # Direct access to /presentacion returns 403 Forbidden for client
        pres_client = await ac.get("/presentacion", follow_redirects=False)
        assert pres_client.status_code == 403

        # Equipment filter FRIO renders cleanly and row breakdown includes full stacked 4-sector audit
        frio_res = await ac.get("/dashboard?equipment=FRIO")
        assert frio_res.status_code == 200
        assert "masterProfileDialog" in frio_res.text
        assert "Ficha Comercial &amp; Padrón Fijo" in dash_res.text
        assert "Precio FTL Pagado por Corredor" in dash_res.text
        assert "Mercadería &amp; Estiba" in dash_res.text
        assert "Cuadre Físico &amp; Económico por CRT" in dash_res.text
        assert "dt-scroll-region" in dash_res.text

        # Default dashboard excludes active Mercotruck clients (no clientes pisados)
        assert "Sin clientes pisados" in dash_res.text
        bunge_default = await ac.get("/dashboard?search=BUNGE")
        assert bunge_default.status_code == 200
        assert "BUNGE CHILE SPA" not in bunge_default.text
        prosud_default = await ac.get("/dashboard?search=PROSUD")
        assert prosud_default.status_code == 200
        assert "PROSUD S.A" not in prosud_default.text

        # Optional SOLO_CLIENTES filter displays active Mercotruck clients with explicit badge
        only_clients = await ac.get("/dashboard?client_filter=SOLO_CLIENTES&search=PROSUD")
        assert only_clients.status_code == 200
        assert "PROSUD S.A" in only_clients.text
        assert "Cliente Mercotruck" in only_clients.text

        # CSV export also excludes active Mercotruck clients by default
        csv_res = await ac.get("/api/v1/prospects/export/csv")
        assert csv_res.status_code == 200
        assert "BUNGE CHILE SPA" not in csv_res.text
        assert "PROSUD S.A" not in csv_res.text

        # /tarifas/ renders the official Tarifario Activo Octubre - Actualidad
        tar_res = await ac.get("/tarifas/")
        assert tar_res.status_code == 200
        assert "Tarifario Activo Oficial" in tar_res.text
        assert "CHACABUCO" in tar_res.text


@pytest.mark.anyio
async def test_master_profile_get_and_lock():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Unauthenticated call to master-profile returns 401
        unauth = await ac.get("/api/v1/prospects/1/master-profile")
        assert unauth.status_code == 401

        # Authenticate as Matías
        login_res = await ac.post(
            "/login",
            data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
            follow_redirects=False
        )
        ac.cookies.set(COOKIE_AUTH_NAME, login_res.cookies[COOKIE_AUTH_NAME])

        list_res = await ac.get("/api/v1/prospects/?page_size=1")
        assert list_res.status_code == 200
        items = list_res.json().get("items", [])
        if items:
            pid = items[0]["id"]
            mp_get = await ac.get(f"/api/v1/prospects/{pid}/master-profile")
            assert mp_get.status_code == 200
            mp_data = mp_get.json()
            assert mp_data["prospect_id"] == pid

            # Save back the exact existing values to verify write + cache invalidation safely
            mp_post = await ac.post(
                f"/api/v1/prospects/{pid}/master-profile",
                json={
                    "trade_name": mp_data.get("trade_name") or "",
                    "shipper_plant_name": mp_data.get("shipper_plant_name") or "",
                    "verified_origin_city": mp_data.get("verified_origin_city") or "ROSARIO",
                    "verified_dest_city": mp_data.get("verified_dest_city") or "SANTIAGO",
                    "default_equipment": mp_data.get("default_equipment") or "SECO",
                    "pallet_mode": mp_data.get("pallet_mode") or "AUTO",
                    "notes": mp_data.get("notes") or ""
                }
            )
            assert mp_post.status_code == 200
            assert mp_post.json()["status"] == "success"


@pytest.mark.anyio
async def test_crosstrade_maria_and_three_verticals():
    from app.etl.pipeline import init_db_tables
    init_db_tables()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Matías (Mercotruck tenant) sees ONLY his Mercotruck product — NO 3-Verticals bar, even if forced via URL
        matias_login = await ac.post(
            "/login",
            data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
            follow_redirects=False
        )
        assert matias_login.status_code in (302, 303)
        ac.cookies.set(COOKIE_AUTH_NAME, matias_login.cookies[COOKIE_AUTH_NAME])

        matias_dash = await ac.get("/dashboard")
        assert matias_dash.status_code == 200
        assert "ct-verticals-bar" not in matias_dash.text
        assert "logo_crosstrade.svg" in matias_dash.text
        assert "/static/images/mercotruck_logo_petrol.png" in matias_dash.text

        # Favicon global es el de CrossTrade (no Mercotruck)
        fav_res = await ac.get("/favicon.ico")
        assert fav_res.status_code == 200
        assert "ctBg" in fav_res.text

        # Backend forces Matías to his Mercotruck product even if ?vertical=V1_ALIMENTOS is passed manually
        matias_bypass = await ac.get("/dashboard?vertical=V1_ALIMENTOS")
        assert matias_bypass.status_code == 200
        assert "ct-verticals-bar" not in matias_bypass.text
        assert "Valor Mercadería FOB" not in matias_bypass.text
        assert "Precio FOB/kg" not in matias_bypass.text
        assert "Inteligencia de Clientes &amp; Tarifas FTL" in matias_bypass.text

        # Matías cannot access any CrossTrade workspace directly
        assert (await ac.get("/crosstrade/workspace?product=market", follow_redirects=False)).status_code == 303
        assert (await ac.get("/crosstrade/workspace?product=supply", follow_redirects=False)).status_code == 303
        assert (await ac.get("/crosstrade/workspace?product=freight", follow_redirects=False)).status_code == 303

        # 2. María (Asesor Comercial CrossTrade, role=COMMERCIAL, company_id=2) operates inside the 3 dedicated Workspaces
        maria_login = await ac.post(
            "/login",
            data={"email": "maria@crosstrade.com", "password": "CrossTrade2026!"},
            follow_redirects=False
        )
        assert maria_login.status_code in (302, 303)
        ac.cookies.set(COOKIE_AUTH_NAME, maria_login.cookies[COOKIE_AUTH_NAME])

        # Attempting /dashboard redirects María cleanly to /radar/setup (never leaks Mercotruck private dashboard)
        maria_dash_redir = await ac.get("/dashboard", follow_redirects=False)
        assert maria_dash_redir.status_code == 303
        assert maria_dash_redir.headers.get("location") == "/radar/setup"

        # Workspace 1: CrossTrade Market (Exportadores, Alimentos, Precios FOB/kg & Marcas)
        mkt_res = await ac.get("/crosstrade/workspace?product=market&category=Aceites+y+grasas&target_price=1.20&client_name=Aceitera+Demo")
        assert mkt_res.status_code == 200
        assert "ct-ws-market" in mkt_res.text
        assert "Mercado, Precios FOB/kg y Compradores" in mkt_res.text
        assert "Banda de Precio Real (USD/kg FOB)" in mkt_res.text
        assert "Aceitera Demo" in mkt_res.text
        assert "Oportunidades vs. Tu Precio" in mkt_res.text
        assert "Sin clientes pisados" not in mkt_res.text
        assert "Softtrade" not in mkt_res.text

        # Workspace 2: CrossTrade Supply (Importadores, Industria, Costos CIF/tn, SACH & ALADI 0%)
        sup_res = await ac.get("/crosstrade/workspace?product=supply&target_price=1800&client_name=Minera+Demo")
        assert sup_res.status_code == 200
        assert "ct-ws-supply" in sup_res.text
        assert "Compras Industriales, Benchmark CIF/tn &amp; ALADI" in sup_res.text
        assert "Costo Unitario (USD/tn CIF)" in sup_res.text
        assert "ALADI 0%" in sup_res.text
        assert "Ahorro Detectado vs." in sup_res.text
        assert "Sin clientes pisados" not in sup_res.text
        assert "Softtrade" not in sup_res.text

        # Workspace 3: CrossTrade Freight (Transporte FTL, Competencia, Nuevos Mercados, Incoterms & Retornos)
        frt_res = await ac.get("/crosstrade/workspace?product=freight&target_price=2200&client_name=Transporte+Demo")
        assert frt_res.status_code == 200
        assert "ct-ws-freight" in frt_res.text
        assert "Radar Logístico FTL, Competencia &amp; Nuevos Mercados" in frt_res.text
        assert "Competencia de transportistas activos" in frt_res.text
        assert "Quién Paga el Flete" in frt_res.text
        assert "Cuentas Ganables vs." in frt_res.text
        assert "Sin clientes pisados" not in frt_res.text
        assert "Softtrade" not in frt_res.text

        # María (COMMERCIAL) cannot access /presentacion or mutate Mercotruck tariffs/master-profiles
        assert (await ac.get("/presentacion", follow_redirects=False)).status_code == 403
        tariff_write = await ac.post(
            "/api/v1/tariffs/",
            json={"origin": "ROSARIO", "destination": "SANTIAGO", "sale_price_usd": 2000},
        )
        assert tariff_write.status_code == 403

        # 3. Superadmin sees EVERYTHING (Wizard + all 3 Workspaces + Cliente Mercotruck + Pitch)
        sa_login = await ac.post(
            "/login",
            data={"email": "admin@crosstrade.com", "password": "ggsolutions123"},
            follow_redirects=False
        )
        assert sa_login.status_code in (302, 303)
        ac.cookies.set(COOKIE_AUTH_NAME, sa_login.cookies[COOKIE_AUTH_NAME])
        sa_dash = await ac.get("/dashboard")
        assert sa_dash.status_code == 200
        assert "CROSSTRADE" in sa_dash.text
        assert "ct-verticals-bar" not in sa_dash.text
        assert "/presentacion" in sa_dash.text
        assert "/radar/setup" in sa_dash.text
        assert "/crosstrade/workspace?product=market" in sa_dash.text
        assert (await ac.get("/crosstrade/workspace?product=supply")).status_code == 200


@pytest.mark.anyio
async def test_crosstrade_wizard_and_live_lookup():
    from app.etl.pipeline import init_db_tables
    init_db_tables()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Matías cannot access /radar/setup (redirected to /dashboard) nor /api/v1/crosstrade/lookup (403)
        matias_login = await ac.post(
            "/login",
            data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
            follow_redirects=False
        )
        ac.cookies.set(COOKIE_AUTH_NAME, matias_login.cookies[COOKIE_AUTH_NAME])
        assert (await ac.get("/radar/setup", follow_redirects=False)).status_code == 303
        assert (await ac.get("/api/v1/crosstrade/lookup?q=LEDESMA")).status_code == 403

        # 2. María (Asesor Comercial) logs in -> redirected directly to /radar/setup Wizard
        maria_login = await ac.post(
            "/login",
            data={"email": "maria@crosstrade.com", "password": "CrossTrade2026!"},
            follow_redirects=False
        )
        assert maria_login.status_code == 303
        assert maria_login.headers.get("location") == "/radar/setup"
        ac.cookies.set(COOKIE_AUTH_NAME, maria_login.cookies[COOKIE_AUTH_NAME])

        wiz_res = await ac.get("/radar/setup")
        assert wiz_res.status_code == 200
        assert "Configurá el Radar para tu Cliente en 3 Pasos" in wiz_res.text
        assert "CrossTrade Market" in wiz_res.text
        assert "CrossTrade Supply" in wiz_res.text
        assert "CrossTrade Freight" in wiz_res.text

        # Live lookup detects real brand/company and real carrier
        lk_brand = await ac.get("/api/v1/crosstrade/lookup?q=LEDESMA")
        assert lk_brand.status_code == 200
        b_data = lk_brand.json()
        assert b_data["count"] >= 1
        assert any("LEDESMA" in r["title"] for r in b_data["results"])

        lk_carrier = await ac.get("/api/v1/crosstrade/lookup?q=FURLONG")
        assert lk_carrier.status_code == 200
        c_data = lk_carrier.json()
        assert c_data["count"] >= 1
        assert any(r["recommended_product"] == "freight" for r in c_data["results"])


@pytest.mark.anyio
async def test_multitenant_clients_console_and_self_service():
    from sqlalchemy import delete, select
    from app.etl.pipeline import init_db_tables
    from app.core.database import AsyncSessionLocal
    from app.domain.models.company import Company
    from app.domain.models.user import User

    init_db_tables()

    transport = ASGITransport(app=app)
    created_company_id = None
    test_email = "admin_aceitera_qa@testclient.com"

    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            # 1. Superadmin login lands on /admin/clientes and navbar has NO hardcoded Mercotruck/Tarifario links
            sa_login = await ac.post(
                "/login",
                data={"email": "admin@crosstrade.com", "password": "ggsolutions123"},
                follow_redirects=False,
            )
            assert sa_login.status_code == 303
            assert sa_login.headers.get("location") == "/admin/clientes"
            ac.cookies.set(COOKIE_AUTH_NAME, sa_login.cookies[COOKIE_AUTH_NAME])

            clients_res = await ac.get("/admin/clientes")
            assert clients_res.status_code == 200
            assert "Clientes &amp; Módulos Contratados" in clients_res.text
            assert "Mercotruck" in clients_res.text
            assert "Cliente Mercotruck" not in clients_res.text
            assert 'href="/tarifas/"' not in clients_res.text

            # 2. Superadmin opens Mercotruck client detail -> sees Tarifario Propio, NOT Productos & Precios
            merco_det = await ac.get("/admin/clientes/1")
            assert merco_det.status_code == 200
            assert "Tarifario Propio" in merco_det.text
            assert "Productos &amp; Precios" not in merco_det.text

            # 3. Superadmin creates a new Market-only client + initial Admin user
            create_res = await ac.post(
                "/admin/clientes/create",
                data={
                    "name": "Aceitera QA Test S.A.",
                    "cuit_rut": "30-77889900-1",
                    "country": "Argentina",
                    "plan_tier": "PRO",
                    "modules": ["market"],
                    "admin_full_name": "Laura Aceitera",
                    "admin_email": test_email,
                    "admin_password": "ClientPass2026!",
                },
                follow_redirects=False,
            )
            assert create_res.status_code == 303
            loc = create_res.headers.get("location", "")
            assert "/admin/clientes/" in loc
            created_company_id = int(loc.split("/admin/clientes/")[1].split("?")[0])

            # New Market client shows Productos & Precios tab and NOT Tarifario Propio
            new_det = await ac.get(f"/admin/clientes/{created_company_id}")
            assert new_det.status_code == 200
            assert "Productos &amp; Precios" in new_det.text
            assert "Tarifario Propio" not in new_det.text

            # 4. Log in as the new Market client Admin -> lands on /crosstrade/workspace?product=market
            c_login = await ac.post(
                "/login",
                data={"email": test_email, "password": "ClientPass2026!"},
                follow_redirects=False,
            )
            assert c_login.status_code == 303
            assert c_login.headers.get("location") == "/crosstrade/workspace?product=market"
            ac.cookies.set(COOKIE_AUTH_NAME, c_login.cookies[COOKIE_AUTH_NAME])

            c_mkt = await ac.get("/crosstrade/workspace?product=market")
            assert c_mkt.status_code == 200
            assert "Aceitera QA Test S.A." in c_mkt.text
            assert "/mi-empresa" in c_mkt.text
            assert "Reconfigurar Radar" not in c_mkt.text

            # Client cannot access uncontracted modules (supply/freight), wizard, Superadmin console, or Mercotruck (#1)
            assert (await ac.get("/crosstrade/workspace?product=supply", follow_redirects=False)).status_code == 303
            assert (await ac.get("/radar/setup", follow_redirects=False)).status_code == 303
            assert (await ac.get("/admin/clientes", follow_redirects=False)).status_code == 403
            assert (await ac.get("/admin/clientes/1", follow_redirects=False)).status_code == 403

            # Client Admin CAN access their own /mi-empresa and add a product
            mi_emp = await ac.get("/mi-empresa?tab=productos")
            assert mi_emp.status_code == 200
            assert "Productos, Insumos &amp; Precios de Referencia" in mi_emp.text
            add_prod = await ac.post(
                f"/admin/clientes/{created_company_id}/products/add",
                data={
                    "module_key": "market",
                    "name": "Aceite de Girasol QA",
                    "sach_code": "151219",
                    "target_unit_price_usd": "1.35",
                    "price_unit": "USD/kg",
                    "return_to": "/mi-empresa",
                },
                follow_redirects=False,
            )
            assert add_prod.status_code == 303

            # 5. Matías (Mercotruck Admin) CAN access his own /mi-empresa, gets 403 on /admin/clientes and other clients
            m_login = await ac.post(
                "/login",
                data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
                follow_redirects=False,
            )
            ac.cookies.set(COOKIE_AUTH_NAME, m_login.cookies[COOKIE_AUTH_NAME])
            assert (await ac.get("/mi-empresa")).status_code == 200
            assert (await ac.get("/admin/clientes", follow_redirects=False)).status_code == 403
            assert (await ac.get(f"/admin/clientes/{created_company_id}", follow_redirects=False)).status_code == 403
    finally:
        if created_company_id:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(User).where(User.email == test_email))
                await db.execute(delete(Company).where(Company.id == created_company_id))
                await db.commit()


@pytest.mark.anyio
async def test_tariff_versioning_temporal_filters_and_multicountry_ingest():
    import io
    import openpyxl
    from sqlalchemy import delete, update
    from app.etl.pipeline import init_db_tables
    from app.core.database import AsyncSessionLocal
    from app.domain.models.tariff import MercotruckTariff, TariffVersionBatch
    from app.domain.models.prospect import Prospect
    from app.domain.models.shipment import SofttradeShipment

    init_db_tables()

    transport = ASGITransport(app=app)
    created_batch_id = None
    test_doc_id = "BR-QA-2026-999888"
    test_prospect_name = "IMPORTADORA BRASIL QA LTDA"

    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            # 1. Matías logs in -> tests temporal/seasonal filters & tariff upload by ISO week
            m_login = await ac.post(
                "/login",
                data={"email": "mpalomino@mercotruck.com", "password": "Mercotruck2026!"},
                follow_redirects=False,
            )
            ac.cookies.set(COOKIE_AUTH_NAME, m_login.cookies[COOKIE_AUTH_NAME])

            # Temporal & seasonal filters in /dashboard
            dash_winter = await ac.get("/dashboard?season=INVIERNO")
            assert dash_winter.status_code == 200
            assert "Último dato aduana:" in dash_winter.text
            assert "Temporada (Estacionalidad)" in dash_winter.text
            assert "Tarifario a comparar" in dash_winter.text

            # Matías cannot access /admin/ingestas (Superadmin only -> 403)
            assert (await ac.get("/admin/ingestas", follow_redirects=False)).status_code == 403

            # Upload a new versioned Excel tariff batch (ISO week 49, non-replacing so baseline stays active)
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["Origen", "Destino", "Paso", "Equipo", "Tarifa USD", "Costo USD", "Categoria"])
            ws.append(["ROSARIO", "CL - SANTIAGO", "LIBERTADORES", "SECO", 2950, 2450, "Aceites"])
            ws.append(["MENDOZA", "CL - LOS ANDES", "LIBERTADORES", "FRIO", 2100, 1750, "Carnes"])
            buf = io.BytesIO()
            wb.save(buf)
            buf.seek(0)

            up_res = await ac.post(
                "/tarifas/upload-excel",
                data={
                    "valid_from": "2026-12-01",
                    "valid_to": "2026-12-07",
                    "period_label": "QA Semana 49 Invierno-Test",
                    "replace_current": "",
                    "company_id": "1",
                },
                files={"file": ("tarifas_s49.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                follow_redirects=False,
            )
            assert up_res.status_code == 303
            loc = up_res.headers.get("location", "")
            assert "batch_id=" in loc
            created_batch_id = int(loc.split("batch_id=")[1].split("&")[0])

            tar_hist = await ac.get(f"/tarifas/?batch_id={created_batch_id}")
            assert tar_hist.status_code == 200
            assert "QA Semana 49 Invierno-Test" in tar_hist.text
            assert "S49/2026" in tar_hist.text

            # Compare /dashboard against that specific uploaded tariff batch
            dash_cmp = await ac.get(f"/dashboard?tariff_batch_id={created_batch_id}")
            assert dash_cmp.status_code == 200

            # 2. Superadmin logs in -> opens /admin/ingestas and uploads a Brasil IMPO Excel
            sa_login = await ac.post(
                "/login",
                data={"email": "admin@crosstrade.com", "password": "ggsolutions123"},
                follow_redirects=False,
            )
            ac.cookies.set(COOKIE_AUTH_NAME, sa_login.cookies[COOKIE_AUTH_NAME])

            ing_page = await ac.get("/admin/ingestas")
            assert ing_page.status_code == 200
            assert "Ingestas de Aduanas &amp; Nuevos Países" in ing_page.text

            wb_br = openpyxl.Workbook()
            ws_br = wb_br.active
            ws_br.title = "Detalle"
            ws_br.append([
                "Documento de Transporte", "Importador", "RUT", "Fecha", "Kgs. Brutos",
                "Flete U$S", "FOB U$S", "U$S CIF", "Vía Transporte", "Puerto de Embarque",
                "Puerto de Desembarque", "Aduana", "Transportista", "Mercadería", "Código SACH", "Marca"
            ])
            ws_br.append([
                test_doc_id, test_prospect_name, "12.345.678/0001-99", "2026-10-15", "24500",
                "2800", "45000", "47800", "CARRETERO-TERRESTRE", "PASO DE LOS LIBRES",
                "URUGUAIANA", "SAO PAULO", "TRANSPORTE MERCOSUR QA", "ACEITE DE OLIVA VIRGEN", "15091000", "OLIVARES QA"
            ])
            buf_br = io.BytesIO()
            wb_br.save(buf_br)
            buf_br.seek(0)

            ing_up = await ac.post(
                "/admin/ingestas/upload",
                data={
                    "fuente": "IMPO",
                    "origin_country": "Argentina",
                    "destination_country": "Brasil",
                    "road_only": "on",
                    "ftl_only": "",
                },
                files={"file": ("brasil_impo_qa.xlsx", buf_br.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                follow_redirects=False,
            )
            assert ing_up.status_code == 303
            assert "1+despachos+nuevos" in ing_up.headers.get("location", "") or "1%20despachos%20nuevos" in ing_up.headers.get("location", "")

            ing_after = await ac.get("/admin/ingestas")
            assert ing_after.status_code == 200
            assert "Argentina → Brasil" in ing_after.text

            # Re-uploading same file deduplicates (0 new, 1 skipped)
            ing_dup = await ac.post(
                "/admin/ingestas/upload",
                data={"fuente": "IMPO", "origin_country": "Argentina", "destination_country": "Brasil"},
                files={"file": ("brasil_impo_qa.xlsx", buf_br.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                follow_redirects=False,
            )
            assert ing_dup.status_code == 303
            assert "0%20despachos%20nuevos" in ing_dup.headers.get("location", "") or "0+despachos+nuevos" in ing_dup.headers.get("location", "")
    finally:
        async with AsyncSessionLocal() as db:
            if created_batch_id:
                await db.execute(delete(MercotruckTariff).where(MercotruckTariff.version_batch_id == created_batch_id))
                await db.execute(delete(TariffVersionBatch).where(TariffVersionBatch.id == created_batch_id))
            await db.execute(delete(SofttradeShipment).where(SofttradeShipment.document_id == test_doc_id))
            await db.execute(delete(Prospect).where(Prospect.name == test_prospect_name))
            from app.domain.models.ingest_job import IngestJob
            await db.execute(delete(IngestJob).where(IngestJob.filename == "brasil_impo_qa.xlsx"))
            await db.commit()
