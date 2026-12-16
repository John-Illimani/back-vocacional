from django.db import transaction
import joblib
import pandas as pd
import numpy as np
from pathlib import Path
from django.conf import settings
import unicodedata
from .models.tests_model import OpcionRespuesta
from .models.student_model import Estudiante
from .models.majors_model import Carreras
from .models.aptitudes_model import Aptitudes
from .models.grades_model import Calificaciones

#carga de los modelos de Random forest
try:
    MODELS_DIR = Path(settings.BASE_DIR) / "modelos"

    meta_modelo_areas = joblib.load(MODELS_DIR / "meta_modelo_areas.pkl")
    bases_areas = joblib.load(MODELS_DIR / "bases_areas.pkl")
    scaler_meta_areas = joblib.load(MODELS_DIR / "scaler_meta_areas.pkl")
    le_area = joblib.load(MODELS_DIR / "encoder_areas.pkl")
    feature_encoders = joblib.load(MODELS_DIR / "encoders_features.pkl")
    modelos_por_area = joblib.load(MODELS_DIR / "modelos_carrera_por_area.pkl")

    try:
        shap_explainer = joblib.load(MODELS_DIR / "shap_explainer_areas.pkl")
    except Exception:
        shap_explainer = None

    carreras_bolivia = {
        "Ingeniería y Tecnología": [
            "Ingeniería Civil", "Ingeniería de Sistemas", "Ingeniería Industrial",
            "Ingeniería Mecánica", "Ingeniería Electrónica", "Ingeniería Química",
            "Arquitectura", "Ingeniería Petrolera"
        ],
        "Ciencias de la Salud": [
            "Medicina", "Enfermería", "Odontología", "Bioquímica y Farmacia",
            "Fisioterapia y Kinesiología", "Nutrición y Dietética"
        ],
        "Ciencias Sociales y Humanidades": [
            "Derecho", "Psicología", "Comunicación Social", "Trabajo Social",
            "Sociología", "Ciencias de la Educación", "Historia", "Turismo"
        ],
        "Ciencias Económicas y Financieras": [
            "Administración de Empresas", "Contaduría Pública",
            "Ingeniería Comercial", "Economía", "Ingeniería Financiera"
        ],
        "Ciencias Puras y Naturales": [
            "Biología", "Física", "Química", "Matemáticas",
            "Informática", "Ingeniería Ambiental"
        ],
        "Artes y Diseño": [
            "Artes Plásticas", "Música",
            "Diseño Gráfico y Comunicación Visual", "Diseño de Modas"
        ],
        "Ciencias Agrícolas": [
            "Ingeniería Agronómica", "Medicina Veterinaria y Zootecnia"
        ],
        "Fuerzas de Seguridad y Defensa": [
            "Colegio Militar del Ejército", "Colegio Militar de Aviación",
            "Escuela Naval Militar", "Academia Nacional de Policías"
        ],
    }

    MODELOS_CARGADOS = True
    print(" Servicios de IA: Pipeline Élite v2.0 (Stacking Ensemble) cargado correctamente.")

except Exception as e:
    print(f" ERROR al cargar modelos: {str(e)}")
    meta_modelo_areas = None
    bases_areas = None
    scaler_meta_areas = None
    le_area = None
    feature_encoders = {}
    modelos_por_area = {}
    shap_explainer = None
    MODELOS_CARGADOS = False


#mapeo de las aptitud y rango de las preguntas
MAP_APTITUD_PREGUNTAS = {
    "verbal":                  list(range(418, 465)) + list(range(568, 594)),
    "calculo":                 list(range(465, 505)),
    "logica_abstracta":        list(range(505, 553)) + list(range(794, 824)),
    "mecanico":                list(range(553, 568)) + list(range(794, 824)),
    "disciplina_organizacion": list(range(99,  183)) + list(range(232, 255)),
    "liderazgo_social":        list(range(183, 232)) + list(range(255, 418)),
}

ENTROPIA_UMBRAL = 1.2
TOP_K = 3


TEMPERATURE_AREAS = 3.0  
TEMPERATURE_CARRERAS = 4.0


