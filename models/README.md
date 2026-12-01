# Modelos

| Archivo | Qué es | Uso |
|---|---|---|
| `model_v4.pt` | Checkpoint PyTorch del clasificador final (EfficientNet-B0, 13 clases) | `train_v2.py export` para reexportar a ONNX |
| `boxes_v2_best.pt` | Pesos Ultralytics del detector de cajas (YOLOv8n, mejor época 108) — **AGPL-3.0** | reentrenar / reexportar |

Los modelos **que corren en producción** están en [`inspection_app/models/`](../inspection_app/models):

| Archivo | Qué es |
|---|---|
| `inspection.onnx` | Clasificador v4 exportado a ONNX (salidas `logits` y `cam`) |
| `pipeline.json` | Contrato entrenamiento ↔ inferencia: ROI, tamaño, normalización, clases, reglas de decisión, referencias y umbrales del chequeo de color |
| `boxes_v2.onnx` | Detector de cajas YOLOv8n exportado a ONNX |
| `train_v2.py` | Copia **sin cambios** del script de entrenamiento: la interfaz importa de aquí `colour_features()` para que el chequeo de color sea idéntico al de entrenamiento |

Los ONNX de ResNet-18 (45 MB) y MobileNetV3 (17 MB) no se incluyen porque no se usan en producción; se
reproducen con los comandos de [docs/entrenamiento.md](../docs/entrenamiento.md) y sus métricas están en
`experiments/`.
