from django.db import transaction
import joblib
import pandas as pd
from pathlib import Path
from django.conf import settings


from .models.tests_model import OpcionRespuesta
from .models.student_model import Estudiante
from .models.majors_model import Carreras
from .models.aptitudes_model import Aptitudes 

# =============================================================================
# 1. CARGA DE TODOS LOS COMPONENTES DEL SISTEMA DE IA ÉLITE
# Este bloque se ejecuta una sola vez cuando Django inicia el servidor.
# =============================================================================
try:
    # Define la ruta base donde guardaste los archivos .pkl
    MODELS_DIR = Path(settings.BASE_DIR) / "back_colegio" / "random forest"
    
    # Carga los 2 modelos entrenados
    modelo_areas = joblib.load(MODELS_DIR / "modelo_areas_elite.pkl")
    modelo_carreras = joblib.load(MODELS_DIR / "modelo_carreras_elite.pkl")
    
    # Carga el codificador para las respuestas (features)
    feature_encoders = joblib.load(MODELS_DIR / "codificadores_features.pkl")
    
    # Carga los codificadores para los resultados (objetivos)
    le_area = joblib.load(MODELS_DIR / "codificador_objetivo_area.pkl")
    le_carrera = joblib.load(MODELS_DIR / "codificador_objetivo_carrera.pkl")
    
    # El diccionario de carreras
    carreras_bolivia = {
        "Ingeniería y Tecnología": ["Ingeniería Civil", "Ingeniería de Sistemas", "Ingeniería Industrial", "Ingeniería Mecánica", "Ingeniería Electrónica", "Ingeniería Química", "Arquitectura", "Ingeniería Petrolera"],
        "Ciencias de la Salud": ["Medicina", "Enfermería", "Odontología", "Bioquímica y Farmacia", "Fisioterapia y Kinesiología", "Nutrición y Dietética"],
        "Ciencias Sociales y Humanidades": ["Derecho", "Psicología", "Comunicación Social", "Trabajo Social", "Sociología", "Ciencias de la Educación", "Historia", "Turismo"],
        "Ciencias Económicas y Financieras": ["Administración de Empresas", "Contaduría Pública", "Ingeniería Comercial", "Economía", "Ingeniería Financiera"],
        "Ciencias Puras y Naturales": ["Biología", "Física", "Química", "Matemáticas", "Informática", "Ingeniería Ambiental"],
        "Artes y Diseño": ["Artes Plásticas", "Música", "Diseño Gráfico y Comunicación Visual", "Diseño de Modas"],
        "Ciencias Agrícolas": ["Ingeniería Agronómica", "Medicina Veterinaria y Zootecnia"],
        "Fuerzas de Seguridad y Defensa": ["Colegio Militar del Ejército", "Colegio Militar de Aviación", "Escuela Naval Militar", "Academia Nacional de Policías"]
    }

    print(" Servicios de IA: Pipeline Élite y todos los componentes cargados correctamente.")

except FileNotFoundError as e:
    print(f" ADVERTENCIA: No se encontró un archivo del modelo de IA: {e.filename}")
    modelo_areas = None

# =============================================================================
# FUNCIÓN PRINCIPAL DEL SERVICIO DE PREDICCIÓN
# =============================================================================