PROB_MIN_DISPLAY = 5.0   
PROB_MAX_DISPLAY = 85.0  

#nombres de las materias creadas con todas sus variantes
KEYWORDS_APTITUD = {
    'verbal': {
        'keywords': ['comunicacion', 'lenguaje', 'castellano', 'literatura',
                     'redaccion', 'lectura', 'ingles', 'idioma', 'oratoria'],
        'peso': 0.30
    },
    'calculo': {
        'keywords': ['matematica', 'fisica', 'quimica', 'calculo', 'algebra',
                     'geometria', 'estadistica', 'contabilidad', 'finanzas'],
        'peso': 0.30
    },
    'logica_abstracta': {
        'keywords': ['ciencias naturales', 'biologia', 'logica', 'filosofia',
                     'informatica', 'programacion', 'investigacion'],
        'peso': 0.20
    },
    'mecanico': {
        'keywords': ['tecnica', 'tecnologia', 'taller', 'dibujo', 'mecanica',
                     'electronica', 'robotica', 'electricidad'],
        'peso': 0.20
    },
    'disciplina_organizacion': {
        'keywords': ['ciencias sociales', 'sociales', 'valores', 'religion',
                     'etica', 'historia', 'civica', 'administracion'],
        'peso': 0.20
    },
    'liderazgo_social': {
        'keywords': ['educacion fisica', 'deportes', 'musical', 'musica',
                     'artes', 'psicologia', 'sociologia', 'liderazgo'],
        'peso': 0.20
    },
}

NOTA_MAXIMA = 100.0

#ciertas utilidades que manejare
def _normalizar_nombre(nombre: str) -> str:
    if not nombre:
        return ""
    nombre = "".join(
        c for c in unicodedata.normalize('NFD', str(nombre))
        if unicodedata.category(c) != 'Mn'
    )
    return nombre.lower().strip()

def _detectar_aptitud_de_materia(nombre_materia: str) -> tuple:
    nombre_lower = _normalizar_nombre(nombre_materia)
    candidatos = []
    for aptitud, config in KEYWORDS_APTITUD.items():
        for keyword in config['keywords']:
            kw_norm = _normalizar_nombre(keyword)
            if kw_norm in nombre_lower:
                candidatos.append(
                    (len(kw_norm), kw_norm, aptitud, config['peso']))
    if not candidatos:
        return None, 0.0
    candidatos.sort(key=lambda x: x[0], reverse=True)
    return candidatos[0][2], candidatos[0][3]

def _calcular_entropia(proba_matrix: np.ndarray) -> np.ndarray:
    
    p = np.clip(proba_matrix, 1e-10, 1)
    return -np.sum(p * np.log(p), axis=1)


def _aplicar_temperature_scaling(proba: np.ndarray, temperature: float) -> np.ndarray:
   
    if temperature <= 0:
        raise ValueError("La temperatura debe ser un valor positivo.")
    if temperature == 1.0:
        return proba

    proba = np.clip(proba, 1e-10, 1.0)
    
    logits = np.log(proba)
    logits_scaled = logits / temperature      
    logits_scaled -= logits_scaled.max()     
    exp_logits = np.exp(logits_scaled)
    return exp_logits / exp_logits.sum()


def _normalizar_para_display(proba: np.ndarray,
                             p_min: float = PROB_MIN_DISPLAY,
                             p_max: float = PROB_MAX_DISPLAY) -> np.ndarray:
    
    p_pct = proba * 100.0
    p_clamped = np.clip(p_pct, p_min, p_max)
    total = p_clamped.sum()
    if total == 0:
        return p_clamped
    return p_clamped / total * 100.0



