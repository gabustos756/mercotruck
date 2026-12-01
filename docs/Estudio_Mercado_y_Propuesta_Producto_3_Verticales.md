# Estudio de Mercado sobre Base Softtrade y Propuesta de Producto en 3 Verticales

**Objetivo:** Definir el alcance estratégico, las **3 Verticales (Nichos de Mercado)** y la arquitectura de **Producto Único Adaptable** a partir de la auditoría completa de los archivos crudos de **Softtrade** y las oportunidades relevadas junto a María.

---

## 1. Radiografía Real de los Archivos de Softtrade: Qué Teníamos vs. El "Oro Oculto"

Al auditar la totalidad de las columnas crudas de los archivos de Softtrade (`SOFTTRADE_IMPO.xlsx`, `SOFTTRADE_EXPO.xlsx` y los lotes bimestrales de `docs/softrade/`), encontramos que contienen **`170.359` registros crudos** y **`41` columnas de información aduanera, comercial y financiera**.

Para Mercotruck solo estábamos utilizando el **40% de las columnas** (las referidas a camiones completos FTL). El **60% restante de los datos ya viene en los archivos** y habilita productos de altísimo valor para empresas productoras, exportadoras, importadoras y logísticas:

| Dato Disponible en Softtrade | Volumen Detectado en Archivos Actuales | Qué permite hacer comercialmente (Nuevas Aristas del Producto) |
| :--- | :--- | :--- |
| **1. Precio Unitario de la Mercadería (`FOB Unitario U$S` y `U$S Unitario CIF`)** | Medido por `Kilo Neto`, `Litro`, `Unidad` o `m²` en el `100%` de los despachos | Permite a cualquier fabricante o distribuidor ver **a cuántos dólares por kilo, litro o unidad está vendiendo o comprando su competidor directo**. |
| **2. Marca Comercial, Variedad y Descripción (`Marca`, `Variedad`, `Mercadería`)** | **`12.489` marcas distintas** (`7.816` en IMPO + `4.673` en EXPO: *Pedigree, Whiskas, Nestlé, YPF, Electrolux, Sun Chemical, Ducasse*, etc.) | Permite filtrar no solo "Alimentos" o "Químicos", sino **seguir marca por marca y variedad** (ej. *Aceite de Oliva Extra Virgen*, *Resina Polietileno*, *Harina de Sangre Aviar*). |
| **3. Código Arancelario Exacto (`Código SACH` / Posición 8 dígitos)** | Miles de posiciones arancelarias estandarizadas | Permite que una empresa industrial o alimenticia busque su **código exacto de producto** y vea el `100%` del mercado sin ruido. |
| **4. Condición Financiera y Plazo de Pago (`Forma de Pago`)** | `Cobranza hasta 1 año` (`42.706` ops), `Pago Anticipado` (`5.869` ops), `Carta de Crédito / Acreditivo` | Permite saber si un comprador extranjero **paga por anticipado o exige financiación a 1 año** antes de salir a venderle. |
| **5. Tipo de Carga Especial (`Tipo de Carga` y `Tipo de Bulto`)** | `General` (`43.441`), **`Frigorizada` (`5.866`)**, **`Líquida` (`305`)**, **`Granel` (`60`)**, en Fardos, Pallets, Tambores o Bolsas | Permite segmentar clientes de **Cadena de Frío**, **Cisternas/Líquidos** y **Graneles** de forma nativa. |
| **6. Aranceles e Impuestos (`Valor ADV.`, `% ADV.`, `Acuerdo ALADI`)** | Identifica quién entra con `0%` arancel (ALADI `500`) vs. quién paga recargo aduanero | Permite detectar empresas que están perdiendo plata por **no aplicar certificados de origen ALADI**. |
| **7. Agentes de Carga, Transportistas y Envíos Consolidados (LTL)** | **`2.589` Agentes Logísticos** + **`1.961` Empresas de Transporte** + miles de envíos parciales (`< 11 tn`) | Al no descartar los envíos chicos (que antes ocultábamos para Mercotruck), se abre todo el mercado de **PyMEs exportadoras y empresas de carga consolidada**. |
| **8. Expansión Multi-País y Multi-Vía (Base Completa Softtrade)** | Acceso a `Carretero`, `Marítimo` y `Aéreo` + Mercosur (`Brasil, Chile, Arg, Uruguay, Paraguay, Perú, Bolivia`) | Permite escalar el mismo software a **importadores marítimos desde China/Brasil** o exportadores a toda Sudamérica. |

