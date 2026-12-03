// Theme Manager (Fixed Light Mode)
function initTheme() {
  document.documentElement.setAttribute('data-theme', 'light');
  localStorage.setItem('mercotruck_theme', 'light');
}

function toggleTheme() {
  document.documentElement.setAttribute('data-theme', 'light');
  localStorage.setItem('mercotruck_theme', 'light');
}

function updateThemeButtonUI(theme) {
  const btn = document.getElementById('themeToggleBtn');
  if (btn) {
    btn.style.display = 'none';
  }
}

let _loadingSafetyTimer = null;

function showLoadingOverlay(subText) {
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) {
    if (subText) {
      const sub = overlay.querySelector('.spinner-sub');
      if (sub) sub.innerText = subText;
    }
    overlay.classList.remove('hidden');
    clearTimeout(_loadingSafetyTimer);
    // Safety net: never leave the user trapped behind the spinner if navigation aborts or returns an error
    _loadingSafetyTimer = setTimeout(hideLoadingOverlay, 12000);
  }
}

function hideLoadingOverlay() {
  clearTimeout(_loadingSafetyTimer);
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) {
    overlay.classList.add('hidden');
  }
}

// Always clear spinner when returning via browser Back/Forward button (bfcache) or tab restore
window.addEventListener('pageshow', () => hideLoadingOverlay());
window.addEventListener('popstate', () => hideLoadingOverlay());
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) hideLoadingOverlay();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') hideLoadingOverlay();
});

document.addEventListener('DOMContentLoaded', () => {
  initTheme();
  setTimeout(hideLoadingOverlay, 250);

  // Attach loader to forms and country buttons
  const filterForm = document.getElementById('dashboardFilterForm');
  if (filterForm) {
    filterForm.addEventListener('submit', () => {
      showLoadingOverlay('Aplicando filtros y matcheando rutas...');
    });
  }

  document.querySelectorAll('a[href^="/"], a[href^="?"]').forEach(link => {
    link.addEventListener('click', (e) => {
      if (!e.ctrlKey && !e.metaKey && !link.target && !link.getAttribute('href').includes('/export/csv')) {
        showLoadingOverlay('Cargando inteligencia CrossTrade...');
      }
    });
  });

  // Fallback for browsers without native <dialog closedby="any"> support (e.g. Safari)
  if (typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)) {
    const outsideDialog = (e, dlg) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dlg.addEventListener('pointerdown', (e) => {
        pressedOutside = e.target === dlg && outsideDialog(e, dlg);
      });
      dlg.addEventListener('pointerup', (e) => {
        if (pressedOutside && e.target === dlg && outsideDialog(e, dlg)) {
          dlg.close();
        }
        pressedOutside = false;
      });
    }
  }

  // Fallback for browsers where popover="hint" defaults to "manual"
  const hintProbe = document.createElement('div');
  hintProbe.popover = 'hint';
  if (hintProbe.popover !== 'hint') {
    document.addEventListener('beforetoggle', ({ target, newState }) => {
      const toggletip = target.getAttribute && target.getAttribute('popover') === 'hint'
        && target.id && document.querySelector(`[popovertarget="${CSS.escape(target.id)}"]`);
      if (newState === 'open' && toggletip) {
        target.popover = 'auto';
      }
    }, true);
  }

  initCalcTooltips();
});

// Client Contact Modal Functions
let activeContactProspectId = null;

async function openClientContactModal(prospectId) {
  if (!prospectId) {
    const sel = document.getElementById('escProspectSelect');
    if (sel && sel.value) prospectId = parseInt(sel.value);
  }
  if (!prospectId) {
    alert('Por favor selecciona una empresa primero.');
    return;
  }

  activeContactProspectId = prospectId;
  const modal = document.getElementById('clientContactModal');
  if (modal) modal.classList.add('active');

  try {
    const res = await fetch(`/api/v1/prospects/${prospectId}/contacts`);
    if (!res.ok) throw new Error('Error al cargar datos del cliente');
    
    const data = await res.json();
    document.getElementById('modalClientName').innerText = data.name;
    document.getElementById('modalClientRut').innerText = `RUT / CUIT: ${data.tax_id}`;
    
    const googleQuery = encodeURIComponent(`${data.name} Chile Argentina telefono contacto logistica`);
    document.getElementById('modalGoogleLink').href = `https://www.google.com/search?q=${googleQuery}`;

    const listEl = document.getElementById('modalContactList');
    if (data.contacts && data.contacts.length > 0) {
      listEl.innerHTML = data.contacts.map(c => `
        <div style="background: var(--bg-card); border: 1px solid var(--border-color); padding: 0.85rem; border-radius: 0.5rem; margin-bottom: 0.5rem;">
          <div style="font-weight: 700; color: var(--accent-cyan); font-size: 0.95rem;">👤 ${c.name} (${c.role_title})</div>
          <div style="font-size: 0.85rem; margin-top: 0.3rem;">📞 Teléfono: <strong>${c.phone}</strong></div>
          <div style="font-size: 0.85rem; margin-top: 0.2rem;">✉️ Email: <strong>${c.email}</strong></div>
        </div>
      `).join('');
    } else {
      listEl.innerHTML = `
        <div style="background: rgba(245,158,11,0.1); border: 1px solid rgba(245,158,11,0.3); padding: 1rem; border-radius: 0.5rem; color: #fbbf24; font-size: 0.85rem;">
          ⚠️ <strong>Aviso Importante:</strong> Esta empresa aún no posee un teléfono/email directo registrado en el CRM.<br>
          <em>(Los manifiestos aduaneros oficiales no contienen datos de contacto directo por normativa aduanera).</em>
        </div>
      `;
    }
  } catch (err) {
    console.error('Error cargando contactos:', err);
  }
}