def _aplicar_feature_engineering(X_raw: pd.DataFrame) -> np.ndarray:
   
    X_feat = pd.DataFrame(index=X_raw.index)

   
    aptitud_medias = {}
    for aptitud, ids in MAP_APTITUD_PREGUNTAS.items():
        cols = [
            f"pregunta_{i}" for i in ids if f"pregunta_{i}" in X_raw.columns]
        if not cols:
            for sufijo in ["mean", "std", "max", "min", "range", "skew", "q75", "consistency"]:
                X_feat[f"{aptitud}_{sufijo}"] = 0
            aptitud_medias[aptitud] = pd.Series([0], index=X_raw.index)
            continue



        bloque = X_raw[cols]
        X_feat[f"{aptitud}_mean"] = bloque.mean(axis=1)
        X_feat[f"{aptitud}_std"] = bloque.std(axis=1).fillna(0)
        X_feat[f"{aptitud}_max"] = bloque.max(axis=1)
        X_feat[f"{aptitud}_min"] = bloque.min(axis=1)




        X_feat[f"{aptitud}_range"] = X_feat[f"{aptitud}_max"] - \
            X_feat[f"{aptitud}_min"]
        X_feat[f"{aptitud}_skew"] = bloque.skew(axis=1).fillna(0)
        X_feat[f"{aptitud}_q75"] = bloque.quantile(0.75, axis=1)
        X_feat[f"{aptitud}_consistency"] = (
            bloque >= bloque.quantile(0.75, axis=1).values[:, None]
        ).mean(axis=1)
        aptitud_medias[aptitud] = X_feat[f"{aptitud}_mean"]

    
    aptitudes = list(MAP_APTITUD_PREGUNTAS.keys())
    for i in range(len(aptitudes)):
        for j in range(i + 1, len(aptitudes)):
            a1, a2 = aptitudes[i], aptitudes[j]
            if f"{a1}_mean" in X_feat.columns and f"{a2}_mean" in X_feat.columns:
                denom = X_feat[f"{a2}_mean"].replace(0, 1e-6)
                X_feat[f"ratio_{a1}_vs_{a2}"] = X_feat[f"{a1}_mean"] / denom

    
    media_cols = [
        f"{a}_mean" for a in aptitudes if f"{a}_mean" in X_feat.columns]
    aptitud_matrix = X_feat[media_cols]

    X_feat["aptitud_dominante_valor"] = aptitud_matrix.max(axis=1)
    X_feat["aptitud_debil_valor"] = aptitud_matrix.min(axis=1)
    X_feat["brecha_dominante_debil"] = (
        X_feat["aptitud_dominante_valor"] - X_feat["aptitud_debil_valor"]
    )
    X_feat["rango_aptitudes"] = aptitud_matrix.std(axis=1)
    X_feat["suma_aptitudes"] = aptitud_matrix.sum(axis=1)

    rank_matrix = aptitud_matrix.rank(axis=1, ascending=False)
    for col in rank_matrix.columns:
        X_feat[f"rank_{col}"] = rank_matrix[col]

    
    if "verbal_mean" in X_feat.columns and "liderazgo_social_mean" in X_feat.columns:
        X_feat["inter_verbal_liderazgo"] = (
            X_feat["verbal_mean"] * X_feat["liderazgo_social_mean"]
        )
    if "calculo_mean" in X_feat.columns and "logica_abstracta_mean" in X_feat.columns:
        X_feat["inter_calculo_logica"] = (
            X_feat["calculo_mean"] * X_feat["logica_abstracta_mean"]
        )
    if "mecanico_mean" in X_feat.columns and "logica_abstracta_mean" in X_feat.columns:
        X_feat["inter_mecanico_logica"] = (
            X_feat["mecanico_mean"] * X_feat["logica_abstracta_mean"]
        )
    if "disciplina_organizacion_mean" in X_feat.columns and "liderazgo_social_mean" in X_feat.columns:
        X_feat["inter_disciplina_liderazgo"] = (
            X_feat["disciplina_organizacion_mean"] *
            X_feat["liderazgo_social_mean"]
        )

    
    stem_cols = [c for c in ["calculo_mean", "logica_abstracta_mean", "mecanico_mean"]
                 if c in X_feat.columns]
    hum_cols = [c for c in ["verbal_mean", "liderazgo_social_mean",
                            "disciplina_organizacion_mean"] if c in X_feat.columns]
    if stem_cols:
        X_feat["perfil_stem"] = X_feat[stem_cols].mean(axis=1)
    if hum_cols:
        X_feat["perfil_humanista"] = X_feat[hum_cols].mean(axis=1)
    if stem_cols and hum_cols:
        X_feat["ratio_stem_hum"] = (
            X_feat["perfil_stem"] / (X_feat["perfil_humanista"] + 1e-6)
        )

    X_feat = X_feat.fillna(0).replace([np.inf, -np.inf], 0)
    return X_feat.values.astype(np.float32)