@transaction.atomic
def ejecutar_prediccion_y_guardar(estudiante_id: int):
    """
    Función de servicio final que:
    1. Obtiene las respuestas de un estudiante de la base de datos.
    2. Las procesa a través del pipeline de IA de dos etapas.
    3. Guarda las 3 mejores recomendaciones y las aptitudes en la base de datos.
    4. Devuelve el resultado.
    """
    # Verificación de que todos los modelos estén cargados antes de proceder
    if not all([modelo_areas, modelo_carreras, feature_encoders, le_area, le_carrera]):
        raise RuntimeError("Los modelos de IA del pipeline Élite no están completamente cargados.")

    # --- 1. OBTENCIÓN Y TRANSFORMACIÓN DE DATOS DESDE LA DB ---
    respuestas_qs = OpcionRespuesta.objects.filter(
        estudiante_id=estudiante_id).values('estudiante_id', 'pregunta_id', 'texto')
    
    if not respuestas_qs.exists():
        raise ValueError(f"No se encontraron respuestas para el estudiante {estudiante_id}.")

    respuestas_df_largo = pd.DataFrame.from_records(respuestas_qs)
    
    respuestas_df_ancho = respuestas_df_largo.pivot(
        index='estudiante_id', columns='pregunta_id', values='texto')
    respuestas_df_ancho.reset_index(drop=True, inplace=True)

    columnas_esperadas = [f'pregunta_{i}' for i in range(1, 824)]
    respuestas_df_ancho.rename(columns=lambda c: f"pregunta_{c}", inplace=True)
    respuestas_df_ancho = respuestas_df_ancho.reindex(columns=columnas_esperadas, fill_value='SIN_RESPUESTA')

    # ===================================================================
    # --- INICIO DEL BLOQUE DE PREDICCIÓN AVANZADO (PIPELINE ÉLITE) ---
    # ===================================================================
    
    # PASO A: Codificar respuestas de texto a números
    for col, le in feature_encoders.items():
        if col in respuestas_df_ancho.columns:
            valor = respuestas_df_ancho.loc[0, col]
            if valor in le.classes_:
                respuestas_df_ancho.loc[0, col] = le.transform([valor])[0]
            else:
                respuestas_df_ancho.loc[0, col] = -1  # Valor por defecto

    respuestas_df_ancho = respuestas_df_ancho.apply(pd.to_numeric, errors='coerce').fillna(0)

    # PASO B: Aplicar Ingeniería de Características para obtener "scores de aptitud"
    map_aptitud_a_preguntas = {
        'verbal': list(range(418, 465)) + list(range(568, 594)),
        'calculo': list(range(465, 505)),
        'logica_abstracta': list(range(505, 553)) + list(range(794, 824)),
        'mecanico': list(range(553, 568)) + list(range(794, 824)),
        'disciplina_organizacion': list(range(99, 183)) + list(range(232, 255)),
        'liderazgo_social': list(range(183, 232)) + list(range(255, 417))
    }
    scores_aptitud = pd.DataFrame(index=respuestas_df_ancho.index)
    for aptitud, ids_preguntas in map_aptitud_a_preguntas.items():
        columnas = [f'pregunta_{i}' for i in ids_preguntas]
        scores_aptitud[aptitud] = respuestas_df_ancho[columnas].mean(axis=1)

    #  NUEVO BLOQUE: convertir aptitudes a JSON
    aptitudes_resultado = []
    for aptitud in scores_aptitud.columns:
        valor = float(scores_aptitud.loc[0, aptitud])
        porcentaje = f"{valor * 100:.2f}%"
        aptitudes_resultado.append({
            "aptitud": aptitud.replace("_", " ").capitalize(),
            "porcentaje": porcentaje
        })

    # PASO C: Predecir el área principal con el modelo general
    pred_area_num = modelo_areas.predict(scores_aptitud)
    area_principal = le_area.inverse_transform(pred_area_num)[0]

    # PASO D: Obtener el ranking global de carreras con el modelo especialista
    probabilidades_carreras = modelo_carreras.predict_proba(scores_aptitud)[0]
    ranking_global = sorted(
        zip(le_carrera.classes_, probabilidades_carreras),
        key=lambda item: item[1],
        reverse=True
    )

    # PASO E: Filtrar el ranking para mostrar solo carreras del área principal
    carreras_del_area_predicha = carreras_bolivia.get(area_principal, [])
    recomendaciones_filtradas = [
        (carrera, prob) for carrera, prob in ranking_global if carrera in carreras_del_area_predicha
    ]
    
    # PASO F: Lógica de Fallback para garantizar siempre 3 recomendaciones
    recomendaciones_finales = recomendaciones_filtradas[:3]
    if len(recomendaciones_finales) < 3:
        carreras_ya_incluidas = [carrera for carrera, prob in recomendaciones_finales]
        for carrera, prob in ranking_global:
            if len(recomendaciones_finales) >= 3:
                break
            if carrera not in carreras_ya_incluidas:
                recomendaciones_finales.append((carrera, prob))

    # ===================================================================
    # --- FIN DEL BLOQUE DE PREDICCIÓN ---
    # ===================================================================

    # Formatear el resultado
    top_3_recomendaciones = []
    for carrera, prob in recomendaciones_finales:
        top_3_recomendaciones.append({
            "carrera": carrera,
            "probabilidad": f"{prob:.2%}"
        })

    # --- 3. GUARDADO EN BASE DE DATOS ---
    try:
        estudiante_obj = Estudiante.objects.get(pk=estudiante_id)
        
        obj, created = Carreras.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={'carreras': top_3_recomendaciones}
        )
        print(f"Recomendación {'creada' if created else 'actualizada'} para el estudiante {estudiante_id}.")

        #  GUARDADO DE APTITUDES EN JSON
        Aptitudes.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={'aptitudes': aptitudes_resultado}
        )
        print(f"Aptitudes guardadas para el estudiante {estudiante_id}.")

    except Estudiante.DoesNotExist:
        raise ValueError(f"El estudiante con ID {estudiante_id} no existe.")

    return top_3_recomendaciones



from django.db import transaction
import joblib
import pandas as pd
from pathlib import Path
from django.conf import settings


from .models.tests_model import OpcionRespuesta
from .models.student_model import Estudiante
from .models.majors_model import Carreras
from .models.aptitudes_model import Aptitudes 