function closeClientContactModal() {
  const modal = document.getElementById('clientContactModal');
  if (modal) modal.classList.remove('active');
}

async function saveNewContact(event) {
  if (event) event.preventDefault();
  if (!activeContactProspectId) return;

  const name = document.getElementById('newContactName').value;
  const role = document.getElementById('newContactRole').value;
  const phone = document.getElementById('newContactPhone').value;
  const email = document.getElementById('newContactEmail').value;

  if (!name || (!phone && !email)) {
    alert('Ingresa el nombre del contacto y al menos un teléfono o email.');
    return;
  }

  try {
    const res = await fetch(`/api/v1/prospects/${activeContactProspectId}/contacts`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: name,
        role_title: role,
        phone: phone,
        email: email
      })
    });

    if (res.ok) {
      alert('✅ Contacto guardado con éxito');
      document.getElementById('newContactName').value = '';
      document.getElementById('newContactPhone').value = '';
      document.getElementById('newContactEmail').value = '';
      openClientContactModal(activeContactProspectId);
    }
  } catch (err) {
    console.error('Error guardando contacto:', err);
  }
}

// Interactive Map Locator (Official Google Maps JS API)
let googleMapInstance = null;
let directionsRenderer = null;

// Coordenadas maestro cliente para fallback rápido si no vienen calculadas
const CLIENT_COORDS_MAP = {
  'CORDOBA': [-31.417, -64.183],
  'MENDOZA': [-32.890, -68.845],
  'ROSARIO': [-32.946, -60.639],
  'BUENOS AIRES': [-34.603, -58.381],
  'SANTIAGO': [-33.459, -70.648],
  'LOS ANDES': [-32.833, -70.600],
  'VALPARAISO': [-33.047, -71.613],
  'SAN ANTONIO': [-33.594, -71.607],
  'VILLA MARIA': [-32.407, -63.238],
  'GRAL DEHEZA': [-33.765, -63.787],
  'GENERAL DEHEZA': [-33.765, -63.787],
  'RIO CUARTO': [-33.131, -64.349],
  'SAN FRANCISCO': [-31.425, -62.084],
  'SANTA FE': [-31.620, -60.699],
  'RAFAELA': [-31.252, -61.487],
  'BAHIA BLANCA': [-38.719, -62.270],
  'TUCUMAN': [-26.808, -65.218],
  'SALTA': [-24.783, -65.423],
  'NEUQUEN': [-38.952, -68.059],
  'SAN JUAN': [-31.537, -68.536],
  'SAN LUIS': [-33.295, -66.338]
};

function resolveClientLatLng(lat, lon, cityName, fallbackLat, fallbackLon) {
  const pLat = parseFloat(lat);
  const pLon = parseFloat(lon);
  if (!isNaN(pLat) && !isNaN(pLon) && pLat !== 0 && pLon !== 0) {
    return [pLat, pLon];
  }
  if (cityName) {
    const clean = cityName.trim().toUpperCase().replace(/^(CLP|BRA|UY|PY)\s*-\s*/, '');
    for (const [k, v] of Object.entries(CLIENT_COORDS_MAP)) {
      if (clean === k || clean.includes(k) || k.includes(clean)) {
        return [v[0], v[1]];
      }
    }
  }
  return [fallbackLat, fallbackLon];
}

function openClientMapModal(itemJsonEncoded) {
  let item = null;
  try {
    item = typeof itemJsonEncoded === 'string' ? JSON.parse(decodeURIComponent(itemJsonEncoded)) : itemJsonEncoded;
  } catch(e) {
    console.error('Error parsing map payload:', e);
    return;
  }

  const modal = document.getElementById('clientMapModal');
  if (!modal) return;

  document.getElementById('mapClientTitle').innerText = item.name;
  document.getElementById('mapClientRouteSubtitle').innerText = `Corredor: ${item.origin_str || 'Origen'} ➔ ${item.destination_str || 'Destino'} | Operación: ${item.fuente}`;

  const [oLat, oLon] = resolveClientLatLng(item.origin_lat, item.origin_lon, item.origin_str, -31.417, -64.183);
  const [dLat, dLon] = resolveClientLatLng(item.dest_lat, item.dest_lon, item.destination_str, -33.459, -70.648);

  const gmapsLink = document.getElementById('modalGoogleMapsLink');
  if (gmapsLink) {
    gmapsLink.href = `https://www.google.com/maps/dir/?api=1&origin=${oLat},${oLon}&destination=${dLat},${dLon}&travelmode=driving`;
  }

  modal.classList.add('active');

  setTimeout(() => {
    initGoogleMap(item);
  }, 120);
}

function closeClientMapModal() {
  const modal = document.getElementById('clientMapModal');
  if (modal) modal.classList.remove('active');
}

