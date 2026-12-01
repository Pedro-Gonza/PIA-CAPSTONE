"""
Spanish texts for the operator interface.

EXACT: English text -> Spanish (keys are matched case-insensitively; an UPPERCASE source gives an UPPERCASE
translation). PATTERNS: (regex over one whole segment, replacement) for texts that contain numbers or names.
Texts are split at " · ", runs of 3+ spaces and new lines before matching, so each piece is looked up alone.
Anything not found stays in English.
"""

PIECES = {"top": "Superior", "middle": "Media", "base": "Base", "no piece": "Sin pieza"}


def _piece(t, tr):
    p = PIECES.get(t.strip().lower())
    return p if p is not None else tr(t)


EXACT = {
    # ---------------------------------------------------------------- top bar, banner, tabs
    "AI Vision Inspector": "Inspector de visión IA",
    "Inspection Station 01": "Estación de inspección 01",
    "Desk Assembly Line": "Línea de ensamblaje",
    "Turntable": "Mesa giratoria", "Plate": "Plato", "Camera": "Cámara", "Light": "Luz", "PLC": "PLC",
    "CONNECTED": "Conectado", "DISCONNECTED": "Desconectado", "DISABLED": "Desactivado",
    "MANUAL (DEMO)": "Manual (demo)", "MANUAL": "Manual", "AUTO": "Auto", "MODE": "Modo",
    "STOP": "Paro", "ON": "Encendida", "OFF": "Apagada",
    "HOME": "Inicio", "HOMING": "Regresando", "PARKED": "Estacionado", "UNKNOWN": "Desconocido",
    "INSPECTING": "Inspeccionando", "ROTATING": "Girando", "JOG": "Ajuste", "STOPPED": "Detenido (paro)",
    "FAULT": "Falla", "OFFLINE": "Sin conexión", "CELL CHECK": "Verificando celda", "MOVING": "En movimiento",
    "Operation": "Operación", "Statistics": "Estadísticas", "Configuration": "Configuración", "Log": "Registro",
    "DEMO MODE": "Modo demo", "SIMULATOR": "Simulador",
    "DEMO MODE - real turntable, camera and AI model.  No Modbus: the PLC / cobot steps are done by the operator.":
        "Modo demo - mesa, cámara y modelo IA reales.  Sin Modbus: los pasos del PLC / cobot los hace el operador.",
    "PLC OFFLINE - the turntable will not move until the PLC link is back.":
        "PLC sin conexión - la mesa no se moverá hasta que vuelva el enlace con el PLC.",
    "STOPPED - plate position unknown. Press HOME to continue.  The cobot is held out.":
        "Detenido - posición del plato desconocida. Presione INICIO para continuar.  El cobot se mantiene fuera.",
    "TURNTABLE FAULT - manual intervention required, then press HOME.  The cobot is held out.":
        "Falla de la mesa - se requiere intervención manual; luego presione INICIO.  El cobot se mantiene fuera.",
    "CYCLE INTERRUPTED - take the piece off by hand, then RESOLVE.  The cobot is held out.":
        "Ciclo interrumpido - retire la pieza a mano y luego RESOLVER.  El cobot se mantiene fuera.",
    "Not for production decisions.": "No apto para decisiones de producción.",
    # ---------------------------------------------------------------- cycle stepper
    "Cycle": "Ciclo", "Piece loaded": "Pieza cargada", "Capture 8 views": "Captura 8 vistas",
    "AI: piece type": "IA: tipo de pieza", "AI: defects": "IA: defectos", "Decision": "Decisión",
    "PLC: result": "PLC: resultado", "Cobot unload": "Descarga cobot", "Homing": "Regreso al inicio",
    "manual": "manual", "operator": "operador", "cobot": "cobot", "by hand": "a mano", "clear": "libre",
"acknowledged": "confirmado", "sending": "enviando", "same pass": "misma pasada",
    "cell check": "verificando celda", "press HOME": "presione INICIO", "stopped": "detenido",
    "failed": "falló", "disconnected": "desconectado", "no piece?": "¿sin pieza?", "no piece": "sin pieza",
    "PLC off": "PLC apagado", "camera": "cámara", "not started": "sin iniciar", "STOP pressed": "PARO presionado",
    "operator: EMPTY": "operador: VACÍO",
    # ---------------------------------------------------------------- views, verdict
    "Turntable views": "Vistas de la mesa", "WAITING": "En espera", "CAPTURING": "Capturando",
    "camera failed": "falló la cámara", "AI VERDICT": "Veredicto IA", "ANALYSING": "Analizando",
    "PASS": "Aprobada", "REJECT": "Rechazada", "REVIEW": "Revisión", "DEFECT": "Defecto",
    "OPERATOR CHECK": "Verificación del operador", "NO RESULT": "Sin resultado",    "SUSPECT": "Sospechosa", "UNCERTAIN": "Incierto", "EMPTY": "Vacío", "EMPTY PLATE?": "¿Plato vacío?",
    "PLATE EMPTY": "Plato vacío", "No piece": "Sin pieza", "the operator must confirm": "el operador debe confirmarlo",
    "confirmed by the operator": "confirmado por el operador", "decided by the operator": "decidido por el operador",
    "Decided by the operator": "Decidido por el operador", "LABELS: ON": "Etiquetas: sí",
    "LABELS: OFF": "Etiquetas: no", "LABELS: N/A": "Etiquetas: n/d", "colour check not active":
        "control de color inactivo", "Low defect-type confidence": "Baja confianza del tipo de defecto",
"Click a photo to enlarge it.": "Haga clic en una foto para ampliarla.",
    "< PREV": "< Anterior", "NEXT >": "Siguiente >", "CLOSE": "Cerrar",
    "(arrow keys: previous / next view)": "(flechas: vista anterior / siguiente)",
    "Labels: still being computed...": "Etiquetas: aún calculándose...",
    "the AI thinks the plate is empty": "la IA cree que el plato está vacío", "no AI result": "sin resultado de IA",
    # ---------------------------------------------------------------- right column
    "CELL STATUS": "Estado de la celda", "Control": "Control", "START INSPECTION": "Iniciar inspección",
    "AI evidence": "Evidencia IA", "Piece type (white line = operator-check limit)":
        "Tipo de pieza (línea = límite de verificación)", "defect probability": "prob. de defecto",
    "max defect probability": "máx. probabilidad de defecto", "WAITING FOR INSPECTION": "Esperando inspección",
    "READY": "Lista", "Ready.": "Lista.", "Load a piece and press START.": "Cargue una pieza y presione INICIAR.",
    "Ready. Load a piece and press START.": "Lista. Cargue una pieza y presione INICIAR.",
    "Waiting for a piece.": "Esperando una pieza.", "Inspection in progress.": "Inspección en curso.",
    "HOME REQUIRED": "Se requiere ir al inicio", "Plate position unknown.": "Posición del plato desconocida.",
    "Press HOME before inspecting.": "Presione INICIO antes de inspeccionar.",
    "Plate not confirmed at home - press HOME first.": "Plato no confirmado en inicio - presione INICIO primero.",
    "Press HOME to bring the turntable back.": "Presione INICIO para regresar la mesa.",
    "AI ANALYSING": "IA analizando", "Identifying the piece, then scanning every view for defects.":
        "Identificando la pieza y revisando cada vista en busca de defectos.",
    "Turntable rotating, one photo per stop.": "Mesa girando, una foto por parada.",
    "Waiting for the operator's decision.": "Esperando la decisión del operador.",
    "Waiting for your decision on the current piece.": "Esperando su decisión sobre la pieza actual.",
    "AI is analysing - the turntable stays still.": "La IA está analizando - la mesa permanece quieta.",
    "Handing the result to the PLC.": "Entregando el resultado al PLC.",
    "Waiting for the cobot to take the piece out - the turntable stays still.":
        "Esperando que el cobot retire la pieza - la mesa permanece quieta.",
    "Making sure the cobot is clear before the turntable moves.":
        "Asegurando que el cobot esté fuera antes de mover la mesa.",
    "Waiting for the PLC to confirm the cobot is clear of the turntable.":
        "Esperando que el PLC confirme que el cobot está fuera de la mesa.",
    "Waiting for the PLC to confirm the cobot is outside the turntable zone. STOP cancels.":
        "Esperando que el PLC confirme que el cobot está fuera de la zona. PARO cancela.",
    "PLC: sending the result...": "PLC: enviando el resultado...", "Homing the turntable...": "Regresando la mesa...",
    "Turntable home - ready for the next piece.": "Mesa en inicio - lista para la siguiente pieza.",
    "Turntable home - the cobot may load.": "Mesa en inicio - el cobot puede cargar.",
    "Overhead light ON...": "Encendiendo la luz superior...",
    "Confirmed by the operator - nothing to sort": "Confirmado por el operador - nada que clasificar",
    "Plate empty": "Plato vacío", "Piece out": "Pieza fuera",
    "PLC has 'plate empty'. Waiting for the PLC to confirm the cell is clear...":
        "El PLC recibió 'plato vacío'. Esperando que confirme que la celda está libre...",
    "PIECE READY TO UNLOAD": "Pieza lista para descargar", "PIECE REMOVED": "Pieza retirada",
    "Take the piece off the turntable, then press PIECE REMOVED.":
        "Retire la pieza de la mesa y presione PIEZA RETIRADA.",
    "OPEN OPERATOR CHECK": "Abrir verificación del operador", "RE-INSPECT": "Reinspeccionar",
    "RE-INSPECTING": "Reinspeccionando", "CAMERA ERROR": "Error de cámara", "AI ERROR": "Error de IA",
    "Capture incomplete.": "Captura incompleta.", "CYCLE INTERRUPTED": "Ciclo interrumpido",
    "PIECE REMOVED - RESOLVE": "Pieza retirada - resolver", "Resolve": "Resolver", "RESOLVED": "Resuelto",
    "ABORTED": "Abortado", "INCOMPLETE": "Incompleto", "INTERRUPTED": "Interrumpido",
    "Nothing was sent to the PLC.": "No se envió nada al PLC.",
    "The model could not evaluate this piece.": "El modelo no pudo evaluar esta pieza.",
    "The cobot is held out. The piece must be taken off by hand.":
        "El cobot se mantiene fuera. La pieza se debe retirar a mano.",
    "Take the piece off the turntable by hand, check the cell is clear, then press RESOLVE. Afterwards HOME the turntable.":
        "Retire la pieza a mano, verifique que la celda esté libre y presione RESOLVER. Después lleve la mesa a INICIO.",
    "The cycle is logged as ABORTED.": "El ciclo queda registrado como ABORTADO.",
    "Nothing more is sent to the PLC for this piece.": "No se envía nada más al PLC para esta pieza.",
    "Nothing was sent to the PLC. Check the camera, HOME and run the inspection again.":
        "No se envió nada al PLC. Revise la cámara, vaya a INICIO y repita la inspección.",
    "Nothing was sent to the PLC. Check the turntable, HOME it and run the inspection again.":
        "No se envió nada al PLC. Revise la mesa, llévela a INICIO y repita la inspección.",
    "Nothing was sent to the PLC. HOME the plate, then run the inspection again.":
        "No se envió nada al PLC. Lleve el plato a INICIO y repita la inspección.",
    "AUTO: the inspection starts when the cobot has loaded a piece (or press START).":
        "AUTO: la inspección inicia cuando el cobot carga una pieza (o presione INICIAR).",
    "AUTO - inspection starts when the PLC reports a new piece":
        "AUTO - la inspección inicia cuando el PLC reporta una pieza nueva",
    # ---------------------------------------------------------------- operator pop-up and dialogs
    "Operator check": "Verificación del operador", "1   PIECE TYPE": "1   Tipo de pieza",
    "2   RESULT": "2   Resultado", "2   CONFIRM THE PLATE IS EMPTY": "2   Confirme que el plato está vacío",
    "GOOD": "Buena", "DEFECTIVE": "Defectuosa", "RE-INSPECT THIS PIECE": "Reinspeccionar esta pieza",
    "Pick the piece type first.  Esc = STOP turntable.": "Elija primero el tipo de pieza.  Esc = PARO de la mesa.",
    "NO PIECE": "Sin pieza", "plate empty": "plato vacío",
    "AN EMPTY PLATE TELLS THE COBOT THE TURNTABLE IS FREE": "Un plato vacío le indica al cobot que la mesa está libre",
    "The cobot will then place a NEW piece on the plate. If a piece is still there, the new piece will be crashed onto it. Look at the turntable itself, not only at the photos.":
        "El cobot colocará entonces una pieza NUEVA en el plato. Si todavía hay una pieza, la nueva chocará contra "
        "ella. Mire la mesa directamente, no solo las fotos.",
    "The AI did not detect an empty plate.": "La IA no detectó un plato vacío.",
    "I have looked at the turntable myself: there is NO piece on it.":
        "Revisé la mesa personalmente: NO hay ninguna pieza.",
    "CONFIRM: PLATE IS EMPTY": "Confirmar: plato vacío", "Plate empty?": "¿Plato vacío?",
    "Mark the turntable as EMPTY?": "¿Marcar la mesa como VACÍA?",
    "Yes, the plate is empty": "Sí, el plato está vacío",
    "Nothing will be sorted. The PLC is told the plate is free, the turntable homes and the cobot will LOAD A NEW PIECE onto it.":
        "No se clasificará nada. Se le indica al PLC que el plato está libre, la mesa regresa al inicio y el cobot "
        "CARGARÁ UNA PIEZA NUEVA en él.",
    "If there is any piece on the plate, press Cancel.": "Si hay alguna pieza en el plato, presione Cancelar.",
    "WRONG COLOUR: this piece is DEFECTIVE. Only the piece type needs your decision.":
        "COLOR INCORRECTO: esta pieza es DEFECTUOSA. Solo debe decidir el tipo de pieza.",
    "The piece type you choose is sent to the PLC (it sets the cobot's pick height).":
        "El tipo de pieza elegido se envía al PLC (define la altura de agarre del cobot).",
    "Confirm: good": "Confirmar: buena", "Confirm: defective": "Confirmar: defectuosa",
    "Yes, good": "Sí, buena", "Yes, defective": "Sí, defectuosa", "CANCEL": "Cancelar",
    "The PLC gets this piece type and sends it to the good line.":
        "El PLC recibe este tipo de pieza y la envía a la línea de buenas.",
    "The PLC gets this piece type and sends it to the reject bin.":
        "El PLC recibe este tipo de pieza y la envía al contenedor de rechazo.",
    "Hands clear?": "¿Manos fuera?", "Is the piece off the turntable and are your hands clear?":
        "¿La pieza está fuera de la mesa y sus manos están fuera?",    "Is the piece off the turntable and the cell clear?": "¿La pieza está fuera de la mesa y la celda libre?",
    "Yes, resolved": "Sí, resuelto", "Abort cycle": "Abortar ciclo", "Yes, abort": "Sí, abortar",
    "Exit?": "¿Salir?", "A cycle is in progress.": "Hay un ciclo en curso.", "Stop & exit": "Detener y salir",
    "The turntable will be stopped and the PLC told the turntable state is unknown.":
        "La mesa se detendrá y se le indicará al PLC que su estado es desconocido.",
    "Language": "Idioma", "Restart": "Reiniciar",
    "Takes a few seconds. The turntable must be homed again afterwards.":
        "Toma unos segundos. Después hay que llevar la mesa al inicio de nuevo.",
    "Crop region check": "Verificación de la región de recorte",
    "Every piece must sit fully inside it.": "Toda pieza debe quedar completamente dentro.",
    "light state unknown": "estado de la luz desconocido",
    "PLC: new piece on the turntable. MANUAL mode - press START.":
        "PLC: pieza nueva en la mesa. Modo MANUAL - presione INICIAR.",
    # variant descriptions and flags (pipeline.json)
    "correct": "correcta", "no front/rear windshield openings": "sin aberturas de parabrisas",
    "no door-window openings": "sin aberturas de ventanas", "box-shaped shell": "carcasa en forma de caja",
    "wrong colour": "color incorrecto", "no seats": "sin asientos", "front seats fused": "asientos delanteros fusionados",
    "blocky seats": "asientos en bloque", "no peg connectors": "sin conectores de clavija",
    "square wheels": "ruedas cuadradas", "deformed contour": "contorno deformado",
    "no piece on the plate": "sin pieza en el plato", "missing": "faltante", "fused": "fusionado", "shape": "forma",
    "PLATE NOT ALIGNED": "Plato no alineado", "NOT ALIGNED": "No alineado", "not aligned": "no alineado",
    "The turntable did not start: the plate is not at home.": "La mesa no arrancó: el plato no está en inicio.",
    "Nothing was sent to the PLC. Press HOME, then START the inspection again.":
        "No se envió nada al PLC. Presione INICIO y luego inicie la inspección de nuevo.",
    "Press HOME, then START.": "Presione INICIO y luego INICIAR.",
    "RUNNING": "En marcha", "WRONG COLOUR": "Color incorrecto", "NO PROGRAM": "Sin programa", "min %": "mín. %",
    "PLC PROGRAM NOT RUNNING - the PLC answers, but its program is stopped (STOP?). The turntable will not move.":
        "PROGRAMA DEL PLC DETENIDO - el PLC responde, pero su programa está parado (¿STOP?). La mesa no se moverá.",
    "PLC connected but its PROGRAM is not running (PLC in STOP?) - the turntable won't move.":
        "PLC conectado, pero su PROGRAMA no se ejecuta (¿PLC en STOP?) - la mesa no se moverá.",
    # v5.3: plate returns home after the photos, before the PLC is told
    "SPIN BACK": "Regreso", "spin back": "regreso", "spinning back to home": "regresando al inicio",
    "HOME · PIECE": "Inicio · pieza", "after homing": "tras el retorno",
    "Result ready - waiting for the turntable to be home.": "Resultado listo - esperando que la mesa llegue al inicio.",
    "Result ready - it goes to the PLC as soon as the turntable is home.":
        "Resultado listo - se envía al PLC en cuanto la mesa esté en el inicio.",
    "Spin back finished": "Regreso terminado",
    "  Light ON during the inspection photos": "  Luz ENCENDIDA durante las fotos de inspección",
    "Applies to production and DEMO alike. The colour check only works under the lighting its reference photos were taken with.":
        "Aplica igual en producción y DEMO. La revisión de color solo funciona con la iluminación con la que se tomaron sus fotos de referencia.",
    "8 photos taken - plate spinning back CCW (cobot held out).":
        "8 fotos tomadas - el plato regresa al inicio en sentido antihorario (cobot fuera).",
    "Re-inspection starts as soon as the plate is home.": "La reinspección empieza en cuanto el plato esté en el inicio.",
    "Plate home - re-inspecting the same piece (the cobot stays out).":
        "Plato en el inicio - reinspeccionando la misma pieza (el cobot sigue fuera).",
    "Re-inspection could not start - press START again.": "La reinspección no pudo empezar - presione INICIAR de nuevo.",
    "Taking all 8 photos again once the plate is home.": "Se tomarán de nuevo las 8 fotos cuando el plato esté en el inicio.",
    "Turntable home and empty. The cobot may load the next piece.":
        "Mesa en el inicio y vacía. El cobot puede cargar la siguiente pieza.",
    "ESP32 reported an error while spinning back - nothing is sent to the PLC.":
        "La ESP32 reportó un error al regresar - no se envía nada al PLC.",
    "HOMING FAILED after the inspection - nothing is sent to the PLC. Manual intervention needed; the cobot stays blocked.":
        "FALLÓ EL RETORNO AL INICIO tras la inspección - no se envía nada al PLC. Se requiere intervención; el cobot sigue bloqueado.",
    "Yes, piece is off": "Sí, la pieza no está", "The station is then ready for the next piece.":
        "La estación queda lista para la siguiente pieza.",
    "Piece out · Homing the turntable...": "Pieza fuera · Llevando la mesa al inicio...",
"homing finished, HOK": "retorno terminado, HOK",
    # v5.4: modes, simulator photos, rating the label boxes
    "SIMULATOR - all hardware simulated; START asks for 8 photos.  Not for production decisions.":
        "Simulador - todo el hardware simulado; INICIAR pide 8 fotos.  No apto para decisiones de producción.",
    "Choose the 8 photos of one piece (view 1 = 0°, view 8 = 315°)":
        "Elija las 8 fotos de una pieza (vista 1 = 0°, vista 8 = 315°)",
    "Photos": "Fotos", "All files": "Todos los archivos", "Simulated camera": "Cámara simulada",
    "Simulated turntable": "Mesa simulada", "Simulated overhead light": "Luz superior simulada",
    "Include in report": "Incluir en el informe", "Min. confidence": "Confianza mín.", "No box to rate": "Sin recuadros que calificar",
    "RATE THE LABEL BOXES (for the report)": "Califique los recuadros (para el informe)",
    "No box drawn in this view.": "No hay recuadros en esta vista.", "BOX GOOD": "Recuadro bien",
    "BOX WRONG": "Recuadro mal", "over-extended": "demasiado grande", "under-extended": "demasiado pequeño",
    "unrelated object": "objeto ajeno",
    "Camera settings lock: not applicable (simulated camera)":
        "Bloqueo de ajustes de cámara: no aplica (cámara simulada)",
    "no PLC (DEMO)": "sin PLC (demo)",
    "If the camera or the plate has moved, the model developer must recalculate the crop.":
        "Si la cámara o el plato se movieron, el desarrollador del modelo debe recalcular el recorte.",
    # PLC program states (E_BRAZO %MW220) and alarms (ALARMA %MW222)
    "starting": "arrancando", "initialising the Dobot": "inicializando el Dobot", "ready": "listo",
    "picking a piece from the belt": "tomando una pieza de la banda",
    "piece not picked - cleaning the belt": "pieza no tomada - limpiando la banda",
    "holding a piece, waiting to place it on the turntable": "con pieza, esperando para dejarla en la mesa",
    "placing a piece on the turntable": "dejando una pieza en la mesa",
    "moving a piece from storage to assembly": "llevando una pieza del almacén al ensamble",
    "unloading the turntable": "descargando la mesa", "DOBOT ERROR": "ERROR DEL DOBOT",
    "DOBOT ERROR - press START on the PLC panel": "ERROR DEL DOBOT - presione START en el tablero del PLC",
    "piece not picked from the belt": "pieza no tomada de la banda", "belt jam": "atasco en la banda",
    "piece height does not match the piece type": "la altura de la pieza no corresponde al tipo",
    "storage full": "almacén lleno", "Dobot error": "error del Dobot", "PC heartbeat lost": "se perdió el latido del PC",
    "see the PLC panel": "vea el tablero del PLC",
    # ---------------------------------------------------------------- statistics
    "This session": "Esta sesión", "Inspected": "Inspeccionadas", "Passed": "Aprobadas", "Rejected": "Rechazadas",
    "Operator checks": "Verificaciones del operador", "AI - operator agreement": "Acuerdo IA - operador",
    "this session": "esta sesión", "no operator checks yet": "aún sin verificaciones",
    "Session report": "Informe de la sesión", "EXPORT CURRENT SESSION REPORT": "Exportar informe de la sesión",
    "A written report of this session: statistics, every inspection, operator checks, faults and other noteworthy events. Exporting again overwrites this session's report.":
        "Informe escrito de esta sesión: estadísticas, cada inspección, verificaciones del operador, fallas y otros "
        "eventos relevantes. Exportar de nuevo sobrescribe el informe de esta sesión. (El informe está en inglés.)",
    "Saved": "Guardado", "Updated": "Actualizado",
    # ---------------------------------------------------------------- configuration tab
    "Turntable (ESP32)": "Mesa giratoria (ESP32)", "CONNECT": "Conectar", "DISCONNECT": "Desconectar",
    "Commands (each one goes through the same safety checks as the main buttons):":
        "Comandos (cada uno pasa por las mismas verificaciones de seguridad que los botones principales):",
    "g  inspect": "g  inspeccionar", "h  home": "h  al inicio", "a  jog CCW": "a  antihorario",
    "d  jog CW": "d  horario", "s  stop": "s  paro",
    "SERIAL MONITOR   >> sent   << received": "Monitor serie   >> enviado   << recibido",
    "Overhead light (ESP32 #2)": "Luz superior (ESP32 #2)", "o  LIGHT ON (test)": "o  encender luz (prueba)",
    "f  LIGHT OFF (test)": "f  apagar luz (prueba)", "Not connected": "No conectada",
    "The light should switch and the ESP32 answer ON / OFF (serial monitor above). If the turntable reacts instead, the two ports are swapped.":
        "La luz debe cambiar y la ESP32 responder ON / OFF (monitor serie arriba). Si en cambio reacciona la mesa, "
        "los dos puertos están intercambiados.",
    "light ON": "luz encendida", "light OFF": "luz apagada", "state unknown": "estado desconocido",
    "Index": "Índice", "RESTART CAMERA": "Reiniciar cámara", "(-1 = simulated)": "(-1 = simulada)",
    "Camera settings: not applied yet": "Ajustes de cámara: aún no aplicados",
    "Camera settings lock: not applicable (simulated / replay camera)":
        "Bloqueo de ajustes de cámara: no aplica (cámara simulada / repetición)",
    "CHECK CROP REGION": "Verificar región de recorte", "Not delivering images (retrying every 3 s)":
        "No entrega imágenes (reintentando cada 3 s)",    "Running": "Funcionando", "PLC & cobot cell": "PLC y celda del cobot", "Ethernet IP": "IP Ethernet",
    "port": "puerto", "unit": "unidad", "SAVE & CONNECT": "Guardar y conectar", "RECONNECT PLC": "Reconectar PLC",
    "AI model": "Modelo IA", "Inspection model": "Modelo de inspección",    "RELOAD MODEL": "Recargar modelo", "DATA FOLDER": "Carpeta de datos", "ABORT CYCLE": "Abortar ciclo",
    "Dataset capture (DEMO only)": "Captura de dataset (solo demo)",
    "Save the 8 photos of every inspection to the dataset": "Guardar las 8 fotos de cada inspección en el dataset",
    "Piece on the plate": "Pieza en el plato", "use for": "usar para",
    "(train = training, test = evaluation only)": "(train = entrenamiento, test = solo evaluación)", "piece no.": "pieza n.º", "bg": "fondo",
    "Set the piece BEFORE pressing START: its code and number are what the photos are labelled with (e.g. T-OK-4 = correct Top, piece 4). NP = empty plate.":
        "Defina la pieza ANTES de presionar INICIAR: su código y número etiquetan las fotos (p. ej. T-OK-4 = "
        "Superior correcta, pieza 4). NP = plato vacío.",
    "OPEN DATASET FOLDER": "Abrir carpeta del dataset", "OFF - nothing is saved": "Apagado - no se guarda nada",
    "Simulator (no hardware)": "Simulador (sin hardware)","Simulated PLC": "PLC simulado",
    "disabled": "desactivado", "ESP32: idle": "ESP32: inactiva", "ESP32: not connected": "ESP32: no conectada",
    "inspection sequence": "secuencia de inspección", "homing": "regreso al inicio", "jog CCW": "ajuste antihorario",
    "jog CW": "ajuste horario", "State: online": "Estado: en línea", "State: offline": "Estado: sin conexión",
    "State: off": "Estado: apagado", "From PLC: -": "Del PLC: -",
    # ---------------------------------------------------------------- log (most frequent lines)
    "Home reached. The cobot may load the next piece.": "Inicio alcanzado. El cobot puede cargar la siguiente pieza.",
    "Homing the turntable (cobot held out, only STOP accepted).":
        "Regresando la mesa (cobot fuera, solo se acepta PARO).",
    "PLC: cobot clear - turntable may move.": "PLC: cobot fuera - la mesa puede moverse.",
    "PLC: cobot has taken the piece out and is clear.": "PLC: el cobot retiró la pieza y está fuera.",
    "PLC: plate empty confirmed, cell clear.": "PLC: plato vacío confirmado, celda libre.",
    "PLC: new piece on the turntable.": "PLC: pieza nueva en la mesa.",
    "MANUAL mode - press START.": "Modo MANUAL - presione INICIAR.",
    "Motion request cancelled.": "Solicitud de movimiento cancelada.",
    "Turntable controller not connected.": "Controlador de la mesa no conectado.",
    "Turntable controller (ESP32) not connected.": "Controlador de la mesa (ESP32) no conectado.",
    "ESP32 not found automatically - pick its port in CONFIGURATION.":
        "No se encontró la ESP32 automáticamente - elija su puerto en CONFIGURACIÓN.",
    "Overhead light (ESP32 #2) not set up - pick its port in CONFIGURATION.":
        "Luz superior (ESP32 #2) sin configurar - elija su puerto en CONFIGURACIÓN.",
    "Overhead light not connected - inspecting without it (photos may be darker).":
        "Luz superior no conectada - se inspecciona sin ella (las fotos pueden salir más oscuras).",
    "Overhead light did not answer ON - inspecting anyway (check ESP32 #2).":
        "La luz superior no respondió ON - se inspecciona de todos modos (revise la ESP32 #2).",
    "Overhead light disconnected by operator.": "Luz superior desconectada por el operador.",
    "Not during an inspection.": "No durante una inspección.", "Overhead light not connected.":
        "Luz superior no conectada.", "Connect it in CONFIGURATION.": "Conéctela en CONFIGURACIÓN.",
    "Turntable controller disconnected by operator.": "Controlador de la mesa desconectado por el operador.",
    "Pick the ESP32 port first.": "Elija primero el puerto de la ESP32.",
    "Pick the overhead-light ESP32 port first.": "Elija primero el puerto de la ESP32 de la luz.",
    "HOMING FAILED - manual intervention needed. The cobot stays blocked.":
        "FALLÓ EL REGRESO - se requiere intervención manual. El cobot sigue bloqueado.",
    "Jog done: aligned with home.": "Ajuste listo: alineado con inicio.",
    "Jog done: not aligned with home.": "Ajuste listo: no alineado con inicio.",
    "PLC offline - the cobot can't be held out, so the turntable won't move.":
        "PLC sin conexión - no se puede retener al cobot, así que la mesa no se moverá.",
    "Wait for the current analysis to finish.": "Espere a que termine el análisis actual.",
    "Change the language between cycles (no inspection running).":
        "Cambie el idioma entre ciclos (sin inspección en curso).",
    "No active cycle to abort.": "No hay ciclo activo para abortar.",
    "Camera is not delivering images.": "La cámara no entrega imágenes.",
    "Press STOP first - the turntable is moving.": "Presione PARO primero - la mesa se está moviendo.",
    "Re-inspection could not start - press HOME, then START.":
        "La reinspección no pudo iniciar - presione INICIO y luego INICIAR.",
    "ESP32 reported an error during the inspection sequence - manual intervention needed.":
        "La ESP32 reportó un error durante la secuencia - se requiere intervención manual.",
    "Cycle interrupted - remove the piece by hand and press RESOLVE first.":
        "Ciclo interrumpido - retire la pieza a mano y presione RESOLVER primero.",
    "PLC address not valid: IP, port 1-65535, unit 0-255.":
        "Dirección del PLC no válida: IP, puerto 1-65535, unidad 0-255.",
    "Jog ERROR reported by ESP32.": "ERROR de ajuste reportado por la ESP32.",
    "The turntable did not accept the command.": "La mesa no aceptó el comando.",
    "The turntable reported a FAULT. Free the plate by hand, then press HOME.":
        "La mesa reportó una FALLA. Libere el plato a mano y presione INICIO.",
    "No camera image to check.": "No hay imagen de cámara para verificar.",
}


