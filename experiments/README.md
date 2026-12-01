# Experimentos

Salidas originales de cada corrida (sin modificar). Análisis en [docs/resultados.md](../docs/resultados.md).

| Carpeta | Modelo | Archivos |
|---|---|---|
| `v1/` | EfficientNet-B0, 9 clases, un fondo | `report_v1.txt`, `roi_preview_v1.jpg` |
| `v2/` | 12 clases, 4 fondos, chequeo de color | `report_v2.txt` (entrenamiento), `report_eval_v2.txt` (reevaluación del ONNX), `errors_eval_v2.csv`, `split.csv` |
| `v3/` | 13 clases, fondo X fuera de entrenamiento | idem + `errors_v3.csv` |
| `v4/` | **modelo final** | idem + `roi_preview.jpg`, `bench_training_pc.txt` |
| `resnet18/` | ResNet-18, mismas condiciones que v4 | `report_r18.txt`, `errors_r18.csv` |
| `mobilenetv3/` | MobileNetV3-Large, mismas condiciones que v4 | `report_eval_mnv3.txt`, `errors_*.csv` |
| `yolo_boxes/` | YOLOv8n | `report_boxes.txt` (por clase), `results.csv` (por época), `args.yaml`, `data.yaml` |
| `bench_production_pc/` | Velocidad de v4, ResNet-18 y MobileNetV3 en la PC de producción (i7-3770, sin GPU) con una pieza buena y una con defecto | `bench_<modelo>_<ok|defect>.txt` (UTF-16) |

* `report_*.txt`: validación y test, matriz de confusión, resultados por condición (fondo/luz) y la lista de **cada**
  inspección errónea, bajo el umbral de confianza o dudosa.
* `errors_*.csv`: una fila por foto de test con la verdad, la predicción y la confianza de esa vista.
* `split.csv`: a qué conjunto (train/val/test) fue cada sesión.
