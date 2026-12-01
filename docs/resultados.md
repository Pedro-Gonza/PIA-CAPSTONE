# Experimentación y resultados

Todos los números de este documento salen de los archivos de [`experiments/`](../experiments) y de
[`reports/`](../reports). Cada reporte lista **todas** las inspecciones de test con error o con baja confianza.

## 1. Cómo se evalúa

* **Unidad de evaluación = una inspección** (las 8 vistas de una pieza), porque así decide el sistema en la línea.
  También se reporta la exactitud **por vista**.
* **Test = piezas físicas que nunca se usaron para entrenar** (una copia por variante; ver [dataset.md](dataset.md)).
  98 inspecciones (784 fotos) en 4 fondos: C, P, X con luz y X por defecto.
* Métricas reportadas:
  * exactitud de la **variante de forma** (13 clases) y del **tipo de pieza** (top/middle/base: lo que usa el cobot)
  * decisión **bueno/defectuoso**, con precision, recall y F1 (defectuoso = positivo)
  * detector de color: detecciones y falsas alarmas
  * casos bajo el **umbral de confianza** (los que irían a revisión del operador)
  * mAP@50 y mAP@50-95 del detector de cajas
  * tiempo de inferencia y tasa de inspección correcta en la línea real
* Con 98 inspecciones de test, un 99 % tiene un intervalo de confianza de Wilson al 95 % de **94.4–99.8 %**. Los
  números de test hay que leerlos con ese margen.

## 2. Evolución del clasificador (v1 → v4)

| | v1 | v2 | v3 | **v4 (final)** |
|---|---|---|---|---|
| Clases | 9 | 12 | 13 (+ plato vacío) | 13 |
| Fondos en entrenamiento | 1 | C, P, G, B | C, P, G, B (X **excluido**) | C, P, G, B + X (solo piezas de train) |
| Inspecciones de test | 27 | 110 | 99 | 98 |
| Forma correcta | 100 % | 100 % | 100 % | **100 %** |
| Por vista (sin agregar) | – | 98 % | 98–100 % | **100 %** |
| Bueno/defectuoso correcto | 100 % | 100 % | 99 % | **99 %** |
| Totalmente correcto (forma + color) | 100 % | 100 % | 96 % | **97 %** |
| Color: detectadas / falsas alarmas | – | 27/27 · 0/83 | 3/3 · 4/96 | **3/3 · 3/95** |
| Bajo el umbral de 90 % de tipo de pieza | – | 18 | 6 | **2** |
| **Solo fondo X nunca visto** | – | – | **75 %** totalmente correcto (12/16) | – |

**Lectura:**

* **v1 → v2:** v1 daba 100 %, pero el propio reporte lo marcó como optimista: un solo fondo, cada tipo de pieza
  fotografiado en su propio bloque y la cámara en automático. El modelo podía estar reconociendo el brillo de cada
  tipo de pieza y no su forma. v2 corrigió el protocolo (cámara bloqueada, 4 fondos, división por pieza física).
* **v2 → v3:** se agregó la clase "plato vacío" y se hizo una prueba más dura: **excluir del entrenamiento el fondo X**,
  el de la línea real. La forma siguió en 100 %, pero la decisión totalmente correcta bajó a **75 % en ese fondo**,
  por falsas alarmas de color. Es la evidencia de que el fondo y la iluminación de la línea sí afectan.
* **v3 → v4:** se agregaron sesiones en el fondo X de las **piezas de entrenamiento** y se recalibraron los umbrales de
  color. Los casos bajo el umbral de confianza bajaron de 6 a 2, y las falsas alarmas de color, de 4 a 3.

## 3. Comparación de arquitecturas

Las tres corrieron con el mismo pipeline, los mismos datos y la misma división (v4). Velocidad medida en la **PC de
producción** (i7-3770, 8 hilos, sin GPU) con `train_v2.py bench`.

| | **EfficientNet-B0 (v4)** | ResNet-18 | MobileNetV3-Large |
|---|---|---|---|
| Totalmente correcto en test | 95/98 (97 %) | 95/98 (97 %) | 95/98 (97 %) |
| Forma correcta (inspección / vista) | 100 % / 100 % | 100 % / 100 % | 100 % / 99.9 % |
| Macro-F1 por vista (13 clases) | **1.000** | **1.000** | 0.999 |
| Bueno/defectuoso | 97/98 | 97/98 | 97/98 |
| Validación (piezas de train, sesiones no vistas) | **33/33** | 32/33 | – |
| Bajo el umbral de 90 % de tipo de pieza | **2** | **2** | 9 |
| Mejor época | 13 | 36 | – |
| Tamaño ONNX | 16 MB | 45 MB | 17 MB |
| Modelo por vista (8 hilos) | 66 ms | 80 ms | **21 ms** |
| Inspección completa, 8 vistas (pieza buena / con defecto) | 1.13 s / 1.20 s | 0.95 s / 1.12 s | **0.60 s / 0.84 s** |
| Mapas de defecto (CAM) | sí | sí | no |

