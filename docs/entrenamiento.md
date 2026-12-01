# Entrenamiento

Hay dos modelos entrenados y un detector sin entrenamiento de red:

| Modelo | Script | Tarea | Salida en producción |
|---|---|---|---|
| Clasificador de forma | `training/train_v2.py` | 13 clases (12 variantes + plato vacío) | `inspection.onnx` + `pipeline.json` |
| Chequeo de color | `training/train_v2.py` (`fit_colour_check`) | anomalía de color, sin ejemplos negativos | referencias y umbrales dentro de `pipeline.json` |
| Detector de cajas | `training/train_boxes.py` | 12 clases de forma, cajas | `boxes_v2.onnx` |

## 1. Entorno

* `training/requirements-train.txt`: numpy, opencv, timm, onnx, onnxruntime, ultralytics.
  **PyTorch se instala aparte**, según el hardware (CUDA, ROCm o CPU).
* Se entrenó en **Windows con una AMD Radeon RX 9060 XT (16 GB) y PyTorch-ROCm**. Al detectar ROCm en Windows,
  `train_v2.py` desactiva la precisión mixta y aplica un arreglo para BatchNorm, porque sin eso aparecían NaN y
  errores de compilación de MIOpen (`rocm_workarounds()`). `training/tools/dll_check.py` diagnostica DLLs de
  PyTorch bloqueadas por Windows Smart App Control.
* En CPU o CUDA funciona sin cambios. `--device cpu` fuerza la CPU.

## 2. Preprocesamiento

1. **Recorte fijo (ROI)** alrededor del plato magenta, calculado automáticamente con 25 fotos por fondo
   (`find_roi`). Ver `experiments/v4/roi_preview.jpg`. ROI final: `[336, 163, 1251, 917]` sobre el cuadro
   de 1920×1080.
2. **Resize a 480×352** (INTER_AREA). Se mantiene la proporción del ROI y hay suficiente detalle para los asientos
   y los conectores.
3. RGB, /255, normalización con la media y la desviación estándar de ImageNet (lo que esperan los pesos
   preentrenados).
4. Los recortes se guardan en caché (`.npy`) para que cada época no tenga que decodificar JPEG.

Los mismos pasos, con los mismos números, quedan escritos en `pipeline.json` y la interfaz los aplica igual.

## 3. Augmentation (solo en entrenamiento)

| Transformación | Rango | Para qué |
|---|---|---|
| Rotación, escala, traslación | ±5°, 0.9–1.1, ±5 % | posición y altura de la pieza |
| Espejo horizontal | 50 % | simetría del carrito |
| Ganancia por canal, contraste, brillo | 0.8–1.25 / 0.75–1.3 | variaciones de luz |
| Cambio de tono HSV (25 % de las veces, tono al azar) + saturación | 0–180° | **ignorar el color** |
| Curvas tonales aleatorias de tono/saturación/brillo (50 %) | – | que una pieza negra o pálida pueda verse de cualquier color |
| Escala de grises (20 %) | – | idem |
| Desenfoque gaussiano (30 %) y ruido (30 %) | σ 0.5–2.0 / 2–6 | foco y ruido del sensor |

Este augmentation hace que **la forma y el color sean independientes**: la red no puede usar el color para
reconocer la variante, y el color lo juzga un detector aparte.

## 4. Clasificador: modelo e hiperparámetros

| Parámetro | Valor |
|---|---|
| Arquitectura | **EfficientNet-B0** (`timm`, pesos ImageNet), cabeza nueva de 13 clases, fine-tuning de toda la red |
| Optimizador | AdamW, lr 3e-4, weight decay 1e-4 |
| Scheduler | warm-up lineal de 1 época + coseno |
| Pérdida | entropía cruzada con label smoothing 0.1 |
| Batch | 16, muestreo **balanceado por clase** (peso 1/frecuencia) |
| Épocas | máx. 40, early stopping con paciencia de 8 sobre la pérdida de validación, mínimo 10 |
| Mejor época (v4) | 13 |
| Semilla | fija (`--seed`) |
| Exportación | ONNX con dos salidas: `logits` y `cam` (mapas de activación de clase, que muestran *dónde* ve el defecto la red) |

**Agregación de las 8 vistas:** softmax por vista → promedio. El tipo de pieza es el que tiene la mayor suma de
probabilidades entre sus variantes. Por eso, aunque el modelo dude entre dos defectos de la misma pieza, el tipo de
pieza que recibe el cobot sigue siendo seguro.