# =============================================================================
# 1. CARGA DE TODOS LOS COMPONENTES DEL SISTEMA DE IA ÉLITE
# Este bloque se ejecuta una sola vez cuando Django inicia el servidor.
# =============================================================================
try:
    # Define la ruta base donde guardaste los archivos .pkl
    MODELS_DIR = Path(settings.BASE_DIR) / "back_colegio" / "random forest"
    
    # Carga los 2 modelos entrenados
    modelo_areas = joblib.load(MODELS_DIR / "modelo_areas_elite.pkl")
    modelo_carreras = joblib.load(MODELS_DIR / "modelo_carreras_elite.pkl")
    
    # Carga el codificador para las respuestas (features)
    feature_encoders = joblib.load(MODELS_DIR / "codificadores_features.pkl")
    
    # Carga los codificadores para los resultados (objetivos)
    le_area = joblib.load(MODELS_DIR / "codificador_objetivo_area.pkl")
    le_carrera = joblib.load(MODELS_DIR / "codificador_objetivo_carrera.pkl")
    
    # El diccionario de carreras
    carreras_bolivia = {
        "Ingeniería y Tecnología": ["Ingeniería Civil", "Ingeniería de Sistemas", "Ingeniería Industrial", "Ingeniería Mecánica", "Ingeniería Electrónica", "Ingeniería Química", "Arquitectura", "Ingeniería Petrolera"],
        "Ciencias de la Salud": ["Medicina", "Enfermería", "Odontología", "Bioquímica y Farmacia", "Fisioterapia y Kinesiología", "Nutrición y Dietética"],
        "Ciencias Sociales y Humanidades": ["Derecho", "Psicología", "Comunicación Social", "Trabajo Social", "Sociología", "Ciencias de la Educación", "Historia", "Turismo"],
        "Ciencias Económicas y Financieras": ["Administración de Empresas", "Contaduría Pública", "Ingeniería Comercial", "Economía", "Ingeniería Financiera"],
        "Ciencias Puras y Naturales": ["Biología", "Física", "Química", "Matemáticas", "Informática", "Ingeniería Ambiental"],
        "Artes y Diseño": ["Artes Plásticas", "Música", "Diseño Gráfico y Comunicación Visual", "Diseño de Modas"],
        "Ciencias Agrícolas": ["Ingeniería Agronómica", "Medicina Veterinaria y Zootecnia"],
        "Fuerzas de Seguridad y Defensa": ["Colegio Militar del Ejército", "Colegio Militar de Aviación", "Escuela Naval Militar", "Academia Nacional de Policías"]
    }

    print(" Servicios de IA: Pipeline Élite y todos los componentes cargados correctamente.")

except FileNotFoundError as e:
    print(f" ADVERTENCIA: No se encontró un archivo del modelo de IA: {e.filename}")
    modelo_areas = None

# =============================================================================
# FUNCIÓN PRINCIPAL DEL SERVICIO DE PREDICCIÓN
# =============================================================================

@transaction.atomic
def ejecutar_prediccion_y_guardar(estudiante_id: int):
    """
    Función de servicio final que:
    1. Obtiene las respuestas de un estudiante de la base de datos.
    2. Las procesa a través del pipeline de IA de dos etapas.
    3. Guarda las 3 mejores recomendaciones y las aptitudes en la base de datos.
    4. Devuelve el resultado.
    """
    # Verificación de que todos los modelos estén cargados antes de proceder
    if not all([modelo_areas, modelo_carreras, feature_encoders, le_area, le_carrera]):
        raise RuntimeError("Los modelos de IA del pipeline Élite no están completamente cargados.")

    # --- 1. OBTENCIÓN Y TRANSFORMACIÓN DE DATOS DESDE LA DB ---
    respuestas_qs = OpcionRespuesta.objects.filter(
        estudiante_id=estudiante_id).values('estudiante_id', 'pregunta_id', 'texto')
    
    if not respuestas_qs.exists():
        raise ValueError(f"No se encontraron respuestas para el estudiante {estudiante_id}.")

    respuestas_df_largo = pd.DataFrame.from_records(respuestas_qs)
    
    respuestas_df_ancho = respuestas_df_largo.pivot(
        index='estudiante_id', columns='pregunta_id', values='texto')
    respuestas_df_ancho.reset_index(drop=True, inplace=True)

    columnas_esperadas = [f'pregunta_{i}' for i in range(1, 824)]
    respuestas_df_ancho.rename(columns=lambda c: f"pregunta_{c}", inplace=True)
    respuestas_df_ancho = respuestas_df_ancho.reindex(columns=columnas_esperadas, fill_value='SIN_RESPUESTA')

    # ===================================================================
    # --- INICIO DEL BLOQUE DE PREDICCIÓN AVANZADO (PIPELINE ÉLITE) ---
    # ===================================================================
    
    # PASO A: Codificar respuestas de texto a números
    for col, le in feature_encoders.items():
        if col in respuestas_df_ancho.columns:
            valor = respuestas_df_ancho.loc[0, col]
            if valor in le.classes_:
                respuestas_df_ancho.loc[0, col] = le.transform([valor])[0]
            else:
                respuestas_df_ancho.loc[0, col] = -1  # Valor por defecto

    respuestas_df_ancho = respuestas_df_ancho.apply(pd.to_numeric, errors='coerce').fillna(0)

    # PASO B: Aplicar Ingeniería de Características para obtener "scores de aptitud"
    map_aptitud_a_preguntas = {
        'verbal': list(range(418, 465)) + list(range(568, 594)),
        'calculo': list(range(465, 505)),
        'logica_abstracta': list(range(505, 553)) + list(range(794, 824)),
        'mecanico': list(range(553, 568)) + list(range(794, 824)),
        'disciplina_organizacion': list(range(99, 183)) + list(range(232, 255)),
        'liderazgo_social': list(range(183, 232)) + list(range(255, 417))
    }
    scores_aptitud = pd.DataFrame(index=respuestas_df_ancho.index)
    for aptitud, ids_preguntas in map_aptitud_a_preguntas.items():
        columnas = [f'pregunta_{i}' for i in ids_preguntas]
        scores_aptitud[aptitud] = respuestas_df_ancho[columnas].mean(axis=1)

    #  NUEVO BLOQUE: convertir aptitudes a JSON
    aptitudes_resultado = []
    for aptitud in scores_aptitud.columns:
        valor = float(scores_aptitud.loc[0, aptitud])
        porcentaje = f"{valor * 100:.2f}%"
        aptitudes_resultado.append({
            "aptitud": aptitud.replace("_", " ").capitalize(),
            "porcentaje": porcentaje
        })

    # PASO C: Predecir el área principal con el modelo general
    pred_area_num = modelo_areas.predict(scores_aptitud)
    area_principal = le_area.inverse_transform(pred_area_num)[0]

    # PASO D: Obtener el ranking global de carreras con el modelo especialista
    probabilidades_carreras = modelo_carreras.predict_proba(scores_aptitud)[0]
    ranking_global = sorted(
        zip(le_carrera.classes_, probabilidades_carreras),
        key=lambda item: item[1],
        reverse=True
    )

    # PASO E: Filtrar el ranking para mostrar solo carreras del área principal
    carreras_del_area_predicha = carreras_bolivia.get(area_principal, [])
    recomendaciones_filtradas = [
        (carrera, prob) for carrera, prob in ranking_global if carrera in carreras_del_area_predicha
    ]
    
    # PASO F: Lógica de Fallback para garantizar siempre 3 recomendaciones
    recomendaciones_finales = recomendaciones_filtradas[:3]
    if len(recomendaciones_finales) < 3:
        carreras_ya_incluidas = [carrera for carrera, prob in recomendaciones_finales]
        for carrera, prob in ranking_global:
            if len(recomendaciones_finales) >= 3:
                break
            if carrera not in carreras_ya_incluidas:
                recomendaciones_finales.append((carrera, prob))

    # ===================================================================
    # --- FIN DEL BLOQUE DE PREDICCIÓN ---
    # ===================================================================

    # Formatear el resultado
    top_3_recomendaciones = []
    for carrera, prob in recomendaciones_finales:
        top_3_recomendaciones.append({
            "carrera": carrera,
            "probabilidad": f"{prob:.2%}"
        })

    # --- 3. GUARDADO EN BASE DE DATOS ---
    try:
        estudiante_obj = Estudiante.objects.get(pk=estudiante_id)
        
        obj, created = Carreras.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={'carreras': top_3_recomendaciones}
        )
        print(f"Recomendación {'creada' if created else 'actualizada'} para el estudiante {estudiante_id}.")

        #  GUARDADO DE APTITUDES EN JSON
        Aptitudes.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={'aptitudes': aptitudes_resultado}
        )
        print(f"Aptitudes guardadas para el estudiante {estudiante_id}.")

    except Estudiante.DoesNotExist:
        raise ValueError(f"El estudiante con ID {estudiante_id} no existe.")

    return top_3_recomendaciones