**Decisión: EfficientNet-B0.** En exactitud las tres empatan. El test no logra separarlas, y eso también es un
resultado: el problema queda resuelto con cualquiera de ellas. Elegimos B0 por tres razones:

1. **Menos revisiones del operador:** 2 inspecciones bajo el umbral contra 9 de MobileNetV3. En la línea, cada caso
   de baja confianza detiene al operador.
2. **La única con validación perfecta** y la que convergió más rápido (época 13).
3. **Tamaño:** pesa la tercera parte de ResNet-18.

MobileNetV3 es 3× más rápida, pero la diferencia (0.5 s) no importa en un ciclo mecánico de ~59 s.

## 4. Baselines

| Baseline | Resultado | Contra el sistema final |
|---|---|---|
| **Una sola vista** en lugar de 8 (v2) | 98 % por vista | 100 % por inspección: la votación de 8 vistas corrige el 2 % |
| **v1**: un fondo, cámara automática | 100 % en su test, pero no fiable fuera de él (reporte v1) | v4 se valida en 4 fondos y en la línea real |
| **Sin datos del fondo de producción** (v3 con X excluido) | 75 % totalmente correcto en X | v4: 10/13 en X con luz y 2/2 en X por defecto |
| Otras arquitecturas (ResNet-18, MobileNetV3) | ver §3 | empate en exactitud; B0 con menos revisiones |

## 5. Métricas detalladas del modelo final (v4, test)

**Variante de forma (13 clases):** las 98 inspecciones caen en la diagonal de la matriz de confusión
(`experiments/v4/report_v4.txt`): precision = recall = F1 = 1.00 en cada clase. Por vista también fue
784/784 correcto. Confianza media por vista: 92 %; mínima: 46 %, en una vista que aun así fue correcta.

**Decisión bueno/defectuoso** (24 inspecciones de piezas buenas, 74 con defecto de forma o de color):

| | Predicho defectuoso | Predicho bueno |
|---|---|---|
| **Defectuosa** | 74 (TP) | **0 (FN)** |
| **Buena** | 1 (FP) | 23 (TN) |

Precision **98.7 %** (IC 95 %: 92.8–99.8) · Recall **100 %** (95.1–100) · F1 **99.3 %** · Exactitud **99.0 %**.
**Ningún defecto pasó como bueno.** El único error fue una pieza buena rechazada (`M-OK-4|s12|X`) por una falsa
alarma de color.

**Detector de color:** detectó las 3 inspecciones de color incorrecto (una por tipo de pieza) con 3 falsas alarmas
en 95 (3.2 %, IC 95 %: 1.1–8.9 %). Las tres falsas alarmas son **piezas Middle (amarillas) en el fondo X con la luz
de la estación encendida**. En dos de ellas la pieza tenía además un defecto de forma, así que la decisión final fue
correcta de todos modos. Causa: el amarillo bajo esa luz se aleja de las referencias. Solo había 2 sesiones de
entrenamiento de Middle en X (una de ellas, `M-OK-3|s10|X`, ya puntuaba 0.63, por encima del umbral de 0.417).
Solución propuesta: más referencias de Middle en X o un umbral por fondo.

**Tipo de pieza (lo que usa el cobot):** 98/98 correcto. La confianza más baja fue 87.4 % (`T-DW-2|s05|X`). Con el
umbral de producción de 70 %, ninguna inspección habría ido a revisión.

## 6. Detector de cajas (YOLOv8n)

Validación (piezas de entrenamiento, sesiones no usadas para entrenar). Mejor época 108: precision 0.945,
recall 0.964, **mAP@50 0.961, mAP@50-95 0.807**.

| Clase | Cajas | Recall | Precision | IoU medio |
|---|---|---|---|---|
| B-OK, M-OK, T-OK, M-FS, T-BX | 72/72/32/24/8 | 100 % | 100 % | 0.95–0.98 |
| M-NS, T-WS, T-DW | 48/7/7 | 100 % | 100 % | 0.82–0.89 |
| B-SW | 90 | 100 % | 94 % | 0.90 |
| M-BS | 59 | 98 % | 94 % | 0.94 |
| B-NP (sin conectores) | 96 | 92 % | 87 % | 0.75 |
| **B-DC (contorno deformado)** | 33 | **76 %** | **56 %** | 0.77 |
| **Total** | 548 | **97 %** | **93 %** | – |

