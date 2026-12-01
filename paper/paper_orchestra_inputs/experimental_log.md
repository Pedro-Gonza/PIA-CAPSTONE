# Bitácora experimental — VisionQC-3D (datos reales; fuente: experiments/ y reports/ del repositorio)

## Configuración
- Dataset: 2,592 imágenes (1920x1080), 324 sesiones de 8 vistas, 37 piezas físicas, 5 fondos (G, B, C, P, X).
  División por pieza física: train+val 1,808 imágenes / test 784 (98 inspecciones). Modelo final: 193 sesiones train, 33 val, 98 test.
- Preprocesamiento: ROI fija 1251x917 → 480x352, normalización ImageNet. Aumento geométrico + color fuerte.
- Clasificador: EfficientNet-B0 (timm, ImageNet), 13 clases, AdamW lr 3e-4 wd 1e-4, warm-up 1 época + coseno,
  CE con label smoothing 0.1, batch 16 balanceado, máx. 40 épocas, paciencia 8; mejor época 13.
- Color: k=5 vecinos, hasta 400 referencias por tipo, mediana de 8 vistas, umbral max(0.25, 1.5·P99) →
  top 0.387, middle 0.417, base 0.250.
- YOLOv8n: 640 px, 150 épocas máx., paciencia 30, 1,730 imágenes etiquetadas (2,672 cajas), val = 20 % sesiones.
- Hardware: entrenamiento AMD RX 9060 XT 16 GB (ROCm); producción Intel i7-3770, 13 GB, sin GPU, ONNX Runtime 1.32.

## Tabla 1 — Evolución (test = piezas físicas no vistas)
| Versión | Clases | Inspecciones test | Forma | Por vista | Bueno/def. | Totalmente correcta | Color det./FA | <90 % conf. |
|---|---|---|---|---|---|---|---|---|
| v1 (1 fondo, cámara auto) | 9 | 27 | 100 % | – | 100 % | 100 % | – | – |
| v2 (4 fondos, color, división por pieza) | 12 | 110 | 100 % | 98 % | 100 % | 100 % | 27/27 · 0/83 | 18 |
| v3 (+NP, fondo X excluido) | 13 | 99 | 100 % | 98–100 % | 99 % | 96 % | 3/3 · 4/96 | 6 |
| v3, solo fondo X | 13 | 16 | 100 % | – | 94 % | 75 % | 3/3 · 4/13 | 5 |
| v4 (final) | 13 | 98 | 100 % | 100 % | 99 % | 97 % | 3/3 · 3/95 | 2 |

## Tabla 2 — Arquitecturas (v4, mismas condiciones)
| Modelo | Totalmente correcta | Macro-F1 vista | Val | <90 % | Época | ONNX | ms/vista prod. | Inspección prod. (buena/defecto) |
|---|---|---|---|---|---|---|---|---|
| EfficientNet-B0 | 95/98 | 1.000 | 33/33 | 2 | 13 | 16 MB | 66 | 1.13 / 1.20 s |
| ResNet-18 | 95/98 | 1.000 | 32/33 | 2 | 36 | 45 MB | 80 | 0.95 / 1.12 s |
| MobileNetV3-L | 95/98 | 0.999 | – | 9 | – | 17 MB | 21 | 0.60 / 0.84 s |

## Tabla 3 — Decisión bueno/defectuoso, v4 (positivo = defectuoso)
TP 74, FN 0, FP 1 (M-OK-4|s12|X, falsa alarma de color), TN 23.
Precision 98.7 % (IC95 Wilson 92.8–99.8), Recall 100 % (95.1–100), F1 99.3 %, Exactitud 99.0 % (94.4–99.8).
Color: 3/3 detectadas, 3/95 falsas alarmas (3.2 %, IC 1.1–8.9), todas Middle en fondo X con luz.

## Tabla 4 — YOLOv8n (validación, mejor época 108)
P 0.945, R 0.964, mAP@50 0.961, mAP@50-95 0.807. Peores clases: B-DC (R 76 %, P 56 %), B-NP (R 92 %, P 87 %).

## Tabla 5 — Prueba en línea real (30-nov-2026, 64 min, modo producción)
38 intentos: 35 completadas (11 Top, 12 Middle, 12 Base; 12 PASS, 23 REJECT) + 3 fallas de hardware (2 plato desalineado, 1 tornamesa sin home).
35/35 decisiones correctas (IC95 90.1–100), 0 revisiones del operador, IA 879 ms/pieza, ciclo 58.9 s.
Error de interfaz: 5 Top con defecto mostraron además "color incorrecto" (decisión correcta; corregido).
## Tabla 6 — Segunda prueba en línea (01-dic-2026, 32 min, interfaz corregida)
14 intentos: 12 completadas (10 Top, 1 Middle, 1 Base; 6 PASS, 6 REJECT: 2 T-DW, 2 T-BX, 2 T-WC) + 2 fallas de hardware.
12/12 correctas; 0 falsas alarmas de color en Top con defecto; PLC en STOP detectado al inicio. IA 1.09 s, ciclo 57.2 s.
Cajas YOLO: 60/67 (89.6 %); recuadro de color (segmentación HSV, no YOLO) 0/16. Total ambas sesiones: 47/47 decisiones, YOLO 311/321 (96.9 %).
