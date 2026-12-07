# VisionQC-3D · Inspección de calidad con visión artificial en una línea de ensamblaje a escala

**Capstone PIA · Universidad Galileo · ERI (Laboratorio de Electrónica y Robótica Industrial)**
Equipo: **Pedro González · Andrés Domínguez · Daniel Suazo** — ver [CONTRIBUTORS.md](CONTRIBUTORS.md)

Sistema que inspecciona piezas impresas en 3D (las tres partes de un carrito: *Top*, *Middle* y *Base*) en una celda
automatizada de escritorio. Un cobot **Dobot Magician E6** carga cada pieza en una tornamesa, una cámara toma
**8 vistas a 45°**, y dos modelos de IA corriendo **en CPU, sin GPU ni nube**, deciden:

1. **Clasificador (EfficientNet-B0, transfer learning)**: qué pieza es y si tiene alguno de los 9 defectos de forma
   entrenados (13 clases: 12 variantes + "plato vacío").
2. **Detector de anomalías de color (k-NN sobre histogramas, sin ejemplos de defecto)**: si el filamento es del
   color equivocado.
3. **Detector de cajas (YOLOv8n, fine-tuning)**: dibuja dónde está la pieza o el defecto. Es solo informativo para el
   operador; nunca decide.

El veredicto (PASS / REJECT y tipo de pieza) se envía por **Modbus TCP** a un **PLC Schneider TM221**, que ordena al
cobot llevar la pieza al almacén o al descarte. Cuando la IA no está segura, **decide el operador**.

<p align="center">
  <img src="docs/img/celda_vista_general.jpg" width="720" alt="Celda de inspección: cobot, tornamesa, cámara, PLC e interfaz">
</p>

## Video del proyecto

