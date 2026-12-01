# PLC Schneider Modicon TM221CE24T

| Archivo | Contenido |
|---|---|
| `Proyecto_PIA_Safe.smbp` | Proyecto de **EcoStruxure Machine Expert – Basic** (antes SoMachine Basic), proyecto "Demostraciones" |
| `Programa_PLC_TM221_Demostraciones.pdf` | Impresión completa del proyecto (63 páginas): hardware, ETH1/Modbus TCP, tabla de símbolos y todos los rungs en ladder |

* Ethernet ETH1: `10.40.43.150/24`, servidor Modbus TCP en el puerto 502 (unit ID 1).
* Interfaz con la PC de inspección: [`inspection_app/PLC_REGISTERS.md`](../inspection_app/PLC_REGISTERS.md).
* Interfaz con el cobot: `%MW230–234` (trabajo, argumentos, secuencia), `%MW236` (secuencia terminada), `%MW237` (error).
* Explicación del ciclo, alarmas y riesgos: [docs/integracion.md](../docs/integracion.md).