# from django.db import transaction
# import joblib
# import pandas as pd
# import numpy as np
# from pathlib import Path
# from django.conf import settings
# import unicodedata
# from .models.tests_model import OpcionRespuesta
# from .models.student_model import Estudiante
# from .models.majors_model import Carreras
# from .models.aptitudes_model import Aptitudes
# from .models.grades_model import Calificaciones

# # =============================================================================
# # 1. CARGA DE TODOS LOS COMPONENTES DEL SISTEMA DE IA ÉLITE
# # =============================================================================
# try:
#     MODELS_DIR = Path(settings.BASE_DIR) / "back_colegio" / "random forest"
#     modelo_areas = joblib.load(MODELS_DIR / "modelo_areas_elite.pkl")
#     modelo_carreras = joblib.load(MODELS_DIR / "modelo_carreras_elite.pkl")
#     feature_encoders = joblib.load(MODELS_DIR / "codificadores_features.pkl")
#     le_area = joblib.load(MODELS_DIR / "codificador_objetivo_area.pkl")
#     le_carrera = joblib.load(MODELS_DIR / "codificador_objetivo_carrera.pkl")
    
#     carreras_bolivia = {
#         "Ingeniería y Tecnología": ["Ingeniería Civil", "Ingeniería de Sistemas", "Ingeniería Industrial", 
#                                   "Ingeniería Mecánica", "Ingeniería Electrónica", "Ingeniería Química", 
#                                   "Arquitectura", "Ingeniería Petrolera"],
#         "Ciencias de la Salud": ["Medicina", "Enfermería", "Odontología", "Bioquímica y Farmacia", 
#                                "Fisioterapia y Kinesiología", "Nutrición y Dietética"],
#         "Ciencias Sociales y Humanidades": ["Derecho", "Psicología", "Comunicación Social", "Trabajo Social", 
#                                          "Sociología", "Ciencias de la Educación", "Historia", "Turismo"],
#         "Ciencias Económicas y Financieras": ["Administración de Empresas", "Contaduría Pública", 
#                                            "Ingeniería Comercial", "Economía", "Ingeniería Financiera"],
#         "Ciencias Puras y Naturales": ["Biología", "Física", "Química", "Matemáticas", "Informática", 
#                                     "Ingeniería Ambiental"],
#         "Artes y Diseño": ["Artes Plásticas", "Música", "Diseño Gráfico y Comunicación Visual", "Diseño de Modas"],
#         "Ciencias Agrícolas": ["Ingeniería Agronómica", "Medicina Veterinaria y Zootecnia"],
#         "Fuerzas de Seguridad y Defensa": ["Colegio Militar del Ejército", "Colegio Militar de Aviación", 
#                                         "Escuela Naval Militar", "Academia Nacional de Policías"]
#     }
#     print("✅ Servicios de IA: Pipeline Élite cargado correctamente.")
# except Exception as e:
#     print(f"❌ ERROR al cargar modelos: {str(e)}")
#     modelo_areas = None
#     modelo_carreras = None
#     feature_encoders = {}
#     le_area = None
#     le_carrera = None

