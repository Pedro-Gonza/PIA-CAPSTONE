# Cambios respecto a la propuesta y respuesta a la retroalimentación

Propuesta original: [`docs/propuesta/Propuesta_Capstone.pdf`](propuesta/Propuesta_Capstone.pdf), evaluada con 65/100.

## 1. Respuesta a cada punto de la retroalimentación

| Retroalimentación | Respuesta | Dónde |
|---|---|---|
| Faltan diagramas | Diagrama de bloques de la celda, pipeline de IA, diagrama de secuencia del ciclo y flujo de datos | [arquitectura.md](arquitectura.md) |
| Faltan nombres de los integrantes | Pedro González, Andrés Domínguez, Daniel Suazo, con sus roles | [CONTRIBUTORS.md](../CONTRIBUTORS.md) |
| Faltan fechas | Cronograma real abajo (§4) y bitácora de versiones del modelo | [entrenamiento.md §8](entrenamiento.md#8-bitácora-de-versiones) |
| Falta el tamaño del dataset | 2,592 fotos, 324 sesiones, 37 piezas físicas, 5 fondos; publicado en Kaggle | [dataset.md](dataset.md) |
| Faltan metas numéricas | Metas y resultados en la tabla del §2 | abajo |
| Demasiados tipos de defecto | Se fijaron **3 defectos de forma por pieza** (faltante, fusión/deformación, forma) + color: 9 de forma en total | [dataset.md](dataset.md) |
| Nombrar el método de detección de anomalías | **k-NN sobre histogramas de color**, entrenado solo con piezas de color correcto, con umbral = 1.5 × percentil 99 de las distancias de entrenamiento | [entrenamiento.md §5](entrenamiento.md#5-chequeo-de-color-detección-de-anomalías) |
| Agregar el riesgo de integrar el PLC y el brazo robótico | 10 riesgos de integración con su control y su evidencia | [integracion.md §5](integracion.md#5-riesgos-de-integración-y-cómo-se-controlaron) |

## 2. Metas numéricas y resultados

La propuesta escrita no tenía metas numéricas. El equipo las fijó en la presentación que hizo después de la
retroalimentación, con el criterio de que **dejar pasar un defecto cuesta más que rechazar una pieza buena**
("recall primero"). Las diapositivas originales están en [`docs/propuesta/`](propuesta):
[metas de éxito](propuesta/metas_de_exito.png), [objetivos](propuesta/metas_objetivos.png) y
[resultado esperado](propuesta/metas_resultado_esperado.png).

| Meta planteada | Valor meta | Resultado | Estado |
|---|---|---|---|
| Recall de piezas defectuosas | ≥ 0.95 | **1.00** (74/74 en test) | ✅ cumplida |
| Precision de defectuosas | ≥ 0.90 | **0.987** (74/75) | ✅ cumplida |
| F1 macro | ≥ 0.90 | **1.00** (13 clases, test) | ✅ cumplida |
| mAP@0.5 del detector (planeado: YOLO26s) | ≥ 0.85 | **0.961** con YOLOv8n (validación) | ✅ cumplida, con otro modelo |
| AUROC de PatchCore (detección de anomalías) | ≥ 0.90 | No medido: PatchCore se reemplazó por k-NN sobre histogramas de color. En su punto de operación: 3/3 detectadas (TPR 100 %), 3/95 falsas alarmas (FPR 3.2 %) | ⚠️ métrica no comparable |
| Inferencia por imagen (planeado con GPU) | ≤ 100 ms | **66 ms** por vista **sin GPU** (i7-3770); ~150 ms por vista incluyendo chequeo de color y cajas (1.13–1.20 s las 8 vistas) | ✅ modelo · ⚠️ pipeline completo |
| Inspección correcta en 100 pruebas en la celda | ≥ 90 % | **47/47 (100 %)** en 47 pruebas (2 sesiones) | ⚠️ exactitud cumplida, pero con 47 pruebas, no 100 |

Lo planeado en esa presentación que cambió en la implementación: YOLO26s → YOLOv8n solo para cajas, con un
clasificador EfficientNet-B0 para decidir; PatchCore y una regla HSV fija → detector de color k-NN con umbrales
aprendidos de piezas buenas; OPC UA → **Modbus TCP**, que es el protocolo del PLC TM221 y del Dobot; ~1,800 imágenes
→ 2,592. Ver §3.
## 3. Cambios técnicos y su justificación

| Propuesta | Implementado | Justificación |
|---|---|---|
| "Ultralytics YOLO como framework inicial para detección y clasificación" | **Clasificador EfficientNet-B0** (timm + PyTorch) para decidir; **YOLOv8n** solo para mostrar dónde está el defecto | La propuesta dejaba abierta la división en dos tareas según la experimentación. Los defectos son de forma global y el clasificador da una probabilidad por pieza fácil de agregar en 8 vistas. Con YOLO, los defectos difusos tienen recall de 76–92 % (B-DC, B-NP). Ver [resultados.md §6](resultados.md#6-detector-de-cajas-yolov8n). |
| "Se evaluará un enfoque de detección de anomalías" para defectos superficiales | Detector de anomalías **para el color** (k-NN sobre histogramas) | Los defectos de forma se pudieron fabricar y etiquetar, así que el aprendizaje supervisado los cubre al 100 %. El color es el caso en que la anomalía se define por diferencia con lo normal. En el expediente de gobernanza se registró PatchCore (Anomalib) como candidato. La versión final usa k-NN sobre histogramas: corre en CPU en ~25 ms por vista, no necesita ejemplos de defecto y su salida es una distancia con un umbral, fácil de explicar al operador. |
| Fotos con "diferentes condiciones de posición, orientación e iluminación" | Tornamesa con **8 vistas a 45°**, 5 fondos, 3 offsets, luz encendida/apagada | La tornamesa hace que la orientación sea sistemática y repetible, tanto al capturar como en producción. |
| Comparar "diferentes tamaños de arquitectura" | EfficientNet-B0 vs ResNet-18 vs MobileNetV3-Large con el mismo pipeline | Ver [resultados.md §3](resultados.md#3-comparación-de-arquitecturas). |
| Integración con cámara, PLC y actuadores como "integración secundaria" | Celda completa en producción: PLC TM221, Dobot E6, banda, tornamesa y luz con ESP32, interfaz de operador con 3 modos | Se priorizó que la demostración fuera una línea real y segura, sin cambiar el núcleo de IA. |
| Hardware no especificado | 2 ESP32 (tornamesa e iluminación) y estación de inspección impresa en 3D (STLs en `cad/ServoBase`) | Hacían falta luz controlada y orientación repetible para que el dataset y la producción coincidieran. |
| Equipo de 3 "en caso de autorizarse" (la rúbrica habla de individual o parejas) | 3 integrantes | Distribución de roles en [CONTRIBUTORS.md](../CONTRIBUTORS.md). |

El objetivo general y los cinco objetivos específicos de la propuesta se mantuvieron:

1. Piezas 3D diseñadas y fabricadas: 3 piezas × (1 correcta + 3 defectos) en STL, más el color → `cad/`
2. Dataset propio bajo diferentes condiciones → `data/`, Kaggle
3. Modelo con transfer learning sobre CNN → EfficientNet-B0 (ImageNet) y YOLOv8n (COCO)
4. Evaluación con precision, recall, F1, mAP y matriz de confusión → [resultados.md](resultados.md)
5. Inferencia sobre una imagen nueva con decisión de inspección → `inspection_app/` (modos INSPECTOR, DEMO y SIMULADOR)

## 4. Cronograma

Fechas reales: las de la fase 1 vienen del registro del equipo; las de las fases 2 a 6, de los archivos generados en cada etapa (marcas de tiempo de `captures.csv`, reportes de `experiments/` y `reports/`).

| Fase (propuesta) | Hito | Fecha |
|---|---|---|
| 1. Diseño y preparación | Delimitación del proyecto, diseño del carrito y fabricación de las primeras piezas OK | sep-2026, semanas 3–4 |
| | Diseño de los defectos | oct-2026, semana 1 |
| | Fabricación de piezas | oct-2026, semanas 2–4 |
| | Bocetos de la maqueta con el PLC y el cobot | oct-2026, semana 2 |
| | Primeras pruebas de conectividad PLC ↔ cobot | oct-2026, semana 3 |
| | Diseño de la tornamesa y del acople de cámara, sensores y servo | oct-2026, semanas 3–4 |
| | Re-fabricación de muchas piezas (cuello de botella: fallas de la impresora y de los imanes de las piezas buenas, restricciones de uso de la impresora, rediseños) | nov-2026, semanas 1–3 |
| | Código de las ESP32 | nov-2026, semana 2 |
| | Tornamesa: de una estructura sólida de ~25×20 cm a un diseño modular (2 versiones) | nov-2026, semanas 2–3 |
| | Gobernanza y RACI del sistema (expediente, Artifact 7) | 16-nov-2026 |
| 2. Generación del dataset | Primeras capturas (fondos C y P, primera versión del programa de captura) | hasta 24-nov-2026 |
| | Campaña de captura final (2,592 fotos) | 25 al 27-nov-2026 |
| | Validación del dataset (0 errores, 11 advertencias) | 26/27-nov-2026 |
| 3. Desarrollo del modelo | v1 (primer modelo) | 24-nov-2026 |
| | v2 (multifondo, color, división por pieza) | 25/26-nov-2026 |
| | v3 (plato vacío, fondo X fuera) y v4 (final) | 27-nov-2026 |
| | Detector de cajas YOLOv8n | 27-nov-2026 |
| 4. Evaluación | ResNet-18 y MobileNetV3; benchmarks en la PC de producción | 30-nov / 01-dic-2026 |
| 5. Integración y demostración | Prueba en la línea real, 35 piezas | 30-nov-2026 |
| | Segunda prueba en línea (piezas Top, interfaz corregida), 12 piezas | 01-dic-2026 |
| 6. Documentación | Repositorio e informes | 01-dic-2026 |

La fabricación física (piezas, re-impresiones y tornamesa) ocupó la mayor parte de los tres meses. Una vez lista la
estación, el pipeline con caché permitió capturar el dataset final e iterar cuatro versiones del modelo en pocos días.