**▶ [Ver VisionQC-3D en YouTube](https://www.youtube.com/watch?v=t24QFkSbxU8)**: la celda funcionando, de la pieza en la banda al veredicto de la IA (~10 min).

Enlace directo: https://www.youtube.com/watch?v=t24QFkSbxU8

## Resultados en una tabla

| Qué se midió | Resultado |
|---|---|
| Dataset propio | **2,592 fotos** · 324 sesiones de 8 vistas · 37 piezas físicas · 5 fondos · [publicado en Kaggle](https://www.kaggle.com/datasets/prmerida/3d-printed-car-assembly-mock-up-parts) |
| Test (piezas físicas nunca vistas en entrenamiento, 98 inspecciones) | Tipo de pieza **100 %** · variante de forma **100 %** · bueno/defectuoso **99 %** (97/98) · totalmente correcto (forma + color) **97 %** |
| Decisión bueno/defectuoso en test (defectuoso = positivo) | Precision **98.7 %** · Recall **100 %** · F1 **99.3 %** (0 defectos dejados pasar) |
| Detector de color (anomalías) en test | 3/3 piezas de color incorrecto detectadas · 3 falsas alarmas en 95 |
| YOLOv8n (validación) | mAP@50 **0.961** · mAP@50-95 **0.807** · precision 0.95 · recall 0.96 (mejor época, 108) |
| Pruebas en la línea real (30-nov y 01-dic-2026, 47 piezas, modo producción) | **47/47** decisiones PASS/REJECT correctas* · 0 intervenciones del operador · ciclo medio **57–59 s** · IA **0.9–1.1 s** por pieza |
| PC de producción (Intel i7-3770 de 2012, sin GPU) | **~66 ms por vista** · inspección completa de 8 vistas **≈1.1–1.2 s** |

\* Ver [docs/resultados.md](docs/resultados.md) para las métricas completas, la comparación con ResNet-18 y
MobileNetV3, el análisis de errores y los sesgos conocidos de la prueba en línea.

## Documentación

| Documento | Contenido |
|---|---|
| [docs/arquitectura.md](docs/arquitectura.md) | Diagramas del sistema, del ciclo de la celda y del flujo de datos; decisiones técnicas |
| [docs/dataset.md](docs/dataset.md) | Piezas, defectos, protocolo de captura, división train/val/test por pieza física |
| [docs/entrenamiento.md](docs/entrenamiento.md) | Preprocesamiento, augmentation, hiperparámetros, cómo reproducir cada modelo |
| [docs/resultados.md](docs/resultados.md) | Experimentos v1→v4, comparación de arquitecturas, baseline, métricas, errores, benchmarks, prueba en línea |
| [docs/integracion.md](docs/integracion.md) | PLC (mapa de registros), cobot (Lua), ESP32, manejo de errores y seguridad |
| [docs/cambios_vs_propuesta.md](docs/cambios_vs_propuesta.md) | Qué cambió respecto a la propuesta, por qué, y respuesta a cada punto de la retroalimentación |
| [paper/Informe_Final_VisionQC-3D.pdf](paper/Informe_Final_VisionQC-3D.pdf) | **Informe final en formato paper** (fuentes LaTeX en `paper/`) |
| [inspection_app/README.md](inspection_app/README.md) | Manual de la interfaz de inspección (instalación, modos, operación, solución de problemas) |

## Estructura del repositorio

```
├── inspection_app/      Interfaz de inspección del operador (Python + Tkinter + ONNX Runtime) y modelos en producción
├── training/            Scripts de entrenamiento y evaluación (clasificador, detector de cajas, validación del dataset)
├── data_collection/     Programa de captura del dataset (tornamesa + cámara)
├── data/                Inventarios (CSV), etiquetas YOLO, muestras para probar sin hardware
├── experiments/         Reportes, divisiones, errores y benchmarks de cada experimento (v1–v4, ResNet-18, MobileNetV3, YOLO)
├── models/              Pesos PyTorch / Ultralytics del modelo final (los ONNX están en inspection_app/models)
├── esp32_firmware/      Código de las 2 ESP32: tornamesa (servo + sensor IR) e iluminación (9 NeoPixels)
├── plc/                 Programa ladder del Schneider TM221 (EcoStruxure Machine Expert – Basic) + PDF
├── cobot/               Scripts Lua del Dobot Magician E6
├── cad/                 STLs de las piezas (correctas y con defectos) y de la estación de inspección
├── reports/             Reportes exportados de las pruebas en la línea real
├── paper/               Informe final (PDF) y fuentes LaTeX
├── media/               Videos de la celda funcionando
├── docs/                Documentación técnica, propuesta original e imágenes
├── tests/               Pruebas automatizadas (pytest)
└── .github/workflows/   Integración continua (GitHub Actions)
```

## Instalación y uso rápido

### Opción A: probar el modelo sin hardware (cualquier PC con Python 3.10–3.13)

```bash
git clone https://github.com/Pedro-Gonza/PIA-CAPSTONE.git
cd PIA-CAPSTONE
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q                      # corre el modelo sobre las 4 sesiones de data/sample
python inspection_app/run_inspector.py --sim --lang es
```

En modo **SIMULADOR** el botón *INICIAR INSPECCIÓN* pide 8 fotos: selecciona las de una carpeta de
`data/sample/` (por ejemplo `M-FS-2_s10_bgX`). Se simula todo el ciclo (luz, tornamesa, PLC y cobot) y se ve el
resultado como en producción.

### Opción B: Windows, con los instaladores de la interfaz

`inspection_app/INSTALL.bat` instala Python (si falta), crea un entorno privado y los accesos directos de los tres
modos: **INSPECTOR** (producción con PLC), **DEMO** (hardware real sin PLC) y **SIMULADOR** (sin hardware).
Detalles en [inspection_app/README.md](inspection_app/README.md).

### Reentrenar los modelos

1. Descargar el dataset de Kaggle y descomprimirlo como `training/dataset/` (debe quedar `raw/`, `captures.csv`
   y `parts.csv`; los CSV también están en `data/`).
2. `pip install -r training/requirements-train.txt` (PyTorch: instalar la versión para su GPU/CPU desde pytorch.org).
3. Clasificador: `python training/train_v2.py train --data training/dataset --out work_v4 --tag v4`
4. Cajas: `python training/train_boxes.py train --data training/dataset --labels data/box_labels --deploy work_v4/deploy_v4`

Todos los comandos, parámetros y tiempos están en [docs/entrenamiento.md](docs/entrenamiento.md).

## Hardware

| Componente | Modelo |
|---|---|
| Cobot | Dobot Magician E6 (Lua, cliente Modbus TCP) |
| PLC | Schneider Modicon TM221CE24T (servidor Modbus TCP) |
| Cámara | Logitech C920 a 1920×1080, exposición/foco/balance de blancos fijos |
| Tornamesa | ESP32 + servo de rotación continua MG996R + sensor IR de posición inicial |
| Iluminación | ESP32 + 9 LEDs WS2812B |
| PC de inferencia (producción) | Intel Core i7-3770 @ 3.4 GHz, 13 GB DDR3, Windows 11 Pro, **sin GPU** |
| PC de entrenamiento | AMD Radeon RX 9060 XT 16 GB (PyTorch con ROCm en Windows) |

## Licencias y atribuciones

Código propio bajo licencia MIT ([LICENSE](LICENSE)). Dependencias de terceros, cada una bajo su propia licencia:
Ultralytics YOLOv8 (**AGPL-3.0**, usado para entrenar el detector de cajas; ver nota en [LICENSE](LICENSE)),
PyTorch y timm (BSD / Apache-2.0, pesos preentrenados de ImageNet), ONNX Runtime (MIT), OpenCV (Apache-2.0),
Adafruit NeoPixel (LGPL-3.0), fuente Bebas Neue (SIL OFL, `inspection_app/assets/fonts`). Las etiquetas de cajas se
dibujaron con [makesense.ai](https://www.makesense.ai). La identidad visual de la interfaz es la del **Laboratorio ERI** de la **Universidad Galileo**.