# # =============================================================================
# # MAPEO DINÁMICO: PALABRAS CLAVE DE MATERIA → APTITUD
# # =============================================================================
# KEYWORDS_APTITUD = {
#     'verbal': {
#         'keywords': ['comunicacion', 'lenguaje', 'castellano', 'literatura', 'redaccion', 'lectura', 
#                     'ingles', 'idioma', 'oratoria'],
#         'peso': 0.30
#     },
#     'calculo': {
#         'keywords': ['matematica', 'fisica', 'quimica', 'calculo', 'algebra', 'geometria', 
#                     'estadistica', 'contabilidad', 'finanzas'],
#         'peso': 0.30
#     },
#     'logica_abstracta': {
#         'keywords': ['ciencias naturales', 'biologia', 'logica', 'filosofia', 'informatica', 
#                     'programacion', 'investigacion'],
#         'peso': 0.20
#     },
#     'mecanico': {
#         'keywords': ['tecnica', 'tecnologia', 'taller', 'dibujo', 'mecanica', 'electronica', 
#                     'robotica', 'electricidad'],
#         'peso': 0.20
#     },
#     'disciplina_organizacion': {
#         'keywords': ['ciencias sociales', 'sociales', 'valores', 'religion', 'etica', 'historia', 
#                     'civica', 'administracion'],
#         'peso': 0.20
#     },
#     'liderazgo_social': {
#         'keywords': ['educacion fisica', 'deportes', 'musical', 'musica', 'artes', 'psicologia', 
#                     'sociologia', 'liderazgo'],
#         'peso': 0.20
#     }
# }

# NOTA_MAXIMA = 100.0

# def _normalizar_nombre(nombre: str) -> str:
#     """Elimina tildes y normaliza texto para búsqueda robusta."""
#     if not nombre:
#         return ""
#     nombre = "".join(c for c in unicodedata.normalize('NFD', str(nombre)) if unicodedata.category(c) != 'Mn')
#     return nombre.lower().strip()

# def _detectar_aptitud_de_materia(nombre_materia: str) -> tuple:
#     nombre_lower = _normalizar_nombre(nombre_materia)
#     candidatos = []
#     for aptitud, config in KEYWORDS_APTITUD.items():
#         for keyword in config['keywords']:
#             kw_norm = _normalizar_nombre(keyword)
#             if kw_norm in nombre_lower:
#                 candidatos.append((len(kw_norm), kw_norm, aptitud, config['peso']))
#     if not candidatos:
#         return None, 0.0
#     candidatos.sort(key=lambda x: x[0], reverse=True)
#     return candidatos[0][2], candidatos[0][3]

# def _calcular_ajuste_por_notas(estudiante_id: int) -> dict:
#     """MEJORADO: Búsqueda robusta de calificaciones con debug"""
#     try:
#         print(f"🔍 Buscando calificaciones para estudiante_id: {estudiante_id}")
#         calificaciones = Calificaciones.objects.filter(estudiante_id=estudiante_id).select_related('materia')
#         print(f"📊 Encontradas {calificaciones.count()} calificaciones")
        
#         if not calificaciones.exists():
#             print("⚠️ No se encontraron calificaciones para este estudiante")
#             return {}
            
#         acumulador = {}
#         for calificacion in calificaciones:
#             try:
#                 # MEJORADO: Manejo robusto del nombre de materia
#                 nombre_materia = getattr(calificacion.materia, 'nombre', None)
#                 if not nombre_materia:
#                     print(f"⚠️ Materia sin nombre: {calificacion.materia}")
#                     continue
                    
#                 aptitud, peso = _detectar_aptitud_de_materia(nombre_materia)
#                 if aptitud is None:
#                     print(f"⚠️ No se detectó aptitud para materia: {nombre_materia}")
#                     continue
                    
#                 # MEJORADO: Manejo robusto del promedio
#                 promedio = getattr(calificacion, 'promedio', 0)
#                 if promedio is None:
#                     promedio = 0
                    
#                 nota_normalizada = min(max(promedio / NOTA_MAXIMA, 0), 1)  # Clamp entre 0-1
                
#                 if aptitud not in acumulador:
#                     acumulador[aptitud] = {'suma': 0.0, 'count': 0, 'peso': peso}
#                 acumulador[aptitud]['suma'] += nota_normalizada
#                 acumulador[aptitud]['count'] += 1
                
#             except Exception as e:
#                 print(f"❌ Error procesando calificación {calificacion.id}: {str(e)}")
#                 continue
        
#         resultado = {apt: {'promedio': d['suma']/d['count'], 'peso': d['peso']} 
#                     for apt, d in acumulador.items()}
#         print(f"✅ Ajuste por notas calculado: {resultado}")
#         return resultado
        
#     except Exception as e:
#         print(f"❌ Error en _calcular_ajuste_por_notas: {str(e)}")
#         return {}

