from typing import Optional
import quickfix as fix
import logging
import os
import time

# -------------------------
# 1. Aplicación QuickFIX
# -------------------------

class TestFixApplication(fix.Application):
    """
    Implementación de quickfix.Application para probar conexión FIX y
    enviar una orden NewOrderSingle de prueba tras el LOGON.

    - Registra eventos importantes (creación de sesión, logon, logout, mensajes).
    - Añade usuario/contraseña (tags 553 y 554) en el Logon si se configuran.
    - Envía una orden simple (D) al recibir el primer LOGON.
    """

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        quantity: Optional[float] = None,
        price: Optional[float] = None,
    ):
        super().__init__()
        self.logger = logging.getLogger(self.__class__.__name__)
        self.username = username
        self.password = password
        self.symbol = symbol
        self.side = side
        self.quantity = quantity
        self.price = price
        self._order_sent = False  # Para no enviar la orden más de una vez

    def onCreate(self, sessionID):
        self.logger.info("Sesión creada: %s", sessionID)

    def onLogon(self, sessionID):
        self.logger.info(">>> LOGON recibido: %s", sessionID)

        # Enviar orden de prueba una sola vez si tenemos parámetros
        if not self._order_sent and self.symbol and self.side and self.quantity and self.price:
            try:
                self.send_test_order(sessionID)
                self._order_sent = True
            except Exception as exc:  # noqa: BLE001
                self.logger.error("Error enviando orden de prueba: %s", exc, exc_info=True)

    def onLogout(self, sessionID):
        self.logger.info(">>> LOGOUT recibido: %s", sessionID)

    def toAdmin(self, message, sessionID):
        """
        Se ejecuta antes de enviar mensajes administrativos (incluido Logon).
        Aquí agregamos usuario (553) y password (554) si están configurados.
        """
        self.logger.debug("toAdmin (%s): %s", sessionID, message)

        # Determinar el tipo de mensaje (MsgType)
        msg_type = fix.MsgType()
        message.getHeader().getField(msg_type)

        # Solo añadimos credenciales en el Logon (MsgType = A)
        if msg_type.getValue() == fix.MsgType_Logon and self.username and self.password:
            message.setField(fix.StringField(553, self.username))
            message.setField(fix.StringField(554, self.password))
            self.logger.info(
                "Agregando credenciales FIX (553/554) en Logon para sesión %s",
                sessionID,
            )

    def fromAdmin(self, message, sessionID):
        self.logger.debug("fromAdmin (%s): %s", sessionID, message)

    def toApp(self, message, sessionID):
        self.logger.info("toApp (%s): %s", sessionID, message)

    def fromApp(self, message, sessionID):
        self.logger.info("fromApp (%s): %s", sessionID, message)

    # -------------------------
    # Envío de orden de prueba
    # -------------------------

    def send_test_order(self, sessionID) -> None:
        """
        Envía un mensaje NewOrderSingle (MsgType=D) sencillo usando los
        parámetros configurados en la aplicación.
        """
        self.logger.info(
            "Enviando orden de prueba: symbol=%s side=%s qty=%s price=%s",
            self.symbol,
            self.side,
            self.quantity,
            self.price,
        )

        # Creamos el mensaje FIX genérico
        message = fix.Message()

        # Cabecera: MsgType = D (NewOrderSingle)
        header = message.getHeader()
        header.setField(fix.MsgType(fix.MsgType_NewOrderSingle))

        # Campos obligatorios típicos para NewOrderSingle
        cl_ord_id = f"TEST-{int(time.time())}"  # ID único por orden

        message.setField(fix.ClOrdID(cl_ord_id))
        # HandlInst '1' = Orden de ejecución automática, privada, sin intervención del broker
        message.setField(fix.HandlInst("1"))
        message.setField(fix.Symbol(self.symbol))
        message.setField(fix.Side(self.side))  # '1' = Compra, '2' = Venta
        message.setField(fix.TransactTime())
        # Orden limitada
        message.setField(fix.OrdType(fix.OrdType_LIMIT))
        message.setField(fix.OrderQty(self.quantity))
        message.setField(fix.Price(self.price))
        # TimeInForce DAY (Válido por el día)
        message.setField(fix.TimeInForce(fix.TimeInForce_DAY))

        fix.Session.sendToTarget(message, sessionID)
        self.logger.info("Orden de prueba enviada. ClOrdID=%s", cl_ord_id)


# -------------------------
# 2. Ayudante para preguntar datos
# -------------------------

def ask(prompt: str, default: Optional[str] = None) -> str:
    """Solicita una entrada al usuario por consola con un valor por defecto."""
    if default is not None:
        text = input(f"{prompt} [{default}]: ")
        text = text.strip()
        return text if text else default
    return input(f"{prompt}: ").strip()


# -------------------------
# 3. Plantilla de configuración
# -------------------------

