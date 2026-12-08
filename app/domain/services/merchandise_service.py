import re
import unicodedata
from typing import List, Tuple, Optional, Dict

def strip_accents(text: str) -> str:
    """Normaliza texto eliminando acentos (ASCII folding) y caracteres de control."""
    if not text:
        return ""
    nfkd = unicodedata.normalize('NFKD', str(text))
    return "".join(c for c in nfkd if not unicodedata.combining(c)).upper().strip()

def clean_product_name(raw_name: Optional[str]) -> str:
    """
    Extrae el nombre limpio y consolidado de un producto aduanero a partir de la
    descripción cruda de Softtrade / DUA.
    
    Ejemplos:
      '(8PK1435   ~ CORREAS DE TRANSMISION~ DAYCO~ M'  -> 'CORREAS DE TRANSMISION'
      '000000218121 ~SOLVENTE X-DSP 60/90'              -> 'SOLVENTE X-DSP 60/90'
      '0000374271 ~POLIETILENO~DOW~INDUSTRIAL~BOLSAS'  -> 'POLIETILENO'
      '0001 ~ ACEITE DE OLIVA'                          -> 'ACEITE DE OLIVA'
      '0001 ~ HARINA DE SANGRE AVIAR~ YARUBA S'         -> 'HARINA DE SANGRE AVIAR'
      '0001 ~ HARINA DE SANGRE AVIAR~ YERUVA S'         -> 'HARINA DE SANGRE AVIAR'
      '0001CAL ~CAL VIVA(HIDRATADA)'                    -> 'CAL VIVA (HIDRATADA)'
      '001-SOJA ~SOJA DESACTIVADA'                      -> 'SOJA DESACTIVADA'
    """
    if not raw_name or str(raw_name).strip().lower() in ('nan', 'none', '', 'no disponible', 'n/d', 'sin datos'):
        return "MERCADERIA GENERAL"

    text = str(raw_name).strip()

    # Si contiene separadores aduaneros '~'
    if '~' in text:
        parts = [p.strip() for p in text.split('~') if p.strip()]
        
        # En la estructura aduanera, la parte 0 suele ser código/lote/item o 'SIN-CODIGO'
        p0_up = parts[0].upper() if parts else ""
        is_code_prefix = (
            bool(re.search(r'\d', p0_up))
            or len(p0_up) <= 3
            or p0_up.startswith(('(', 'SIN-CODIGO', 'SIN CODIGO', 'S/COD', 'S/C', 'SIN MARCA', 'N/A', 'NO APLICA'))
        )
        if len(parts) >= 2 and is_code_prefix:
            candidate = parts[1]
        elif parts:
            candidate = parts[0]
        else:
            candidate = text
    else:
        # Si no tiene '~', remover prefijos numéricos de inicio tipo '0001 - ', '0001 ', '(8PK1435) '
        candidate = re.sub(r'^\(?\d+[\d\-_/\.A-Z]*\)?\s*[-:]?\s*', '', text)

    # Limpiar prefijos de código remanentes en el candidato (solo si inician con números o paréntesis numéricos)
    candidate = re.sub(r'^\(?\d+[\d\-_/\.]*\)?\s*', '', candidate)

    # Formatear paréntesis con espacios prolijos: ej. 'CAL VIVA(HIDRATADA)' -> 'CAL VIVA (HIDRATADA)'
    candidate = re.sub(r'\s*\(\s*', ' (', candidate)
    candidate = re.sub(r'\s*\)\s*', ') ', candidate)

    # Normalizar espacios múltiples y caracteres de relleno
    candidate = re.sub(r'\s+', ' ', candidate).strip(" ~-–_/*#")

    # Si tras la limpieza quedó vacío o muy corto, fallback a la descripción original
    if len(candidate) < 2:
        return text.upper().strip()

    return candidate.upper().strip()