# def _aplicar_ajuste_notas_a_scores(scores_aptitud: pd.DataFrame, ajuste_notas: dict) -> pd.DataFrame:
#     scores_ajustados = scores_aptitud.copy()
#     for aptitud, datos in ajuste_notas.items():
#         if aptitud in scores_ajustados.columns:
#             score_original = float(scores_aptitud.loc[0, aptitud])
#             promedio_nota = datos['promedio']
#             peso = datos['peso']
#             score_final = (score_original * (1 - peso)) + (promedio_nota * peso)
#             scores_ajustados.loc[0, aptitud] = score_final
#             print(f"📈 {aptitud}: {score_original:.3f} → {score_final:.3f} (ajuste: {promedio_nota:.3f})")
#     return scores_ajustados

# # =============================================================================
# # FUNCIÓN PRINCIPAL DEL SERVICIO DE PREDICCIÓN
# # =============================================================================
# @transaction.atomic
# def ejecutar_prediccion_y_guardar(estudiante_id: int):
#     """
#     MEJORADO: Función principal con manejo robusto de errores y debug completo
#     """
#     print(f"🚀 Iniciando predicción para estudiante_id: {estudiante_id}")
    
#     # Verificación inicial de modelos
#     if not all([modelo_areas, modelo_carreras, feature_encoders, le_area, le_carrera]):
#         raise RuntimeError("Los modelos de IA no están cargados. Verifique los archivos .pkl")
    
#     # --- 0. VERIFICACIÓN Y OBTENCIÓN DEL ESTUDIANTE ---
#     try:
#         estudiante_obj = Estudiante.objects.get(pk=estudiante_id)
#         print(f"✅ Estudiante encontrado: {estudiante_obj}")
#     except Estudiante.DoesNotExist:
#         print(f"❌ Estudiante con ID {estudiante_id} NO EXISTE en la base de datos")
#         raise ValueError(f"El estudiante con ID {estudiante_id} no existe.")
    
#     # --- 1. OBTENCIÓN DE RESPUESTAS (ROBUSTO) ---
#     try:
#         print("🔍 Buscando respuestas del test...")
#         respuestas_qs = OpcionRespuesta.objects.filter(estudiante_id=estudiante_id)
#         print(f"📊 Encontradas {respuestas_qs.count()} respuestas")
        
#         if not respuestas_qs.exists():
#             print(f"⚠️ ADVERTENCIA: El estudiante {estudiante_id} no tiene respuestas")
#             # Continuar con scores por defecto en lugar de fallar
#             respuestas_df_ancho = pd.DataFrame()
#         else:
#             datos_estudiante = {f'pregunta_{r.pregunta_id}': r.texto for r in respuestas_qs}
#             respuestas_df_ancho = pd.DataFrame([datos_estudiante])
            
#             # Garantizar todas las columnas esperadas
#             columnas_esperadas = [f'pregunta_{i}' for i in range(1, 824)]
#             respuestas_df_ancho = respuestas_df_ancho.reindex(columns=columnas_esperadas, fill_value='SIN_RESPUESTA')
            
#     except Exception as e:
#         print(f"❌ Error obteniendo respuestas: {str(e)}")
#         respuestas_df_ancho = pd.DataFrame()
    
#     # --- PASO A: Codificación de texto (ROBUSTO) ---
#     try:
#         if not respuestas_df_ancho.empty:
#             for col, le in feature_encoders.items():
#                 if col in respuestas_df_ancho.columns:
#                     valor = str(respuestas_df_ancho.loc[0, col])
#                     if valor in le.classes_:
#                         respuestas_df_ancho.loc[0, col] = le.transform([valor])[0]
#                     else:
#                         respuestas_df_ancho.loc[0, col] = -1
#             respuestas_df_ancho = respuestas_df_ancho.apply(pd.to_numeric, errors='coerce').fillna(0)
#         else:
#             # DataFrame vacío: crear con ceros
#             columnas_esperadas = [f'pregunta_{i}' for i in range(1, 824)]
#             respuestas_df_ancho = pd.DataFrame(0, index=[0], columns=columnas_esperadas)
#         print("✅ Codificación completada")
#     except Exception as e:
#         print(f"❌ Error en codificación: {str(e)}")
#         raise
    
#     # --- PASO B: Calcular scores de aptitud ---
#     map_aptitud_a_preguntas = {
#         'verbal': list(range(418, 465)) + list(range(568, 594)),
#         'calculo': list(range(465, 505)),
#         'logica_abstracta': list(range(505, 553)) + list(range(794, 824)),
#         'mecanico': list(range(553, 568)) + list(range(794, 824)),
#         'disciplina_organizacion': list(range(99, 183)) + list(range(232, 255)),
#         'liderazgo_social': list(range(183, 232)) + list(range(255, 417))
#     }
    
#     scores_aptitud = pd.DataFrame(index=[0])
#     for aptitud, ids_preguntas in map_aptitud_a_preguntas.items():
#         columnas = [f'pregunta_{i}' for i in ids_preguntas if f'pregunta_{i}' in respuestas_df_ancho.columns]
#         if columnas:
#             scores_aptitud[aptitud] = respuestas_df_ancho[columnas].mean(axis=1).fillna(0)
#         else:
#             scores_aptitud[aptitud] = 0
#     print(f"📊 Scores de aptitud calculados: {scores_aptitud.to_dict()}")
    
#     # --- PASO B2: Ajustar con calificaciones reales (MEJORADO) ---
#     ajuste_notas = _calcular_ajuste_por_notas(estudiante_id)
#     if ajuste_notas:
#         scores_aptitud = _aplicar_ajuste_notas_a_scores(scores_aptitud, ajuste_notas)
    
