# Dataset

Dataset propio, capturado por el equipo en la estación de inspección. Está publicado en Kaggle:
**[3D-printed car assembly mock-up parts](https://www.kaggle.com/datasets/prmerida/3d-printed-car-assembly-mock-up-parts)**.
Los inventarios están en este repositorio (`data/`), así que los conteos de abajo se pueden verificar sin descargar
las imágenes.

## Piezas y defectos

El "producto" es un carrito de tres piezas impresas en 3D (STLs en [`cad/Carrito`](../cad/Carrito)). Por cada pieza se
diseñaron **tres defectos de forma**, impresos como STL aparte, y un defecto de **color** (la misma pieza en
filamento verde). En total son **12 variantes de forma + "plato vacío"**, más el color como chequeo independiente.

| Pieza (color correcto) | Código | Variante | Tipo de defecto |
|---|---|---|---|
| **Top**, chasis (morado) | T-OK | correcta | – |
| | T-WS | sin aberturas de parabrisas | faltante |
| | T-DW | sin ventanas de puertas | faltante |
| | T-BX | carrocería en forma de caja | forma |
| | T-WC | color incorrecto (verde) | color |
| **Middle**, asientos (amarillo) | M-OK | correcta | – |
| | M-NS | sin asientos | faltante |
| | M-FS | asientos delanteros fusionados | fusión |
| | M-BS | asientos en bloque | forma |
| | M-WC | color incorrecto (verde) | color |
| **Base** (negro) | B-OK | correcta | – |
| | B-NP | sin conectores (pegs) | faltante |
| | B-SW | ruedas cuadradas | forma |
| | B-DC | contorno deformado | forma |
| | B-WC | color incorrecto (verde) | color |
| – | NP | plato vacío | – |

La retroalimentación de la propuesta señaló que había "demasiados tipos de defecto". Por eso se fijaron **exactamente
tres defectos de forma por pieza**, uno de cada familia (faltante / fusionado-deformado / forma), más el color.
Ver [cambios_vs_propuesta.md](cambios_vs_propuesta.md).

## Protocolo de captura

* **Estación:** tornamesa con plato magenta, cámara Logitech C920 fija arriba, 9 LEDs blancos.
* **Una sesión = 8 fotos** de la misma pieza a 0°, 45°, … 315° (`dataset_collector.py` envía `g` a la ESP32 y
  guarda una foto con cada `K`).
* **Cámara bloqueada:** exposición, foco, ganancia y balance de blancos manuales, guardados por foto en
  `captures.csv`. La versión v1 mostró que la cámara en automático hacía que cada tipo de pieza tuviera "su propio"
  brillo, y el modelo podía aprender eso en lugar de la forma.
* **5 fondos** (`background`, en el nombre del archivo como `bgX`): **G** mesa gris, **B** mesa negra, **X** mesa gris
  con objetos alrededor, igual que la línea de producción, **C** carton sobre la mesa gris y **P** hoja de papel blanco envuelta alrededor de la tornamesa, corresponden a las dos configuraciones de la estación
  usadas en la primera campaña de captura.
* **Iluminación:** con la luz de la estación encendida, apagada o por defecto (columna `notes`). Desde la campaña
  en la línea de producción, la luz queda **siempre encendida** durante la captura.
* **Desplazamientos:** la pieza se coloca centrada o con dos offsets en la ranura en U del plato, para que el modelo
  no dependa de la posición exacta.
* **Varias copias físicas por variante** (1–4). Esto permite separar train y test por **pieza física**.

## Tamaño

| | Fotos | Sesiones (inspecciones) |
|---|---|---|
| Total | **2,592** | **324** |
| Piezas de entrenamiento (train + val) | 1,808 | 226 |
| Piezas de test (nunca usadas para entrenar) | 784 | 98 |
| Excluidas por el validador (`excluded.csv`) | 128 | – |

Por tipo: Base 1,032 · Middle 1,032 · Top 472 · plato vacío 56.
Por fondo: P 1,232 · C 672 · G 256 · B 256 · X 176.

Por variante (fotos): B-OK 336, M-OK 336, B-DC/B-NP/B-SW/M-BS/M-FS/M-NS 184 c/u, B-WC 144, M-WC 144, T-OK 144,
T-DW 88, T-WS 88, T-BX 80, T-WC 72, NP 56. Hay **menos sesiones de Top** porque dicho tipo de pieza no se prestaba a "offset" dentro del plato por sus diomensiones. Eso se nota en
el test: 3–4 inspecciones por variante Top contra 10–11 de Base y Middle. Es una limitación declarada en
[resultados.md](resultados.md).

## División train / validation / test

La regla está en `parts.csv` y se aplica en `train_v2.py`. Se verifica de forma automática en
`tests/test_dataset_split.py`.

1. **Test = piezas físicas completas** marcadas `split=test` en `parts.csv` (una copia de cada variante, por ejemplo
   `B-OK-4`, `M-FS-2`, `T-WS-2`). **Ninguna foto de esas piezas llega al entrenamiento**, ni a la elección de
   hiperparámetros ni al umbral de color.
2. **Validación ≈ 15 % de las sesiones** de las piezas de entrenamiento, elegidas al azar (semilla fija). Se usa
   solo para el *early stopping* y para elegir la época.
3. Los umbrales del chequeo de color se calculan solo con piezas de entrenamiento (leave-one-session-out). Las piezas
   verdes de test solo **miden** el detector.

Resultado de la división final (v4, `experiments/v4/split.csv`): 193 sesiones de train, 33 de validación y
98 de test.

En la v3 se dejó fuera el fondo **X** completo (`--holdout-bg X`) para medir la generalización a un fondo nunca
visto. El resultado bajó (ver [resultados.md](resultados.md)), así que en la v4 se agregaron sesiones en el fondo X de
las **piezas de entrenamiento**. Las piezas de test siguen sin entrar nunca al entrenamiento, en ningún fondo.

## Etiquetas de cajas (detector YOLO)

* Pre-etiquetado automático (`train_boxes.py prelabel`), después corregido a mano en makesense.ai.
* `data/box_labels/`: exportaciones de makesense por pieza física (zip con `labels.txt` + un `.txt` YOLO por foto,
  coordenadas sobre el cuadro completo 1920×1080). Si una foto aparece en varias exportaciones, se usa la más reciente.
* **1,730 fotos etiquetadas, 2,672 cajas**, todas de piezas de entrenamiento. Las piezas verdes se etiquetan como la
  forma `-OK` correspondiente, porque su forma es correcta.
* Validación del detector: 20 % de las sesiones etiquetadas (338 fotos, 548 cajas).

## Validación de calidad del dataset

`training/validate_dataset.py` revisa las 2,592 fotos (reporte en `data/validation_report/`):
**0 errores y 11 advertencias**: 3 sesiones etiquetadas con fondo X que parecen fondo C, 5 fotos con muy pocos píxeles
de pieza (pieza fuera del plato) y 3 sesiones con marcas de tiempo fuera de orden. Además, `excluded.csv` lista **128 fotos** (16 sesiones) que se excluyeron
porque se tomaron en la línea de producción **sin luz**, antes de que se decidiera tener la luz siempre encendida
durante la captura.

## Privacidad

Las fotos solo muestran el plato y la pieza. El encuadre fijo de la cámara no capta personas. No hay datos personales.