**Por qué EfficientNet-B0:** con el mismo pipeline se entrenaron ResNet-18 y MobileNetV3-Large. Los tres empatan en
el test. B0 da menos casos de "baja confianza" que MobileNetV3, pesa una tercera parte de ResNet-18 y además exporta
los mapas de defecto. Ver la comparación en [resultados.md](resultados.md#3-comparación-de-arquitecturas).

## 5. Chequeo de color (detección de anomalías)

1. En cada vista se segmenta el plato magenta. Todo píxel no magenta dentro del plato es de la pieza.
2. Se calcula un histograma de color de esos píxeles (`colour_features`).
3. Distancia a los **k = 5 vecinos más cercanos** entre hasta 400 histogramas de referencia **del mismo tipo de
   pieza**, tomados de piezas de entrenamiento con el color correcto.
4. La inspección usa la **mediana** de las 8 vistas.
5. Umbral por tipo de pieza = **1.5 × percentil 99** de las distancias de las piezas de entrenamiento, calculadas
   dejando fuera la propia sesión (leave-one-session-out), con un mínimo de 0.25. Umbrales v4: top 0.387,
   middle 0.417, base 0.250.

Es un detector de **novedad de una sola clase**: solo aprende cómo se ve el color correcto. Las piezas verdes nunca
se usan para ajustarlo, solo para medirlo. Por eso detectaría también un color que nunca se imprimió (rojo, blanco…).

## 6. Detector de cajas (YOLOv8n)

| Parámetro | Valor |
|---|---|
| Modelo base | `yolov8n.pt` (Ultralytics, COCO) |
| Entrada | el mismo ROI del clasificador, 640 px |
| Épocas | 150 máx., paciencia 30 (paró en la 138) |
| Batch / optimizador / lr0 | 16 / auto / 0.01 |
| Datos | 1,730 fotos etiquetadas de piezas de entrenamiento; validación = 20 % de las sesiones |
| Tiempo | ~1.9 h en la RX 9060 XT |
| Exportación | `boxes_v2.onnx`, inferencia con numpy + ONNX Runtime (no requiere `ultralytics` en producción) |

Configuración completa: `experiments/yolo_boxes/args.yaml`. Curvas por época: `experiments/yolo_boxes/results.csv`.

## 7. Cómo reproducir

```bash
# 0) dataset de Kaggle en training/dataset/  (raw/, captures.csv, parts.csv)
python training/validate_dataset.py check --data training/dataset    # revisa fondos, piezas, sesiones
python training/train_v2.py check --data training/dataset            # resumen, división, roi_preview.jpg

# 1) clasificador + chequeo de color (v4)
python training/train_v2.py train --data training/dataset --out work_v4 --tag v4 --holdout-bg ""
#    arquitecturas alternativas
python training/train_v2.py train --data training/dataset --out work_r18  --tag r18  --model resnet18 --holdout-bg ""
python training/train_v2.py train --data training/dataset --out work_mnv3 --tag mnv3 --model mobilenetv3_large_100 --holdout-bg ""

# 2) evaluar cualquier modelo exportado, sobre TODAS las imágenes de test
python training/train_v2.py evaluate --data training/dataset --deploy work_v4/deploy_v4

# 3) velocidad en la PC actual
python training/train_v2.py bench --deploy work_v4/deploy_v4 --images training/dataset/raw/M-FS-2

# 4) detector de cajas
python training/train_boxes.py train --data training/dataset --labels data/box_labels --deploy work_v4/deploy_v4
```

Cada corrida escribe `report_<tag>.txt` (validación, test, matriz de confusión, lista de **cada** inspección
errónea o con baja confianza), `errors_<tag>.csv` (la respuesta del modelo para cada vista de test) y `split.csv`.
Las salidas de todas las corridas del proyecto están en [`experiments/`](../experiments).

## 8. Bitácora de versiones

| Versión | Fecha | Cambio principal | Motivo |
|---|---|---|---|
| v1 | 24-nov-2026 | Primer modelo, 9 clases, un solo fondo | línea base del pipeline |
| v2 | 25/26-nov | 12 clases de forma, 4 fondos, chequeo de color, división estricta por pieza física, cámara bloqueada | v1 daba 100 %, pero con un solo fondo y la cámara en automático: resultado optimista |
| v3 | 27-nov | clase NP (plato vacío), fondo X excluido por completo (prueba de generalización) | el cobot necesita saber si el plato está vacío |
| v4 | 27-nov | sesiones del fondo X de piezas de entrenamiento, umbrales de color recalibrados, dataset validado | v3 bajaba a 75 % en el fondo X |
| ResNet-18, MobileNetV3 | 30-nov | mismas condiciones que v4, otra arquitectura | comparación de arquitecturas (propuesta) |
| boxes_v1 → v2 | 27-nov | más etiquetas corregidas a mano (pre-etiquetado + makesense) | cajas más ajustadas |
