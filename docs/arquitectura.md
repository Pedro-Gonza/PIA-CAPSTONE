# Arquitectura del sistema

## 1. Vista general

```mermaid
flowchart LR
    subgraph Celda["Celda de ensamblaje (escritorio)"]
        BANDA["Banda transportadora<br/>+ sensor de presencia/altura"]
        COBOT["Dobot Magician E6<br/>(Lua, cliente Modbus TCP)"]
        MESA["Tornamesa<br/>ESP32 + servo MG996R + sensor IR"]
        LUZ["Iluminación<br/>ESP32 + 9× WS2812B"]
        CAM["Cámara Logitech C920<br/>1920×1080, ajustes fijos"]
    end

    subgraph PC["PC de inspección · i7-3770, sin GPU"]
        APP["AI Vision Inspector<br/>(Python + Tkinter)"]
        CLS["inspection.onnx<br/>EfficientNet-B0 · 13 clases"]
        COL["Chequeo de color<br/>k-NN sobre histogramas"]
        BOX["boxes_v2.onnx<br/>YOLOv8n · solo informativo"]
        LOG[("data/<br/>inspections.csv, fotos,<br/>logs, reportes")]
    end

    PLC["PLC Schneider TM221CE24T<br/>servidor Modbus TCP"]
    OP(("Operador"))

    CAM -- USB --> APP
    APP -- "serial 115200<br/>g / h / s" --> MESA
    APP -- "serial<br/>o / f" --> LUZ
    APP --> CLS & COL & BOX
    APP --> LOG
    APP <-- "Modbus TCP<br/>%MW100-114" --> PLC
    COBOT <-- "Modbus TCP<br/>%MW230-237" --> PLC
    PLC --- BANDA
    COBOT -- "carga / descarga" --> MESA
    OP <-- "revisión cuando<br/>la IA no está segura" --> APP
```

La PC **nunca habla directamente con el cobot**. Toda la coordinación pasa por el PLC: la PC escribe el resultado y
pide permiso para girar la mesa, y el PLC decide cuándo se mueve el brazo. Así, la lógica de seguridad de la celda
queda en el PLC y en el paro de emergencia cableado, nunca en el modelo de IA.

## 2. Pipeline de IA (una inspección)

```mermaid
flowchart TD
    A["8 fotos 1920×1080<br/>(una cada 45°)"] --> B["Recorte fijo ROI 1251×917<br/>(pipeline.json)"]
    B --> C["Resize 480×352 · RGB · normalización ImageNet"]
    C --> D["EfficientNet-B0 (ONNX)<br/>batch de 8 vistas"]
    D --> E["softmax por vista →<br/>promedio de las 8 vistas"]
    E --> F{"Tipo de pieza =<br/>suma de prob. de sus variantes"}
    F -- "< 70 %" --> R1["REVISIÓN del operador<br/>(define tipo y bueno/defectuoso)"]
    F -- "clase NP (plato vacío, EDGE CASE)" --> R2["El operador confirma<br/>3 veces"]
    F -- "≥ 70 %" --> G["Variante = mejor clase<br/>dentro de ese tipo"]
    A --> H["Chequeo de color: píxeles de la pieza dentro<br/>del plato magenta → histograma → distancia k-NN<br/>a referencias del mismo tipo → mediana de 8 vistas"]
    H -- "> umbral" --> W["COLOR INCORRECTO<br/>= defecto siempre"]
    G --> V{"¿variante con defecto<br/>o color incorrecto?"}
    W --> V
    V -- sí --> REJ["REJECT"]
    V -- no --> PASS["PASS"]
    A -.-> Y["YOLOv8n (ONNX): resaltar el defecto o pieza correcta<br/>"]
```

**Decisiones técnicas y por qué:**

| Decisión | Alternativa descartada | Motivo |
|---|---|---|
| Clasificador de imagen completa (EfficientNet-B0) para decidir | Usar YOLO para clasificar y detectar (como decía la propuesta) | Los defectos son de **forma de toda la pieza** (asientos fusionados, ruedas cuadradas, ventanas cerradas); un clasificador sobre la pieza recortada los separa mejor y da una probabilidad calibrada por pieza. YOLO se mantuvo solo para mostrar *dónde* está el defecto. |
| 8 vistas por pieza y promedio de probabilidades | Una sola foto | Algunos defectos solo se ven desde ciertos ángulos. La votación sube la exactitud de 98 % por vista a 100 % por inspección (v2, v3). |
| Augmentation que ignora el color durante el entrenamiento + chequeo de color separado | Que la red aprenda también el color | Con una sola pieza verde por tipo, la red habría aprendido "verde = defecto" por memoria. Separar forma y color permite detectar **cualquier** color fuera de lo normal, aunque nunca se haya visto. |
| Detector de anomalías de color por k-NN sobre histogramas, con umbral en el percentil 99 de las piezas de entrenamiento × 1.5 | PatchCore u otro modelo de anomalías profundo | Funciona sin ejemplos de defecto, se calcula en ~25 ms por vista en CPU, es explicable (una distancia y un umbral) y su umbral se ajusta solo con piezas buenas. |
| ONNX Runtime en CPU | Inferencia con PyTorch o en la nube | La PC del laboratorio no tiene GPU ni internet garantizado. El ciclo mecánico dura ~59 s; la IA tarda ~1 s. |
| Umbral de confianza del tipo de pieza (70 %) → revisión humana | Aceptar siempre la predicción | El tipo de pieza fija la altura de agarre del cobot; un error podría chocar la pieza. Además, el PLC compara el tipo con la altura medida en la banda (ALARMA 3). |
| El plato vacío nunca se acepta automáticamente | Confiar en la clase NP | Si hubiera una pieza y la IA dijera "vacío", el cobot pondría otra encima. |

