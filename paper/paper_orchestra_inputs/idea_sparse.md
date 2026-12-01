# Idea: VisionQC-3D — inspección de calidad multivista en el borde para una línea de ensamblaje robotizada a escala

## Problema
La inspección visual manual es subjetiva y difícil de repetir. Con un dataset propio pequeño, un modelo de visión
puede sobreajustarse al fondo, a la iluminación o a la copia física de la pieza; algunos defectos solo se ven desde
ciertos ángulos; y la decisión debe llegar a un PLC y a un cobot sin poner en riesgo la celda.

## Idea central
Fotografiar cada pieza en 8 vistas (tornamesa) y separar la forma del color:
(a) un clasificador EfficientNet-B0 (transfer learning, ImageNet), entrenado con aumento de color fuerte para que
ignore el color, decide el tipo de pieza y la variante de forma promediando las 8 vistas;
(b) un detector de anomalías de una clase (k-NN sobre histogramas de color, ajustado solo con piezas de color
correcto) decide si el color es incorrecto;
(c) YOLOv8n solo localiza para el operador. Inferencia ONNX en CPU, integrada con un PLC TM221 (Modbus TCP) y un
cobot Dobot Magician E6, con revisión humana cuando la confianza es baja.

## Contribuciones
1. Dataset propio publicado (2,592 imágenes, 324 inspecciones, 37 piezas físicas, 5 fondos) con división por pieza física.
2. Pipeline multivista que separa forma (supervisado) y color (anomalía de una clase).
3. Experimentación progresiva v1→v4, comparación EfficientNet-B0 / ResNet-18 / MobileNetV3, intervalos de Wilson.
4. Integración en una celda real con inferencia en el borde (PC i7-3770 sin GPU) y prueba de extremo a extremo.

## Alcance y limitaciones
Producto de prueba (carrito impreso en 3D, 3 piezas, 9 defectos de forma diseñados + color). Conjunto de prueba
pequeño (una copia física por variante). El clasificador solo conoce los defectos diseñados.