CONFIG_TEMPLATE = """
[DEFAULT]
# 1) Tipo de conexión: este proceso es el iniciador (cliente FIX)
ConnectionType=initiator

# 2) Reintento de conexión cada N segundos si se cae la red / servidor
ReconnectInterval=60

# 3) Heartbeat (intervalo de latidos) en segundos
HeartBtInt={heart_bt}

# 4) Ventana de tiempo en la que la sesión está activa
StartTime=00:00:00
EndTime=23:59:59

# 5) Validación y manejo de mensajes/secuencias
UseDataDictionary=N
ValidateSequenceNumbers=Y

# 6) Control de latencia: mensajes con más de MaxLatency segundos se consideran viejos
CheckLatency=Y
MaxLatency=120

# 7) Directorios para store (secuencias/mensajes) y logs internos de QuickFIX
FileStorePath=store
FileLogPath=log

# 8) Manejo de errores de secuencia: reset en distintos eventos
ResetOnLogon=Y
ResetOnLogout=Y
ResetOnDisconnect=Y

[SESSION]
# Versión FIX (BeginString, tag 8)
BeginString={begin_string}

# Identificadores únicos de la empresa (SenderCompID = 49, TargetCompID = 56)
SenderCompID={sender_comp}
TargetCompID={target_comp}

# Datos de la conexión TCP al servidor FIX
SocketConnectHost={host}
SocketConnectPort={port}
"""


def build_config_file(
    filename: str,
    host: str,
    port: int,
    begin_string: str,
    sender_comp: str,
    target_comp: str,
    heart_bt: int,
) -> None:
    """
    Genera un archivo .cfg de QuickFIX con los parámetros proporcionados.
    """
    config_str = CONFIG_TEMPLATE.format(
        host=host,
        port=port,
        begin_string=begin_string,
        sender_comp=sender_comp,
        target_comp=target_comp,
        heart_bt=heart_bt,
    )

    with open(filename, "w", encoding="utf-8") as f:
        f.write(config_str)

    # Creamos directorios para store y log si no existen
    os.makedirs("store", exist_ok=True)
    os.makedirs("log", exist_ok=True)


# -------------------------
# 4. Función Principal (Main)
# -------------------------

def main():
    # Nombre del archivo de log
    log_filename = "fix_tester_debug.log"

    # Configuración de logs: Salida a consola Y a archivo de texto
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        handlers=[
            logging.FileHandler(log_filename, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )

    print("=== Tester FIX con QuickFIX/Python ===")
    print(f"Los registros se guardarán en: {log_filename}")
    print("Incluye: Logon, Heartbeats, secuencias, latencia y orden de prueba (NewOrderSingle)\n")
    print("Introduce los datos de la sesión FIX (o Enter para usar el valor por defecto)\n")

    host = ask("Host FIX", "127.0.0.1")
    port_str = ask("Puerto FIX", "9876")
    begin_string = ask("BeginString (versión FIX)", "FIX.4.4")
    sender_comp = ask("SenderCompID (tu ID FIX)", "CLIENT1")
    target_comp = ask("TargetCompID (ID del servidor)", "SERVER")
    heart_bt_str = ask("HeartBtInt (segundos)", "30")

    print("\n--- Credenciales opcionales para Logon FIX (tags 553/554) ---")
    print("Si tu broker no requiere usuario/contraseña, puedes dejar estos campos vacíos.\n")
    username = ask("Usuario FIX (tag 553)", "")
    password = ask("Password FIX (tag 554)", "")

    print("\n--- Parámetros de la orden de prueba (NewOrderSingle) ---")
    print("Estos datos se usarán para enviar UNA orden de prueba al recibir LOGON.\n")
    symbol = ask("Símbolo (tag 55)", "TEST")
    side = ask("Side (tag 54) - 1=Buy, 2=Sell", "1")
    qty_str = ask("Cantidad (tag 38)", "1")
    price_str = ask("Precio (tag 44)", "100")

    try:
        port = int(port_str)
        heart_bt = int(heart_bt_str)
        quantity = float(qty_str)
        price = float(price_str)
    except ValueError:
        print("Error: Puerto, HeartBtInt, Cantidad y Precio deben ser numéricos.")
        return

    cfg_filename = "quickfix_test.cfg"
    build_config_file(
        filename=cfg_filename,
        host=host,
        port=port,
        begin_string=begin_string,
        sender_comp=sender_comp,
        target_comp=target_comp,
        heart_bt=heart_bt,
    )

    print(f"\nArchivo de configuración generado: {cfg_filename}")
    print("Contenido básico (puedes editarlo si lo necesitas):\n")
    with open(cfg_filename, encoding="utf-8") as f:
        print(f.read())

    # Crear componentes QuickFIX
    application = TestFixApplication(
        username=username or None,
        password=password or None,
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
    )
    settings = fix.SessionSettings(cfg_filename)
    store_factory = fix.FileStoreFactory(settings)
    # Log_factory maneja los logs de los mensajes FIX crudos
    log_factory = fix.FileLogFactory(settings) 
    initiator = fix.SocketInitiator(application, store_factory, settings, log_factory)

    print("Iniciando initiator FIX...")
    initiator.start()
    print("Initiator en marcha.")
    print("Tras el LOGON, se intentará enviar una orden NewOrderSingle de prueba.")
    print("Revisa los logs y la contraparte FIX para confirmar que la orden llegó.")
    print("Pulsa Ctrl+C para detener.\n")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nDeteniendo initiator...")
    finally:
        initiator.stop()
        print("Initiator detenido. Fin.")


if __name__ == "__main__":
    main()