# ── DEFINICIÓN MAESTRA DE CATEGORÍAS Y KEYWORDS ──────────────────────────────
# Agrupadas por dominio comercial. Se compilarán y ordenarán por longitud descendente
# de frase para que las más específicas ganen siempre sobre los unigramas genéricos.
CATEGORIAS_DEFINICION: List[Tuple[str, List[str]]] = [
    ('Alimentación animal', [
        'HARINA DE PESCADO', 'HARINA DE SANGRE AVIAR', 'HARINA DE SANGRE', 'HARINA DE CARNE',
        'HARINA DE HUESO', 'ALIMENTO PARA AVES', 'ALIMENTO PARA PECES', 'ALIMENTO GANADO',
        'ALIMENTO PARA MASCOTA', 'ALIMENTO PARA MASCOTAS', 'ALIMENTOS PARA MASCOTA',
        'ALIMENTOS PARA MASCOTAS', 'ALIMENTO PARA PERRO', 'ALIMENTO PARA PERROS',
        'ALIMENTOS PARA PERRO', 'ALIMENTOS PARA PERROS', 'ALIMENTO PARA GATO',
        'ALIMENTO PARA GATOS', 'ALIMENTOS PARA GATO', 'ALIMENTOS PARA GATOS',
        'ALIMENTOS PARA ANIMALES', 'ALIMENTOS PARA ANIMALE', 'PET FOOD',
        'COMIDA PARA PERRO', 'COMIDA PARA GATO', 'ALIMENTO BALANCEADO',
        'BALANCEADO', 'FORRAJE', 'SILO'
    ]),
    ('Carnes y derivados', [
        'CARNE DE VACUNO', 'CARNE BOVINA', 'CARNE DE POLLO', 'CARNE DE CERDO',
        'CARNE PORCINA', 'CARNE DE CORDERO', 'CARNE VACUNA', 'CARNE',
        'VACUNO', 'BOVINO', 'PORCINO', 'POLLO', 'CERDO', 'CORDERO',
        'FRIGORIF', 'EMBUTIDO', 'SALCHICHA', 'JAMON', 'FIAMBRE', 'VISCERA', 'MONDONGO'
    ]),
    ('Salmon y pesca', [
        'FILETE DE SALMON', 'FILETE DE TRUCHA', 'FILETE DE MERLUZA', 'FILETE DE PESCADO',
        'FILETE DE', 'SALMON', 'TRUCHA', 'MERLUZA', 'PESCADO', 'MARISCO', 'CALAMAR', 'ATUN'
    ]),
    ('Plásticos y polímeros', [
        'RESINA PLASTICA', 'POLIPROPILENO', 'POLIETILENO', 'POLIESTIRENO',
        'POLIVINILO', 'PVC', 'PLASTICO', 'POLIMERO', 'GRANULO'
    ]),
    ('Minerales y fertilizantes', [
        'CARBONATO DE CALCIO', 'CARBONATO', 'POLISULFURO DE CALCIO', 'POLISULFURO',
        'SULFATO DE COBRE', 'SULFATO', 'FOSFATO', 'NITRATO', 'UREA', 'FERTILIZANTE',
        'MINERAL', 'POTASIO', 'AZUFRE', 'SAL INDUSTRIAL'
    ]),
    ('Combustibles y gas', [
        'CARBON VEGETAL', 'CARBON DE LEÑA', 'CARBON COQUE', 'CARBON ACTIVADO',
        'GAS PROPANO', 'GAS BUTANO', 'GAS LICUADO', 'GLP', 'GNL',
        'COMBUSTIBLE', 'GASOIL', 'DIESEL', 'NAFTA', 'KEROSENE', 'COQUE', 'CARBON'
    ]),
    ('Aceites y grasas', [
        'ACIDO GRASO', 'ACEITE DE OLIVA', 'ACEITE DE GIRASOL', 'ACEITE DE SOJA',
        'ACEITE DE MAIZ', 'ACEITE VEGETAL', 'ACEITE REFINADO', 'ACEITE CRUDO',
        'MANTECA VEGETAL', 'MANTECA DE CERDO', 'ACEITE', 'GRASA', 'OLEINA',
        'SEBO', 'MARGARINA'
    ]),
    ('Lácteos', [
        'MANTECA DE LECHE', 'MANTEQUILLA', 'MANTECA', 'QUESO', 'LECHE',
        'YOGUR', 'CREMA DE LECHE', 'CREMA', 'SUERO DE LECHE', 'SUERO',
        'LACTEO', 'LACTOSUERO'
    ]),
    ('Azúcar y dulces', [
        'AZUCAR', 'GLUCOSA', 'FRUCTOSA', 'JARABE', 'CARAMELO', 'CHOCOLATE',
        'CACAO', 'DULCE DE LECHE', 'DULCE', 'MIEL', 'ALMIBAR', 'GALLETITA',
        'GALLETA', 'BIZCOCHO', 'ALFAJOR'
    ]),
    ('Cereales y harinas', [
        'HARINA DE TRIGO', 'HARINA DE MAIZ', 'HARINA DE SOJA', 'SOJA DESACTIVADA',
        'MAIZ', 'TRIGO', 'SOJA', 'ARROZ', 'HARINA', 'ALMIDON', 'FECULA',
        'CEREAL', 'GRANOLA', 'AVENA', 'CEBADA', 'SORGO', 'GIRASOL', 'MANI',
        'EXPELLER', 'PELLET', 'SEMILLA'
    ]),
    ('Frutas y verduras', [
        'PALTA', 'LIMON', 'UVA', 'CEREZA', 'KIWI', 'ARANDANO', 'MANZANA',
        'PERA', 'DURAZNO', 'CITRICO', 'FRUTA', 'VERDURA', 'TOMATE', 'PAPA',
        'CEBOLLA', 'AJO', 'LECHUGA', 'ESPINACA', 'ZAPALLO', 'BROCOLI',
        'FRAMBUESA', 'OREGANO', 'ESPECIA', 'LEGUMBRE'
    ]),
    ('Bebidas', [
        'VINO TINTO', 'VINO BLANCO', 'VINO', 'VINOS', 'CERVEZA', 'BEBIDA',
        'BEBIDAS', 'JUGO', 'NECTAR', 'GASEOSA', 'AGUA MINERAL', 'SPIRITS',
        'WHISKY', 'LICOR', 'SIDRA'
    ]),
    ('Tabaco', [
        'CIGARRILLO', 'CIGARRILLOS', 'TABACO', 'CIGARRO'
    ]),
    ('Pasta y panificados', [
        'PASTA ALIMENTICIA', 'FIDEOS', 'SPAGHETTI', 'TALLARINES',
        'PANIFICADO', 'PAN', 'TOSTADA'
    ]),
    ('Congelados y helados', [
        'HELADO', 'CONGELADO', 'PRECOCINADO', 'PAPAS PREFRITA', 'PAPAS PREPARA',
        'PIZZA', 'EMPANADA'
    ]),
    ('Yerba y infusiones', [
        'YERBA MATE', 'YERBA', 'MATE', 'TE', 'CAFE', 'INFUSION', 'HIERBA'
    ]),
    ('Químicos industriales', [
        'SOLVENTE', 'DISOLVENTE', 'ACIDO', 'RESINA', 'PIGMENTO', 'TINTA',
        'BARNIZ', 'PINTURA', 'BREA', 'ADITIVO', 'ANHIDRIDO', 'REACTIVO',
        'CATALIZADOR', 'BIOCIDA', 'FUNGICIDA', 'HERBICIDA', 'PESTICIDA'
    ]),
    ('Metales y siderurgia', [
        'ACERO', 'HIERRO', 'ALUMINIO', 'COBRE', 'ZINC', 'PLOMO',
        'ALAMBRE', 'ALAMBRON', 'CHAPA DE GRANITO', 'CHAPA', 'PLANCHA', 'TUBO',
        'CAÑO', 'PERFIL METALICO', 'BARRA DE', 'LINGOTE'
    ]),
    ('Papel y cartón', [
        'BALDE (RECIPIENTE) DE PAPEL', 'BALDE DE PAPEL', 'CAJA DE CARTON',
        'ENVASE DE CARTON', 'BOLSA DE PAPEL', 'PAPEL', 'CARTON',
        'CARTULINA', 'TISSUE', 'HIGIENICO'
    ]),
    ('Vidrio y cerámica', [
        'VIDRIO', 'CERAMICA', 'PORCELANA', 'LADRILLO', 'LADRILL',
        'BALDOSA', 'REVESTIMIENTO'
    ]),
    ('Madera y corcho', [
        'MADERA ASERRADA', 'TAPON DE CORCHO', 'MADERA', 'CORCHO', 'TRIPLAY', 'MDF'
    ]),
    ('Textil y calzado', [
        'PANTALON DE VESTIR', 'PANTALONES', 'PANTALON', 'CALCETINES', 'CALCETINE',
        'ZAPATILLA', 'ZAPATILLAS', 'CALZADO', 'ZAPATO', 'BOTA', 'BOTAS',
        'CAMISA', 'VESTIDO', 'ROPA', 'INDUMENTARIA', 'TELA', 'TEJIDO',
        'MEDIA', 'TEXTIL', 'HILO', 'LANA', 'FIBRA TEXTIL'
    ]),
    ('Envases y embalajes', [
        'BOTELLA', 'LATA', 'TARRO', 'TAMBOR', 'BIDON', 'SACHET',
        'BANDEJA', 'BOLSA', 'CONTENEDOR', 'EMBALAJE', 'ENVASE'
    ]),
    ('Vehículos y autopartes', [
        'CORREAS DE TRANSMISION', 'CORREA DE TRANSMISION', 'CORREA', 'CORREAS',
        'CAMIONETA', 'STATION WAGON', 'AUTOMOVIL', 'VEHICULO', 'AUTOPARTE',
        'REPUESTO', 'NEUMATICO', 'LLANTA', 'MOTOR AUTOMOTRIZ'
    ]),
    ('Materiales construcción', [
        'CAL VIVA (HIDRATADA)', 'CAL VIVA(HIDRATADA)', 'CAL HIDRATADA', 'CAL VIVA',
        'CAL', 'CEMENTO', 'YESO', 'ARENA', 'HORMIGON', 'AGREGADO',
        'AISLANTE', 'LANA DE VIDRIO', 'FIBRA DE VIDRIO'
    ]),
    ('Maquinaria y equipos', [
        'MAQUINARIA', 'EQUIPO', 'MOTOR', 'TURBINA', 'COMPRESOR',
        'BOMBA', 'VALVULA', 'ELECTRODOMESTICO', 'CALEFACTOR', 'GENERADOR'
    ]),
    ('Electrónica', [
        'ELECTRONICO', 'ELECTRONICA', 'CABLES', 'INTERRUPTOR', 'PILAS',
        'BATERIA', 'TRANSFORMADOR', 'CIRCUITO'
    ]),
    ('Farmacia y salud', [
        'FARMACO', 'MEDICAMENTO', 'CAPSULAS', 'AMPOLLA', 'COMPRIMIDO',
        'VACUNA', 'ANTIBIOTICO', 'VITAMINA', 'SUPLEMENTO', 'COSMETICO',
        'PERFUME', 'SHAMPOO', 'JABON', 'DETERGENTE', 'LIMPIEZA'
    ]),
]