#prediccion
def _predecir_areas_stacking(X_feat_arr: np.ndarray) -> tuple:
    
    n_clases = len(le_area.classes_)
    n_modelos = len(bases_areas)
    meta_inf = np.zeros((1, n_modelos * n_clases))

    for m_idx, (nombre, modelo) in enumerate(bases_areas.items()):
        p = modelo.predict_proba(X_feat_arr)
        meta_inf[:, m_idx * n_clases:(m_idx + 1) * n_clases] = p

    meta_inf_s = scaler_meta_areas.transform(meta_inf)
    proba_raw = meta_modelo_areas.predict_proba(meta_inf_s)[0]

    
    proba_suavizada = _aplicar_temperature_scaling(
        proba_raw, TEMPERATURE_AREAS)
    print(
        f"Áreas (antes T): max={proba_raw.max():.3f} min={proba_raw.min():.3f}")
    print(
        f"Áreas (tras T={TEMPERATURE_AREAS}): max={proba_suavizada.max():.3f} min={proba_suavizada.min():.3f}")

    return proba_suavizada, meta_inf_s


def _predecir_carreras_stacking(area: str, X_feat_arr: np.ndarray) -> list:
  
    if area not in modelos_por_area:
        return []

    info = modelos_por_area[area]
    le_c = info["encoder"]

    if info["tipo"] == "stacking":
        n_c = len(le_c.classes_)
        meta_c = np.zeros((1, len(info["bases"]) * n_c))
        for m_i, (nm, mo) in enumerate(info["bases"].items()):
            p =mo.predict_proba(X_feat_arr)
            meta_c[:, m_i * n_c:(m_i + 1) * n_c] = p
        meta_c_s = info["scaler"].transform(meta_c)
        proba_raw = info["meta"].predict_proba(meta_c_s)[0]
    else:
        proba_raw = info["modelo"].predict_proba(X_feat_arr)[0]

    #Aplicar temperature scaling 
    proba_suavizada = _aplicar_temperature_scaling(
        proba_raw, TEMPERATURE_CARRERAS)
    print(
        f"Carreras (antes T): max={proba_raw.max():.3f} min={proba_raw.min():.3f}")
    print(
        f"Carreras (tras T={TEMPERATURE_CARRERAS}): max={proba_suavizada.max():.3f} min={proba_suavizada.min():.3f}")

    ranking = sorted(
        zip(le_c.classes_, proba_suavizada),
        key=lambda x: x[1],
        reverse=True,
    )
    return [{"carrera": c, "probabilidad": float(p)} for c, p in ranking]


#ajustes por las calificaciones escolares
def _calcular_ajuste_por_notas(estudiante_id: int) -> dict:
    try:
        print(f" Buscando calificaciones para estudiante_id: {estudiante_id}")
        calificaciones = Calificaciones.objects.filter(
            estudiante_id=estudiante_id
        ).select_related('materia')
        print(f" Encontradas {calificaciones.count()} calificaciones")

        if not calificaciones.exists():
            print(" Sin calificaciones para este estudiante")
            return {}

        acumulador = {}
        for cal in calificaciones:
            try:
                nombre_materia = getattr(cal.materia, 'nombre', None)
                if not nombre_materia:
                    continue
                aptitud, peso = _detectar_aptitud_de_materia(nombre_materia)
                if aptitud is None:
                    continue
                promedio = getattr(cal, 'promedio', 0) or 0
                nota_norm = min(max(float(promedio) / NOTA_MAXIMA, 0.0), 1.0)

                if aptitud not in acumulador:
                    acumulador[aptitud] = {
                        'suma': 0.0, 'count': 0, 'peso': peso}
                acumulador[aptitud]['suma'] += nota_norm
                acumulador[aptitud]['count'] += 1
            except Exception as e:
                print(f" Error en calificación {cal.id}: {e}")

        resultado = {
            apt: {'promedio': d['suma'] / d['count'], 'peso': d['peso']}
            for apt, d in acumulador.items()
        }
        print(f"Ajuste por notas: {resultado}")
        return resultado

    except Exception as e:
        print(f"Error en _calcular_ajuste_por_notas: {e}")
        return {}