#     # --- PASO B3: Preparar Aptitudes para JSON ---
#     aptitudes_resultado = [
#         {"aptitud": apt.replace("_", " ").title(), 
#          "porcentaje": f"{float(scores_aptitud.loc[0, apt]) * 100:.2f}%"} 
#         for apt in scores_aptitud.columns
#     ]
#     print(f"✅ Aptitudes finales: {aptitudes_resultado}")
    
#     # --- PASO C: Predicciones de IA ---
#     try:
#         pred_area_num = modelo_areas.predict(scores_aptitud)
#         area_principal = le_area.inverse_transform(pred_area_num)[0]
        
#         probabilidades_carreras = modelo_carreras.predict_proba(scores_aptitud)[0]
#         ranking_global = sorted(
#             zip(le_carrera.classes_, probabilidades_carreras),
#             key=lambda item: item[1],
#             reverse=True
#         )
#         print(f"🌟 Área principal predicha: {area_principal}")
#         print(f"📈 Top 5 carreras predichas: {ranking_global[:5]}")
        
#     except Exception as e:
#         print(f"❌ Error en predicción de IA: {str(e)}")
#         raise
    
#     # --- PASO D: Filtrado y Garantía de Top 3 ---
#     carreras_del_area = carreras_bolivia.get(area_principal, [])
#     recomendaciones_finales = [
#         {"carrera": c, "probabilidad": f"{p:.2%}"} 
#         for c, p in ranking_global if c in carreras_del_area
#     ][:3]
    
#     # Rellenar si es necesario
#     if len(recomendaciones_finales) < 3:
#         ya_incluidas = [r["carrera"] for r in recomendaciones_finales]
#         for carrera, prob in ranking_global:
#             if len(recomendaciones_finales) >= 3:
#                 break
#             if carrera not in ya_incluidas:
#                 recomendaciones_finales.append({"carrera": carrera, "probabilidad": f"{prob:.2%}"})
    
#     print(f"✅ Recomendaciones finales: {recomendaciones_finales}")
    
#     # --- 3. GUARDADO FINAL EN BASE DE DATOS ---
#     try:
#         # Guardar Carreras
#         Carreras.objects.update_or_create(
#             estudiante=estudiante_obj,
#             defaults={'carreras': recomendaciones_finales}
#         )
        
#         # Guardar Aptitudes
#         Aptitudes.objects.update_or_create(
#             estudiante=estudiante_obj,
#             defaults={'aptitudes': aptitudes_resultado}
#         )
        
#         print(f"✅ PROCESO COMPLETADO EXITOSAMENTE para Estudiante ID: {estudiante_id}")
#         print(f"💾 Datos guardados correctamente en la base de datos")
        
#     except Exception as e:
#         print(f"❌ Error guardando en BD: {str(e)}")
#         raise
    