_DAYS = {"Mon": "lun", "Tue": "mar", "Wed": "mié", "Thu": "jue", "Fri": "vie", "Sat": "sáb", "Sun": "dom"}
_MONTHS = {"Jan": "ene", "Feb": "feb", "Mar": "mar", "Apr": "abr", "May": "may", "Jun": "jun", "Jul": "jul",
           "Aug": "ago", "Sep": "sep", "Oct": "oct", "Nov": "nov", "Dec": "dic"}

PATTERNS = [
    (r"LABELS: ON\s+≥(\d+%)", r"Etiquetas: sí  ≥\1"),
    (r"(\S+) \+ WRONG COLOUR", r"\1 + color incorrecto"),
    (r"Label confidence set to (\d+%) \(saved\)\.", r"Confianza de etiquetas fijada en \1 (guardada)."),
    (r"Turntable refused the inspection \('(\w+)'\): the plate is not aligned with home\. Nothing was photographed or sent to the PLC\. Press HOME, then START again\.",
     r"La mesa rechazó la inspección ('\1'): el plato no está alineado con inicio. No se tomó ninguna foto ni se envió nada al PLC. Presione INICIO y luego INICIAR de nuevo."),
    (r"Turntable home \((.+)\)\. The result can now be sent to the PLC\.",
     lambda m, tr: f"Mesa en el inicio ({tr(m.group(1))}). Ya se puede enviar el resultado al PLC."),
    (r"Turntable home \((.+)\)\.", lambda m, tr: f"Mesa en el inicio ({tr(m.group(1))})."),
    (r"(.+) - running the homing sequence before telling the PLC\.",
     lambda m, tr: f"{tr(m.group(1))} - llevando la mesa al inicio antes de avisar al PLC."),
    (r"No end-of-sequence line end from the turntable (\d+) s after the photos",
     r"La mesa no señaló el fin de la secuencia \1 s después de las fotos"),
    (r"#(\d+): (PASS|REJECT|EMPTY) decided - waiting for the turntable to be home before telling the PLC\.",
     lambda m, tr: f"n.º {m.group(1)}: {tr(m.group(2))} decidido - esperando que la mesa esté en el inicio antes de avisar al PLC."),
    (r"(Plate empty|Piece out · cycle [\d.]+ s) · Turntable home - ready for the next piece\.",
     lambda m, tr: ("Plato vacío" if m.group(1) == "Plate empty" else m.group(1).replace("Piece out · cycle", "Pieza fuera · ciclo"))
                   + " · Mesa en el inicio - lista para la siguiente pieza."),
    (r"Move this (.+) to the (good line|reject bin), then confirm the piece is off and your hands are clear\.",
     lambda m, tr: f"Lleve esta {tr(m.group(1))} a {'la línea de buenas' if m.group(2) == 'good line' else 'el contenedor de rechazo'}"
                   " y confirme que la pieza ya no está y que sus manos están fuera."),
    (r"turntable (left its home position|did not get back home) \((.+)\)",
     lambda m, tr: ("la mesa dejó su posición de inicio" if m.group(1).startswith("left") else "la mesa no regresó al inicio")
                   + f" ({tr(m.group(2))})"),
    (r"Cycle #(\d+) INTERRUPTED: (.+)\. Cobot held out \(table state FAULT\)\.",
     lambda m, tr: f"Ciclo n.º {m.group(1)} INTERRUMPIDO: {tr(m.group(2))}. Cobot fuera (estado de mesa FALLA)."),
    (r"Inspection #(\d+): (turntable .+)\.", lambda m, tr: f"Inspección n.º {m.group(1)}: {tr(m.group(2))}."),
    (r"(\d+)/(\d+) boxes rated", r"\1/\2 calificados"),
    (r"#(\d+)\s+·\s+model (\S+)", r"n.º \1  ·  modelo \2"),
    (r"#(\d+): rate the label boxes for the report - click each photo and mark every box\.",
     r"n.º \1: califique los recuadros para el informe - haga clic en cada foto y marque cada recuadro."),
    (r"Simulated piece = (.+) \(in this order, 0° to 315°\)\.", r"Pieza simulada = \1 (en este orden, 0° a 315°)."),
    (r"Choose exactly (\d+) photos \((\d+) chosen\)\.", r"Elija exactamente \1 fotos (\2 elegidas)."),
    (r"Not an image: (.+)", r"No es una imagen: \1"),
    (r"(.+) is (\d+)x(\d+); the model needs (\d+)x(\d+) photos from the station camera\.",
     r"\1 mide \2x\3; el modelo necesita fotos de \4x\5 de la cámara de la estación."),
    (r"PLC ALARM (\d+): (.+)", lambda m, tr: f"ALARMA DEL PLC {m.group(1)}: {tr(m.group(2))}"),
    (r"Waiting for the PLC to confirm the cobot is outside the turntable zone\. STOP cancels\.\nThe PLC holds the turntable: cobot (.+)\.",
     lambda m, tr: "Esperando que el PLC confirme que el cobot está fuera de la zona de la mesa. PARO cancela.\n"
                   f"El PLC retiene la mesa: cobot {tr(m.group(1))}."),
    (r"PLC PROGRAM NOT RUNNING: (.+)", r"PROGRAMA DEL PLC DETENIDO: \1"),
    (r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\d\d) (\w{3}) (\d{4})",
     lambda m, tr: f"{_DAYS[m.group(1)]} {m.group(2)} {_MONTHS.get(m.group(3), m.group(3))} {m.group(4)}"),
    (r"(.+) - ERI - (.+)", lambda m, tr: f"Inspector de visión IA - ERI - {tr(m.group(2))}"),
    (r"([A-Z]-[A-Z]{2}|NP) - (.+?)(\s+\((.+)\))?",
     lambda m, tr: f"{m.group(1)} - {tr(m.group(2))}" + (f"  ({', '.join(tr(x.strip()) for x in m.group(4).split(','))})"
                                                       if m.group(4) else "")),
    (r"([A-Z]-[A-Z]{2}|NP): (.+?)( \+ wrong colour)?",
     lambda m, tr: f"{m.group(1)}: {tr(m.group(2))}" + (" + color incorrecto" if m.group(3) else "")),
    (r"(\S+)  ·  (.+?)( \+ wrong colour)?", lambda m, tr: f"{tr(m.group(1))}  ·  {tr(m.group(2))}" +
                                                         (" + color incorrecto" if m.group(3) else "")),
    (r"Camera (\d+) not found - retrying", r"Cámara \1 no encontrada - reintentando"),
    (r"ESP32 \(ignored\): (.+)", r"ESP32 (ignorado): \1"),
    (r"(?:AI  )?Wrong-colour check active \((.+)\)", r"Control de color activo (\1)"),
    (r"(?:AI  )?Wrong-colour check NOT active: (.+)", r"Control de color INACTIVO: \1"),
    (r"(?:AI  )?Labelling model: (\S+) \((\d+) labels\) - LABELS toggle",
     r"Modelo de etiquetado: \1 (\2 etiquetas) - botón ETIQUETAS"),
    (r"(?:AI  )?Labelling model not loaded: (.+)", r"Modelo de etiquetado no cargado: \1"),
    (r"(?:AI  )?Model (.+): (\S+), (\d+) variants, input (\S+), crop (.+)", r"Modelo \1: \2, \3 variantes, entrada \4, recorte \5"),
    (r"config\.json tidied up for v(\S+) \(settings of older versions removed\)\.",
     r"config.json depurado para v\1 (se quitaron ajustes de versiones anteriores)."),
    # numbers / names inside texts ------------------------------------------------------------------------
    (r"CAPTURING\s+(\d+)/(\d+)", r"Capturando  \1/\2"),
    (r"Inspection #(\d+)", r"Inspección n.º \1"),
    (r"Inspection #(\d+)\s+·\s+(\d+) views", r"Inspección n.º \1  ·  \2 vistas"),
    (r"inspection #(\d+)", r"inspección n.º \1"),
    (r"model (\S+)", r"modelo \1"),
    (r"(\d+) views", r"\1 vistas"), (r"(\d+) views, 1 batch", r"\1 vistas, 1 lote"),
    (r"(\d+) views, one batch on the CPU", r"\1 vistas, un lote en la CPU"),
    (r"view (\d+)/(\d+)", r"vista \1/\2"), (r"(\d+) ms on CPU", r"\1 ms en CPU"),
    (r"Inspection #(\d+): decide the piece type and the result", r"Inspección n.º \1: decida el tipo de pieza y el resultado"),
    (r"Inspection #(\d+) - view (\d+)", r"Inspección n.º \1 - vista \2"),
    (r"View (\d+) of (\d+)", r"Vista \1 de \2"), (r"turntable (\d+)°", r"mesa \1°"),
    (r"This view alone: (\S+) \((\d+%)\)", r"Solo esta vista: \1 (\2)"),
    (r"probability of some defect (\d+%)", r"probabilidad de algún defecto \1"),
    (r"defect (\d+%)", r"defecto \1"), (r"variant (\d+%)", r"variante \1"),
    (r"Piece type (\d+%)", r"Tipo de pieza \1"), (r"piece type\s+(\d+%)", r"tipo de pieza  \1"),
    (r"defect type\s+(\d+%)", r"tipo de defecto  \1"),
    (r"EMPTY\? (\d+%)", r"¿VACÍO? \1"), (r"AI (\d+%)", r"IA \1"), (r"Base (\d+%)", r"Base \1"),
    (r"Top (\d+%)", r"Superior \1"), (r"Middle (\d+%)", r"Media \1"),
    (r"TOP\nAI (\d+%)", r"SUPERIOR\nIA \1"),
    (r"(\d+%) yield", r"\1 rendimiento"), (r"(\d+%) of pieces", r"\1 de las piezas"),
    (r"type (\d+)/(\d+)", r"tipo \1/\2"), (r"good/defect (\d+)/(\d+)", r"buena/defecto \1/\2"),
    (r"evidence in view\(s\) ([\d, ]+)", r"evidencia en vista(s) \1"),
    (r"top variants: (.+)", r"variantes principales: \1"), (r"Model (\S+ \S+)", r"Modelo \1"),
    (r"operator: (PASS|REJECT)", lambda m, tr: "operador: " + tr(m.group(1))),
    (r"AI: (PASS|REJECT)", lambda m, tr: "IA: " + tr(m.group(1))),
    (r"AI suggested (EMPTY|PASS|REJECT)( \((\w+)\))?\.?",
     lambda m, tr: f"La IA sugirió {tr(m.group(1))}" + (f" ({_piece(m.group(3), tr)})" if m.group(3) else "")),
    (r"AI suggested EMPTY\. The PLC is told the plate is free\.",
     "La IA sugirió VACÍO. Se le indica al PLC que el plato está libre."),
    (r"Decided by the operator · AI suggested (.+)", lambda m, tr: "Decidido por el operador · " + tr("AI suggested " + m.group(1))),
    (r"(Top|Middle|Base)", lambda m, tr: _piece(m.group(1), tr)),
    (r"(TOP|MIDDLE|BASE)\nAI (\d+%)", lambda m, tr: f"{_piece(m.group(1), tr).upper()}\nIA {m.group(2)}"),
    (r"NO PIECE\nplate empty · AI (\d+%)", r"SIN PIEZA\nplato vacío · IA \1"),
    (r"(Top|Middle|Base)\s+·\s+decided by the operator",
     lambda m, tr: f"{_piece(m.group(1), tr)}  ·  decidido por el operador"),
    (r"(Top|Middle|Base)\s+·\s+(.+)", lambda m, tr: f"{_piece(m.group(1), tr)}  ·  {tr(m.group(2))}"),
    (r"AI piece type: (\w+) at (\d+%)", lambda m, tr: f"Tipo de pieza IA: {_piece(m.group(1), tr)} al {m.group(2)}"),
    (r"best variant (\S+) \((.+)\) at (\d+%)", r"mejor variante \1 (\2) al \3"),
    (r"AI: the plate looks EMPTY \((\d+%)\)\. Best real piece type: (\w+) at (\d+%)\. Choose NO PIECE only after looking at the turntable\.",
     lambda m, tr: f"IA: el plato parece VACÍO ({m.group(1)}). Mejor tipo de pieza real: {_piece(m.group(2), tr)} al "
                   f"{m.group(3)}. Elija SIN PIEZA solo después de mirar la mesa."),
    (r"Why: (.+?)\.?", lambda m, tr: "Motivo: " + "; ".join(tr(x).rstrip(".") for x in m.group(1).split("; ")) + "."),
    (r"Image quality: (.+)", r"Calidad de imagen: \1"),
    (r"The AI thinks the plate is EMPTY \((\d+%)\) - the operator must confirm it with their own eyes\.?",
     r"La IA cree que el plato está VACÍO (\1) - el operador debe confirmarlo con sus propios ojos."),
    (r"Piece type confidence (\d+%) is below (\d+%) - the cobot's pick height depends on it\.?",
     r"Confianza del tipo de pieza \1 por debajo del \2 - de ella depende la altura de agarre del cobot."),
    (r"Wrong colour \(score (\S+) > limit (\S+)\) - the piece is DEFECTIVE regardless of anything else\.?",
     r"Color incorrecto (puntaje \1 > límite \2) - la pieza es DEFECTUOSA sin importar lo demás."),
    (r"Colour could not be measured in (\d+) of (\d+) views \(magenta plate or piece not found\) - check the colour by eye\.?",
     r"No se pudo medir el color en \1 de \2 vistas (no se encontró el plato magenta o la pieza) - revise el color a simple vista."),
    (r"The AI also thinks the plate is empty \((\d+%)\)\.", r"La IA también cree que el plato está vacío (\1)."),
    (r"WARNING: the AI thinks there IS a piece \((\w+) (\d+%)\)\.",
     lambda m, tr: f"ATENCIÓN: la IA cree que SÍ hay una pieza ({_piece(m.group(1), tr)} {m.group(2)})."),
    (r"This is a GOOD\s+(\w+)\?", lambda m, tr: f"¿Esta pieza {_piece(m.group(1), tr)} es BUENA?"),
    (r"This\s+(\w+)\s+is DEFECTIVE\?", lambda m, tr: f"¿Esta pieza {_piece(m.group(1), tr)} es DEFECTUOSA?"),
    (r"Restart the program in (.+)\?", r"¿Reiniciar el programa en \1?"),
    (r"Abort inspection #(\d+)\?", r"¿Abortar la inspección n.º \1?"),
    (r"Low defect-type confidence \((\d+%)\) - the result still goes ahead\.",
     r"Baja confianza del tipo de defecto (\1) - el resultado sigue adelante."),
    (r"cycle (\S+) s", r"ciclo \1 s"),
    (r"PLC has the result\. Cobot taking the piece to the (good line|reject bin)\.\.\.",
     lambda m, tr: "El PLC tiene el resultado. El cobot lleva la pieza a " +
                   ("la línea de buenas..." if m.group(1) == "good line" else "el contenedor de rechazo...")),
    (r"Asking the PLC to hold the cobot out before (.+)\.\.\.",
     lambda m, tr: f"Pidiendo al PLC que retenga al cobot antes de: {tr(m.group(1))}..."),
    (r"Turntable busy \((.+)\) - only STOP is accepted\.",
     lambda m, tr: f"Mesa ocupada ({tr(m.group(1))}) - solo se acepta PARO."),
    (r"ESP32: busy - (.+)", lambda m, tr: "ESP32: ocupada - " + tr(m.group(1))),
    (r"Plate: (\w+)", lambda m, tr: "Plato: " + tr(m.group(1))),
    (r"Reported to PLC: table state (\d+) \((\w+)\), motion request (\d+)",
     r"Enviado al PLC: estado de mesa \1 (\2), solicitud de movimiento \3"),
    (r"heartbeat (\d+)", r"latido \1"), (r"State: (\w+)", lambda m, tr: "Estado: " + tr(m.group(1))),
    (r"From PLC: (.+)", r"Del PLC: \1"),
    (r"last frame (\d+) ms ago", r"último cuadro hace \1 ms"),
    (r"Connected on (\S+)", r"Conectada en \1"),
    (r"light (ON|OFF)", lambda m, tr: "luz " + ("encendida" if m.group(1) == "ON" else "apagada")),
    (r"Piece codes sent to %MW100: (.+), no piece = 0",
     lambda m, tr: "Códigos de pieza enviados a %MW100: " +
                   ", ".join(f"{_piece(k.split(' = ')[0], tr)} = {k.split(' = ')[1]}" for k in m.group(1).split(", "))
                   + ", sin pieza = 0"),
    (r"Operator check below (\d+%) piece-type confidence",
     r"Verificación del operador por debajo del \1 de confianza del tipo de pieza"),
    (r"ON - folder (.+)", r"Encendido - carpeta \1"), (r"Saved this session: (\d+) inspection\(s\)",
                                                         r"Guardadas en esta sesión: \1 inspección(es)"),
    (r"Average cycle (\S+) s \(start to piece out\)", r"Ciclo promedio \1 s (inicio a pieza fuera)"),
    (r"average AI time (\d+) ms", r"tiempo promedio de IA \1 ms"),
    (r"Empty plates confirmed by the operator: (\d+)", r"Platos vacíos confirmados por el operador: \1"),
    (r"AI said 'empty' but there was a piece: (\d+)", r"La IA dijo 'vacío' pero había una pieza: \1"),
    (r"Agreement = operator checks where the operator chose the same piece type AND the same",
     "Acuerdo = verificaciones donde el operador eligió el mismo tipo de pieza Y el mismo"),
    (r"good/defective result as the AI's best guess \((\d+)/(\d+)\)\.",
     r"resultado buena/defectuosa que la mejor estimación de la IA (\1/\2)."),
    (r"(Saved|Updated) (\d\d:\d\d:\d\d):\s+(.+)", lambda m, tr: f"{tr(m.group(1))} {m.group(2)}:  {m.group(3)}"),
    (r"Labels \(information only\): none drawn - (.+)",
     lambda m, tr: "Etiquetas (solo informativas): no se dibuja ninguna - " + tr(m.group(1))),
    (r"Labels \(information only\): no (\S+) label at >= (\d+%) in this view",
     r"Etiquetas (solo informativas): ninguna etiqueta \1 con >= \2 en esta vista"),
    (r"Labels \(information only\): (.+)", r"Etiquetas (solo informativas): \1"),
    (r"piece type uncertain \((\d+%)\)", r"tipo de pieza incierto (\1)"),
    (r"variant uncertain \((\S+) (\d+%)\)", r"variante incierta (\1 \2)"),
    # log lines with numbers --------------------------------------------------------------------------------
    (r"Inspection #(\d+) started \((.+)\)\.", r"Inspección n.º \1 iniciada (\2)."),
    (r"Operator decided (PASS|REJECT) / (\w+) \((agrees with|OVERRIDES) the AI\)\.",
     lambda m, tr: f"El operador decidió {tr(m.group(1))} / {_piece(m.group(2), tr)} "
                   f"({'coincide con' if m.group(3) == 'agrees with' else 'CORRIGE a'} la IA)."),
    (r"#(\d+): (PASS|REJECT) / (\w+) handed over \((.+)\)\.",
     lambda m, tr: f"n.º {m.group(1)}: {tr(m.group(2))} / {_piece(m.group(3), tr)} entregado ({tr(m.group(4))})."),
    (r"#(\d+): EMPTY plate handed over \((.+)\)\.", lambda m, tr: f"n.º {m.group(1)}: plato VACÍO entregado ({tr(m.group(2))})."),
    (r"#(\d+): operator CONFIRMED THE PLATE IS EMPTY \(AI suggested (\w+)\)\.",
     lambda m, tr: f"n.º {m.group(1)}: el operador CONFIRMÓ QUE EL PLATO ESTÁ VACÍO (la IA sugirió {tr(m.group(2))})."),
    (r"#(\d+): wrong colour - result forced to REJECT\.", r"n.º \1: color incorrecto - resultado forzado a RECHAZADA."),
    (r"#(\d+): wrong colour - result forced to REJECT \(overhead light (\w+) during the photos(.*)\)\.",
     lambda m, tr: f"n.º {m.group(1)}: color incorrecto - resultado forzado a RECHAZADA (luz superior "
                   f"{ {'ON': 'ENCENDIDA', 'OFF': 'APAGADA'}.get(m.group(2), m.group(2)) } durante las fotos"
                   + m.group(3).replace("colour score", "puntaje de color").replace("limit", "límite") + ")."),
    (r"Overhead light will be (ON|OFF) during the inspection photos\.",
     lambda m, tr: f"La luz superior estará {'ENCENDIDA' if m.group(1) == 'ON' else 'APAGADA'} durante las fotos de inspección."),
    (r"Labels #(\d+): none drawn \((.+)\)\.", lambda m, tr: f"Etiquetas n.º {m.group(1)}: ninguna ({tr(m.group(2))})."),
    (r"Labels #(\d+): (\d+) (\S+) label\(s\) drawn on (\d+) views\.",
     r"Etiquetas n.º \1: \2 etiqueta(s) \3 en \4 vistas."),
    (r"Labels (shown|hidden) \(labelling model (.+)\)\.",
     lambda m, tr: f"Etiquetas {'visibles' if m.group(1) == 'shown' else 'ocultas'} (modelo de etiquetado {m.group(2)})."),
    (r"Dataset: #(\d+) saved as (.+)\.", r"Dataset: n.º \1 guardado como \2."),
    (r"Overhead light \(ESP32 #2\) connected on (\S+)\. Use the LIGHT ON / OFF test buttons to check it\.",
     r"Luz superior (ESP32 #2) conectada en \1. Use los botones de prueba ENCENDER / APAGAR para comprobarla."),
    (r"Turntable controller connected on (\S+)\. Position unknown - press HOME\.",
     r"Controlador de la mesa conectado en \1. Posición desconocida - presione INICIO."),
    (r"Overhead light did not answer '(\w)' - is the right ESP32 selected\?",
     r"La luz superior no respondió a '\1' - ¿está seleccionada la ESP32 correcta?"),
    (r"(\S+) is the TURNTABLE ESP32 - pick the overhead light's port\.",
     r"\1 es la ESP32 de la MESA - elija el puerto de la luz superior."),
    (r"(\S+) is the overhead-light ESP32 - pick the turntable's port\.",
     r"\1 es la ESP32 de la luz superior - elija el puerto de la mesa."),
    (r"AI #(\d+): (.+)", r"IA n.º \1: \2"),
    (r"PLC (ONLINE|OFFLINE|ERROR): (.+)", lambda m, tr: f"PLC {tr({'ONLINE': 'en línea', 'OFFLINE': 'sin conexión', 'ERROR': 'error'}[m.group(1)])}: {m.group(2)}"),
    (r"(.+) v(\d+\.\d+\.\d+) started\. Data folder: (.+)", r"Inspector de visión IA v\2 iniciado. Carpeta de datos: \3"),
    (r"Session report (written|updated): (.+)",
     lambda m, tr: f"Informe de sesión {'guardado' if m.group(1) == 'written' else 'actualizado'}: {m.group(2)}"),
    (r"STOP pressed - ESP32 told to stop\.(.*)",
     lambda m, tr: "PARO presionado - se ordenó detenerse a la ESP32." +
                   (" Posición del plato desconocida: presione INICIO antes de continuar." if m.group(1) else "")),
]