def _aplicar_ajuste_notas(X_raw: pd.DataFrame, ajuste_notas: dict) -> pd.DataFrame:
   
    X_ajustado = X_raw.copy()
    for aptitud, datos in ajuste_notas.items():
        ids_preguntas = MAP_APTITUD_PREGUNTAS.get(aptitud, [])
        cols = [
            f"pregunta_{i}" for i in ids_preguntas if f"pregunta_{i}" in X_ajustado.columns]
        if not cols:
            continue
        score_original = float(X_ajustado[cols].mean(axis=1).iloc[0])
        promedio_nota = datos['promedio']
        peso = datos['peso']
        score_final = score_original * (1 - peso) + promedio_nota * peso
        factor = score_final / (score_original + 1e-9)
        X_ajustado[cols] = X_ajustado[cols] * factor
        print(
            f" {aptitud}: media {score_original:.3f} → {score_final:.3f} (factor {factor:.3f})")
    return X_ajustado

#se ejecuta la prediccion y se guarda
@transaction.atomic
def ejecutar_prediccion_y_guardar(estudiante_id: int) -> dict:
    print(f" Iniciando predicción v2.0 para estudiante_id: {estudiante_id}")

    if not MODELOS_CARGADOS:
        raise RuntimeError(
            "Los modelos de IA no están cargados")

  
    try:
        estudiante_obj = Estudiante.objects.get(pk=estudiante_id)
        print(f" Estudiante: {estudiante_obj}")
    except Estudiante.DoesNotExist:
        raise ValueError(f"El estudiante con ID {estudiante_id} no existe.")

    
    try:
        respuestas_qs = OpcionRespuesta.objects.filter(
            estudiante_id=estudiante_id)
        columnas_esperadas = [f"pregunta_{i}" for i in range(1, 824)]
        print(f" Respuestas encontradas: {respuestas_qs.count()}")

        if respuestas_qs.exists():
            datos = {f"pregunta_{r.pregunta_id}": r.texto for r in respuestas_qs}
            X_raw = pd.DataFrame([datos]).reindex(
                columns=columnas_esperadas, fill_value="SIN_RESPUESTA"
            )
        else:
            print(" Sin respuestas — se usarán ceros como base")
            X_raw = pd.DataFrame(0, index=[0], columns=columnas_esperadas)

    except Exception as e:
        print(f" Error obteniendo respuestas: {e}")
        raise

   
    try:
        for col, le in feature_encoders.items():
            if col in X_raw.columns:
                valor = str(X_raw.loc[0, col])
                X_raw.loc[0, col] = (
                    le.transform([valor])[0] if valor in le.classes_ else -1
                )
        X_raw = X_raw.apply(pd.to_numeric, errors='coerce').fillna(0)
        print(" Codificación completada")
    except Exception as e:
        print(f" Error en codificación: {e}")
        raise

    
    ajuste_notas = _calcular_ajuste_por_notas(estudiante_id)
    if ajuste_notas:
        X_raw = _aplicar_ajuste_notas(X_raw, ajuste_notas)

    
    X_feat_arr = _aplicar_feature_engineering(X_raw)
    print(f" Feature engineering: {X_feat_arr.shape[1]} features generadas")

    
    try:
        proba_areas, _ = _predecir_areas_stacking(X_feat_arr)
    except Exception as e:
        print(f" Error en predicción de áreas: {e}")
        raise

    entropia_val = float(_calcular_entropia(proba_areas.reshape(1, -1))[0])
    es_ambiguo = entropia_val > ENTROPIA_UMBRAL
    indices_top = np.argsort(proba_areas)[::-1]
    area_principal = le_area.classes_[indices_top[0]]

    top_areas = [
        {
            "area":         le_area.classes_[i],
            "probabilidad": f"{proba_areas[i] * 100:.1f}%",
            "confianza":    round(float(proba_areas[i]), 4),
        }
        for i in indices_top[:TOP_K]
    ]
    print(
        f" Área principal: {area_principal} ({proba_areas[indices_top[0]] * 100:.1f}%)")
    print(f" Perfil ambiguo: {es_ambiguo} (entropía={entropia_val:.3f})")

    ranking_por_area = {}
    for area_iter in le_area.classes_:
        try:
            ranking_por_area[area_iter] = _predecir_carreras_stacking(
                area_iter, X_feat_arr)
        except Exception as e:
            print(f" Sin modelo para área {area_iter}: {e}")
            ranking_por_area[area_iter] = []

   
    candidatas = []
    areas_usadas = set()

    for idx_area in indices_top:                          
        if len(candidatas) >= TOP_K:
            break
        area_iter = le_area.classes_[idx_area]
        if area_iter in areas_usadas:
            continue
        mejor = ranking_por_area.get(area_iter, [])
        if not mejor:
            continue
        candidatas.append({
            "carrera":      mejor[0]["carrera"],
            "probabilidad": mejor[0]["probabilidad"],
        })
        areas_usadas.add(area_iter)
        print(f"   {mejor[0]['carrera']} (área: {area_iter})")

    proba_top3 = np.array([r["probabilidad"] for r in candidatas])

    if proba_top3.sum() > 0:
        proba_top3_norm = proba_top3 / proba_top3.sum()
        proba_display = _normalizar_para_display(proba_top3_norm)
    else:
        proba_display = np.full(
            len(candidatas), 100.0 / max(len(candidatas), 1))

    recomendaciones = [
        {
            "carrera":      r["carrera"],
            "probabilidad": f"{proba_display[idx]:.1f}%",
        }
        for idx, r in enumerate(candidatas)
    ]
    print(f" Recomendaciones: {recomendaciones}")




    # GUARDAR APTITUDES

    aptitudes_resultado = []

    for aptitud, ids in MAP_APTITUD_PREGUNTAS.items():

        cols = [
            f"pregunta_{i}"
            for i in ids
            if f"pregunta_{i}" in X_raw.columns
        ]

        if not cols:
            score_normalizado = 0.0

        else:

            bloque = X_raw[cols].astype(float)

         

            valor_min = bloque.min().min()
            valor_max = bloque.max().max()

            # PARA SACAR EL PROMEDIO

            if valor_max > valor_min:

                bloque_norm = (
                    (bloque - valor_min)
                    / (valor_max - valor_min)
                )

                score_normalizado = float(
                    bloque_norm.mean(axis=1).iloc[0]
                )

            else:
                score_normalizado = 0.0

        porcentaje = round(score_normalizado * 100, 2)

        # GUARDAR 

        aptitudes_resultado.append({
            "aptitud": aptitud.replace("_", " ").title(),
            "porcentaje": f"{porcentaje:.2f}%",
            "score": round(score_normalizado, 4),
        })

        
   #guardado en la base de datos
    try:
        Carreras.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={"carreras": recomendaciones}
        )
        Aptitudes.objects.update_or_create(
            estudiante=estudiante_obj,
            defaults={"aptitudes": aptitudes_resultado}
        )
        print(f" Guardado en BD para estudiante {estudiante_id}")
    except Exception as e:
        print(f" Error guardando en BD: {e}")
        raise

   
    return {
        "aptitudes":       aptitudes_resultado,
        "area_principal":  area_principal,
        "top_areas":       top_areas,
        "recomendaciones": recomendaciones,
        "perfil_ambiguo":  es_ambiguo,
        "entropia":        round(entropia_val, 3),
        "ajuste_notas":    ajuste_notas,
        "nota_perfil": (
            "Perfil claro con aptitudes definidas."
            if not es_ambiguo
            else "Perfil con múltiples aptitudes."
        ),
    }
