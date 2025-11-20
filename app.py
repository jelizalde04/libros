import os
import json
import streamlit as st
import pandas as pd
import folium
from streamlit_folium import st_folium
import math
import hashlib
import requests
import time
import re

# ==============================
# CONFIGURACIÓN INICIAL
# ==============================
st.set_page_config(page_title="📚 Análisis de Venta de Libros", page_icon="📚", layout="wide")

# ==============================
# ESTILOS
# ==============================
st.markdown("""
    <style>
        .metric-card {
            background: black;
            padding: 15px;
            border-radius: 10px;
            box-shadow: 0 2px 6px rgba(0,0,0,0.1);
            text-align: center;
            color: white;
        }
        .small-note { font-size:12px; color: #666; }
    </style>
""", unsafe_allow_html=True)

# ==============================
# CÓDIGOS CIIU DE LIBRERÍAS (normalizados)
# ==============================
CIIU_CODIGOS = {"G464993", "464993", "G476101", "476101"}

# ==============================
# COORDENADAS DE PROVINCIAS
# ==============================
PROVINCIAS_COORDS = {
    "Pichincha": [-0.1807, -78.4678],
    "Guayas": [-2.1894, -79.8711],
    "Manabí": [-1.0659, -80.7378],
    "Tungurahua": [-1.2177, -78.6359],
    "Cotopaxi": [-0.8964, -78.6149],
    "Imbabura": [0.3516, -78.1197],
    "Carchi": [0.5879, -77.1997],
    "Esmeraldas": [0.9633, -78.1636],
    "Sucumbíos": [-0.1213, -76.3864],
    "Orellana": [-0.4661, -76.9827],
    "Pastaza": [-1.5236, -78.1177],
    "Morona Santiago": [-2.3076, -78.1847],
    "Zamora Chinchipe": [-4.7131, -78.9450],
    "Loja": [-3.9977, -79.2044],
    "El Oro": [-3.3642, -79.9633],
    "Santa Elena": [-2.2235, -80.3636],
    "Los Ríos": [-1.6298, -79.5839],
    "Chimborazo": [-1.6734, -78.6469]
}

# ==============================
# FUNCIONES AUXILIARES
# ==============================

def detectar_separador(uploaded_file):
    """Detecta separador más probable analizando múltiples líneas."""
    try:
        uploaded_file.seek(0)
        sample = uploaded_file.read(8192).decode('latin1', errors='ignore')
        uploaded_file.seek(0)
        
        candidates = [',', ';', '|', '\t']
        counts = {}
        
        # Analizar solo las primeras 5 líneas de datos (excluyendo el encabezado)
        lines = sample.split('\n')[1:6]
        
        for sep in candidates:
            total_count = sum(line.count(sep) for line in lines)
            counts[sep] = (total_count / len(lines)) if lines else 0

        if counts and max(counts.values()) > 0:
            sep = max(counts, key=counts.get)
        else:
            sep = '|' # Fallback
            
        return sep
    except Exception:
        try:
            uploaded_file.seek(0)
        except:
            pass
        return '|'


def detectar_provincia(uploaded_file, df):
    """Detecta provincia automáticamente: por nombre de archivo o por columna."""
    try:
        nombre = uploaded_file.name.lower()
        for prov in PROVINCIAS_COORDS:
            if prov.lower() in nombre:
                return prov
    except:
        pass
    for col in df.columns:
        if 'provincia' in col.lower() or 'jurisdiccion' in col.lower():
            val = df[col].dropna().mode()
            if not val.empty:
                # Intentar mapear a clave conocida
                v0 = str(val.iloc[0]).strip()
                for prov_key in PROVINCIAS_COORDS.keys():
                    if v0.lower() in prov_key.lower() or prov_key.lower() in v0.lower():
                        return prov_key
                return v0
    return "Pichincha"

def _parse_number_try(v):
    if pd.isna(v):
        return None
    s = str(v).strip()
    if s == '':
        return None
    s = s.replace(',', '.')
    try:
        return float(s)
    except:
        return None