# Construir lista aplanada compilada ordenada por longitud de frase descendente
# Cada elemento: (regex_pattern, category_name, raw_kw)
_COMPILED_RULES: List[Tuple[re.Pattern, str, str]] = []

seen_kws = set()
flat_rules = []
for cat_name, kws in CATEGORIAS_DEFINICION:
    for kw in kws:
        clean_kw = strip_accents(kw)
        if (clean_kw, cat_name) not in seen_kws:
            seen_kws.add((clean_kw, cat_name))
            flat_rules.append((clean_kw, cat_name))

# Ordenar por longitud de la palabra clave descendente (específicas primero)
flat_rules.sort(key=lambda x: len(x[0]), reverse=True)

for kw, cat in flat_rules:
    # Usar \b para coincidencia exacta de palabra y evitar colisiones como PAN -> PANTALON
    pattern = re.compile(rf'\b{re.escape(kw)}\b', re.IGNORECASE)
    _COMPILED_RULES.append((pattern, cat, kw))


def categorizar_mercaderia(nombre: Optional[str]) -> str:
    """
    Clasifica una descripción de mercadería aduanera en una de las macro-categorías.
    Utiliza coincidencia de palabras con límites de palabra (\b) y evaluación
    por prioridad de longitud de frase (específicas primero).
    """
    if not nombre or str(nombre).strip().lower() in ('nan', 'none', '', 'no disponible', 'n/d'):
        return 'Otros'

    texto_normalizado = strip_accents(str(nombre))

    for pattern, cat, _ in _COMPILED_RULES:
        if pattern.search(texto_normalizado):
            return cat

    return 'Otros'


