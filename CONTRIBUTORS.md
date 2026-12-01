# Integrantes y contribuciones

| Integrante | Rol principal | Responsable de |
|---|---|---|
| **Pedro González** | ML Lead · Machine Learning / Deep Learning | Diseño y entrenamiento de los modelos (EfficientNet-B0, detector de color, YOLOv8n), experimentos v1–v4 y comparación de arquitecturas (ResNet-18, MobileNetV3), exportación a ONNX, benchmarks, licencias de terceros. Recopiló el material y publicó este repositorio. |
| **Andrés Domínguez** | Data Owner · Dataset / Computer Vision · Supervisión humana | Diseño de piezas y defectos, protocolo de captura (fondos, iluminación, offsets), programa de captura, validación del dataset, etiquetado de cajas en makesense.ai, división por pieza física; diseño de la revisión del operador (umbrales, confirmación de plato vacío, autoridad de parada). |
| **Daniel Suazo** | System Owner · Inferencia, integración y validación · Seguridad TI/OT | Interfaz de inspección, integración con el PLC TM221 (Modbus TCP, handshakes, watchdog), programa del cobot en Lua, código de las ESP32, red de la celda, pruebas de extremo a extremo y prueba en la línea real. |

Los roles siguen la distribución de la propuesta y la
matriz RACI que el equipo elaboró en el expediente de gobernanza del proyecto (Artifact 7, 16-nov-2026).

## Cómo se trabajó

Los roles indican quién **coordinó y respondió** por cada área, no quién la hizo en exclusiva. Los tres integrantes
trabajaron juntos, de forma presencial, en el laboratorio ERI donde está la celda y donde será la presentación final:
la captura del dataset, el entrenamiento y la puesta en marcha se hicieron con el equipo reunido frente a la misma
estación. Por eso las responsabilidades se cruzaron, como anticipaba la propuesta, y cada integrante puede explicar
cualquier parte del sistema.

## Sobre el historial de commits

El trabajo se hizo sin control de versiones compartido, en las computadoras del laboratorio. El requisito de
entregar mediante un repositorio de GitHub se conoció cinco días antes de la entrega final. Pedro González reunió
todos los archivos, los ordenó con la estructura actual y los subió en **un único commit**. Ese commit incluye a
Andrés Domínguez y a Daniel Suazo como coautores (`Co-authored-by`), así que GitHub muestra a los tres integrantes
como contribuidores.

La división del trabajo está documentada aquí y en los documentos de `docs/`, no en el historial de git. Preferimos
decirlo así, en lugar de repartir los archivos en varios commits artificiales que no reflejarían cómo se hizo el trabajo.
