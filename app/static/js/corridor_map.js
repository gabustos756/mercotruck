/**
 * CrossTrade Corridor Atlas — Interactive Route, Border & Merchandise Map (Leaflet USD 0)
 * - Dibuja arcos Bezier curvos por color según corredor (Arg->Chile, Chile->Arg, Arg->Paraguay, etc.)
 * - Grosor proporcional al volumen (camiones FTL o despachos) + pulso direccional al pasar el mouse
 * - Tooltips ricos con camiones, FOB, flete mediano, paso fronterizo y chips visuales de mercadería
 * - Sincronización bidireccional con los filtros del Wizard, Market, Supply, Freight y Dashboard
 */
(function () {
  const ATLAS_INSTANCES = {};

  function esc(str) {
    return String(str || "").replace(/[&<>"']/g, (s) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[s]));
  }

  /**
   * Genera puntos suaves de una curva Bezier cuadrática pasando cerca del paso fronterizo
   * (o curvando sutilmente según el sentido IMPO/EXPO para que ida y vuelta nunca se pisen).
   */
  function buildCurvedPoints(orig, border, dest, fuente) {
    const [lat1, lon1] = orig;
    const [lat2, lon2] = dest;
    const dLat = lat2 - lat1;
    const dLon = lon2 - lon1;
    const dist = Math.hypot(dLat, dLon) || 1;
    // Perpendicular unit vector para separar visualmente ida vs vuelta
    const sign = fuente === "EXPO" ? -1 : 1;
    const bend = Math.min(2.2, Math.max(0.45, dist * 0.16)) * sign;
    const perpLat = (-dLon / dist) * bend;
    const perpLon = (dLat / dist) * bend;

    let ctrlLat = (lat1 + lat2) / 2 + perpLat;
    let ctrlLon = (lon1 + lon2) / 2 + perpLon;
    if (border && Array.isArray(border) && border.length === 2) {
      // Atraer el arco suavemente hacia el paso fronterizo real + pequeño offset por sentido
      ctrlLat = border[0] * 0.72 + ((lat1 + lat2) / 2) * 0.28 + perpLat * 0.35;
      ctrlLon = border[1] * 0.72 + ((lon1 + lon2) / 2) * 0.28 + perpLon * 0.35;
    }

    const pts = [];
    const steps = 26;
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const omt = 1 - t;
      const lat = omt * omt * lat1 + 2 * omt * t * ctrlLat + t * t * lat2;
      const lon = omt * omt * lon1 + 2 * omt * t * ctrlLon + t * t * lon2;
      pts.push([lat, lon]);
    }
    return pts;
  }

  function renderCargoChipsHtml(categories, maxCount) {
    const list = (categories || []).slice(0, maxCount || 3);
    if (!list.length) return "";
    return list.map((c) => (
      `<span class="ct-merc-chip" style="background:${esc(c.bg)};color:${esc(c.fg)};border-color:${esc(c.border || c.bg)};">` +
      `<span aria-hidden="true">${esc(c.icon)}</span> ${esc(c.name)}` +
      (c.share_pct ? ` <small>${c.share_pct}%</small>` : "") +
      `</span>`
    )).join("");
  }

  function buildRouteTooltipHtml(r, ftlOnly) {
    const volMain = ftlOnly && r.trucks > 0
      ? `<strong>${esc(r.trucks_str)}</strong> camiones FTL`
      : `<strong>${esc(r.ops_str)}</strong> despachos` + (r.trucks > 0 ? ` · <strong>${esc(r.trucks_str)}</strong> cam.` : "");
    const prods = (r.top_products || []).slice(0, 2).map((p) => esc(p)).join(" · ");
    const comps = (r.top_companies || []).slice(0, 2).map((c) => esc(c)).join(", ");
    return `
      <div class="ct-map-tip">
        <div class="ct-map-tip-top">
          <span class="ct-map-tip-corr" style="background:${esc(r.corridor_color)};">${esc(r.corridor_flag)}</span>
          <span class="ct-map-tip-border">Paso ${esc(r.border_crossing)}</span>
        </div>
        <div class="ct-map-tip-lane">${esc(r.origin_city)} → ${esc(r.dest_city)}</div>
        <div class="ct-map-tip-kpis">
          <span>${volMain}</span>
          <span>FOB <strong>${esc(r.fob_str)}</strong></span>
          <span>Flete <strong>${esc(r.med_fpt_str)}</strong></span>
        </div>
        <div class="ct-map-tip-cargo">${renderCargoChipsHtml(r.top_categories, 3)}</div>
        ${prods ? `<div class="ct-map-tip-sub">📦 ${prods}</div>` : ""}
        ${comps ? `<div class="ct-map-tip-sub">🏢 ${comps}</div>` : ""}
        <div class="ct-map-tip-cta">Click para seleccionar y filtrar esta ruta</div>
      </div>
    `;
  }

  class CrossTradeAtlas {
    constructor(shellEl) {
      this.shell = shellEl;
      this.id = shellEl.dataset.atlasId;
      this.mode = shellEl.dataset.mode || "freight";
      this.formId = shellEl.dataset.formId || "";
      this.ftlOnly = shellEl.dataset.ftlOnly === "true";

      this.state = {
        corridor: shellEl.dataset.corridor || "TODOS",
        origin_country: shellEl.dataset.origCountry || "TODOS",
        destination_country: shellEl.dataset.destCountry || "TODOS",
        fuente: shellEl.dataset.fuente || "TODAS",
        category: shellEl.dataset.category || "TODAS",
        equipment: shellEl.dataset.equipment || "TODOS",
        q: shellEl.dataset.q || "",
      };

      this.canvasEl = document.getElementById(`${this.id}Canvas`);
      this.summaryEl = document.getElementById(`${this.id}Summary`);
      this.pillsEl = document.getElementById(`${this.id}CorridorPills`);
      this.cargoStripEl = document.getElementById(`${this.id}CargoStrip`);
      this.routeListEl = document.getElementById(`${this.id}RouteList`);
      this.routeCountEl = document.getElementById(`${this.id}RouteCount`);
      this.selectedCardEl = document.getElementById(`${this.id}SelectedCard`);
      this.resetBtn = document.getElementById(`${this.id}ResetBtn`);
      this.toggleBtn = document.getElementById(`${this.id}ToggleBtn`);
      this.bodyEl = document.getElementById(`${this.id}Body`);
      this.legendEl = document.getElementById(`${this.id}LegendBar`);

      this.map = null;
      this.routeLayerGroup = null;
      this.nodeLayerGroup = null;
      this.polylinesById = {};
      this.routesData = [];
      this.selectedRouteId = null;
      this.initialized = false;

      this._bindChrome();
    }

    _bindChrome() {
      if (this.toggleBtn && this.bodyEl) {
        this.toggleBtn.addEventListener("click", () => {
          const isHidden = this.bodyEl.classList.toggle("hidden");
          if (this.legendEl) this.legendEl.classList.toggle("hidden", isHidden);
          this.toggleBtn.setAttribute("aria-expanded", String(!isHidden));
          this.toggleBtn.textContent = isHidden ? "▸ Mostrar mapa interactivo" : "▾ Ocultar mapa";
          if (!isHidden) {
            this.ensureMap();
            setTimeout(() => { if (this.map) this.map.invalidateSize(); }, 180);
          }
        });
      }

      if (this.resetBtn) {
        this.resetBtn.addEventListener("click", () => {
          this.selectCorridor("TODOS", "TODOS", "TODOS", "TODAS", true);
        });
      }
    }

    ensureMap() {
      if (this.map || !this.canvasEl || typeof window.L === "undefined") return;
      this.map = L.map(this.canvasEl, {
        center: [-30.2, -63.0],
        zoom: 5,
        minZoom: 3,
        maxZoom: 12,
        scrollWheelZoom: false,
        attributionControl: true,
      });

      L.tileLayer("https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png", {
        attribution: "&copy; OpenStreetMap &copy; CARTO",
        subdomains: "abcd",
        maxZoom: 19,
      }).addTo(this.map);

      this.routeLayerGroup = L.layerGroup().addTo(this.map);
      this.nodeLayerGroup = L.layerGroup().addTo(this.map);
    }

    async load(overrides) {
      if (overrides) {
        Object.assign(this.state, overrides);
      }
      this.ensureMap();
      if (!this.map) return;

      const qs = new URLSearchParams({
        corridor: this.state.corridor || "TODOS",
        origin_country: this.state.origin_country || "TODOS",
        destination_country: this.state.destination_country || "TODOS",
        fuente: this.state.fuente || "TODAS",
        category: this.state.category || "TODAS",
        equipment: this.state.equipment || "TODOS",
        q: this.state.q || "",
        ftl_only: this.ftlOnly ? "true" : "false",
        limit: this.mode === "wizard" ? "32" : "42",
      });

      try {
        const res = await fetch(`/api/v1/crosstrade/map-routes?${qs.toString()}`);
        if (!res.ok) return;
        const data = await res.json();
        this.render(data);
        this.initialized = true;
      } catch (err) {
        if (this.routeListEl) {
          this.routeListEl.innerHTML = `<div class="ct-atlas-empty">No se pudieron cargar las rutas del mapa.</div>`;
        }
      }
    }

    render(data) {
      this.routesData = data.routes || [];
      this.polylinesById = {};
      this.selectedRouteId = null;
      if (this.selectedCardEl) this.selectedCardEl.classList.add("hidden");

      const sum = data.summary || {};
      if (this.summaryEl) {
        this.summaryEl.innerHTML =
          `<strong>${esc(sum.total_routes || 0)}</strong> rutas · ` +
          `<strong>${esc(sum.total_trucks_str || "0")}</strong> cam. FTL · ` +
          `<strong>${esc(sum.total_fob_str || "USD 0")}</strong> FOB`;
      }
      if (this.routeCountEl) {
        this.routeCountEl.textContent = `${this.routesData.length} rutas`;
      }

      const hasActiveFilter = (
        (this.state.corridor && this.state.corridor !== "TODOS") ||
        (this.state.origin_country && this.state.origin_country !== "TODOS") ||
        (this.state.destination_country && this.state.destination_country !== "TODOS") ||
        (this.state.category && this.state.category !== "TODAS")
      );
      if (this.resetBtn) {
        this.resetBtn.style.display = hasActiveFilter ? "inline-flex" : "none";
      }

      this._renderCorridorPills(data.corridors || []);
      this._renderCargoStrip(sum.top_categories || []);
      this._renderMapLayers(data.routes || [], data.borders || []);
      this._renderSidebarList(data.routes || []);
    }

    _renderCorridorPills(corridors) {
      if (!this.pillsEl) return;
      const curCorr = this.state.corridor || "TODOS";
      const allActive = curCorr === "TODOS" && this.state.origin_country === "TODOS" && this.state.destination_country === "TODOS";
      let html = `
        <button type="button" class="ct-atlas-corr-pill ${allActive ? "active" : ""}" data-corr="TODOS" data-orig="TODOS" data-dest="TODOS" data-fuente="TODAS">
          <span class="ct-corr-swatch" style="background:#083A47;"></span>
          <span>🌎 Todos</span>
        </button>
      `;
      for (const c of corridors) {
        const active = curCorr.toLowerCase() === c.corridor.toLowerCase();
        html += `
          <button type="button" class="ct-atlas-corr-pill ${active ? "active" : ""}"
            data-corr="${esc(c.corridor)}"
            data-orig="${esc(c.origin_country)}"
            data-dest="${esc(c.destination_country)}"
            data-fuente="${esc(c.fuente)}">
            <span class="ct-corr-swatch" style="background:${esc(c.color)};"></span>
            <span>${esc(c.flag_label)}</span>
            <small>${esc(this.ftlOnly ? c.trucks_str + " cam" : c.ops_str + " ops")}</small>
          </button>
        `;
      }
      this.pillsEl.innerHTML = html;
      this.pillsEl.querySelectorAll(".ct-atlas-corr-pill").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.selectCorridor(btn.dataset.corr, btn.dataset.orig, btn.dataset.dest, btn.dataset.fuente, true);
        });
      });
    }

    _renderCargoStrip(topCats) {
      if (!this.cargoStripEl) return;
      if (!topCats.length) {
        this.cargoStripEl.innerHTML = "";
        return;
      }
      const curCat = (this.state.category || "TODAS").toLowerCase();
      let html = `<div class="ct-atlas-cargo-title">Mercadería predominante (click para filtrar):</div><div class="ct-atlas-cargo-pills">`;
      for (const c of topCats) {
        const isAct = curCat === c.name.toLowerCase();
        html += `
          <button type="button" class="ct-merc-chip ct-merc-chip-btn ${isAct ? "active" : ""}"
            data-cat="${esc(c.name)}"
            style="background:${esc(c.bg)};color:${esc(c.fg)};border-color:${isAct ? esc(c.fg) : esc(c.border || c.bg)};">
            <span aria-hidden="true">${esc(c.icon)}</span> ${esc(c.name)} <small>${esc(c.ops_str)}</small>
          </button>
        `;
      }
      html += `</div>`;
      this.cargoStripEl.innerHTML = html;
      this.cargoStripEl.querySelectorAll(".ct-merc-chip-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const picked = btn.dataset.cat;
          const nextCat = (this.state.category || "TODAS").toLowerCase() === picked.toLowerCase() ? "TODAS" : picked;
          this.selectCategory(nextCat, true);
        });
      });
    }

    _renderMapLayers(routes, borders) {
      this.routeLayerGroup.clearLayers();
      this.nodeLayerGroup.clearLayers();
      const boundsPts = [];

      const maxMetric = Math.max(1, ...routes.map((r) => (this.ftlOnly ? r.trucks : r.ops)));
      const cityHubs = {};

      for (const r of routes) {
        const metric = this.ftlOnly ? r.trucks : r.ops;
        const ratio = Math.sqrt(metric / maxMetric);
        const weight = Number((2.4 + ratio * 5.2).toFixed(1));
        const pts = buildCurvedPoints(r.origin_coords, r.border_coords, r.dest_coords, r.fuente);

        const poly = L.polyline(pts, {
          color: r.corridor_color,
          weight,
          opacity: 0.78,
          smoothFactor: 1.4,
          className: "ct-atlas-arc",
        });

        poly.bindTooltip(buildRouteTooltipHtml(r, this.ftlOnly), {
          sticky: true,
          direction: "top",
          opacity: 0.98,
          className: "ct-leaflet-tip-wrap",
        });

        poly.on("mouseover", () => {
          if (this.selectedRouteId !== r.id) {
            poly.setStyle({ weight: weight + 2.5, opacity: 1 });
            poly.bringToFront();
          }
          this._highlightSidebarItem(r.id, true);
        });
        poly.on("mouseout", () => {
          if (this.selectedRouteId !== r.id) {
            poly.setStyle({ weight, opacity: 0.78 });
          }
          this._highlightSidebarItem(r.id, false);
        });
        poly.on("click", () => {
          this.focusRoute(r.id, true);
        });

        poly.addTo(this.routeLayerGroup);
        this.polylinesById[r.id] = { poly, baseWeight: weight, route: r };

        boundsPts.push(r.origin_coords, r.dest_coords);
        if (r.border_coords) boundsPts.push(r.border_coords);

        // Acumular nodos origen / destino
        for (const [city, coords, role] of [
          [r.origin_city, r.origin_coords, "Origen"],
          [r.dest_city, r.dest_coords, "Destino"],
        ]) {
          const hk = `${city}:${coords[0].toFixed(2)},${coords[1].toFixed(2)}`;
          if (!cityHubs[hk]) {
            cityHubs[hk] = { city, coords, ops: 0, trucks: 0, color: r.corridor_color, role };
          }
          cityHubs[hk].ops += r.ops;
          cityHubs[hk].trucks += r.trucks;
        }
      }

      // Nodos circulares de ciudades/aduanas
      const maxHub = Math.max(1, ...Object.values(cityHubs).map((h) => h.ops));
      for (const hub of Object.values(cityHubs)) {
        const radius = 4.5 + Math.sqrt(hub.ops / maxHub) * 5.5;
        const marker = L.circleMarker(hub.coords, {
          radius,
          fillColor: "#FFFFFF",
          color: "#083A47",
          weight: 2.2,
          fillOpacity: 0.95,
        });
        marker.bindTooltip(
          `<div class="ct-hub-tip"><strong>${esc(hub.city)}</strong><br><span>${hub.ops.toLocaleString("es-AR")} ops · ${hub.trucks.toLocaleString("es-AR")} cam.</span></div>`,
          { direction: "top", className: "ct-leaflet-tip-wrap" }
        );
        marker.addTo(this.nodeLayerGroup);
      }

      // Marcadores rombo de Pasos Fronterizos
      for (const b of borders) {
        const icon = L.divIcon({
          className: "ct-border-pin-wrap",
          html: `<div class="ct-border-diamond" title="Paso ${esc(b.name)}"></div>`,
          iconSize: [14, 14],
          iconAnchor: [7, 7],
        });
        const bm = L.marker(b.coords, { icon });
        bm.bindTooltip(
          `<div class="ct-map-tip">` +
          `<div class="ct-map-tip-lane">🛂 Paso ${esc(b.name)}</div>` +
          `<div class="ct-map-tip-kpis"><span><strong>${esc(b.ops_str)}</strong> ops</span><span><strong>${esc(b.trucks_str)}</strong> cam.</span><span><strong>${esc(b.fob_str)}</strong></span></div>` +
          `<div class="ct-map-tip-cargo">${renderCargoChipsHtml(b.top_categories, 3)}</div>` +
          `</div>`,
          { direction: "top", className: "ct-leaflet-tip-wrap" }
        );
        bm.addTo(this.nodeLayerGroup);
      }

      if (boundsPts.length >= 2) {
        try {
          this.map.fitBounds(L.latLngBounds(boundsPts), { padding: [28, 28], maxZoom: 7 });
        } catch (_) {}
      }
    }

    _renderSidebarList(routes) {
      if (!this.routeListEl) return;
      if (!routes.length) {
        this.routeListEl.innerHTML = `<div class="ct-atlas-empty">Sin rutas georreferenciadas para esta combinación de filtros.</div>`;
        return;
      }
      this.routeListEl.innerHTML = routes.slice(0, 22).map((r) => `
        <button type="button" class="ct-atlas-route-item" data-route-id="${esc(r.id)}">
          <div class="ct-ari-top">
            <span class="ct-corr-swatch" style="background:${esc(r.corridor_color)};"></span>
            <strong class="ct-ari-lane">${esc(r.origin_city)} → ${esc(r.dest_city)}</strong>
            <span class="ct-ari-vol">${esc(this.ftlOnly ? r.trucks_str + " cam" : r.ops_str + " ops")}</span>
          </div>
          <div class="ct-ari-meta">
            <span>🛂 ${esc(r.border_crossing)}</span>
            <span>💵 ${esc(r.med_fpt_str)}</span>
          </div>
          <div class="ct-ari-cargo">${renderCargoChipsHtml(r.top_categories, 2)}</div>
        </button>
      `).join("");

      this.routeListEl.querySelectorAll(".ct-atlas-route-item").forEach((btn) => {
        const rid = btn.dataset.routeId;
        btn.addEventListener("mouseenter", () => {
          const entry = this.polylinesById[rid];
          if (entry && this.selectedRouteId !== rid) {
            entry.poly.setStyle({ weight: entry.baseWeight + 2.5, opacity: 1 });
            entry.poly.bringToFront();
            entry.poly.openTooltip();
          }
        });
        btn.addEventListener("mouseleave", () => {
          const entry = this.polylinesById[rid];
          if (entry && this.selectedRouteId !== rid) {
            entry.poly.setStyle({ weight: entry.baseWeight, opacity: 0.78 });
            entry.poly.closeTooltip();
          }
        });
        btn.addEventListener("click", () => {
          this.focusRoute(rid, true);
        });
      });
    }

    _highlightSidebarItem(rid, on) {
      if (!this.routeListEl) return;
      const el = this.routeListEl.querySelector(`[data-route-id="${rid}"]`);
      if (el) el.classList.toggle("hover", on);
    }

    focusRoute(rid, syncWizardImmediately) {
      const entry = this.polylinesById[rid];
      if (!entry) return;
      this.selectedRouteId = rid;

      // Atenuar el resto y destacar la ruta elegida
      for (const [k, e] of Object.entries(this.polylinesById)) {
        if (k === rid) {
          e.poly.setStyle({ weight: e.baseWeight + 3.2, opacity: 1, dashArray: "10 6" });
          e.poly.bringToFront();
        } else {
          e.poly.setStyle({ weight: e.baseWeight, opacity: 0.25, dashArray: null });
        }
      }

      if (this.routeListEl) {
        this.routeListEl.querySelectorAll(".ct-atlas-route-item").forEach((el) => {
          el.classList.toggle("selected", el.dataset.routeId === rid);
        });
      }

      const r = entry.route;
      try {
        this.map.fitBounds(entry.poly.getBounds(), { padding: [45, 45], maxZoom: 7 });
      } catch (_) {}

      this._renderSelectedCard(r);

      // En el Wizard, sincronizamos inmediatamente los selects del Paso 3 al tocar una ruta
      if (this.mode === "wizard" && syncWizardImmediately) {
        this._syncFormValues(r, false);
      }
    }

    _renderSelectedCard(r) {
      if (!this.selectedCardEl) return;
      const prods = (r.top_products || []).slice(0, 3).map((p) => `<span class="ct-mini-tag">${esc(p)}</span>`).join("");
      const comps = (r.top_companies || []).slice(0, 3).map((c) => esc(c)).join(" · ");
      const applyLabel = this.mode === "wizard"
        ? "✓ Ruta cargada en Paso 3"
        : "🎯 Filtrar tablero con esta ruta";

      this.selectedCardEl.innerHTML = `
        <div class="ct-as-head">
          <div>
            <span class="ct-map-tip-corr" style="background:${esc(r.corridor_color)};">${esc(r.corridor_flag)}</span>
            <strong class="ct-as-title">${esc(r.origin_city)} → ${esc(r.dest_city)}</strong>
          </div>
          <button type="button" class="ct-as-close" aria-label="Cerrar detalle de ruta">✕</button>
        </div>
        <div class="ct-as-metrics">
          <span>🛂 Paso <strong>${esc(r.border_crossing)}</strong></span>
          <span>🚛 <strong>${esc(r.trucks_str)}</strong> cam. FTL</span>
          <span>📦 <strong>${esc(r.ops_str)}</strong> ops</span>
          <span>💵 <strong>${esc(r.med_fpt_str)}</strong></span>
          <span>💰 <strong>${esc(r.fob_str)}</strong> FOB</span>
        </div>
        <div class="ct-as-cargo">${renderCargoChipsHtml(r.top_categories, 3)}</div>
        ${prods ? `<div class="ct-as-prods">${prods}</div>` : ""}
        ${comps ? `<div class="ct-as-comps">🏢 Top empresas: ${comps}</div>` : ""}
        <div class="ct-as-actions">
          ${this.mode !== "wizard" ? `<button type="button" class="btn-primary ct-as-apply">${applyLabel}</button>` : `<span class="ct-as-synced">${applyLabel}</span>`}
          <button type="button" class="ct-atlas-btn-ghost ct-as-clear">Ver todas</button>
        </div>
      `;
      this.selectedCardEl.classList.remove("hidden");

      const closeBtn = this.selectedCardEl.querySelector(".ct-as-close");
      const clearBtn = this.selectedCardEl.querySelector(".ct-as-clear");
      const applyBtn = this.selectedCardEl.querySelector(".ct-as-apply");

      const resetHighlight = () => {
        this.selectedRouteId = null;
        this.selectedCardEl.classList.add("hidden");
        for (const e of Object.values(this.polylinesById)) {
          e.poly.setStyle({ weight: e.baseWeight, opacity: 0.78, dashArray: null });
        }
        if (this.routeListEl) {
          this.routeListEl.querySelectorAll(".ct-atlas-route-item").forEach((el) => el.classList.remove("selected"));
        }
      };

      if (closeBtn) closeBtn.addEventListener("click", resetHighlight);
      if (clearBtn) clearBtn.addEventListener("click", resetHighlight);
      if (applyBtn) {
        applyBtn.addEventListener("click", () => {
          this._syncFormValues(r, true);
        });
      }
    }

    selectCorridor(corridor, orig, dest, fuente, syncForm) {
      this.state.corridor = corridor || "TODOS";
      this.state.origin_country = orig || "TODOS";
      this.state.destination_country = dest || "TODOS";
      if (fuente) this.state.fuente = fuente;

      if (syncForm && this.mode === "wizard") {
        if (typeof window.applyStep3Corridor === "function") {
          window.applyStep3Corridor(this.state.corridor, this.state.origin_country, this.state.destination_country, this.state.fuente, null, true);
        }
        this.load();
      } else if (syncForm && this.formId) {
        this._syncFormValues({
          corridor: this.state.corridor,
          origin_country: this.state.origin_country,
          destination_country: this.state.destination_country,
          fuente: this.state.fuente,
          origin_city: "",
          dest_city: "",
        }, true);
      } else {
        this.load();
      }
    }

    selectCategory(catName, syncForm) {
      this.state.category = catName || "TODAS";
      if (syncForm && this.mode === "wizard") {
        const catSel = document.getElementById("wizCategory");
        if (catSel) {
          catSel.value = this.state.category;
          catSel.dispatchEvent(new Event("change"));
        }
        this.load();
      } else if (syncForm && this.formId) {
        const form = document.getElementById(this.formId);
        if (form) {
          const catEl = form.querySelector('[name="category"]');
          if (catEl) catEl.value = this.state.category;
          form.submit();
          return;
        }
        this.load();
      } else {
        this.load();
      }
    }

    _syncFormValues(routeObj, shouldSubmit) {
      if (this.mode === "wizard") {
        if (typeof window.applyStep3Corridor === "function") {
          window.applyStep3Corridor(
            routeObj.corridor || "TODOS",
            routeObj.origin_country || "TODOS",
            routeObj.destination_country || "TODOS",
            routeObj.fuente || "TODAS",
            null,
            true
          );
        }
        if (routeObj.top_categories && routeObj.top_categories[0]) {
          const catSel = document.getElementById("wizCategory");
          if (catSel && catSel.value === "TODAS") {
            for (const opt of catSel.options) {
              if (opt.value === routeObj.top_categories[0].name) {
                catSel.value = opt.value;
                break;
              }
            }
          }
        }
        if (typeof window.updateLaunchSummary === "function") window.updateLaunchSummary();
        return;
      }

      const form = this.formId ? document.getElementById(this.formId) : null;
      if (!form) return;

      const setField = (name, val) => {
        const el = form.querySelector(`[name="${name}"]`);
        if (!el || val === undefined) return;
        if (el.tagName === "SELECT") {
          let found = false;
          for (const opt of el.options) {
            if (opt.value.toLowerCase() === String(val).toLowerCase()) {
              el.value = opt.value;
              found = true;
              break;
            }
          }
          if (!found && val) {
            const opt = document.createElement("option");
            opt.value = val;
            opt.textContent = val;
            el.appendChild(opt);
            el.value = val;
          }
        } else {
          el.value = val;
        }
      };

      setField("corridor", routeObj.corridor || "TODOS");
      setField("origin_country", routeObj.origin_country || "TODOS");
      setField("destination_country", routeObj.destination_country || "TODOS");
      if (routeObj.fuente) setField("fuente", routeObj.fuente);

      // En Dashboard (Mercotruck) también completamos Origen/Destino cuando se elige una ruta específica
      if (this.mode === "dashboard") {
        if (routeObj.origin_city && routeObj.origin_city !== "ARGENTINA" && routeObj.origin_city !== "PARAGUAY") {
          setField("origin", routeObj.origin_city);
        } else if (routeObj.origin_city === "") {
          setField("origin", "");
        }
        if (routeObj.dest_city && routeObj.dest_city !== "ARGENTINA" && routeObj.dest_city !== "PARAGUAY") {
          setField("destination", routeObj.dest_city);
        } else if (routeObj.dest_city === "") {
          setField("destination", "");
        }
      } else if (routeObj.origin_city && routeObj.dest_city) {
        // En Workspaces (Market/Supply/Freight), si eligió una ciudad concreta distinta al país genérico, afinamos q/lane
        const generic = new Set(["ARGENTINA", "CHILE", "PARAGUAY", "BRASIL", "URUGUAY"]);
        if (this.mode === "freight" && routeObj.raw_lane) {
          let laneInput = form.querySelector('input[name="lane"]');
          if (!laneInput) {
            laneInput = document.createElement("input");
            laneInput.type = "hidden";
            laneInput.name = "lane";
            form.appendChild(laneInput);
          }
          laneInput.value = routeObj.raw_lane;
        } else if (!generic.has(routeObj.origin_city)) {
          setField("q", routeObj.origin_city);
        } else if (!generic.has(routeObj.dest_city)) {
          setField("q", routeObj.dest_city);
        }
      }

      if (shouldSubmit) {
        form.submit();
      }
    }
  }

  function initAllAtlases() {
    document.querySelectorAll(".ct-atlas-shell[data-atlas-id]").forEach((shell) => {
      const aid = shell.dataset.atlasId;
      if (ATLAS_INSTANCES[aid]) return;
      const inst = new CrossTradeAtlas(shell);
      ATLAS_INSTANCES[aid] = inst;
      // Si el atlas está visible en pantalla (no dentro de un paso oculto del wizard), cargar de inmediato
      if (shell.offsetParent !== null) {
        inst.load();
      }
    });
  }

  window.CrossTradeAtlasRegistry = ATLAS_INSTANCES;
  window.refreshCrossTradeAtlas = function (atlasId, overrides) {
    const inst = ATLAS_INSTANCES[atlasId];
    if (!inst) return;
    inst.ensureMap();
    if (inst.map) {
      setTimeout(() => inst.map.invalidateSize(), 120);
    }
    inst.load(overrides || {});
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAllAtlases);
  } else {
    initAllAtlases();
  }
})();