VERTICAL_1_ALIMENTOS_CATEGORIES = {
    'Aceites y grasas',
    'Carnes y derivados',
    'Salmon y pesca',
    'Lácteos',
    'Azúcar y dulces',
    'Cereales y harinas',
    'Alimentación animal',
    'Frutas y verduras',
    'Bebidas',
    'Pasta y panificados',
    'Congelados y helados',
    'Yerba y infusiones',
    'Tabaco',
}

VERTICAL_2_INDUSTRIA_CATEGORIES = {
    'Minerales y fertilizantes',
    'Químicos industriales',
    'Plásticos y polímeros',
    'Combustibles y gas',
    'Metales y siderurgia',
    'Papel y cartón',
    'Vidrio y cerámica',
    'Madera y corcho',
    'Envases y embalajes',
    'Vehículos y autopartes',
    'Materiales construcción',
    'Maquinaria y equipos',
    'Electrónica',
    'Farmacia y salud',
    'Textil y calzado',
}


def get_category_vertical(category: Optional[str]) -> str:
    """Devuelve la vertical comercial principal ('V1_ALIMENTOS' o 'V2_INDUSTRIA') de una categoría."""
    cat = (category or "").strip()
    if cat in VERTICAL_1_ALIMENTOS_CATEGORIES:
        return "V1_ALIMENTOS"
    return "V2_INDUSTRIA"