---

## 2. Estudio de Mercado: Las 3 Verticales (Nichos) para Atacar con María

### VERTICAL 1 · Alimentos, Bebidas, Agroindustria y Consumo Masivo
- **Tamaño Real en Nuestra Base Actual (`USD 1.730+ Millones FOB`):**
  1. **Aceites y Grasas (`6.498` envíos · `USD 573,7 Millones FOB`)**
  2. **Carnes y Frigoríficos (`1.496` envíos · `USD 246,3 Millones FOB`)**
  3. **Cereales, Molinos y Harinas (`4.548` envíos · `USD 208,0 Millones FOB`)**
  4. **Azúcar, Golosinas y Dulces (`2.831` envíos · `USD 184,5 Millones FOB`)**
  5. **Lácteos (`1.778` envíos · `USD 152,0 Millones FOB`)**
  6. **Alimentación Animal y *Pet Food* (`2.290` envíos · `USD 98,1 Millones FOB`)**
  7. **Frutas, Verduras, Vinos y Pesca (`1.500+` envíos · `USD 110+ Millones FOB`)**
- **Qué les resuelve:** Detectar compradores/distribuidores reales en el exterior (con Web + Google Maps), ver el **precio unitario (`USD/kg` o `USD/litro`) y las marcas** que vende la competencia, ver plazos de pago y auditar si están pagando caro su flete refrigerado o seco.

### VERTICAL 2 · Minería, Químicos, Plásticos, Energía e Insumos Industriales
- **Tamaño Real en Nuestra Base Actual (`USD 1.110+ Millones FOB`):**
  1. **Vehículos, Maquinaria y Autopartes (`1.840` envíos · `USD 374,6 Millones FOB`)**
  2. **Combustibles, Gas y Energía (`1.708` envíos · `USD 137,2 Millones FOB`)**
  3. **Plásticos, Resinas y Polímeros (`2.385` envíos · `USD 109,7 Millones FOB`)**
  4. **Metales, Siderurgia y Construcción (`2.341` envíos · `USD 132,4 Millones FOB`)**
  5. **Papel, Celulosa y Packaging (`2.433` envíos · `USD 91,5 Millones FOB`)**
  6. **Minerales, Fertilizantes y Químicos Industriales (`1.800+` envíos · `USD 115+ Millones FOB`)**
- **Qué les resuelve:** Sustitución de proveedores y captación de fábricas compradoras por **Código SACH / Posición Arancelaria**, benchmark de costo de materias primas (`FOB/tn` y `CIF/tn`) y directorio de transportistas habilitados para cargas peligrosas (IMO), líquidas o a granel.

### VERTICAL 3 · Empresas de Transporte Internacional, Cadena de Frío y Forwarders (FTL + LTL)
- **Tamaño Real en Nuestra Base Actual:** **`1.961` empresas de transporte carretero**, **`2.589` agentes de carga**, **`5.866` despachos frigorizados** y miles de envíos consolidados LTL.
- **Qué les resuelve:** El motor probado en Mercotruck pero multi-cuenta (cada transporte sube su propio Tarifario y bloquea sus clientes actuales), sumando filtros para **Cadena de Frío**, **Cargas Consolidada (LTL)** y **Retornos (`Backhaul`)**.