function initGoogleMap(item) {
  const mapContainer = document.getElementById('googleMapContainer');
  if (!mapContainer) return;

  const [oLat, oLon] = resolveClientLatLng(item.origin_lat, item.origin_lon, item.origin_str, -31.417, -64.183);
  const [dLat, dLon] = resolveClientLatLng(item.dest_lat, item.dest_lon, item.destination_str, -33.459, -70.648);

  if (typeof google === 'undefined' || !google.maps) {
    mapContainer.innerHTML = `
      <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100%; color:var(--text-muted); text-align:center; padding:2rem; background:#0b1120;">
        <div style="font-size:2.5rem; margin-bottom:0.75rem;">🗺️</div>
        <h3 style="color:var(--text-main); font-size:1.1rem; margin-bottom:0.5rem; font-weight:700;">Google Maps API Key Requerida</h3>
        <p style="font-size:0.85rem; max-width:480px; margin-bottom:1.25rem; color:var(--text-muted); line-height:1.5;">
          Ingresa tu <strong>GOOGLE_MAPS_API_KEY</strong> en el archivo <code>.env</code> para habilitar la visualización interactiva del mapa nativo de Google Maps.
        </p>
        <a href="https://www.google.com/maps/dir/?api=1&origin=${oLat},${oLon}&destination=${dLat},${dLon}&travelmode=driving" target="_blank" class="btn-primary" style="font-size:0.85rem; padding:0.6rem 1.2rem;">
          🌐 Abrir ruta directamente en Google Maps
        </a>
      </div>
    `;
    return;
  }

  const originLatLng = { lat: oLat, lng: oLon };
  const destLatLng = { lat: dLat, lng: dLon };
  const centerLatLng = { lat: (oLat + dLat) / 2, lng: (oLon + dLon) / 2 };

  // Custom Dark Mode Styling matching Mercotruck Enterprise theme
  const darkMapStyle = [
    { elementType: "geometry", stylers: [{ color: "#0b1120" }] },
    { elementType: "labels.text.stroke", stylers: [{ color: "#0b1120" }] },
    { elementType: "labels.text.fill", stylers: [{ color: "#94a3b8" }] },
    { featureType: "administrative.locality", elementType: "labels.text.fill", stylers: [{ color: "#cbd5e1" }] },
    { featureType: "poi", elementType: "labels.text.fill", stylers: [{ color: "#06b6d4" }] },
    { featureType: "poi.park", elementType: "geometry", stylers: [{ color: "#0f172a" }] },
    { featureType: "road", elementType: "geometry", stylers: [{ color: "#1e293b" }] },
    { featureType: "road", elementType: "geometry.stroke", stylers: [{ color: "#0f172a" }] },
    { featureType: "road", elementType: "labels.text.fill", stylers: [{ color: "#64748b" }] },
    { featureType: "road.highway", elementType: "geometry", stylers: [{ color: "#334155" }] },
    { featureType: "road.highway", elementType: "geometry.stroke", stylers: [{ color: "#0f172a" }] },
    { featureType: "road.highway", elementType: "labels.text.fill", stylers: [{ color: "#f8fafc" }] },
    { featureType: "water", elementType: "geometry", stylers: [{ color: "#0284c7" }] },
    { featureType: "water", elementType: "labels.text.fill", stylers: [{ color: "#38bdf8" }] }
  ];

  googleMapInstance = new google.maps.Map(mapContainer, {
    zoom: 6,
    center: centerLatLng,
    styles: darkMapStyle,
    disableDefaultUI: false,
    zoomControl: true,
    mapTypeControl: false,
    streetViewControl: false
  });

  const initialBounds = new google.maps.LatLngBounds();
  initialBounds.extend(originLatLng);
  initialBounds.extend(destLatLng);
  googleMapInstance.fitBounds(initialBounds);

  // Markers
  const originMarker = new google.maps.Marker({
    position: originLatLng,
    map: googleMapInstance,
    title: `ORIGEN: ${item.origin_str || 'Origen'}`,
    icon: {
      url: 'https://maps.google.com/mapfiles/ms/icons/cyan-dot.png'
    }
  });

  const destMarker = new google.maps.Marker({
    position: destLatLng,
    map: googleMapInstance,
    title: `DESTINO: ${item.destination_str || 'Destino'}`,
    icon: {
      url: 'https://maps.google.com/mapfiles/ms/icons/red-dot.png'
    }
  });

  const originInfoWindow = new google.maps.InfoWindow({
    content: `
      <div style="color: #0f172a; font-family: sans-serif; padding: 4px;">
        <strong style="color: #0284c7;">🚛 ORIGEN: ${item.origin_str || 'Origen'}</strong><br>
        <b>Empresa:</b> ${item.name || 'Cliente'}<br>
        <b>Camiones:</b> ${item.total_trucks || 1}
      </div>
    `
  });

  const destInfoWindow = new google.maps.InfoWindow({
    content: `
      <div style="color: #0f172a; font-family: sans-serif; padding: 4px;">
        <strong style="color: #059669;">📍 DESTINO: ${item.destination_str || 'Destino'}</strong><br>
        <b>Flete Competencia:</b> ${item.avg_freight_per_truck_usd || 'N/A'}
      </div>
    `
  });

  originMarker.addListener('click', () => originInfoWindow.open(googleMapInstance, originMarker));
  destMarker.addListener('click', () => destInfoWindow.open(googleMapInstance, destMarker));

  // Route calculation with DirectionsService
  const directionsService = new google.maps.DirectionsService();
  if (directionsRenderer) {
    directionsRenderer.setMap(null);
  }

  directionsRenderer = new google.maps.DirectionsRenderer({
    map: googleMapInstance,
    suppressMarkers: true,
    polylineOptions: {
      strokeColor: "#06b6d4",
      strokeWeight: 5,
      strokeOpacity: 0.85
    }
  });

  directionsService.route(
    {
      origin: originLatLng,
      destination: destLatLng,
      travelMode: google.maps.TravelMode.DRIVING
    },
    (result, status) => {
      if (status === google.maps.DirectionsStatus.OK) {
        directionsRenderer.setDirections(result);
      } else {
        // Fallback: geodesic polyline if Directions API returns ZERO_RESULTS or key restricted
        const routePath = new google.maps.Polyline({
          path: [originLatLng, destLatLng],
          geodesic: true,
          strokeColor: "#06b6d4",
          strokeOpacity: 0.85,
          strokeWeight: 4
        });
        routePath.setMap(googleMapInstance);

        const bounds = new google.maps.LatLngBounds();
        bounds.extend(originLatLng);
        bounds.extend(destLatLng);
        googleMapInstance.fitBounds(bounds);
      }
    }
  );

  // Fetch Live Google Places Intelligence Data
  fetchGooglePlacesData(item, googleMapInstance);
}