def obtener_coordenadas(row):
    """Busca columnas de lat/lon con distintos nombres y formatos."""
    lat_names = ['lat', 'latitud', 'latitude', 'y']
    lon_names = ['lon', 'long', 'longitud', 'longitude', 'x']
    lat_col = next((c for c in row.index if any(n == c.lower() or n in c.lower() for n in lat_names)), None)
    lon_col = next((c for c in row.index if any(n == c.lower() or n in c.lower() for n in lon_names)), None)

    if lat_col and lon_col:
        lat = _parse_number_try(row[lat_col])
        lon = _parse_number_try(row[lon_col])
        # si los valores están invertidos (lat fuera de rango pero lon dentro), intentar swap
        if lat is not None and lon is not None:
            if (-90 <= lat <= 90) and (-180 <= lon <= 180):
                return [lat, lon]
            if (-90 <= lon <= 90) and (-180 <= lat <= 180):
                return [lon, lat]
    return None

def _jitter_coords(base, key, magnitude=0.0006):
    """Pequeña variación determinista para separar marcadores sin coords exactas."""
    key_s = str(key)
    h = int(hashlib.md5(key_s.encode()).hexdigest()[:8], 16)
    angle = (h % 360) * math.pi / 180.0
    r = ((h >> 8) % 100) / 100.0 * magnitude
    return [base[0] + r * math.cos(angle), base[1] + r * math.sin(angle)]


def _maybe_save_df(df_to_save, provincia, prefix="filtered"):
    """Guarda el DataFrame una sola vez por contenido. Devuelve (file_path, saved_bool)."""
    try:
        out_dir = os.path.join(os.getcwd(), "filtered_datasets")
        os.makedirs(out_dir, exist_ok=True)
        prov_safe = re.sub(r'[^A-Za-z0-9_-]', '_', str(provincia))
        # usar hash del contenido para evitar guardados duplicados por rerun de Streamlit
        csv_bytes = df_to_save.to_csv(index=False).encode('utf-8')
        content_hash = hashlib.md5(csv_bytes).hexdigest()[:10]
        filename = f"{prefix}_{prov_safe}_{content_hash}.csv"
        file_path = os.path.join(out_dir, filename)
        if os.path.exists(file_path):
            return file_path, False
        # guardar con BOM para Excel/compatibilidad
        df_to_save.to_csv(file_path, index=False, encoding='utf-8-sig')
        return file_path, True
    except Exception:
        return None, False

# -------------------------
# Geocoding cache + Nominatim
# -------------------------
GEOCODE_CACHE_PATH = os.path.join(os.getcwd(), "geocode_cache.json")