def extract_brand_from_raw_desc(raw_name: Optional[str]) -> Optional[str]:
    """
    Extrae la marca o variedad comercial desde la descripción aduanera con separadores '~'.
    Ejemplo: '0000374271 ~POLIETILENO~DOW~INDUSTRIAL~BOLSAS' -> 'DOW'
    """
    if not raw_name or '~' not in str(raw_name):
        return None
    parts = [p.strip().upper() for p in str(raw_name).split('~') if p.strip()]
    if len(parts) >= 3:
        candidate = parts[2].strip(" -_./*()")
        noise = {
            'SIN MARCA', 'S/M', 'SM', 'N/A', 'NO APLICA', 'SIN-MARCA',
            'GENERICO', 'GENERICA', 'INDUSTRIAL', 'COMERCIAL', 'GRANEL',
            'CAJAS', 'BOLSAS', 'PALLETS', 'TAMBORES', 'F', 'M', 'S/C',
        }
        if len(candidate) >= 2 and candidate not in noise and not candidate.isdigit():
            return candidate[:28]
    return None


# ── SISTEMA VISUAL DE MERCADERÍAS (Ícono + Paleta Semántica con alto contraste WCAG AA) ──
CATEGORY_VISUALS: Dict[str, Dict[str, str]] = {
    "Aceites y grasas":          {"icon": "🫒", "bg": "#FEF3C7", "fg": "#92400E", "border": "#FDE68A", "accent": "#D97706"},
    "Cereales y harinas":        {"icon": "🌾", "bg": "#FEF9C3", "fg": "#854D0E", "border": "#FEF08A", "accent": "#CA8A04"},
    "Azúcar y dulces":           {"icon": "🍬", "bg": "#FCE7F3", "fg": "#9D174D", "border": "#FBCFE8", "accent": "#DB2777"},
    "Lácteos":                   {"icon": "🧀", "bg": "#EFF6FF", "fg": "#1D4ED8", "border": "#BFDBFE", "accent": "#2563EB"},
    "Carnes y derivados":        {"icon": "🥩", "bg": "#FEE2E2", "fg": "#991B1B", "border": "#FECACA", "accent": "#DC2626"},
    "Salmon y pesca":            {"icon": "🐟", "bg": "#E0F2FE", "fg": "#0369A1", "border": "#BAE6FD", "accent": "#0284C7"},
    "Frutas y verduras":         {"icon": "🍎", "bg": "#DCFCE7", "fg": "#166534", "border": "#BBF7D0", "accent": "#16A34A"},
    "Bebidas":                   {"icon": "🍷", "bg": "#F3E8FF", "fg": "#6B21A8", "border": "#E9D5FF", "accent": "#9333EA"},
    "Yerba y infusiones":        {"icon": "🧉", "bg": "#ECFCCB", "fg": "#3F6212", "border": "#D9F99D", "accent": "#65A30D"},
    "Pasta y panificados":       {"icon": "🍝", "bg": "#FFEDD5", "fg": "#9A3412", "border": "#FED7AA", "accent": "#EA580C"},
    "Congelados y helados":      {"icon": "❄️", "bg": "#CFFAFE", "fg": "#155E75", "border": "#A5F3FC", "accent": "#0891B2"},
    "Alimentación animal":       {"icon": "🐾", "bg": "#FEF3C7", "fg": "#78350F", "border": "#FDE68A", "accent": "#B45309"},
    "Tabaco":                    {"icon": "🍂", "bg": "#FEF3C7", "fg": "#78350F", "border": "#FDE68A", "accent": "#B45309"},
    "Plásticos y polímeros":     {"icon": "🧪", "bg": "#E0E7FF", "fg": "#3730A3", "border": "#C7D2FE", "accent": "#4F46E5"},
    "Químicos industriales":     {"icon": "⚗️", "bg": "#FAE8FF", "fg": "#86198F", "border": "#F5D0FE", "accent": "#C026D3"},
    "Combustibles y gas":        {"icon": "⛽", "bg": "#FFEDD5", "fg": "#9A3412", "border": "#FED7AA", "accent": "#EA580C"},
    "Metales y siderurgia":      {"icon": "🔩", "bg": "#E2E8F0", "fg": "#1E293B", "border": "#CBD5E1", "accent": "#475569"},
    "Papel y cartón":            {"icon": "📦", "bg": "#FEF3C7", "fg": "#92400E", "border": "#FDE68A", "accent": "#D97706"},
    "Vehículos y autopartes":    {"icon": "🚗", "bg": "#DBEAFE", "fg": "#1E40AF", "border": "#BFDBFE", "accent": "#2563EB"},
    "Vidrio y cerámica":         {"icon": "🏺", "bg": "#F1F5F9", "fg": "#334155", "border": "#CBD5E1", "accent": "#64748B"},
    "Materiales construcción":   {"icon": "🧱", "bg": "#FEE2E2", "fg": "#9A3412", "border": "#FECACA", "accent": "#C2410C"},
    "Madera y corcho":           {"icon": "🪵", "bg": "#FEF3C7", "fg": "#78350F", "border": "#FDE68A", "accent": "#B45309"},
    "Minerales y fertilizantes": {"icon": "⛏️", "bg": "#CCFBF1", "fg": "#115E59", "border": "#99F6E4", "accent": "#0D9488"},
    "Farmacia y salud":          {"icon": "💊", "bg": "#DCFCE7", "fg": "#15803D", "border": "#BBF7D0", "accent": "#16A34A"},
    "Envases y embalajes":       {"icon": "🥡", "bg": "#F1F5F9", "fg": "#334155", "border": "#CBD5E1", "accent": "#475569"},
    "Textil y calzado":          {"icon": "👕", "bg": "#FCE7F3", "fg": "#9D174D", "border": "#FBCFE8", "accent": "#DB2777"},
    "Electrónica":               {"icon": "🔌", "bg": "#DBEAFE", "fg": "#1D4ED8", "border": "#BFDBFE", "accent": "#2563EB"},
    "Maquinaria y equipos":      {"icon": "⚙️", "bg": "#E2E8F0", "fg": "#1E293B", "border": "#CBD5E1", "accent": "#334155"},
    "Otros":                     {"icon": "📋", "bg": "#F1F5F9", "fg": "#475569", "border": "#E2E8F0", "accent": "#64748B"},
}


def get_category_visual(category: Optional[str]) -> Dict[str, str]:
    """Devuelve ícono y paleta semántica de una categoría de mercadería para chips y mapa."""
    cat = (category or "Otros").strip()
    if cat in CATEGORY_VISUALS:
        return CATEGORY_VISUALS[cat]
    return CATEGORY_VISUALS["Otros"]