// Google Places Live Intelligence Fetcher
let lastFetchedPlacesData = null;

function fetchGooglePlacesData(item, googleMapInstance) {
  const loadingEl = document.getElementById('placesLoading');
  const emptyEl = document.getElementById('placesEmpty');
  const contentEl = document.getElementById('placesContent');
  const copyBtn = document.getElementById('placesCopyContactBtn');

  if (loadingEl) loadingEl.style.display = 'block';
  if (emptyEl) emptyEl.style.display = 'none';
  if (contentEl) contentEl.style.display = 'none';
  if (copyBtn) copyBtn.style.display = 'none';

  if (typeof google === 'undefined' || !google.maps || !google.maps.places) {
    if (loadingEl) loadingEl.style.display = 'none';
    if (emptyEl) emptyEl.style.display = 'block';
    return;
  }

  const dummyDiv = document.createElement('div');
  const service = new google.maps.places.PlacesService(googleMapInstance || dummyDiv);
  const queryStr = `${item.name} ${item.origin_str || ''}`.trim();

  service.textSearch({ query: queryStr }, (results, status) => {
    if (status === google.maps.places.PlacesServiceStatus.OK && results && results.length > 0) {
      const firstResult = results[0];
      
      service.getDetails({
        placeId: firstResult.place_id,
        fields: ['name', 'formatted_address', 'formatted_phone_number', 'international_phone_number', 'website', 'rating', 'user_ratings_total', 'photos', 'address_components', 'url']
      }, (place, detailStatus) => {
        if (loadingEl) loadingEl.style.display = 'none';

        if (detailStatus === google.maps.places.PlacesServiceStatus.OK && place) {
          lastFetchedPlacesData = {
            name: place.name || item.name,
            address: place.formatted_address || 'Sin dirección registrada',
            phone: place.formatted_phone_number || place.international_phone_number || '',
            website: place.website || place.url || '',
            rating: place.rating || null,
            reviews: place.user_ratings_total || 0,
            city: extractCityFromAddressComponents(place.address_components) || item.origin_str || '—'
          };
          renderGooglePlacesData(lastFetchedPlacesData, place);
        } else {
          lastFetchedPlacesData = {
            name: firstResult.name || item.name,
            address: firstResult.formatted_address || 'Sin dirección registrada',
            phone: '',
            website: '',
            rating: firstResult.rating || null,
            reviews: firstResult.user_ratings_total || 0,
            city: item.origin_str || '—'
          };
          renderGooglePlacesData(lastFetchedPlacesData, firstResult);
        }
      });
    } else {
      if (loadingEl) loadingEl.style.display = 'none';
      if (emptyEl) {
        emptyEl.style.display = 'block';
        emptyEl.innerHTML = `
          <div style="font-size: 1.8rem; margin-bottom: 0.4rem;">🏬</div>
          <div style="font-weight:700; color:var(--text-main); margin-bottom:0.2rem;">${item.name}</div>
          <div style="font-size:0.775rem;">Ubicación: ${item.origin_str || 'Origen'}</div>
        `;
      }
    }
  });
}

function extractCityFromAddressComponents(components) {
  if (!components || !Array.isArray(components)) return null;
  for (const c of components) {
    if (c.types.includes('locality') || c.types.includes('administrative_area_level_2')) {
      return c.long_name;
    }
  }
  for (const c of components) {
    if (c.types.includes('administrative_area_level_1')) {
      return c.long_name;
    }
  }
  return null;
}

