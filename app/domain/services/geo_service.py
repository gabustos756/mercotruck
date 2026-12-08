import numpy as np

# ADUANAS ARGENTINAS (Código de aduana -> Nombre, (Lat, Lon))
ADUANAS = {
    '001': ('Bs.As. Capital',      (-34.603, -58.381)),
    '003': ('Bahía Blanca',         (-38.719, -62.270)),
    '004': ('Bahía Blanca',         (-38.719, -62.270)),
    '005': ('Barranqueras',         (-27.484, -58.941)),
    '006': ('Bs.As. Palermo',       (-34.588, -58.416)),
    '007': ('Campana',              (-34.163, -58.959)),
    '008': ('Campana',              (-34.163, -58.959)),
    '009': ('Clorinda',             (-25.283, -57.722)),
    '010': ('Comodoro Rivadavia',   (-45.864, -67.500)),
    '011': ('Concordia',            (-31.393, -58.021)),
    '012': ('Córdoba',              (-31.417, -64.183)),
    '013': ('Corrientes',           (-27.467, -58.833)),
    '014': ('Cruz Alta',            (-33.013, -61.814)),
    '015': ('Colón',                (-32.224, -58.141)),
    '016': ('Mendoza',              (-32.890, -68.845)),
    '017': ('Córdoba',              (-31.417, -64.183)),
    '018': ('Reconquista',          (-29.144, -59.646)),
    '019': ('Resistencia',          (-27.451, -58.986)),
    '020': ('Diamante',             (-32.074, -60.638)),
    '023': ('Esquel',               (-42.909, -71.320)),
    '024': ('Formosa',              (-26.180, -58.175)),
    '025': ('Goya',                 (-29.141, -59.263)),
    '026': ('Gualeguaychú',         (-33.011, -58.518)),
    '029': ('Iguazú',               (-25.588, -54.566)),
    '031': ('Jujuy',                (-24.185, -65.299)),
    '033': ('La Plata',             (-34.921, -57.954)),
    '034': ('La Quiaca',            (-22.103, -65.598)),
    '037': ('Mar del Plata',        (-38.005, -57.541)),
    '038': ('Mendoza',              (-32.890, -68.845)),
    '040': ('Necochea',             (-38.554, -58.739)),
    '041': ('Paraná',               (-31.733, -60.530)),
    '042': ('Paso de los Libres',   (-29.718, -57.090)),
    '045': ('Pocitos',              (-22.383, -63.692)),
    '046': ('Posadas',              (-27.367, -55.896)),
    '047': ('Pto. Madryn',          (-42.768, -65.038)),
    '048': ('Río Gallegos',         (-51.623, -69.216)),
    '049': ('Río Grande',           (-53.788, -67.707)),
    '052': ('Rosario',              (-32.946, -60.639)),
    '053': ('Salta',                (-24.783, -65.423)),
    '054': ('San Javier',           (-30.576, -59.944)),
    '055': ('San Juan',             (-31.537, -68.536)),
    '057': ('San Lorenzo',          (-32.744, -60.737)),
    '058': ('San Martín de los Andes', (-40.158, -71.353)),
    '059': ('San Nicolás',          (-33.336, -60.209)),
    '060': ('San Pedro',            (-33.679, -59.666)),
    '062': ('Santa Fe',             (-31.620, -60.699)),
    '064': ('Concepción del Uruguay', (-32.482, -58.238)),
    '066': ('Tinogasta',            (-28.066, -67.567)),
    '067': ('Ushuaia',              (-54.801, -68.302)),
    '069': ('Villa Constitución',   (-33.227, -60.337)),
    '073': ('Ezeiza',               (-34.822, -58.535)),
    '074': ('Tucumán',              (-26.808, -65.218)),
    '075': ('Neuquén',              (-38.952, -68.059)),
    '076': ('Orán',                 (-23.135, -64.325)),
    '078': ('San Rafael',           (-34.617, -68.330)),
    '079': ('La Rioja',             (-29.413, -66.855)),
    '080': ('San Antonio Oeste',    (-40.731, -65.011)),
    '082': ('Bernardo de Irigoyen', (-26.291, -53.650)),
    '083': ('San Luis',             (-33.295, -66.338)),
    '084': ('Santo Tomé',           (-28.546, -56.043)),
    '085': ('Villa Regina',         (-39.101, -67.075)),
    '086': ('Oberá',                (-27.487, -55.119)),
    '087': ('Caleta Olivia',        (-46.440, -67.526)),
    '088': ('General Deheza',       (-33.765, -63.787)),
    '089': ('Santiago del Estero',  (-27.794, -64.261)),
    '090': ('General Pico',         (-35.656, -63.757)),
    '091': ('Bs.As. Norte',         (-34.520, -58.479)),
    '092': ('Bs.As. Sur',           (-34.700, -58.400)),
    '093': ('Villa María',          (-32.407, -63.238)),
    '094': ('Río Tercero',          (-32.173, -64.114)),
    '095': ('San Francisco',        (-31.425, -62.084)),
    '096': ('Venado Tuerto',        (-33.746, -61.969)),
    '097': ('Rafaela',              (-31.252, -61.487)),
    '098': ('Zona Franca Córdoba',  (-31.320, -64.210)),
    '099': ('Multiaduana',          (-34.603, -58.381)),
    '201': ('Zona Franca La Plata', (-34.866, -57.908)),
    '251': ('Zona Franca Córdoba',  (-31.320, -64.210)),
    '255': ('Zona Franca Mendoza',  (-33.035, -68.878)),
}