## 3. Ciclo de la celda

```mermaid
sequenceDiagram
    autonumber
    participant B as Banda + sensor
    participant R as Cobot (Lua)
    participant P as PLC TM221
    participant A as PC (AI Vision Inspector)
    participant T as Tornamesa / Luz (ESP32)

    B->>P: pieza detectada + altura
    P->>R: JOB 1 tomar en banda · JOB 2 cargar mesa
    R-->>P: listo (%MW236 = seq)
    P->>A: %MW110 PLC_REQUEST_SEQ +1 (pieza en la mesa)
    A->>P: %MW104 pide permiso de giro
    P-->>A: %MW114 concede (cobot fuera de la zona)
    A->>T: luz ON · 'g' (7 pasos de 45°)
    T-->>A: 'K' en cada posición → 8 fotos
    A->>T: luz OFF · 'h' regreso a home
    T-->>A: 'HOK'
    Note over A: IA: clasificador + color + cajas (~1 s)
    A->>P: %MW100 tipo · %MW101 PASS/REJECT · %MW102 seq nueva
    P-->>A: %MW111 = seq (resultado recibido)
    P->>R: JOB 3 mesa → almacén por tipo (PASS) o descarte (REJECT)
    R-->>P: descarga terminada
    P-->>A: %MW113 = seq → mesa libre para la siguiente pieza
```

El detalle de registros, handshakes y casos de falla está en [integracion.md](integracion.md) y en
[`inspection_app/PLC_REGISTERS.md`](../inspection_app/PLC_REGISTERS.md).

## 4. Flujo de datos y versiones de modelo

```mermaid
flowchart LR
    CAP["data_collection/<br/>dataset_collector.py"] --> RAW["raw/ + captures.csv<br/>+ parts.csv"]
    RAW --> VAL["training/validate_dataset.py<br/>(fondo, pieza, sesión)"]
    VAL --> TR["training/train_v2.py<br/>(clasificador + color)"]
    RAW --> LBL["makesense.ai → data/box_labels/"]
    LBL --> TB["training/train_boxes.py<br/>(YOLOv8n)"]
    TR --> DEP["deploy: inspection.onnx<br/>+ pipeline.json"]
    TB --> DEP2["boxes_v2.onnx"]
    DEP & DEP2 --> APP["inspection_app/models/"]
    APP --> REV["data/review_labels.csv<br/>(decisiones del operador =<br/>datos para reentrenar)"]
```

`pipeline.json` es el **contrato** entre entrenamiento e inferencia: contiene el recorte, el tamaño de entrada, la
normalización, las clases, los umbrales de decisión y las referencias del chequeo de color. La interfaz no tiene
ningún número del modelo escrito en el código: si cambia el modelo, solo se reemplazan los archivos de `models/`.
El chequeo de color de la interfaz usa la función `colour_features()` del mismo `train_v2.py` con el que se
entrenó, cargada sin cambios. Así, inferencia y entrenamiento calculan exactamente lo mismo.

## 5. Componentes de software

| Módulo | Responsabilidad |
|---|---|
| `inspection_app/inspector/ai.py` | Carga de `pipeline.json` y del ONNX, preprocesamiento, inferencia por lotes, reglas de veredicto, calidad de imagen |
| `inspection_app/inspector/colour.py` | Chequeo de color (carga `colour_features` de `inspection_app/models/train_v2.py`) |
| `inspection_app/inspector/plc.py` | Cliente Modbus TCP: escritura FC16, lectura FC03, heartbeat, detección de PLC en STOP |
| `inspection_app/inspector/esp32.py` | Protocolo serial de la tornamesa y la luz |
| `inspection_app/inspector/camera.py` | Cámara con exposición, foco y balance de blancos bloqueados |
| `inspection_app/inspector/sim.py` | Hardware simulado (modo SIMULADOR) |
| `inspection_app/inspector/records.py`, `report.py` | Registro por pieza, reporte de sesión HTML |
| `inspection_app/inspector/ui/` | Pantallas (operación, estadísticas, configuración, log), en inglés y español |
| `training/train_v2.py` | Dataset, división, ROI, caché, entrenamiento, evaluación, exportación ONNX, benchmark |
| `training/train_boxes.py` | Etiquetas makesense → YOLO, entrenamiento y evaluación del detector de cajas |
| `training/validate_dataset.py` | Detección de fondos mal etiquetados, platos vacíos y sesiones desordenadas |
| `cobot/src0.lua`, `src1.lua`, `global.lua` | Movimiento por corredor seguro, buzón de trabajos entre hilos, cliente Modbus |
| `esp32_firmware/esp32_turntable`, `esp32_lighting` | Tornamesa por pasos con homing por IR; luces on/off |