function renderGooglePlacesData(data, placeObj) {
  const contentEl = document.getElementById('placesContent');
  const copyBtn = document.getElementById('placesCopyContactBtn');
  if (!contentEl) return;

  document.getElementById('placesName').innerText = data.name;
  
  const ratingEl = document.getElementById('placesRating');
  const reviewsEl = document.getElementById('placesReviews');
  if (data.rating) {
    ratingEl.innerText = `⭐ ${data.rating.toFixed(1)} / 5.0`;
    reviewsEl.innerText = `(${data.reviews} opiniones en Google)`;
  } else {
    ratingEl.innerText = `⭐ Sin calificaciones en Google`;
    reviewsEl.innerText = ``;
  }

  document.getElementById('placesAddress').innerText = data.address;
  document.getElementById('placesCity').innerText = `🏙️ ${data.city}`;

  const phoneLink = document.getElementById('placesPhoneLink');
  if (data.phone) {
    phoneLink.innerText = data.phone;
    phoneLink.href = `tel:${data.phone.replace(/[^0-9+]/g, '')}`;
    phoneLink.style.color = '#60a5fa';
  } else {
    phoneLink.innerText = 'No publicado en Google Maps';
    phoneLink.href = '#';
    phoneLink.style.color = 'var(--text-muted)';
  }

  const websiteContainer = document.getElementById('placesWebsiteContainer');
  const websiteLink = document.getElementById('placesWebsiteLink');
  if (data.website) {
    websiteContainer.style.display = 'block';
    websiteLink.href = data.website;
    try {
      const urlObj = new URL(data.website);
      websiteLink.innerText = `🌐 ${urlObj.hostname}`;
    } catch(e) {
      websiteLink.innerText = `🌐 ${data.website}`;
    }
  } else {
    websiteContainer.style.display = 'none';
  }

  // Photo
  const photoContainer = document.getElementById('placesPhotoContainer');
  const photoEl = document.getElementById('placesPhoto');
  if (placeObj && placeObj.photos && placeObj.photos.length > 0) {
    try {
      const photoUrl = placeObj.photos[0].getUrl({ maxWidth: 400, maxHeight: 220 });
      photoEl.src = photoUrl;
      photoContainer.style.display = 'block';
    } catch(e) {
      photoContainer.style.display = 'none';
    }
  } else {
    photoContainer.style.display = 'none';
  }

  contentEl.style.display = 'block';
  if (copyBtn) copyBtn.style.display = 'block';
}

function copyPlacesContactToForm() {
  if (!lastFetchedPlacesData) return;

  closeClientMapModal();

  const phoneInput = document.getElementById('newContactPhone');
  const nameInput = document.getElementById('newContactName');
  const modalClientName = document.getElementById('modalClientName');

  if (modalClientName) {
    modalClientName.innerText = `Ficha de Contacto — ${lastFetchedPlacesData.name}`;
  }

  if (phoneInput && lastFetchedPlacesData.phone) {
    phoneInput.value = lastFetchedPlacesData.phone;
  }
  if (nameInput) {
    nameInput.value = `Contacto Principal (${lastFetchedPlacesData.city})`;
  }

  const contactModal = document.getElementById('clientContactModal');
  if (contactModal) {
    contactModal.classList.add('active');
  }
}

// Dynamic Client-Side Table Sorting System
let currentSortKey = null;
let isSortAscending = true;

function sortTable(sortKey) {
  const table = document.getElementById('prospectsTable');
  if (!table) return;

  const tbody = table.querySelector('tbody');
  if (!tbody) return;

  if (currentSortKey === sortKey) {
    isSortAscending = !isSortAscending;
  } else {
    currentSortKey = sortKey;
    isSortAscending = (sortKey === 'name'); // Name defaults ASC, numeric defaults DESC
  }

  // Update Header Sort Icons
  table.querySelectorAll('th.sortable').forEach(th => {
    const icon = th.querySelector('.sort-icon');
    if (th.getAttribute('data-sort') === sortKey) {
      icon.innerText = isSortAscending ? ' ▲' : ' ▼';
      th.style.color = '#1B5E6B';
    } else {
      icon.innerText = ' ↕';
      th.style.color = '';
    }
  });

  // Collect Data Rows paired with Detail Rows
  const rows = Array.from(tbody.querySelectorAll('tr.dr'));
  const rowPairs = rows.map(dr => {
    const id = dr.id.replace('row-', '');
    const er = document.getElementById(`detail-${id}`);
    return { dr, er, id };
  });

  rowPairs.sort((a, b) => {
    let valA = a.dr.getAttribute(`data-${sortKey.replace('_', '-')}`) || '';
    let valB = b.dr.getAttribute(`data-${sortKey.replace('_', '-')}`) || '';

    // Numerical parsing for numeric keys
    if (['trucks', 'flete-mercado', 'flete-mercotruck', 'recency', 'match'].includes(sortKey.replace('_', '-'))) {
      valA = parseFloat(valA) || 0;
      valB = parseFloat(valB) || 0;
    } else {
      valA = valA.toString().toLowerCase();
      valB = valB.toString().toLowerCase();
    }

    if (valA < valB) return isSortAscending ? -1 : 1;
    if (valA > valB) return isSortAscending ? 1 : -1;
    return 0;
  });

  // Re-append in sorted order
  rowPairs.forEach(pair => {
    tbody.appendChild(pair.dr);
    if (pair.er) tbody.appendChild(pair.er);
  });
}

