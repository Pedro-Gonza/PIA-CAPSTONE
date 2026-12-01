# Datos

| Archivo / carpeta | Contenido |
|---|---|
| `parts.csv` | Inventario de las 37 piezas físicas: pieza, variante, color, banderas de defecto y **split (train/test) por pieza física** |
| `captures.csv` | Inventario de las 2,592 fotos: pieza, sesión, fondo, posición (1–8), split, marca de tiempo, ajustes de cámara, notas (offset, luz) |
| `excluded.csv` | 128 fotos excluidas del entrenamiento y el motivo |
| `validation_report/` | Salida de `training/validate_dataset.py check` (0 errores, 11 advertencias) |
| `box_labels/` | Etiquetas de cajas exportadas de makesense.ai (YOLO, cuadro completo 1920×1080), una exportación zip por pieza física; las usa directamente `train_boxes.py --labels data/box_labels` |
| `sample/` | 4 inspecciones completas (8 fotos cada una) de **piezas de test en el fondo de producción X** para probar sin hardware: `B-OK-4` (buena), `M-FS-2` (asientos fusionados), `T-WS-2` (sin parabrisas), `M-WC-2` (color incorrecto) |

## Imágenes completas

Las 2,592 fotos (≈675 MB) están en Kaggle:
**https://www.kaggle.com/datasets/prmerida/3d-printed-car-assembly-mock-up-parts**

Para reentrenar, descomprimir en `training/dataset/` de modo que quede:

```
training/dataset/
├── captures.csv
├── parts.csv
├── excluded.csv
└── raw/<part_id>/<part_id>_sNN_bg<X>_pN.jpg
```

Nombres de archivo: `B-OK-4_s11_bgX_p3.jpg` = pieza física `B-OK-4`, sesión 11, fondo X, posición 3 (90°).
Descripción completa del dataset: [docs/dataset.md](../docs/dataset.md).