#     return {
#         'aptitudes': aptitudes_resultado,
#         'area_principal': area_principal,
#         'recomendaciones': recomendaciones_finales,
#         'ajuste_notas': ajuste_notas
#     }


    """
    Pipeline completo v2.0 con temperature scaling:
      1. Obtener respuestas del test
      2. Codificar + Feature Engineering
      3. Ajustar con calificaciones escolares
      4. Predecir área con stacking ensemble (+ temperature scaling)
      5. Predecir carreras con modelo jerárquico (+ temperature scaling)
      6. Normalizar probabilidades para display (clamp suave al top-3)
      7. Detectar perfil ambiguo por entropía
      8. Guardar en BD y retornar resultado
    """
    print(f"🚀 Iniciando predicción v2.0 para estudiante_id: {estudiante_id}")

    if not MODELOS_CARGADOS:
        raise RuntimeError("Los modelos de IA no están cargados. Verifique los archivos .pkl en ./modelos/")

    # ── 0. Obtener estudiante ─────────────────────────────────────────────────
    try:
        estudiante_obj = Estudiante.objects.get(pk=estudiante_id)
        print(f"✅ Estudiante: {estudiante_obj}")
    except Estudiante.DoesNotExist:
        raise ValueError(f"El estudiante con ID {estudiante_id} no existe.")

    # ── 1. Obtener respuestas del test ────────────────────────────────────────
    try:
        respuestas_qs     = OpcionRespuesta.objects.filter(estudiante_id=estudiante_id)
        columnas_esperadas = [f"pregunta_{i}" for i in range(1, 824)]
        print(f"📊 Respuestas encontradas: {respuestas_qs.count()}")

        if respuestas_qs.exists():
            datos = {f"pregunta_{r.pregunta_id}": r.texto for r in respuestas_qs}
            X_raw = pd.DataFrame([datos]).reindex(
                columns=columnas_esperadas, fill_value="SIN_RESPUESTA"
            )
        else:
            print("⚠️ Sin respuestas — se usarán ceros como base")
            X_raw = pd.DataFrame(0, index=[0], columns=columnas_esperadas)

    except Exception as e:
        print(f"❌ Error obteniendo respuestas: {e}")
        raise

    # ── 2. Codificar texto → numérico ─────────────────────────────────────────
    try:
        for col, le in feature_encoders.items():
            if col in X_raw.columns:
                valor = str(X_raw.loc[0, col])
                X_raw.loc[0, col] = (
                    le.transform([valor])[0] if valor in le.classes_ else -1
                )
        X_raw = X_raw.apply(pd.to_numeric, errors='coerce').fillna(0)
        print("✅ Codificación completada")
    except Exception as e:
        print(f"❌ Error en codificación: {e}")
        raise

    # ── 3. Ajuste por calificaciones escolares ────────────────────────────────
    ajuste_notas = _calcular_ajuste_por_notas(estudiante_id)
    if ajuste_notas:
        X_raw = _aplicar_ajuste_notas(X_raw, ajuste_notas)

    # ── 4. Feature Engineering ────────────────────────────────────────────────
    X_feat_arr = _aplicar_feature_engineering(X_raw)
    print(f"✅ Feature engineering: {X_feat_arr.shape[1]} features generadas")

    # ── 5. Predicción de ÁREAS con stacking + temperature scaling ─────────────
    try:
        proba_areas, _ = _predecir_areas_stacking(X_feat_arr)
    except Exception as e:
        print(f"❌ Error en predicción de áreas: {e}")
        raise

    # Entropía se calcula sobre las probabilidades suavizadas (más representativo)
    entropia_val  = float(_calcular_entropia(proba_areas.reshape(1, -1))[0])
    es_ambiguo    = entropia_val > ENTROPIA_UMBRAL

    indices_top   = np.argsort(proba_areas)[::-1]
    area_principal = le_area.classes_[indices_top[0]]

    top_areas = [
        {
            "area":         le_area.classes_[i],
            "probabilidad": f"{proba_areas[i] * 100:.1f}%",
            "confianza":    round(float(proba_areas[i]), 4),
        }
        for i in indices_top[:TOP_K]
    ]
    print(f"🌟 Área principal: {area_principal} ({proba_areas[indices_top[0]] * 100:.1f}%)")
    print(f"🔀 Perfil ambiguo: {es_ambiguo} (entropía={entropia_val:.3f})")

    # ── 6. Predicción de CARRERAS + temperature scaling ───────────────────────
    try:
        ranking_carreras = _predecir_carreras_stacking(area_principal, X_feat_arr)
    except Exception as e:
        print(f"❌ Error en predicción de carreras: {e}")
        ranking_carreras = []

    # Filtrar por carreras del área y tomar top-K
    carreras_del_area = set(carreras_bolivia.get(area_principal, []))
    candidatas        = [r for r in ranking_carreras if r["carrera"] in carreras_del_area][:TOP_K]

    # Rellenar hasta TOP_K si hay pocas del área
    if len(candidatas) < TOP_K:
        ya_incluidas = {r["carrera"] for r in candidatas}
        for r in ranking_carreras:
            if len(candidatas) >= TOP_K:
                break
            if r["carrera"] not in ya_incluidas:
                candidatas.append(r)
                ya_incluidas.add(r["carrera"])

    # ── Normalizar el top-3 para display (clamp suave) ────────────────────────
    # Extraer probabilidades del top-3, normalizarlas y re-asignar
    proba_top3 = np.array([r["probabilidad"] for r in candidatas])

    if proba_top3.sum() > 0:
        proba_top3_norm = proba_top3 / proba_top3.sum()           # renormalizar al 100%
        proba_display   = _normalizar_para_display(proba_top3_norm)  # clamp suave
    else:
        # Distribución uniforme si todo es cero
        proba_display = np.full(len(candidatas), 100.0 / max(len(candidatas), 1))

    recomendaciones = [
        {
            "carrera":      r["carrera"],
            # Probabilidad amigable: renormalizada + clampeada al top-3
            "probabilidad": f"{proba_display[idx]:.1f}%",
        }
        for idx, r in enumerate(candidatas)
    ]

    print(f"✅ Recomendaciones: {recomendaciones}")

    # ── 7. Calcular aptitudes para el reporte ─────────────────────────────────
    aptitudes_resultado = []
    for aptitud, ids in MAP_APTITUD_PREGUNTAS.items():
        cols  = [f"pregunta_{i}" for i in ids if f"pregunta_{i}" in X_raw.columns]
        score = float(X_raw[cols].mean(axis=1).iloc[0]) if cols else 0.0
        aptitudes_resultado.append({
            "aptitud":    aptitud.replace("_", " ").title(),
            "porcentaje": f"{score * 100:.2f}%",
            "score":      round(score, 4),
        })
    print(f"✅ Aptitudes: {aptitudes_resultado}")

    # ── 8. Guardar en base de datos ───────────────────────────────────────────
    try:
        Carreras.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={"carreras": recomendaciones}
        )
        Aptitudes.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={"aptitudes": aptitudes_resultado}
        )
        print(f"💾 Guardado en BD para estudiante {estudiante_id}")
    except Exception as e:
        print(f"❌ Error guardando en BD: {e}")
        raise

    # ── 9. Retornar resultado completo ────────────────────────────────────────
    return {
        "aptitudes":       aptitudes_resultado,
        "area_principal":  area_principal,
        "top_areas":       top_areas,
        "recomendaciones": recomendaciones,
        "perfil_ambiguo":  es_ambiguo,
        "entropia":        round(entropia_val, 3),
        "ajuste_notas":    ajuste_notas,
        "nota_perfil": (
            "Perfil claro con aptitudes bien definidas."
            if not es_ambiguo
            else "Perfil con múltiples aptitudes. Se recomienda orientación vocacional adicional."
        ),
    }