Los dos defectos más difíciles de **localizar** son los más difusos: los conectores faltantes son varias zonas
pequeñas, y la deformación no tiene bordes claros. Aun así, el clasificador los **identifica** al 100 %.

## 7. Prueba en la línea real (30-nov-2026)

Sesión de 1 h 4 min en modo **INSPECTOR** (producción): PLC, cobot, banda, tornamesa y cámara reales, umbral de
tipo de pieza en 70 %. Reporte completo: [`reports/sesion_produccion_2026-11-30.html`](../reports/sesion_produccion_2026-11-30.html).

| | |
|---|---|
| Intentos | **38**: 35 inspecciones completadas + 3 no completadas por causas de **hardware**, ninguna atribuible al modelo (2 plato desalineado, 1 tornamesa sin regresar a home) |
| Inspecciones completadas | **35** (11 Top, 12 Middle, 12 Base): 12 PASS, 23 REJECT |
| Decisiones PASS/REJECT correctas | **35/35*** (IC 95 %: 90.1–100 %) |
| Rechazos por color incorrecto | 6 piezas verdes (2 por tipo), todas detectadas |
| Revisiones del operador | 0 |
| Tiempo de IA por pieza | **879 ms** promedio (CPU) |
| Ciclo completo por pieza | **58.9 s** promedio (carga del cobot → pieza fuera) |
| Confianza del tipo de pieza | 88–98 % |

\* La interfaz registra lo que decidió el modelo, no la verdad. La verdad viene del orden en que el equipo cargó las
piezas: 2 de cada variante, más piezas buenas adicionales. Las 23 piezas rechazadas incluyen exactamente las 2 de
cada uno de los 9 defectos de forma y las 6 verdes. Las 12 aprobadas son piezas `-OK`.

**Fallas y cómo las manejó el sistema** (evidencia del manejo de errores):

* **2 inicios rechazados:** el plato no estaba alineado (la ESP32 respondió `AF`). No se tomó ninguna foto ni se
  envió nada al PLC; el operador presionó HOME.
