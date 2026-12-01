# Modelos 3D (STL)

## `Carrito/`: piezas inspeccionadas

| Archivo | Variante |
|---|---|
| `Correctos/Top.STL`, `Middle.STL`, `Base.STL` | T-OK, M-OK, B-OK |
| `Defectos/Top/Top_windshields.STL` | T-WS sin aberturas de parabrisas |
| `Defectos/Top/Top_ventanas.STL` | T-DW sin ventanas de puertas |
| `Defectos/Top/Top_deforme.STL` | T-BX carrocería en forma de caja |
| `Defectos/Middle/Middle_asientos.STL` | M-NS sin asientos |
| `Defectos/Middle/Middle_asientos_fusion.STL` | M-FS asientos delanteros fusionados |
| `Defectos/Middle/Middle_asientos_deforme.STL` | M-BS asientos en forma de bloque |
| `Defectos/Base/Base_conectores.STL` | B-NP sin conectores |
| `Defectos/Base/Base_llantas.STL` | B-SW ruedas cuadradas |
| `Defectos/Base/Base_deformado.STL` | B-DC contorno deformado |
| `Booster_Middle.STL` | No corresponde a ninguna categoria del modelo, esta pieza se usa unicamente para "elevar" la altura de las piezas tipo Middle para que su altura coicidan con las tipo Base, se usa con fines de facilitar la "toma" de la pieza por el brazo colaborativo en la banda transportadora. |

El defecto de color (`*-WC`) es la pieza correcta impresa en filamento verde.
Colores correctos: Top morado, Middle amarillo, Base negro.

*(Equipo: revisar que la correspondencia archivo → variante sea correcta.)*

## `ServoBase/`: estación de inspección

Base, tambor de la tornamesa (con soportes para la ESP32, el servo y el sensor IR), plato magenta con tope y torre de
la cámara con separadores.
