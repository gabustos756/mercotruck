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
        assert "CROSSTRADE" not in matias_dash.text
        assert "/static/images/mercotruck_logo_petrol.png" in matias_dash.text

        # Backend forces Matías to his Mercotruck product even if ?vertical=V1_ALIMENTOS is passed manually
        matias_bypass = await ac.get("/dashboard?vertical=V1_ALIMENTOS")
        assert matias_bypass.status_code == 200
        assert "ct-verticals-bar" not in matias_bypass.text
        assert "Valor Mercadería FOB" not in matias_bypass.text
        assert "Precio FOB/kg" not in matias_bypass.text
        assert "Inteligencia de Clientes &amp; Tarifas FTL" in matias_bypass.text

        # 2. María (Asesor Comercial CrossTrade, role=COMMERCIAL, company_id=2) sees CrossTrade + all 3 verticals cleanly
        maria_login = await ac.post(
            "/login",
            data={"email": "maria@crosstrade.com", "password": "CrossTrade2026!"},
            follow_redirects=False
        )
        assert maria_login.status_code in (302, 303)
        ac.cookies.set(COOKIE_AUTH_NAME, maria_login.cookies[COOKIE_AUTH_NAME])

        # Default landing for María opens V1 Alimentos with full CrossTrade 3-vertical selector & NO Mercotruck private leak
        maria_default = await ac.get("/dashboard")
        assert maria_default.status_code == 200
        assert "CROSSTRADE" in maria_default.text
        assert "ct-verticals-bar" in maria_default.text
        assert "Alimentos, Bebidas &amp; Agroindustria" in maria_default.text
        assert "Valor Mercadería FOB" in maria_default.text
        assert "Precio FOB/kg" in maria_default.text
        assert "Sin clientes pisados" not in maria_default.text
        assert "Cliente Mercotruck" not in maria_default.text

        # Vertical 2: Minería & Industria
        v2_res = await ac.get("/dashboard?vertical=V2_INDUSTRIA")
        assert v2_res.status_code == 200
        assert "Minería, Químicos, Plásticos &amp; Industria B2B" in v2_res.text
        assert "Costo USD/tn" in v2_res.text

        # Vertical 3: Transporte & Logística (shows Tarifa Referencia, NOT private Tarifa Mercotruck)
        v3_res = await ac.get("/dashboard?vertical=V3_TRANSPORTE")
        assert v3_res.status_code == 200
        assert "Inteligencia de Clientes &amp; Tarifas FTL" in v3_res.text
        assert "Tarifa Referencia" in v3_res.text

        # María (COMMERCIAL) cannot access /presentacion or mutate Mercotruck tariffs/master-profiles
        assert (await ac.get("/presentacion", follow_redirects=False)).status_code == 403
        tariff_write = await ac.post(
            "/api/v1/tariffs/",
            json={"origin": "ROSARIO", "destination": "SANTIAGO", "sale_price_usd": 2000},
        )
        assert tariff_write.status_code == 403

        # 3. Superadmin sees EVERYTHING (3 verticals + Pitch Comercial)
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
        assert "ct-verticals-bar" in sa_dash.text
        assert "Pitch Comercial" in sa_dash.text