function toggleRowDetail(rowId) {
  const detailRow = document.getElementById(`detail-${rowId}`);
  const chev = document.getElementById(`chev-${rowId}`);
  if (!detailRow) return;

  if (detailRow.style.display === 'none' || !detailRow.style.display) {
    detailRow.style.display = 'table-row';
    if (chev) chev.classList.add('open');
  } else {
    detailRow.style.display = 'none';
    if (chev) chev.classList.remove('open');
  }
}

function fetchGooglePlacesIntel(rowId) {
  const gBox = document.getElementById(`gIntel-${rowId}`);
  if (!gBox || gBox.getAttribute('data-loaded') === 'true') return;

  const companyName = gBox.getAttribute('data-name') || '';
  const country = gBox.getAttribute('data-country') || 'CHILE';
  const searchQuery = `${companyName} ${country}`;

  if (window.google && google.maps && google.maps.places) {
    try {
      const dummyDiv = document.createElement('div');
      const service = new google.maps.places.PlacesService(dummyDiv);

      service.textSearch({ query: searchQuery }, (results, status) => {
        if (status === google.maps.places.PlacesServiceStatus.OK && results && results.length > 0) {
          const place = results[0];
          const rating = place.rating ? `${place.rating} ★ (${place.user_ratings_total || 0})` : 'Sin reseñas';
          const address = place.formatted_address || 'Dirección detectada';

          service.getDetails({ placeId: place.place_id, fields: ['formatted_phone_number', 'website', 'url', 'rating', 'formatted_address'] }, (detail, statusDetail) => {
            gBox.setAttribute('data-loaded', 'true');
            const phone = detail && detail.formatted_phone_number ? detail.formatted_phone_number : null;
            const website = detail && detail.website ? detail.website : null;
            const googleUrl = detail && detail.url ? detail.url : `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(searchQuery)}`;

            let phoneHtml = phone 
              ? `<a href="tel:${phone}" style="color: var(--accent-cyan); font-weight: 700; text-decoration: none;">📞 ${phone}</a>`
              : `<span style="color: var(--text-muted);">📞 Teléfono no informado</span>`;

            let webHtml = website 
              ? `<a href="${website}" target="_blank" style="color: #3b82f6; font-weight: 700; text-decoration: none; word-break: break-all;">🌐 ${website.replace(/^https?:\/\//, '').replace(/\/$/, '')}</a>`
              : `<span style="color: var(--text-muted);">🌐 Sitio Web no informado</span>`;

            gBox.innerHTML = `
              <div style="background: rgba(27, 94, 107, 0.08); border: 1px solid rgba(27, 94, 107, 0.2); border-radius: 8px; padding: 10px 12px; margin-top: 8px; font-size: 0.8rem;">
                <div style="font-weight: 800; color: #134552; margin-bottom: 4px; display: flex; justify-content: space-between; align-items: center;">
                  <span>📍 Datos Verificados Google Places</span>
                  <span style="color: #f59e0b; font-weight: 700; font-size: 0.775rem;">⭐ ${rating}</span>
                </div>
                <div style="margin-bottom: 4px; color: var(--text-main); font-size: 0.775rem;">🏢 ${address}</div>
                <div style="display: flex; gap: 12px; flex-wrap: wrap; margin-top: 6px; font-size: 0.775rem; border-top: 1px solid rgba(0,0,0,0.06); padding-top: 6px;">
                  ${phoneHtml}
                  ${webHtml}
                  <a href="${googleUrl}" target="_blank" style="color: var(--text-muted); font-size: 0.725rem; text-decoration: underline;">🗺️ Abrir en Maps</a>
                </div>
              </div>
            `;
          });
        } else {
          renderFallbackIntel(gBox, companyName, country);
        }
      });
      return;
    } catch (e) {
      console.warn("Google Places API search warning:", e);
    }
  }

  renderFallbackIntel(gBox, companyName, country);
}