def _load_geocode_cache():
    try:
        if os.path.exists(GEOCODE_CACHE_PATH):
            with open(GEOCODE_CACHE_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
    except:
        pass
    return {}

def _save_geocode_cache(cache):
    try:
        with open(GEOCODE_CACHE_PATH, "w", encoding="utf-8") as fh:
            json.dump(cache, fh, ensure_ascii=False, indent=2)
    except:
        pass

def geocode_parroquia(parr, canton=None, provincia=None, sleep_sec=1.0):
    """Geocodifica 'parr' usando Nominatim; resultado cacheado."""
    if not parr or str(parr).strip() == "":
        return None
    cache = _load_geocode_cache()
    key = "|".join([str(parr).strip().lower(), str(canton or "").strip().lower(), str(provincia or "").strip().lower()])
    if key in cache:
        v = cache[key]
        if v is None:
            return None
        return [v["lat"], v["lon"]]

    q_parts = [str(parr).strip()]
    if canton:
        q_parts.append(str(canton).strip())
    if provincia:
        q_parts.append(str(provincia).strip())
    q_parts.append("Ecuador")
    query = ", ".join([p for p in q_parts if p])

    url = "https://nominatim.openstreetmap.org/search"
    headers = {"User-Agent": "libros-streamlit-app/1.0 (contacto)"}
    params = {"format": "json", "q": query, "limit": 1}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and len(data) > 0:
                item = data[0]
                lat = float(item.get("lat"))
                lon = float(item.get("lon"))
                cache[key] = {"lat": lat, "lon": lon}
                _save_geocode_cache(cache)
                time.sleep(sleep_sec)
                return [lat, lon]
    except Exception:
        pass

    # cache negative result
    cache[key] = None
    _save_geocode_cache(cache)
    time.sleep(sleep_sec)
    return None
# -------------------------

# -------------------------
# FILTRADO (solo reglas requeridas) + DEDUP
# -------------------------
def _find_column(df, keywords):
    """Busca la primera columna que contenga cualquiera de las keywords (heurística)."""
    cols = list(df.columns)
    for k in keywords:
        for c in cols:
            if k.lower() == c.lower():
                return c
    for c in cols:
        for k in keywords:
            if k.lower() in c.lower():
                return c
    return None

def _find_id_column(df):
    """Intenta encontrar una columna identificadora (RUC / IDENTIFICACION / ID)."""
    return _find_column(df, ['RUC', 'RUC_CONTRIBUYENTE', 'IDENTIFICACION', 'ID', 'ID_CONTRIBUYENTE', 'NUMERO_DOCUMENTO'])

def filtrar_librerias_unificado(df, provincia_target):
    """
    Aplica el filtro estricto pedido:
    1) Provincia coincide
    2) ESTADO_CONTRIBUYENTE en {ACTIVO, PASIVO}
    3) ESTADO_ESTABLECIMIENTO = abierto (si existe columna)
    4) Establecimiento operativo según fechas (sin suspensión o reinicio posterior)
    5) CODIGO_CIIU en {G464993, G476101}
    6) Eliminar duplicados
    """
    df = df.copy()

    # detectar columnas relevantes (heurística flexible)
    col_prov = _find_column(df, ['DESCRIPCION_PROVINCIA_EST', 'PROVINCIA', 'PROVINCIA_JURISDICCION', 'CODIGO_JURISDICCION'])
    col_estado_contrib = _find_column(df, ['ESTADO_CONTRIBUYENTE', 'ESTADO'])
    col_estado_est = _find_column(df, ['ESTADO_ESTABLECIMIENTO', 'ESTADO_EST', 'ESTADO_DEL_ESTABLECIMIENTO', 'ESTADO_ESTA'])
    col_fecha_susp = _find_column(df, ['FECHA_SUSPENSION_DEFINITIVA', 'FECHA_SUSPENSION'])
    col_fecha_reini = _find_column(df, ['FECHA_REINICIO_ACTIVIDADES', 'FECHA_REINICIO'])
    col_ci = _find_column(df, ['CODIGO_CIIU', 'CIIU'])
    id_col = _find_id_column(df)
    name_col = _find_column(df, ['RAZON_SOCIAL', 'NOMBRE', 'NOMBRE_COMERCIAL', 'NOMBRE_FANTASIA'])
    addr_col = _find_column(df, ['DIRECCION', 'direccion', 'ADDRESS'])

    st.info(f"Columnas detectadas para filtrado: provincia='{col_prov}', estado_contrib='{col_estado_contrib}', estado_est='{col_estado_est}', fecha_susp='{col_fecha_susp}', fecha_reini='{col_fecha_reini}', ciiu='{col_ci}', id_col='{id_col}'")

    # Normalizar columnas de texto que existan
    for c in [col_prov, col_estado_contrib, col_ci, col_estado_est]:
        if c and c in df.columns:
            df[c] = df[c].astype(str).str.strip()

    # 1) Filtrar por provincia si existe columna
    if col_prov:
        mask_prov = df[col_prov].astype(str).str.lower().str.contains(str(provincia_target).lower(), na=False)
        df = df[mask_prov].copy()
        st.info(f"Se filtraron {mask_prov.sum()} registros por provincia '{provincia_target}'.")
    else:
        st.info("No se encontró columna de provincia; no se filtró por provincia en esta etapa.")

    if df.empty:
        st.warning("No quedan registros después del filtro por provincia.")
        return df

    # 2) Filtrar por estado del contribuyente (ACTIVO o PASIVO)
    if col_estado_contrib:
        df[col_estado_contrib] = df[col_estado_contrib].fillna('').astype(str)
        mask_estado = df[col_estado_contrib].str.upper().isin(['ACTIVO', 'PASIVO'])
        if mask_estado.sum() == 0:
            mask_estado = df[col_estado_contrib].str.upper().str.contains('ACT|PAS', na=False)
        df = df[mask_estado].copy()
        st.info(f"Registros tras filtrar por estado del contribuyente (ACTIVO/PASIVO): {len(df)}")
    else:
        st.info("No se encontró columna ESTADO_CONTRIBUYENTE; se mantiene el conjunto actual.")

    if df.empty:
        st.warning("No quedan registros después de filtrar por estado del contribuyente.")
        return df

    # 3) Filtrar por estado del establecimiento (solo abiertas) si existe la columna
    if col_estado_est:
        df[col_estado_est] = df[col_estado_est].fillna('').astype(str)
        mask_est = df[col_estado_est].str.upper().str.contains('ABI|ABIER|OPEN', na=False)
        df = df[mask_est].copy()
        st.info(f"Registros tras filtrar por estado del establecimiento (abierto): {len(df)}")
    else:
        st.info("No se encontró columna ESTADO_ESTABLECIMIENTO; no se filtró por estado de establecimiento.")

    if df.empty:
        st.warning("No quedan registros después de filtrar por estado del establecimiento (abierto).")
        return df

    # 4) Manejo de fechas: operatividad
    if col_fecha_susp:
        try:
            df[col_fecha_susp] = pd.to_datetime(df[col_fecha_susp], errors='coerce')
        except:
            df[col_fecha_susp] = pd.NaT
    if col_fecha_reini:
        try:
            df[col_fecha_reini] = pd.to_datetime(df[col_fecha_reini], errors='coerce')
        except:
            df[col_fecha_reini] = pd.NaT

    def _establecimiento_operativo(row):
        if col_fecha_susp is None:
            return True
        susp = row.get(col_fecha_susp)
        reini = row.get(col_fecha_reini) if col_fecha_reini else pd.NaT

        if pd.isna(susp):
            return True
        if pd.isna(reini):
            return False
        try:
            return reini > susp
        except:
            return False

    mask_operativo = df.apply(_establecimiento_operativo, axis=1)
    antes = len(df)
    df = df[mask_operativo].copy()
    st.info(f"Registros tras evaluar operatividad (fechas): {len(df)} (se excluyeron {antes - len(df)})")

    if df.empty:
        st.warning("No quedan registros después de aplicar la regla de operatividad por fechas.")
        return df

    # 5) Filtrar por CODIGO_CIIU (G464993 / G476101)
    if col_ci:
        df[col_ci] = df[col_ci].astype(str).str.upper().str.replace(' ', '')
        normalized_codes = {c.upper().replace(' ', '') for c in CIIU_CODIGOS}
        mask_ciiu = df[col_ci].apply(lambda x: any(code in x for code in normalized_codes))
        df = df[mask_ciiu].copy()
        st.info(f"Registros tras filtrar por CIIU (G464993/G476101): {len(df)}")
    else:
        st.warning("No se encontró columna CODIGO_CIIU; no se filtró por CIIU.")

    if df.empty:
        st.warning("No quedan registros después del filtro por CIIU.")
        return df

    # 6) Eliminar duplicados
    dedup_subset = None
    if id_col and id_col in df.columns:
        dedup_subset = [id_col]
    else:
        if name_col and addr_col and name_col in df.columns and addr_col in df.columns:
            dedup_subset = [name_col, addr_col]
        elif name_col and name_col in df.columns:
            dedup_subset = [name_col]

    before_dedup = len(df)
    try:
        if dedup_subset:
            df = df.drop_duplicates(subset=dedup_subset)
        else:
            df = df.drop_duplicates()
    except Exception:
        df = df.drop_duplicates()
    after_dedup = len(df)
    if before_dedup != after_dedup:
        st.info(f"Se eliminaron {before_dedup - after_dedup} duplicados (criterio aplicado: {dedup_subset or 'global'}).")

    return df

# -------------------------
# MAPA (se mantiene igual)
# -------------------------
def crear_mapa(df_filtrado, provincia):
    df = df_filtrado.reset_index(drop=True)
    province_col_in_df = None
    for c in df.columns:
        if 'provincia' in c.lower():
            province_col_in_df = c
            break
    if province_col_in_df:
        try:
            mask = df[province_col_in_df].astype(str).str.lower().str.contains(str(provincia).lower(), na=False)
            if mask.any():
                df = df[mask].reset_index(drop=True)
                st.info(f"Se filtraron {mask.sum()} registros por columna '{province_col_in_df}' con provincia {provincia}.")
            else:
                st.info(f"No se encontraron filas en la columna '{province_col_in_df}' que coincidan con '{provincia}'. Se usará el dataset completo para intentar ubicar.")
        except:
            pass
    centro = PROVINCIAS_COORDS.get(provincia, [-1.8312, -78.1834])
    prov_center_lat, prov_center_lon = float(centro[0]), float(centro[1])
    radius_km = 200.0
    mapa = folium.Map(location=[prov_center_lat, prov_center_lon], zoom_start=10)
    parroquia_col = None
    canton_col = None
    for c in df.columns:
        if c.lower() == 'descripcion_parroquia_est':
            parroquia_col = c
        if c.lower() == 'descripcion_canton_est':
            canton_col = c
    if not parroquia_col:
        for c in df.columns:
            if 'parroq' in c.lower() or 'parroquia' in c.lower():
                parroquia_col = c
                break
    if not canton_col:
        for c in df.columns:
            if 'canton' in c.lower():
                canton_col = c
                break
    def _norm_text(v):
        if pd.isna(v):
            return None
        s = str(v).strip()
        if s == '':
            return None
        if ';' in s:
            s = s.split(';')[-1].strip()
        return s.lower()
    coords_list = df.apply(obtener_coordenadas, axis=1).tolist()
    gdf = None
    geo_paths = [
        os.path.join(os.getcwd(), "parroquias.geojson"),
        os.path.join(os.getcwd(), "data", "parroquias.geojson"),
        os.path.join(os.getcwd(), "parroquias.shp"),
        os.path.join(os.getcwd(), "data", "parroquias.shp"),
    ]
    for p in geo_paths:
        try:
            if not p or not os.path.exists(p):
                continue
            try:
                import geopandas as gpd
                gdf = gpd.read_file(p)
                try:
                    gdf = gdf.to_crs(epsg=4326)
                except:
                    pass
                break
            except:
                gdf = None
                continue
        except:
            continue
    parish_centroids = {}
    gdf_name_field = None
    province_field = None
    province_shape = None
    use_polygon_check = False
    if gdf is not None and not gdf.empty:
        for candidate in ['nombre', 'NAME', 'NOMBRE', 'parroquia', 'PARROQUIA', 'DPA_NOM_PAR', 'NOMBRE_PAR']:
            if candidate in gdf.columns:
                gdf_name_field = candidate
                break
        for candidate in ['provincia', 'PROVINCIA', 'NOM_PROV', 'DPA_NOM_PROV', 'PROV']:
            if candidate in gdf.columns:
                province_field = candidate
                break
        if province_field:
            try:
                mask = gdf[province_field].astype(str).str.contains(str(provincia), case=False, na=False)
                gdf = gdf[mask]
            except:
                pass
        try:
            if not gdf.empty:
                folium.GeoJson(
                    gdf.to_json(),
                    name="Parroquias",
                    tooltip=folium.GeoJsonTooltip(fields=[gdf_name_field] if gdf_name_field else None,
                                                 aliases=["Parroquia:"] if gdf_name_field else None,
                                                 localize=True)
                ).add_to(mapa)
                try:
                    province_shape = gdf.unary_union
                    use_polygon_check = True
                except:
                    province_shape = None
                    use_polygon_check = False
        except:
            pass
        try:
            centroids = gdf.geometry.centroid
            for idx, row in gdf.iterrows():
                nm = None
                if gdf_name_field and pd.notna(row.get(gdf_name_field)):
                    nm = str(row[gdf_name_field]).strip().lower()
                else:
                    for k, v in row.items():
                        if k == gdf.geometry.name:
                            continue
                        if isinstance(v, str) and v.strip():
                            nm = v.strip().lower()
                            break
                if not nm:
                    continue
                try:
                    c = centroids.iloc[idx]
                    parish_centroids[nm] = [float(c.y), float(c.x)]
                except:
                    continue
        except:
            pass
    else:
        st.info("No se encontró GeoData local de parroquias (o no cargable). Usaremos datos del dataset y geocoding como respaldo.")
    parr_coords = {}
    canton_coords = {}
    def _acc(d, key, coord):
        if key not in d:
            d[key] = {'lats': [], 'lons': []}
        d[key]['lats'].append(coord[0]); d[key]['lons'].append(coord[1])
    for i, row in df.iterrows():
        coord = coords_list[i]
        if coord is None:
            continue
        if parroquia_col:
            p = _norm_text(row.get(parroquia_col))
            if p:
                _acc(parr_coords, p, coord)
        if canton_col:
            c = _norm_text(row.get(canton_col))
            if c:
                _acc(canton_coords, c, coord)
    parr_from_data = {k: [sum(v['lats'])/len(v['lats']), sum(v['lons'])/len(v['lons'])] for k, v in parr_coords.items() if v['lats']}
    canton_from_data = {k: [sum(v['lats'])/len(v['lats']), sum(v['lons'])/len(v['lons'])] for k, v in canton_coords.items() if v['lats']}
    merged_parr_centroids = dict(parr_from_data)
    for k, v in parish_centroids.items():
        merged_parr_centroids.setdefault(k, v)
    def _find_parish_match(name):
        if not name:
            return None
        key = name.lower()
        if key in merged_parr_centroids:
            return merged_parr_centroids[key]
        for k in merged_parr_centroids.keys():
            if key in k or k in key:
                return merged_parr_centroids[k]
        try:
            import difflib
            matches = difflib.get_close_matches(key, list(merged_parr_centroids.keys()), n=1, cutoff=0.7)
            if matches:
                return merged_parr_centroids[matches[0]]
        except:
            pass
        return None
    to_geocode = set()
    if parroquia_col:
        for i, row in df.iterrows():
            if coords_list[i] is not None:
                continue
            p = _norm_text(row.get(parroquia_col))
            if not p:
                continue
            if _find_parish_match(p) is None:
                to_geocode.add(p)
    if to_geocode:
        st.info(f"Geocodificando {len(to_geocode)} parroquias (Nominatim, cache)...")
        geocoded = 0
        for p in sorted(to_geocode):
            try:
                g = geocode_parroquia(p, provincia=provincia, sleep_sec=0.6)
                if g:
                    merged_parr_centroids[p] = g
                    geocoded += 1
            except:
                continue
        if geocoded:
            st.info(f"Se geocodificaron {geocoded} parroquias (guardadas en geocode_cache.json)")
    placed_count = 0
    missing_count = 0
    excluded_outside = 0
    Point = None
    try:
        from shapely.geometry import Point
    except:
        Point = None
    for i, row in df.iterrows():
        coord = coords_list[i]
        use_loc = None
        if isinstance(coord, (list, tuple)) and len(coord) >= 2:
            try:
                lat_c = float(coord[0]); lon_c = float(coord[1])
                if not (-90 <= lat_c <= 90 and -180 <= lon_c <= 180):
                    if -90 <= lon_c <= 90 and -180 <= lat_c <= 180:
                        lat_c, lon_c = lon_c, lat_c
                use_loc = [lat_c, lon_c]
            except:
                use_loc = None
        if use_loc is None and parroquia_col:
            pname = _norm_text(row.get(parroquia_col))
            use_loc = _find_parish_match(pname)
        if use_loc is None and canton_col:
            cname = _norm_text(row.get(canton_col))
            if cname and cname in canton_from_data:
                use_loc = canton_from_data[cname]
        if use_loc is None and parroquia_col:
            pname = _norm_text(row.get(parroquia_col))
            if pname:
                geoc = geocode_parroquia(pname, canton=_norm_text(row.get(canton_col)) if canton_col else None, provincia=provincia, sleep_sec=0.6)
                if geoc:
                    merged_parr_centroids[pname] = geoc
                    use_loc = geoc
        if use_loc is None:
            missing_count += 1
            continue
        inside = False
        try:
            lat_val = float(use_loc[0]); lon_val = float(use_loc[1])
            if use_polygon_check and Point is not None and province_shape is not None:
                try:
                    pt = Point(lon_val, lat_val)
                    if province_shape.contains(pt) or province_shape.touches(pt):
                        inside = True
                except:
                    inside = False
            else:
                def _haversine_km(lat1, lon1, lat2, lon2):
                    R = 6371.0
                    phi1 = math.radians(lat1)
                    phi2 = math.radians(lat2)
                    dphi = math.radians(lat2 - lat1)
                    dlambda = math.radians(lon2 - lon1)
                    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
                    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
                    return R * c
                dist_km = _haversine_km(prov_center_lat, prov_center_lon, lat_val, lon_val)
                inside = dist_km <= radius_km
        except:
            inside = False
        if not inside:
            excluded_outside += 1
            continue
        try:
            use_loc = _jitter_coords([lat_val, lon_val], key=f"{i}-{row.get(parroquia_col, '')}", magnitude=0.0005)
        except:
            use_loc = [lat_val, lon_val]
        nombre = None
        for cand in ['RAZON_SOCIAL', 'razon_social', 'Nombre', 'NOMBRE', 'razon', 'nombre']:
            if cand in row and pd.notna(row[cand]) and str(row[cand]).strip() != '':
                nombre = str(row[cand])
                break
        if not nombre:
            nombre = 'Sin nombre'
        popup_lines = [f"<b>{nombre}</b>"]
        if parroquia_col and pd.notna(row.get(parroquia_col)):
            popup_lines.append(f"Parroquia: {row.get(parroquia_col)}")
        if canton_col and pd.notna(row.get(canton_col)):
            popup_lines.append(f"Cantón: {row.get(canton_col)}")
        for col in ['DIRECCION', 'direccion', 'Direccion']:
            if col in row and pd.notna(row[col]) and str(row[col]).strip() != '':
                popup_lines.append(f"Dirección: {row[col]}")
        popup = "<br>".join(popup_lines)
        folium.Marker(location=[use_loc[0], use_loc[1]], popup=popup, icon=folium.Icon(color="blue")).add_to(mapa)
        placed_count += 1
    try:
        folium.LayerControl().add_to(mapa)
    except:
        pass
    try:
        out_path = os.path.join(os.getcwd(), "map_parroquias.html")
        mapa.save(out_path)
        st.info(f"Mapa guardado en: {out_path}")
    except:
        pass
    if excluded_outside > 0:
        st.warning(f"Se excluyeron {excluded_outside} ubicaciones fuera de {provincia} (según polígono o radio {int(radius_km)} km).")
    if missing_count > 0:
        st.warning(f"⚠️ {missing_count} registros no pudieron ubicarse.")
    st.info(f"Marcadores colocados dentro de {provincia}: {placed_count} / {len(df)}")
    return mapa

# ==============================
# INTERFAZ PRINCIPAL CON SELECCIÓN DE COLUMNAS
# ==============================
st.title("📚 Análisis de Venta de Libros por Provincia")
st.caption("Sistema para analizar distribución de librerías en Ecuador — filtro: Provincia + Estado (ACTIVO/PASIVO) + Estado Establecimiento (abierto) + Operatividad + CIIU")

archivo = st.file_uploader("📤 Carga tu dataset CSV", type=["csv"])

if archivo:
    try:
        # --- LÓGICA DE CARGA MEJORADA ---
        sep = detectar_separador(archivo)
        df = None

        separadores_a_probar = [sep] + [s for s in [',', ';', '|'] if s != sep]

        for s in separadores_a_probar:
            try:
                archivo.seek(0)
                df = pd.read_csv(archivo, sep=s, encoding='latin1', engine='python', on_bad_lines='skip', dtype=str)
                if df.shape[1] > 1:
                    sep = s
                    break
            except pd.errors.ParserError as e:
                st.warning(f"Intento con separador '{s}' fallido: {e}")
                continue
            except Exception as e:
                raise e

        if df is None or df.shape[1] <= 1:
            st.error("❌ Falló la detección de columnas. Intenta guardar el archivo con otro separador (ej: Coma ',').")
            st.stop()
        # --- FIN LÓGICA DE CARGA MEJORADA ---

        st.success(f"✅ Dataset cargado con {len(df)} registros. Separador utilizado: **'{sep}'**.")
        st.dataframe(df.head())

        provincia = detectar_provincia(archivo, df)
        st.info(f"📍 Provincia detectada automáticamente: **{provincia}**")

        # APLICO EL FILTRO UNIFICADO
        df_filtrado = filtrar_librerias_unificado(df, provincia)

        # MÉTRICAS
        col1, col2, col3 = st.columns(3)
        with col1:
            st.markdown(f"<div class='metric-card'><h3>Total registros</h3><h2>{len(df)}</h2></div>", unsafe_allow_html=True)
        with col2:
            st.markdown(f"<div class='metric-card'><h3>Librerías detectadas</h3><h2>{len(df_filtrado)}</h2></div>", unsafe_allow_html=True)
        with col3:
            parroquia_col = None
            for c in df_filtrado.columns if not df_filtrado.empty else []:
                if 'parroq' in c.lower() or 'parroquia' in c.lower() or c.lower() == 'descripcion_parroquia_est':
                    parroquia_col = c
                    break

            if parroquia_col and not df_filtrado.empty:
                parr_series = df_filtrado[parroquia_col].dropna().astype(str).str.strip()
                if parr_series.str.contains(';').any():
                    parr_series = parr_series.apply(lambda s: s.split(';')[-1].strip() if ';' in s else s)
                if not parr_series.empty:
                    top = parr_series.mode()
                    if not top.empty:
                        top_parr = top.iloc[0]
                        count = (parr_series == top_parr).sum()
                        st.markdown(f"<div class='metric-card'><h3>Parroquia con más tiendas</h3><h2>{top_parr} ({count})</h2></div>", unsafe_allow_html=True)
                    else:
                        st.markdown(f"<div class='metric-card'><h3>Parroquia con más tiendas</h3><h2>Sin datos</h2></div>", unsafe_allow_html=True)
                else:
                    st.markdown(f"<div class='metric-card'><h3>Parroquia con más tiendas</h3><h2>Sin datos</h2></div>", unsafe_allow_html=True)
            else:
                st.markdown(f"<div class='metric-card'><h3>Parroquia con más tiendas</h3><h2>No existe columna de parroquia o no hay datos</h2></div>", unsafe_allow_html=True)

        # ----------------------------------------------------------------------------------
        # SECCIÓN CORREGIDA: TABLA DE REGISTROS FILTRADOS CON COLUMNAS SELECCIONADAS
        # ----------------------------------------------------------------------------------
        st.subheader("📋 Registros de Librerías Filtradas (Selección de columnas clave)")
        
        if not df_filtrado.empty:
            
            # Definir la lista de columnas deseadas y sus posibles nombres en el DF
            column_mapping = {
                'RUC': ['NUMERO_RUC', 'RUC'],
                'RAZON_SOCIAL': ['RAZON_SOCIAL', 'NOMBRE', 'RAZON'],
                'ESTADO_CONTRIBUYENTE': ['ESTADO_CONTRIBUYENTE', 'ESTADO'],
                'NUMERO_ESTABLECIMIENTO': ['NUMERO_ESTABLECIMIENTO', 'ESTABLECIMIENTO_NUMERO', 'ESTABLECIMIENTO'],
                'NOMBRE_FANTASIA_COMERCIAL': ['NOMBRE_FANTASIA_COMERCIAL', 'NOMBRE_FANTASIA', 'NOMBRE_COMERCIAL'],
                'CANTON': ['DESCRIPCION_CANTON_EST', 'CANTON'],
                'PARROQUIA': ['DESCRIPCION_PARROQUIA_EST', 'PARROQUIA'],
                'CODIGO_CIIU': ['CODIGO_CIIU', 'CIIU'],
                'ACTIVIDAD_ECONOMICA': ['ACTIVIDAD_ECONOMICA', 'ACTIVIDAD']
            }
            
            selected_columns = {}
            df_cols = df_filtrado.columns.tolist()
            
            # Buscar el nombre real de cada columna deseada
            for desired_name, keywords in column_mapping.items():
                found_col = None
                for keyword in keywords:
                    # Búsqueda exacta primero, luego parcial (la lógica de _find_column simplificada)
                    if keyword in df_cols:
                        found_col = keyword
                        break
                    if found_col is None:
                        # Fallback a la heurística de substring si no hubo match exacto
                        found_col = next((c for c in df_cols if keyword.lower() in c.lower()), None)
                        if found_col:
                            break
                            
                if found_col:
                    # Renombrar la columna temporalmente para mostrar el nombre deseado
                    selected_columns[found_col] = desired_name
            
            # Seleccionar y renombrar las columnas encontradas
            if selected_columns:
                df_display = df_filtrado[selected_columns.keys()].rename(columns=selected_columns)
                st.dataframe(df_display)
                # --- GUARDAR AUTOMÁTICAMENTE EL DATAFRAME FILTRADO EN BACKEND (UNA SOLA VEZ) ---
                file_path, saved = _maybe_save_df(df_display, provincia, prefix="filtered")
                if file_path:
                    if saved:
                        st.info(f"Archivo del dataframe filtrado guardado en backend: {file_path}")
                    else:
                        st.info(f"Archivo ya existente (no se volvió a guardar): {file_path}")
                else:
                    st.warning("No se pudo guardar el archivo filtrado en el backend.")
            else:
                st.warning("No se encontraron suficientes columnas clave para mostrar. Mostrando el DataFrame completo filtrado.")
                st.dataframe(df_filtrado)
                # --- GUARDAR AUTOMÁTICAMENTE EL DATAFRAME FILTRADO (FALLBACK) EN BACKEND (UNA SOLA VEZ) ---
                file_path, saved = _maybe_save_df(df_filtrado, provincia, prefix="filtered_full")
                if file_path:
                    if saved:
                        st.info(f"Archivo del dataframe filtrado guardado en backend: {file_path}")
                    else:
                        st.info(f"Archivo ya existente (no se volvió a guardar): {file_path}")
                else:
                    st.warning("No se pudo guardar el archivo filtrado en el backend.")
            
        else:
            st.info("No se encontraron registros de librerías después de aplicar los filtros (Provincia + Estado + EstadoEstablecimiento(abierto) + Operatividad + CIIU).")

        # MAPA
        if not df_filtrado.empty:
            mapa = crear_mapa(df_filtrado, provincia)
            st.subheader(f"🗺️ Mapa de librerías en {provincia}")
            st_folium(mapa, width=1400, height=600)
        else:
            st.warning("No hay librerías para mostrar en el mapa después del filtrado.")

    except Exception as e:
        st.error(f"Error al procesar el archivo: {e}")
        st.exception(e)
else:
    st.info("👆 Sube un archivo CSV para comenzar el análisis.")