# COORDENADAS DE CIUDADES / PUNTOS DE EMBARQUE Y DESTINO
COORDS = {
    'OTROS ARGENTINA': (-34.603, -58.381),
    'BUENOS AIRES': (-34.603, -58.381),
    'MENDOZA': (-32.890, -68.845),
    'CORDOBA': (-31.417, -64.183),
    'ROSARIO': (-32.946, -60.639),
    'BAHIA BLANCA': (-38.719, -62.270),
    'MAR DEL PLATA': (-38.005, -57.541),
    'COMODORO RIVADAVIA': (-45.864, -67.500),
    'TUCUMAN': (-26.808, -65.218),
    'SALTA': (-24.783, -65.423),
    'NEUQUEN': (-38.952, -68.059),
    'SANTA FE': (-31.620, -60.699),
    'POSADAS': (-27.367, -55.896),
    'CORRIENTES': (-27.467, -58.833),
    'JUJUY': (-24.185, -65.299),
    'SAN FRANCISCO': (-31.425, -62.084),
    'VILLA MARIA': (-32.407, -63.238),
    'VILLA MARÍA': (-32.407, -63.238),
    'TIO PUJIO': (-32.309, -63.320),
    'RIO TERCERO': (-32.173, -64.114),
    'RÍO TERCERO': (-32.173, -64.114),
    'CORDOBA - RIO TERCERO': (-32.173, -64.114),
    'GENERAL DEHEZA': (-33.765, -63.787),
    'COLON': (-32.224, -58.141),
    'COLÓN': (-32.224, -58.141),
    'ENTRE RIOS - COLON': (-32.224, -58.141),
    'CONCEPCION DEL URUGUAY': (-32.482, -58.238),
    'CONCEPCIÓN DEL URUGUAY': (-32.482, -58.238),
    'SAN MARTIN DE LOS ANDES': (-40.158, -71.353),
    'SAN MARTÍN DE LOS ANDES': (-40.158, -71.353),
    'RAFAELA': (-31.252, -61.487),
    'VENADO TUERTO': (-33.746, -61.969),
    'SANTA FE - VENADO TUERTO': (-33.746, -61.969),
    'SAN LORENZO': (-32.744, -60.737),
    'VILLA CONSTITUCION': (-33.227, -60.337),
    'PARANA': (-31.733, -60.530),
    'TUCUMAN - COLOMBRES': (-26.578, -64.936),
    'SALTA - TABACAL': (-23.246, -64.262),
    'SALTA - METAN VIEJO': (-25.498, -64.970),
    'SALTA - MOSCONI': (-22.614, -63.812),
    'SALTA - PICHANAL': (-23.322, -64.218),
    'SALTA - ROSARIO DE LA FRONTERA': (-25.803, -64.970),
    'SALTA - CERRILLOS': (-24.906, -65.486),
    'SALTA - CAMPO QUIJANO': (-24.909, -65.638),
    'SALTA - LAS LAJITAS': (-24.716, -63.481),
    'SALTA - CARBONCITO': (-22.860, -64.164),
    'JUJUY - PAMPA BLANCA': (-23.748, -65.397),
    'CORRIENTES - MERCEDES': (-29.182, -58.078),
    'CORRIENTES - PASO DE LOS LIBRES': (-29.718, -57.090),
    'MISIONES': (-27.367, -55.896),
    'MISIONES - SANTO PIPO': (-27.091, -55.431),
    'MISIONES - APOSTOLES': (-27.918, -55.758),
    'MISIONES - SANTA ANA': (-27.368, -55.577),
    'ENTRE RIOS': (-31.733, -60.530),
    'ENTRE RIOS - VILLA ELISA': (-32.169, -58.397),
    'ENTRE RIOS - CONCEPCION DEL URUGUAY': (-32.482, -58.238),
    'ENTRE RIOS - SAN SALVADOR': (-31.619, -58.503),
    'ENTRE RIOS - GUALEGUAYCHU': (-33.011, -58.518),
    'ENTRE RIOS - CRESPO': (-32.028, -60.311),
    'ENTRE RIOS - CHAJARI': (-30.760, -57.980),
    'ENTRE RIOS - CONCORDIA': (-31.393, -58.021),
    'ENTRE RIOS - NOGOYÁ': (-32.394, -59.793),
    'ENTRE RIOS - PARANA': (-31.733, -60.530),
    'SANTA FE - ROSARIO': (-32.946, -60.639),
    'SANTA FE - SAN JERONIMO SUD': (-32.695, -60.943),
    'SANTA FE - FRANCK': (-31.583, -61.284),
    'SANTA FE - RAFAELA': (-31.252, -61.487),
    'SANTA FE - FRONTERA': (-31.069, -61.521),
    'SANTA FE - ESPERANZA': (-31.447, -60.931),
    'SANTA FE - BELLA ITALIA': (-29.551, -60.663),
    'SANTA FE - CORONDA': (-31.974, -60.921),
    'SANTA FE - RECREO': (-31.485, -60.735),
    'SANTA FE - CARCARAÑA': (-32.856, -61.153),
    'SANTE FE - AREQUITO': (-33.143, -61.465),
    'CORDOBA - GRAL DEHEZA': (-33.765, -63.787),
    'CORDOBA - GENERAL DEHEZA': (-33.765, -63.787),
    'CORDOBA - PORTEÑA': (-30.872, -62.005),
    'CORDOBA - PORTENA': (-30.872, -62.005),
    'CORDOBA - GRAL CABRERA': (-32.808, -63.878),
    'CORDOBA - GENERAL CABRERA': (-32.808, -63.878),
    'CORDOBA - EL TIO': (-30.363, -62.583),
    'CORDOBA - TIO PUJIO': (-32.309, -63.320),
    'CORDOBA - VILLA MARIA': (-32.407, -63.238),
    'CORDOBA - ALEJANDRO ROCA': (-33.358, -63.723),
    'CORDOBA - RIO CUARTO': (-33.131, -64.349),
    'CORDOBA - MONTE CRISTO': (-31.345, -63.945),
    'CORDOBA - MORTEROS': (-30.707, -62.000),
    'CORDOBA - SANTA ROSA DE CALAMUCHITA': (-32.069, -64.540),
    'CORDOBA - PILAR': (-31.682, -63.879),
    'CORDOBA - TANCACHA': (-32.239, -63.953),
    'CORDOBA - HERNANDO': (-32.426, -63.729),
    'CORDOBA - CHALACEA': (-30.964, -63.561),
    'CORDOBA - JUAREZ CELMAN': (-31.262, -64.165),
    'CORDOBA - LAS JUNTURAS': (-31.829, -63.454),
    'CORDOBA - ONCATIVO': (-31.913, -63.681),
    'CORDOBA - SINSACATE': (-30.935, -64.084),
    'CORDOBA - CORDOBA': (-31.417, -64.183),
    'CORDOBA - TICINO': (-33.060, -62.890),
    'BUENOS AIRES - BARADERO': (-33.808, -59.510),
    'BUENOS AIRES - MAR DEL PLATA': (-38.005, -57.541),
    'BUENOS AIRES - EZEIZA': (-34.822, -58.535),
    'BUENOS AIRES - BUENOS AIRES': (-34.603, -58.381),
    'BUENOS AIRES - CHACABUCO': (-34.642, -60.474),
    'BUENOS AIRES - EL TALAR PACHECO': (-34.462, -58.641),
    'BUENOS AIRES - EL TALAR': (-34.462, -58.641),
    'BUENOS AIRES - PILAR': (-34.459, -58.915),
    'BUENOS AIRES - LANUS': (-34.701, -58.394),
    'BUENOS AIRES - ZARATE': (-34.101, -59.028),
    'BUENOS AIRES - AVELLANEDA': (-34.665, -58.368),
    'BUENOS AIRES - ESCOBAR': (-34.346, -58.796),
    'BUENOS AIRES - BELEN DE ESCOBAR': (-34.346, -58.796),
    'BUENOS AIRES - 9 DE JULIO': (-35.444, -60.882),
    'BUENOS AIRES - TRES ARROYOS': (-38.376, -60.275),
    'BUENOS AIRES - SAN PEDRO': (-33.679, -59.666),
    'BUENOS AIRES - BERAZATEGUI': (-34.762, -58.211),
    'BUENOS AIRES - TORTUGUITAS': (-34.428, -58.748),
    'BUENOS AIRES - BURZACO': (-34.831, -58.391),
    'BUENOS AIRES - LINCOLN': (-34.865, -61.527),
    'BUENOS AIRES - CAMPANA': (-34.163, -58.959),
    'BUENOS AIRES - LA PLATA': (-34.921, -57.954),
    'BUENOS AIRES - LOS CARDALES': (-34.332, -59.115),
    'BUENOS AIRES - PEHUAJO': (-35.810, -61.893),
    'BUENOS AIRES - ENSENADA': (-34.866, -57.908),
    'TUCUMAN - BANDA DEL RIO SALI': (-26.839, -65.164),
    'TUCUMAN - CONCEPCION': (-27.345, -65.592),
    'TUCUMAN - SAN MIGUEL DE TUCUMAN': (-26.808, -65.218),
    'TUCUMAN - SANTA ROSA': (-27.071, -65.399),
    'MENDOZA - MENDOZA': (-32.890, -68.845),
    'MENDOZA - LUJAN DE CUYO': (-33.072, -68.878),
    'MENDOZA - SAN RAFAEL': (-34.617, -68.330),
    'MENDOZA - TUNUYAN': (-33.578, -69.020),
    'MENDOZA - GRAL ALVEAR': (-34.978, -67.715),
    'SAN LUIS': (-33.295, -66.338),
    'SAN LUIS - ARGENTINA': (-33.295, -66.338),
    'SAN JUAN': (-31.537, -68.536),
    'SAN JUAN - CHIMBAS': (-31.459, -68.551),
    'LA RIOJA': (-29.413, -66.855),
    'LA RIOJA - ANGUINAN': (-29.272, -67.812),
    'RIO NEGRO - VIEDMA': (-40.812, -62.997),
    'CATAMARCA': (-28.469, -65.779),
    'CATAMARCA - FIAMBALA': (-27.688, -67.619),
    'SANTA FE - SANTA FE': (-31.620, -60.699),
    # Chile — destinos y orígenes
    'CLP - SANTIAGO': (-33.459, -70.648),
    'CLP - RANCAGUA': (-34.170, -70.741),
    'CLP - PUNTA ARENAS': (-53.163, -70.917),
    'CLP - OSORNO': (-40.573, -73.136),
    'CLP - CODEGUA': (-34.032, -70.682),
    'CLP - PUERTO SAN ANTONIO': (-33.593, -71.621),
    'CLP - SAN ANTONIO': (-33.593, -71.621),
    'CLP - PLACILLA': (-34.088, -70.693),
    'CLP - VALPARAISO': (-33.047, -71.619),
    'CLP - MOLINA': (-35.114, -71.283),
    'CLP - ILLAPEL': (-31.638, -71.163),
    'CLP - CURICO': (-34.985, -71.239),
    'CLP - LOS ANGELES': (-37.470, -72.354),
    'CLP - TALCA': (-35.426, -71.655),
    'CLP - CONCON': (-32.926, -71.527),
    'CLP - LA CALERA': (-32.786, -71.196),
    'CLP - TALAGANTE': (-33.666, -70.929),
    'CLP - LAMPA': (-33.281, -70.879),
    'CLP - TALCAHUANO': (-36.724, -73.115),
    'CLP - OHHIGNS': (-34.170, -70.741),
    'CLP - SAN FERNANDO': (-34.586, -70.993),
    'CLP - MARCHIGUE': (-34.395, -71.530),
    'CLP - PAINE': (-33.812, -70.739),
    'CLP - MALLOA': (-34.451, -70.955),
    'CLP - QUILLOTA': (-32.878, -71.248),
    'CLP - CASABLANCA': (-33.320, -71.420),
    'CLP - CORONEL': (-37.029, -73.142),
    'CLP - COQUIMBO': (-29.953, -71.339),
    'CLP - CHILOE': (-42.480, -73.764),
    'CLP - LONGAVI': (-35.965, -71.683),
    'CLP - CURACAVI': (-33.405, -71.133),
    'CLP - PUDAHUEL': (-33.441, -70.767),
    'CLP - SAN BERNARDO': (-33.592, -70.699),
    'CORONEL': (-37.029, -73.142),
    'COQUIMBO': (-29.953, -71.339),
    'CHILOE': (-42.480, -73.764),
    'LONGAVI': (-35.965, -71.683),
    'CURACAVI': (-33.405, -71.133),
    'PUDAHUEL': (-33.441, -70.767),
    'SAN BERNARDO': (-33.592, -70.699),
    'CONCON': (-32.926, -71.527),
    'QUILLOTA': (-32.878, -71.248),
    'CODEGUA': (-34.032, -70.682),
    'PLACILLA': (-34.088, -70.693),
    'RANCAGUA': (-34.170, -70.741),
    'SAN FERNANDO': (-34.586, -70.993),
    'ILLAPEL': (-31.638, -71.163),
    'LAMPA': (-33.281, -70.879),
    'SANTIAGO': (-33.459, -70.648),
    'VALPARAISO': (-33.047, -71.613),
    'SAN ANTONIO': (-33.594, -71.607),
    'LOS ANDES': (-32.833, -70.600),
    'TALCAHUANO': (-36.724, -73.115),
    'OSORNO': (-40.573, -73.136),
    'ANTOFAGASTA': (-23.650, -70.400),
    'PUNTA ARENAS': (-53.163, -70.917),
    'PUERTO MONTT': (-41.472, -72.936),
    'ARICA': (-18.478, -70.322),
    'IQUIQUE': (-20.213, -70.152),
    'COYHAIQUE': (-45.571, -72.066),
    'METROPOLITANA': (-33.459, -70.648),
    'PUERTO AYSEN': (-45.401, -72.698),
    # Mercosur
    'BRA - SAO PABLO': (-23.550, -46.633),
    'BRA - PORTO ALEGRE': (-30.033, -51.230),
    'BRA - RIO DE JANEIRO': (-22.906, -43.173),
    'BRA - CAXIAS DO SUL': (-29.168, -51.179),
    'BRA - SAO PAULO': (-23.550, -46.633),
    'BRA - SÃO PAULO': (-23.550, -46.633),
    'SAO PAULO': (-23.550, -46.633),
    'BRA - CAMPINAS': (-22.905, -47.060),
    'BRA - CURITIBA': (-25.429, -49.271),
    'CURITIBA': (-25.429, -49.271),
    'BRA - PORTO ALEGRE': (-30.034, -51.217),
    'PORTO ALEGRE': (-30.034, -51.217),
    'BRA - SANTOS': (-23.960, -46.333),
    'SANTOS': (-23.960, -46.333),
    'BRA - URUGUAIANA': (-29.755, -57.088),
    'URUGUAIANA': (-29.755, -57.088),
    'BRA - SAO BORJA': (-28.660, -56.004),
    'BRA - FOZ DO IGUACU': (-25.516, -54.585),
    'FOZ DE IGUAZU': (-25.516, -54.585),
    'BRA - JOINVILLE': (-26.304, -48.848),
    'BRA - ITAJAI': (-26.907, -48.661),
    'BRA - BLUMENAU': (-26.919, -49.066),
    'BRA - BELO HORIZONTE': (-19.916, -43.934),
    'BRA - PARANAGUA': (-25.516, -48.509),
    'UY - URUGUAY': (-32.522, -55.765),
    'UY - MONTEVIDEO': (-34.901, -56.165),
    'MONTEVIDEO': (-34.901, -56.165),
    'UY - FRAY BENTOS': (-33.116, -58.300),
    'UY - PAYSANDU': (-32.317, -58.083),
    'UY - NUEVA PALMIRA': (-33.866, -58.416),
    'UY - COLONIA': (-34.462, -57.840),
    'PY - PARAGUAY': (-23.442, -58.444),
    'PARAGUAY': (-25.263, -57.575),
    'PY - ASUNCION': (-25.263, -57.575),
    'ASUNCION': (-25.263, -57.575),
    'ASUNCIÓN': (-25.263, -57.575),
    'PY - CIUDAD DEL ESTE': (-25.509, -54.611),
    'CIUDAD DEL ESTE': (-25.509, -54.611),
    'TER. DE CARGAS KM.12': (-25.512, -54.718),
    'ZA FRCA GLOBAL': (-25.515, -54.705),
    'PY - ENCARNACION': (-27.330, -55.866),
    'ENCARNACION': (-27.330, -55.866),
    'ENCARNACIÓN': (-27.330, -55.866),
    'PY - VILLETA': (-25.508, -57.562),
    'VILLETA': (-25.508, -57.562),
    'TERPORT - VILLETA': (-25.508, -57.562),
    'TERPORT': (-25.492, -57.568),
    'PY - JOSE FALCON': (-25.258, -57.711),
    'JOSE FALCON': (-25.258, -57.711),
    'JOSÉ FALCÓN': (-25.258, -57.711),
    'CLORINDA': (-25.283, -57.722),
    'ITA ENRAMADA': (-25.351, -57.643),
    'ITÁ ENRAMADA': (-25.351, -57.643),
    'PUERTO SECO BOREAL': (-25.214, -57.558),
    'PUERTOS Y ESTIBAJES': (-25.276, -57.642),
    'SOLUCION LOGISTICA': (-25.228, -57.548),
    'EMPEDRIL S.A.': (-25.242, -57.561),
    'PAKSA': (-25.291, -57.628),
    'CODESA': (-25.235, -57.552),
    'CAACUPEMI': (-25.209, -57.567),
    'PTO SEGURO FLUVIAL': (-25.498, -57.566),
    'CHACOI': (-25.246, -57.638),
    'CAMPESTRE S.A.': (-25.318, -57.535),
    'PY - SAN LORENZO': (-25.339, -57.508),
    'PY - CAPITAN MIRANDA': (-27.201, -55.811),
    'PE - LIMA': (-12.046, -77.042),
    'PE - CALLAO': (-12.056, -77.118),
    'PE - AREQUIPA': (-16.409, -71.537),
    'BO - SANTA CRUZ': (-17.783, -63.182),
    'BO - LA PAZ': (-16.489, -68.119),
    'BO - COCHABAMBA': (-17.389, -66.156),
}