function renderFallbackIntel(gBox, companyName, country) {
  gBox.setAttribute('data-loaded', 'true');
  const searchUrl = `https://www.google.com/search?q=${encodeURIComponent(companyName + ' ' + country + ' telefono contacto logistica')}`;
  const mapsUrl = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(companyName + ' ' + country)}`;

  gBox.innerHTML = `
    <div style="background: rgba(27, 94, 107, 0.05); border: 1px solid rgba(27, 94, 107, 0.15); border-radius: 8px; padding: 10px 12px; margin-top: 8px; font-size: 0.8rem;">
      <div style="font-weight: 800; color: #134552; margin-bottom: 4px; display: flex; justify-content: space-between; align-items: center;">
        <span>📍 Inteligencia Comercial</span>
        <span style="color: var(--text-muted); font-size: 0.725rem;">Acceso Directo</span>
      </div>
      <div style="display: flex; gap: 10px; flex-wrap: wrap; font-size: 0.775rem; margin-top: 4px;">
        <a href="${searchUrl}" target="_blank" style="color: var(--accent-cyan); font-weight: 700; text-decoration: none;">🔍 Buscar Teléfono & Web</a>
        <a href="${mapsUrl}" target="_blank" style="color: #3b82f6; font-weight: 700; text-decoration: none;">🗺️ Abrir en Google Maps</a>
      </div>
    </div>
  `;
}

function setCountryFilter(countryCode) {
  showLoadingOverlay('Filtrando por ' + (countryCode || 'Todos') + '...');
  const form = document.querySelector('form.filters-bar');
  let countryInput = document.getElementById('filterCountryInput');
  if (!countryInput && form) {
    countryInput = document.createElement('input');
    countryInput.type = 'hidden';
    countryInput.name = 'country';
    countryInput.id = 'filterCountryInput';
    form.appendChild(countryInput);
  }
  if (countryInput) {
    countryInput.value = countryCode;
  }
  if (form) {
    form.submit();
  }
}

function copyScriptToClipboard(btn, text) {
  if (!navigator.clipboard) {
    const textArea = document.createElement('textarea');
    textArea.value = text;
    document.body.appendChild(textArea);
    textArea.select();
    document.execCommand('copy');
    document.body.removeChild(textArea);
  } else {
    navigator.clipboard.writeText(text);
  }
  if (btn) {
    const origText = btn.innerHTML;
    btn.innerHTML = '✓ ¡Script Copiado!';
    btn.style.background = 'var(--accent-emerald)';
    btn.style.color = '#fff';
    setTimeout(() => {
      btn.innerHTML = origText;
      btn.style.background = '';
      btn.style.color = '';
    }, 2000);
  }
}

// Padrón Maestro Fijo (Mesa de Trabajo de los Lunes) — Native <dialog> Modal
async function openMasterProfileModal(prospectId) {
  const dlg = document.getElementById('masterProfileDialog');
  if (!dlg || !prospectId) return;

  document.getElementById('mpProspectId').value = prospectId;
  document.getElementById('mpLegalSubtitle').innerText = 'Cargando ficha del cliente...';

  if (!dlg.open) {
    dlg.showModal();
  }

  try {
    const res = await fetch(`/api/v1/prospects/${prospectId}/master-profile`);
    if (!res.ok) throw new Error('No se pudo cargar el perfil maestro');
    const data = await res.json();

    document.getElementById('mpLegalSubtitle').innerText =
      `Razón social aduanera: ${data.legal_name}${data.tax_id ? ' · RUT/CUIT: ' + data.tax_id : ''}`;
    document.getElementById('mpTradeName').value = data.trade_name || '';
    document.getElementById('mpShipperName').value = data.shipper_plant_name || '';
    document.getElementById('mpOriginCity').value = data.verified_origin_city || '';
    document.getElementById('mpDestCity').value = data.verified_dest_city || '';
    document.getElementById('mpEquipment').value = data.default_equipment || 'SECO';
    document.getElementById('mpPalletMode').value = data.pallet_mode || 'AUTO';
    document.getElementById('mpNotes').value = data.notes || '';
  } catch (err) {
    console.error('Error abriendo perfil maestro:', err);
  }
}

function closeMasterProfileModal() {
  const dlg = document.getElementById('masterProfileDialog');
  if (dlg && dlg.open) {
    dlg.close();
  }
}

async function saveMasterProfile(event) {
  if (event) event.preventDefault();
  const prospectId = document.getElementById('mpProspectId').value;
  if (!prospectId) return;

  const btn = document.getElementById('mpSaveBtn');
  const origLabel = btn ? btn.innerText : '';
  if (btn) {
    btn.disabled = true;
    btn.innerText = 'Guardando...';
  }

  const payload = {
    trade_name: document.getElementById('mpTradeName').value,
    shipper_plant_name: document.getElementById('mpShipperName').value,
    verified_origin_city: document.getElementById('mpOriginCity').value,
    verified_dest_city: document.getElementById('mpDestCity').value,
    default_equipment: document.getElementById('mpEquipment').value,
    pallet_mode: document.getElementById('mpPalletMode').value,
    notes: document.getElementById('mpNotes').value
  };

  try {
    const res = await fetch(`/api/v1/prospects/${prospectId}/master-profile`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!res.ok) throw new Error('Error al guardar en Padrón Maestro');
    closeMasterProfileModal();
    showLoadingOverlay('Recalculando camiones, rutas y tarifas del cliente...');
    window.location.reload();
  } catch (err) {
    console.error('Error guardando perfil maestro:', err);
    alert('No se pudo guardar el perfil maestro. Intentá nuevamente.');
    if (btn) {
      btn.disabled = false;
      btn.innerText = origLabel;
    }
  }
}

// Top-Layer Calculation Tooltip Controller (Click-to-Open / Click-to-Close)
function initCalcTooltips() {
  const hintEl = document.getElementById('mtCalcHint');
  const titleEl = document.getElementById('mtCalcHintTitle');
  const bodyEl = document.getElementById('mtCalcHintBody');
  const formulaEl = document.getElementById('mtCalcHintFormula');
  if (!hintEl || !titleEl || !bodyEl || !formulaEl) return;

  let activeTrigger = null;

  const closeAllPwTooltips = (exceptPw = null) => {
    document.querySelectorAll('.pw.open').forEach((el) => {
      if (el !== exceptPw) el.classList.remove('open');
    });
  };

  const isHintOpen = () => {
    try {
      if (typeof hintEl.matches === 'function' && hintEl.matches(':popover-open')) return true;
    } catch (_) {}
    return hintEl.classList.contains(':popover-open');
  };

  const positionPopover = (trigger) => {
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const popWidth = Math.min(315, window.innerWidth - 24);
    hintEl.style.width = `${popWidth}px`;

    const popRect = hintEl.getBoundingClientRect();
    const popHeight = popRect.height || 100;

    // Flip-block fallback when near top edge of viewport
    let top = rect.top - popHeight - 8;
    if (top < 12) {
      top = rect.bottom + 8;
      hintEl.setAttribute('data-flipped', 'block');
    } else {
      hintEl.removeAttribute('data-flipped');
    }

    let left = rect.left + (rect.width / 2) - (popWidth / 2);
    if (left < 12) left = 12;
    if (left + popWidth > window.innerWidth - 12) {
      left = window.innerWidth - popWidth - 12;
    }

    hintEl.style.top = `${Math.round(top)}px`;
    hintEl.style.left = `${Math.round(left)}px`;
  };

  const hideCalcHint = () => {
    if (activeTrigger) {
      activeTrigger.removeAttribute('data-calc-active');
      activeTrigger = null;
    }
    try {
      if (typeof hintEl.hidePopover === 'function' && hintEl.matches(':popover-open')) {
        hintEl.hidePopover();
      }
    } catch (_) {}
    hintEl.classList.remove(':popover-open');
  };

  const showCalcHint = (trigger) => {
    const tip = trigger.getAttribute('data-calc-tip');
    if (!tip) return;

    closeAllPwTooltips();

    if (activeTrigger && activeTrigger !== trigger) {
      activeTrigger.removeAttribute('data-calc-active');
    }

    const title = trigger.getAttribute('data-calc-title') || 'Cálculo del Indicador';
    const formula = trigger.getAttribute('data-calc-formula') || '';

    activeTrigger = trigger;
    trigger.setAttribute('data-calc-active', 'true');
    titleEl.textContent = title;
    bodyEl.textContent = tip;

    if (formula) {
      formulaEl.textContent = formula;
      formulaEl.style.display = 'block';
    } else {
      formulaEl.textContent = '';
      formulaEl.style.display = 'none';
    }

    if (!trigger.hasAttribute('aria-describedby')) {
      trigger.setAttribute('aria-describedby', 'mtCalcHint');
    }

    try {
      if (typeof hintEl.showPopover === 'function' && !hintEl.matches(':popover-open')) {
        hintEl.showPopover();
      } else {
        hintEl.classList.add(':popover-open');
      }
    } catch (_) {
      hintEl.classList.add(':popover-open');
    }

    positionPopover(trigger);
  };

  // Capture-phase click handler so tooltips inside sortable <th> or expandable <tr.dr>
  // toggle cleanly without firing sortTable() or toggleRowDetail()
  document.addEventListener('click', (e) => {
    // 1. Clicking inside the open #mtCalcHint popover closes it on click
    if (e.target.closest('#mtCalcHint')) {
      e.stopPropagation();
      hideCalcHint();
      return;
    }

    // 2. Clicking on a Tarifa Mercotruck price wrapper (.pw) toggles its .tt card
    const pwEl = e.target.closest('.pw');
    if (pwEl) {
      e.stopPropagation();
      hideCalcHint();
      const willOpen = !pwEl.classList.contains('open');
      closeAllPwTooltips(pwEl);
      pwEl.classList.toggle('open', willOpen);
      return;
    }

    // 3. Clicking the "?" badge inside a sortable <th> opens/closes that header's tooltip
    //    without sorting the column; clicking the header text sorts normally.
    const thBadge = e.target.closest('th[data-calc-tip] .th-tip-badge');
    if (thBadge) {
      e.stopPropagation();
      e.preventDefault();
      const thTrigger = thBadge.closest('th[data-calc-tip]');
      if (activeTrigger === thTrigger && isHintOpen()) {
        hideCalcHint();
      } else {
        showCalcHint(thTrigger);
      }
      return;
    }

    // 4. Clicking any other [data-calc-tip] element (except a sortable <th> text area)
    const calcTrigger = e.target.closest('[data-calc-tip]');
    if (calcTrigger && !calcTrigger.matches('th.sortable')) {
      // Do not block interactive buttons/links/inputs if any exist inside a card
      if (e.target.closest('a, button, input, select, textarea')) {
        return;
      }
      e.stopPropagation();
      if (activeTrigger === calcTrigger && isHintOpen()) {
        hideCalcHint();
      } else {
        showCalcHint(calcTrigger);
      }
      return;
    }

    // 5. Clicking anywhere else closes any open tooltip
    hideCalcHint();
    closeAllPwTooltips();
  }, true);

  // Dismiss on Escape key
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      hideCalcHint();
      closeAllPwTooltips();
    }
  });

  window.addEventListener('scroll', () => {
    if (activeTrigger && isHintOpen()) positionPopover(activeTrigger);
  }, { passive: true, capture: true });
}

// Global Exports
window.openClientMapModal = openClientMapModal;
window.closeClientMapModal = closeClientMapModal;
window.openClientContactModal = openClientContactModal;
window.closeClientContactModal = closeClientContactModal;
window.openMasterProfileModal = openMasterProfileModal;
window.closeMasterProfileModal = closeMasterProfileModal;
window.saveMasterProfile = saveMasterProfile;
window.copyPlacesContactToForm = copyPlacesContactToForm;
window.toggleRowDetail = toggleRowDetail;
window.setCountryFilter = setCountryFilter;
window.copyScriptToClipboard = copyScriptToClipboard;
window.sortTable = sortTable;