* **1 ciclo interrumpido (#35):** la tornamesa no regresó a home después de las fotos. La interfaz **no envió el
  resultado al PLC**, mantuvo al cobot bloqueado y pidió intervención manual. El operador retiró la pieza y la repitió.
* **Error de interfaz** `'popdown'` (2 veces, sin efecto en la inspección) y la cámara rechazó 2 ajustes manuales
  (autofocus, auto_exposure). Ambos quedaron registrados en el log.

**Sesgos conocidos de esta prueba:**

1. **Falsa alarma de color en las piezas Top con defecto.** Las 5 piezas Top con defecto (#31–34, #36) también se
   marcaron como "color incorrecto". La decisión (REJECT) y la variante de forma fueron correctas, pero el motivo
   mostrado no. Esto se atribuye a un pequeño bug en la jerarquia de la interfaz de usuario NO DEL MODELO ya que la identificacion de la pieza es correcta, este error ha sido corregido en la ultima version del software de inspeccion y puede ser corroborado en el segundo reporte "end-to-end" generado evaluando unicamente piezas tipo Top (ver *Segunda prueba* abajo: 0 falsas alarmas de color en las piezas Top con defecto).
2. **Calificación de las cajas.** De 341 cajas calificadas, la precisión global fue 74 %. Pero 87 de las cajas
   "incorrectas" son el recuadro de **COLOR INCORRECTO**, que dibuja el chequeo de color, no YOLO. En las piezas Top
   con defecto, ese recuadro se calificó como "objeto no relacionado" por el sesgo anterior (1).  **Solo las cajas de YOLO:
   251 de 254 correctas (98.8 %, IC 95 %: 96.6–99.6 %)**. Los 3 errores son cajas cortas (2 en T-OK, 1 en T-BX).
3. Solo se dibujan cajas con confianza ≥ 75 % de la variante predicha. Por eso esta prueba mide la **precisión** de
   las cajas, no su recall.

### Segunda prueba: piezas Top (01-dic-2026)

Sesión de 32 min en modo INSPECTOR con la versión corregida de la interfaz. Reporte:
[`reports/session_20261201_100309_report.html`](../reports/session_20261201_100309_report.html).
Se cargó un ensamble OK completo (Base, Middle y Top) y después las piezas Top. El cuarto Top se procesó como parte
del ensamble para que no se descartara por falta de espacio en el almacén.

| | |
|---|---|
| Intentos | **14**: 12 inspecciones completadas + 2 no completadas por causas de **hardware** (1 plato desalineado, 1 tornamesa sin regresar a home, #23) |
| Inspecciones completadas | 12 (10 Top, 1 Middle, 1 Base): 6 PASS (M-OK, B-OK y 4 T-OK) y 6 REJECT (2 T-DW, 2 T-BX, 2 T-WC verdes) |
| Decisiones PASS/REJECT correctas | **12/12** (IC 95 %: 75.7–100 %), según el orden de carga en la banda |
| Falsas alarmas de color en Top con defecto | **0** de 4 (en la sesión anterior eran 5 de 5): **el error de la interfaz quedó corregido** |
| Color incorrecto detectado | 2/2 piezas Top verdes |
| Revisiones del operador | 0 |
| Tiempo de IA / ciclo por pieza | 1.09 s / 57.2 s promedio |

**Cajas.** De 83 cajas calificadas, 60 fueron correctas (72 %). Las 16 cajas de **COLOR INCORRECTO** (las 2 piezas
verdes) se calificaron todas como cortas. Ese recuadro **no lo dibuja YOLO**: lo dibuja `colour_box()` de
`train_v2.py`, una segmentación clásica por tono (HSV) a partir de los píxeles que mide el chequeo de color. Que quede
corto apunta a los umbrales de tono, saturación y brillo de esa segmentación (sombras y reflejos de la pieza), no al
aprendizaje de YOLO. **Solo las cajas de YOLO: 60 de 67 correctas (89.6 %, IC 95 %: 80.0–94.8 %)**. T-DW: 13/13,
T-OK: 36/38, T-BX: 11/16. Los 7 errores son 5 cajas demasiado grandes y 2 cortas, y se concentran en T-BX, cuya
carrocería en caja tiene bordes menos definidos.

**Manejo de errores observado:** al iniciar, la interfaz detectó el **PLC en STOP** (la sonda de `%MW112`) y una
desconexión Modbus, y bloqueó el movimiento hasta que el PLC volvió a RUN. El plato desalineado se rechazó sin tomar
fotos, y el fallo de homing interrumpió el ciclo sin enviar el resultado al PLC.

**Ambas pruebas juntas:** **47/47 decisiones correctas** (IC 95 %: 92.4–100 %), 0 revisiones del operador y 5 fallas
de hardware en 52 intentos, ninguna atribuible al modelo. Cajas de YOLO: **311 de 321 correctas (96.9 %)**.

## 8. Rendimiento: ¿IA en el borde?

| PC | Modelo por vista | Inspección completa (8 vistas + color + cajas) |
|---|---|---|
| Entrenamiento (12 hilos de CPU, ONNX Runtime) | 18–20 ms | ≈0.58 s |
| **Producción: Intel i7-3770 (2012), 4 núcleos / 8 hilos, DDR3, sin GPU** | **66–67 ms** | **1.13–1.20 s** |
| Medido en la línea (incluye captura y lógica) | – | **0.88 s** promedio |

Sí: a criterio del equipo consideramos que se trata de un caso de **IA en el borde (edge AI)** en el sentido industrial del término. La inferencia corre **en la
estación, junto a la máquina**, en una PC de escritorio de hace 14 años, **sin GPU, sin nube y sin conexión a
internet**. La decisión llega en ~1 s, mientras el ciclo mecánico dura ~59 s, así que la IA ocupa menos del 2 % del
ciclo. Lo que permite esto es exportar a ONNX, usar una red de ~4 M de parámetros (EfficientNet-B0 con 13 clases) y procesar las 8 vistas en un solo
lote. No es IA *embebida* (microcontrolador o acelerador tipo Jetson): el equipo de borde es una PC industrial
genérica.

## 9. Limitaciones

* **Test pequeño:** una copia física por variante y 3–4 inspecciones por variante Top. Los resultados de 97–100 %
  tienen intervalos de confianza de ±5 puntos.
* **Menos datos de Top** que de Base y Middle. Ya que Top no se le puede aplicar "offset" por sus dimensiones.
* **Color sensible a la iluminación del fondo X:** 3 % de falsas alarmas en test, concentradas en Middle con luz encendida.
* **Defectos difusos (B-DC, B-NP) difíciles de localizar** para YOLO, aunque el clasificador los identifica bien.
* El modelo solo conoce los 9 defectos diseñados. Un defecto de forma nuevo se clasificaría como la variante más
  parecida. El color sí generaliza, porque es un detector de anomalías.
* Si la cámara se mueve, el ROI deja de ser válido y hay que recalibrarlo.

## 10. Conclusión

El clasificador identifica la pieza y su variante de forma con 100 % de exactitud en piezas físicas nunca vistas.
La decisión de calidad no dejó pasar ningún defecto (recall 100 %) y rechazó una sola pieza buena. En la línea real,
el sistema completo inspeccionó 47 piezas en dos sesiones (47/47 decisiones correctas) sin intervención del operador, en una PC sin GPU, con ~1 s de cómputo por
pieza. Lo que más se puede mejorar es el **chequeo de color bajo la iluminación de producción**, no el modelo de forma.