# Lista pre-ordenada por especificidad (más largas primero)
import re
import unicodedata


def _norm_geo(text: str) -> str:
    """Normaliza acentos (salvo Ñ->N opcional), apóstrofes y espacios múltiples para georreferencia exacta."""
    if not text:
        return ""
    s = str(text).strip().upper()
    s = s.replace("’", "'").replace("`", "'")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = re.sub(r"\s*-\s*", " - ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


_NORM_COORDS = {_norm_geo(k): v for k, v in COORDS.items()}
_SORTED_COORDS = sorted(COORDS.items(), key=lambda x: len(x[0]), reverse=True)
_SORTED_NORM_COORDS = sorted(_NORM_COORDS.items(), key=lambda x: len(x[0]), reverse=True)

def haversine_matrix(lat1, lon1, lat2, lon2):
    """Calcula distancia en km usando Haversine."""
    R = 6371.0
    lat1, lon1, lat2, lon2 = map(np.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = np.sin(dlat/2.0)**2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon/2.0)**2
    c = 2 * np.arcsin(np.sqrt(a))
    return R * c

def pasos_coinciden(paso1: str, paso2: str) -> bool:
    if not paso1 or not paso2:
        return True
    p1 = _norm_geo(paso1)
    p2 = _norm_geo(paso2)
    if p1 == p2:
        return True
    lib = ("LIBERTADORES", "LOS LIBERTADORES", "CRISTO REDENTOR")
    if p1 in lib and p2 in lib:
        return True
    if (
        ("JAMA" in p1 and "JAMA" in p2)
        or ("PINO HACHADO" in p1 and "PINO HACHADO" in p2)
        or ("SAMORE" in p1 and "SAMORE" in p2)
        or ("ENCARNACION" in p1 and "ENCARNACION" in p2)
        or (("LIBRES" in p1 or "URUGUAIANA" in p1) and ("LIBRES" in p2 or "URUGUAIANA" in p2))
        or (("SANTO TOME" in p1 or "SAO BORJA" in p1) and ("SANTO TOME" in p2 or "SAO BORJA" in p2))
        or (("IGUAZU" in p1 or "IGUACU" in p1) and ("IGUAZU" in p2 or "IGUACU" in p2))
        or (("CLORINDA" in p1 or "FALCON" in p1) and ("CLORINDA" in p2 or "FALCON" in p2))
        or (("FRAY BENTOS" in p1 or "GUALEGUAYCHU" in p1) and ("FRAY BENTOS" in p2 or "GUALEGUAYCHU" in p2))
    ):
        return True
    return p1 in p2 or p2 in p1

BORDER_COORDS = {
    "LOS LIBERTADORES": (-32.825, -70.072),
    "LIBERTADORES": (-32.825, -70.072),
    "CRISTO REDENTOR": (-32.825, -70.072),
    "CARDENAL SAMORE": (-40.717, -71.945),
    "SAMORE": (-40.717, -71.945),
    "PINO HACHADO": (-38.662, -70.903),
    "JAMA": (-23.235, -67.072),
    "SICO": (-23.848, -67.256),
    "AGUA NEGRA": (-30.193, -69.825),
    "PEHUENCHE": (-35.983, -70.402),
    "SAN SEBASTIAN": (-53.318, -68.606),
    "INTEGRACION AUSTRAL": (-52.142, -69.512),
    "MONTE AYMOND": (-52.142, -69.512),
    "DOROTEA": (-51.585, -72.349),
    "CLORINDA / JOSE FALCON": (-25.270, -57.716),
    "JOSE FALCON": (-25.258, -57.711),
    "CLORINDA / ITA ENRAMADA": (-25.351, -57.643),
    "ITA ENRAMADA": (-25.351, -57.643),
    "POSADAS / ENCARNACION": (-27.367, -55.882),
    "ENCARNACION": (-27.330, -55.866),
    "IGUAZU / CIUDAD DEL ESTE": (-25.510, -54.602),
    "CIUDAD DEL ESTE": (-25.509, -54.611),
    "PASO DE LOS LIBRES": (-29.736, -57.089),
    "URUGUAIANA": (-29.755, -57.088),
    "SANTO TOME": (-28.546, -56.043),
    "FRAY BENTOS": (-33.116, -58.300),
}


def get_border_coords(border_name: str):
    """Resuelve coordenadas exactas (lat, lon) de un paso fronterizo."""
    if not border_name:
        return None
    u = _norm_geo(border_name)
    if u in BORDER_COORDS:
        return BORDER_COORDS[u]
    for key, coords in BORDER_COORDS.items():
        if key in u or u in key:
            return coords
    fallback = get_coords(border_name)
    if fallback and fallback[0] is not None and fallback[1] is not None:
        return fallback
    return None


def resolve_paraguay_border_crossing(aduana: str) -> str:
    """Mapea aduanas y puertos secos paraguayos al paso fronterizo físico con Argentina."""
    u = _norm_geo(aduana)
    if not u:
        return "CLORINDA / JOSÉ FALCÓN"
    if "ENCARNACION" in u or "CAPITAN MIRANDA" in u or "ITAPUA" in u:
        return "POSADAS / ENCARNACIÓN"
    if "CIUDAD DEL ESTE" in u or "KM.12" in u or "KM 12" in u or "FRCA" in u or "ALTO PARANA" in u:
        return "IGUAZÚ / CIUDAD DEL ESTE"
    if "ITA ENRAMADA" in u:
        return "CLORINDA / ITÁ ENRAMADA"
    # José Falcón, Puerto Seco Boreal, Empedril, Solución Logística, Puertos y Estibajes, PAKSA, CODESA, Caacupemí, Villeta, Chaco'i
    return "CLORINDA / JOSÉ FALCÓN"


def get_coords(name: str):
    """Resuelve coordenadas (lat, lon) priorizando formato estructurado 'PAIS - PROVINCIA - CIUDAD' y sin sesgo de provincia."""
    if not name or str(name).strip().lower() in ('nan', 'none', '', 'no disponible', 'desconocido'):
        return (None, None)
    clean = str(name).strip().upper()
    norm = _norm_geo(clean)

    # 1. Código aduana directo (ej. '012', '088')
    if clean in ADUANAS:
        return ADUANAS[clean][1]

    # 2. Coincidencia directa exacta (con o sin acentos)
    if clean in COORDS:
        return COORDS[clean]
    if norm in _NORM_COORDS:
        return _NORM_COORDS[norm]

    # 3. Formato estructurado de 3 niveles: 'ARG - CORDOBA - PILAR' / 'CL - VALPARAISO - CONCON' / 'PRY - ITAPUA - CAPITAN MIRANDA'
    parts = [p.strip() for p in norm.split(" - ") if p.strip()]
    if len(parts) >= 3:
        country_p, prov_p, city_p = parts[0], parts[1], parts[-1]
        prov_city = f"{prov_p} - {city_p}"
        if prov_city in _NORM_COORDS:
            return _NORM_COORDS[prov_city]
        if country_p in ("CL", "CLP", "CHILE") and f"CLP - {city_p}" in _NORM_COORDS:
            return _NORM_COORDS[f"CLP - {city_p}"]
        if country_p in ("PY", "PRY", "PARAGUAY") and f"PY - {city_p}" in _NORM_COORDS:
            return _NORM_COORDS[f"PY - {city_p}"]
        if country_p in ("BR", "BRA", "BRASIL") and f"BRA - {city_p}" in _NORM_COORDS:
            return _NORM_COORDS[f"BRA - {city_p}"]
        if country_p in ("UY", "URY", "URUGUAY") and f"UY - {city_p}" in _NORM_COORDS:
            return _NORM_COORDS[f"UY - {city_p}"]
        if city_p in _NORM_COORDS:
            return _NORM_COORDS[city_p]
        # Buscar coincidencia exacta de ciudad dentro de la misma provincia si existe
        for k_norm, coords in _SORTED_NORM_COORDS:
            if " - " in k_norm:
                kp, kc = k_norm.split(" - ", 1)
                if kc == city_p and (kp == prov_p or kp in ("CLP", "PY", "BRA", "UY")):
                    return coords
        if prov_p in _NORM_COORDS:
            return _NORM_COORDS[prov_p]

    # 4. Remover prefijos comunes de país (ej. 'CLP - SANTIAGO', 'ARG - ROSARIO')
    norm_stripped = re.sub(r'^(ARG|CL|CLP|BRA|BR|UY|URY|PY|PRY)\s*-\s*', '', norm)
    if norm_stripped in _NORM_COORDS:
        return _NORM_COORDS[norm_stripped]

    # 5. Pasada 1: coincidencia de clave completa normalizada contenida en el texto (más específicas primero)
    for k_norm, v in _SORTED_NORM_COORDS:
        if k_norm == norm or k_norm == norm_stripped:
            return v
        if len(k_norm) >= 5 and (k_norm in norm or k_norm in norm_stripped):
            return v

    # 6. Pasada 2: coincidencia por localidad final cuando el input es solo ciudad
    target_city = norm_stripped.split(" - ")[-1] if " - " in norm_stripped else norm_stripped
    for k_norm, v in _SORTED_NORM_COORDS:
        k_city = k_norm.split(' - ')[-1] if ' - ' in k_norm else k_norm
        if target_city == k_city:
            return v
    for k_norm, v in _SORTED_NORM_COORDS:
        k_city = k_norm.split(' - ')[-1] if ' - ' in k_norm else k_norm
        if len(k_city) >= 5 and (k_city in target_city or target_city in k_city):
            return v

    # 7. Búsqueda por coincidencia de nombre de ciudad en ADUANAS
    for code, (aduana_city, coords) in ADUANAS.items():
        ad_norm = _norm_geo(aduana_city)
        if ad_norm in norm or norm in ad_norm:
            return coords

    return (None, None)

def resolver_origen_impo(puerto: str = "", aduana_raw: str = "", doc_str: str = "") -> str:
    """
    Resuelve origen para importación argentina.
    Si el puerto de embarque es un paso fronterizo ('LOS LIBERTADORES', 'MENDOZA', etc.)
    o genérico ('OTROS ARGENTINA'), resuelve la aduana de origen real mediante los
    primeros 3 caracteres del documento aduanero.
    """
    p = (puerto or "").strip().upper()
    doc = str(doc_str or aduana_raw or "").strip()
    cod3 = doc[:3] if len(doc) >= 3 else None
    
    # Si el puerto declarado es un paso fronterizo de tránsito o genérico, resolver por aduana
    pasos_transito = ("LOS LIBERTADORES", "LIBERTADORES", "CRISTO REDENTOR", "OTROS ARGENTINA", "", "SIN INFORMACION", "NO DECLARADO", "—")
    if p in pasos_transito and cod3 and cod3 in ADUANAS:
        return ADUANAS[cod3][0].upper()
        
    if p and p not in pasos_transito:
        return p
        
    if cod3 and cod3 in ADUANAS:
        return ADUANAS[cod3][0].upper()
        
    return "OTROS ARGENTINA"

def resolver_destino_expo(aduana_raw: str, puerto_desembarque: str) -> str:
    """Resuelve destino para exportación chilena."""
    p = (puerto_desembarque or "").strip().upper()
    if p and p not in ("SIN INFORMACION", "NO DECLARADO", "—"):
        return p
    a = (aduana_raw or "").strip().upper()
    if a:
        return a
    return "SANTIAGO"

def check_mendoza_transit_disclaimer(dest_name: str, fuente: str = "EXPO") -> bool:
    """
    Detecta si el documento EXPO indica 'MENDOZA' como destino, 
    lo cual habitualmente corresponde a la aduana de cruce/ingreso y no al destino final.
    """
    if not dest_name:
        return False
    clean = dest_name.strip().upper()
    return "MENDOZA" in clean and (fuente.upper() == "EXPO" or "EXPO" in fuente.upper())

def check_camionera_mendocina_disclaimer(origin_name: str, dest_name: str) -> bool:
    """
    Detecta si la ruta corresponde a 'CAMIONERA MENDOCINA' (Hub o depósito transitorio).
    """
    o = (origin_name or "").strip().upper()
    d = (dest_name or "").strip().upper()
    return "CAMIONERA MENDOCINA" in o or "CAMIONERA MENDOCINA" in d
