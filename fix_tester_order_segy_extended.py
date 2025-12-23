from typing import Optional
import logging
import os
import time

# Intentamos usar quickfix-segy (binding moderno).
# Si por algún motivo el módulo se expone como "quickfix" (según instalación),
# dejamos un pequeño fallback.
try:
    import quickfix_segy as fix
except ImportError:
    import quickfix as fix  # fallback si el nombre del módulo es "quickfix"


# =====================================================
# 1. Aplicación QuickFIX: lógica de la sesión FIX
# =====================================================

class TestFixApplication(fix.Application):
    """
    Implementación de quickfix.Application para probar conexión FIX y
    enviar una orden NewOrderSingle de prueba después del LOGON.

    Responsabilidades de esta clase:
    - Recibir callbacks de QuickFIX cuando:
      * se crea la sesión (onCreate)
      * se realiza el logon (onLogon)
      * se hace logout (onLogout)
      * se envían/reciben mensajes administrativos (toAdmin/fromAdmin)
      * se envían/reciben mensajes de aplicación (toApp/fromApp)
    - Inyectar credenciales (usuario/contraseña) en el mensaje de Logon.
    - Enviar una orden de prueba (NewOrderSingle, MsgType = D) tras el primer LOGON.
    - Incluir campos extra típicos de muchos brokers: Account, SecurityID, SecurityIDSource, Currency.
    """

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        quantity: Optional[float] = None,
        price: Optional[float] = None,
        account: Optional[str] = None,
        security_id: Optional[str] = None,
        security_id_source: Optional[str] = None,
        currency: Optional[str] = None,
    ):
        super().__init__()
        self.logger = logging.getLogger(self.__class__.__name__)

        # Credenciales para el Logon FIX (tags 553 y 554)
        self.username = username
        self.password = password

        # Parámetros de la orden de prueba
        self.symbol = symbol
        self.side = side          # '1' = Buy, '2' = Sell
        self.quantity = quantity
        self.price = price

        # Campos adicionales habituales en órdenes reales
        # 1  = Account
        # 48 = SecurityID
        # 22 = SecurityIDSource (ej. '4' = ISIN, '8' = ExchangeSymbol, etc.)
        # 15 = Currency (ej. 'USD')
        self.account = account
        self.security_id = security_id
        self.security_id_source = security_id_source
        self.currency = currency

        # Flag para no enviar más de una vez la orden de prueba
        self._order_sent = False

    # ---- Callbacks básicos de sesión ----

    def onCreate(self, sessionID):
        """Se llama cuando QuickFIX crea la sesión a partir del .cfg."""
        self.logger.info("Sesión creada: %s", sessionID)

    def onLogon(self, sessionID):
        """
        Se llama cuando el servidor FIX acepta el Logon.
        Aquí sabemos que la sesión FIX está ACTIVA.
        """
        self.logger.info(">>> LOGON recibido: %s", sessionID)

        # Enviar una orden de prueba UNA sola vez si tenemos datos suficientes
        if (not self._order_sent
                and self.symbol
                and self.side
                and self.quantity is not None
                and self.price is not None):
            try:
                self.send_test_order(sessionID)
                self._order_sent = True
            except Exception as exc:  # noqa: BLE001
                self.logger.error(
                    "Error enviando orden de prueba: %s",
                    exc,
                    exc_info=True,
                )

    def onLogout(self, sessionID):
        """Se llama cuando la sesión FIX se cierra (logout)."""
        self.logger.info(">>> LOGOUT recibido: %s", sessionID)

    # ---- Mensajes ADMIN (Logon, Logout, Heartbeat, etc.) ----

    def toAdmin(self, message, sessionID):
        """
        Se ejecuta antes de enviar mensajes administrativos (incluido el Logon).
        Aquí agregamos usuario (553) y password (554) si están configurados.
        """
        self.logger.debug("toAdmin (%s): %s", sessionID, message)

        # Obtenemos el tipo de mensaje (MsgType)
        msg_type = fix.MsgType()
        message.getHeader().getField(msg_type)

        # Solo añadimos credenciales en el mensaje Logon (MsgType = A)
        if msg_type.getValue() == fix.MsgType_Logon and self.username and self.password:
            # 553 = Username, 554 = Password
            message.setField(fix.StringField(553, self.username))
            message.setField(fix.StringField(554, self.password))
            self.logger.info(
                "Agregando credenciales FIX (553/554) en Logon para sesión %s",
                sessionID,
            )

    def fromAdmin(self, message, sessionID):
        """
        Se llama cuando recibimos un mensaje administrativo desde el servidor:
        - Heartbeats (0)
        - TestRequest (1)
        - ResendRequest (2)
        - Reject (3)
        - Logon (A)
        - Logout (5)
        etc.
        """
        self.logger.debug("fromAdmin (%s): %s", sessionID, message)

    # ---- Mensajes de aplicación (órdenes, ejecuciones, etc.) ----

    def toApp(self, message, sessionID):
        """Se llama cuando enviamos mensajes de aplicación (por ej. órdenes)."""
        self.logger.info("toApp (%s): %s", sessionID, message)

    def fromApp(self, message, sessionID):
        """
        Se llama cuando recibimos mensajes de aplicación, por ejemplo:
        - ExecutionReport
        - OrderCancelReject
        - etc.
        """
        self.logger.info("fromApp (%s): %s", sessionID, message)

    # =====================================================
    # Envío de la orden de prueba (NewOrderSingle)
    # =====================================================

    def send_test_order(self, sessionID) -> None:
        """
        Envía un mensaje NewOrderSingle (MsgType = D) sencillo utilizando
        los parámetros configurados en la aplicación.

        Esta orden es solo para prueba de flujo FIX:
        - No es producción.
        - No tiene manejo de estados avanzados.
        """
        self.logger.info(
            "Enviando orden de prueba: symbol=%s side=%s qty=%s price=%s "
            "account=%s security_id=%s security_id_source=%s currency=%s",
            self.symbol,
            self.side,
            self.quantity,
            self.price,
            self.account,
            self.security_id,
            self.security_id_source,
            self.currency,
        )

        # Creamos un mensaje FIX genérico
        message = fix.Message()

        # ---- Cabecera FIX ----
        header = message.getHeader()
        # Tipo de mensaje: D = NewOrderSingle
        header.setField(fix.MsgType(fix.MsgType_NewOrderSingle))

        # ---- Campos obligatorios típicos para NewOrderSingle ----
        # ClOrdID: identificador único de la orden del cliente
        cl_ord_id = f"TEST-{int(time.time())}"  # algo simple pero único
        message.setField(fix.ClOrdID(cl_ord_id))

        # HandlInst: cómo debe ser manejada la orden
        # '1' = Automated execution, private, sin intervención del broker
        message.setField(fix.HandlInst("1"))

        # Símbolo del instrumento (tag 55)
        message.setField(fix.Symbol(self.symbol))

        # Lado de la operación (tag 54): '1' = Buy, '2' = Sell
        message.setField(fix.Side(self.side))

        # TransactTime: timestamp del momento de la orden
        message.setField(fix.TransactTime())

        # Tipo de orden: Limit (L = 2)
        message.setField(fix.OrdType(fix.OrdType_LIMIT))

        # Cantidad (tag 38)
        message.setField(fix.OrderQty(self.quantity))

        # Precio límite (tag 44)
        message.setField(fix.Price(self.price))

        # TimeInForce: DAY (GTC, IOC, FOK, etc. según el broker)
        message.setField(fix.TimeInForce(fix.TimeInForce_DAY))

        # ---- Campos adicionales (si fueron provistos) ----
        if self.account:
            # 1 = Account
            message.setField(fix.Account(self.account))

        if self.security_id:
            # 48 = SecurityID (identificador del instrumento, por ejemplo ISIN, symbol interno, etc.)
            message.setField(fix.SecurityID(self.security_id))

        if self.security_id_source:
            # 22 = SecurityIDSource, define qué tipo de identificador es el tag 48
            # Ejemplos típicos: '4' = ISIN, '8' = ExchangeSymbol, etc.
            message.setField(fix.SecurityIDSource(self.security_id_source))

        if self.currency:
            # 15 = Currency (ej. USD, EUR, COP, etc.)
            message.setField(fix.Currency(self.currency))

        # ---- Envío a la sesión ----
        fix.Session.sendToTarget(message, sessionID)
        self.logger.info("Orden de prueba enviada. ClOrdID=%s", cl_ord_id)


# =====================================================
# 2. Helper para leer datos por consola
# =====================================================

def ask(prompt: str, default: Optional[str] = None) -> str:
    """
    Pide un valor por consola.
    Si se pasa un valor por defecto y el usuario solo da Enter,
    se regresa el valor por defecto.
    """
    if default is not None:
        text = input(f"{prompt} [{default}]: ")
        text = text.strip()
        return text if text else default
    return input(f"{prompt}: ").strip()


# =====================================================
# 3. Plantilla de configuración para QuickFIX
# =====================================================

# Este string se convertirá en quickfix_test.cfg
# con los valores que ingrese el usuario.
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

# 7) Directorios para store (secuencias/mensajes) y logs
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
    Genera un archivo .cfg de QuickFIX con los parámetros proporcionados
    y crea las carpetas de store y log si no existen.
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

    # Directorios donde QuickFIX guardará:
    # - Store: secuencias y mensajes persistidos
    # - Log: mensajes FIX en crudo
    os.makedirs("store", exist_ok=True)
    os.makedirs("log", exist_ok=True)


# =====================================================
# 4. Función main: orquesta todo
# =====================================================

def main():
    # Configuramos logging básico a consola
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )

    print("=== Tester FIX con quickfix-segy (Python) ===")
    print("Incluye: Logon, Heartbeats, secuencias, latencia y orden de prueba (NewOrderSingle)")
    print("Campos extra: Account, SecurityID, SecurityIDSource, Currency\n")
    print("Introduce los datos de la sesión FIX (o Enter para usar el valor por defecto)\n")

    # ---- Parámetros de sesión FIX ----
    host = ask("Host FIX", "127.0.0.1")
    port_str = ask("Puerto FIX", "9876")
    begin_string = ask("BeginString (versión FIX)", "FIX.4.4")
    sender_comp = ask("SenderCompID (tu ID FIX)", "CLIENT1")
    target_comp = ask("TargetCompID (ID del servidor)", "SERVER")
    heart_bt_str = ask("HeartBtInt (segundos)", "30")

    # ---- Credenciales opcionales ----
    print("\n--- Credenciales opcionales para Logon FIX (tags 553/554) ---")
    print("Si tu broker no requiere usuario/contraseña, puedes dejar estos campos vacíos.\n")
    username = ask("Usuario FIX (tag 553)", "")
    password = ask("Password FIX (tag 554)", "")

    # ---- Parámetros de la orden de prueba ----
    print("\n--- Parámetros de la orden de prueba (NewOrderSingle) ---")
    print("Estos datos se usarán para enviar UNA orden de prueba al recibir LOGON.\n")
    symbol = ask("Símbolo (tag 55)", "TEST")
    side = ask("Side (tag 54) - 1=Buy, 2=Sell", "1")
    qty_str = ask("Cantidad (tag 38)", "1")
    price_str = ask("Precio (tag 44)", "100")

    # ---- Campos adicionales habituales ----
    print("\n--- Campos adicionales de la orden ---")
    print("Estos campos dependen mucho del broker, pero son muy comunes.\n")
    account = ask("Account (tag 1) - cuenta de trading", "")
    security_id = ask("SecurityID (tag 48) - identificador del instrumento", "")
    security_id_source = ask(
        "SecurityIDSource (tag 22) - ej. '4'=ISIN, '8'=ExchangeSymbol",
        "",
    )
    currency = ask("Currency (tag 15) - ej. USD, EUR, COP", "")

    # Conversión de tipos y validación sencilla
    try:
        port = int(port_str)
        heart_bt = int(heart_bt_str)
        quantity = float(qty_str)
        price = float(price_str)
    except ValueError:
        print("❌ Puerto, HeartBtInt, Cantidad y Precio deben ser numéricos.")
        return

    # ---- Generar archivo de configuración ----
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

    # ---- Crear componentes QuickFIX ----
    application = TestFixApplication(
        username=username or None,
        password=password or None,
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        account=account or None,
        security_id=security_id or None,
        security_id_source=security_id_source or None,
        currency=currency or None,
    )

    # SessionSettings lee el .cfg y construye las definiciones de sesión
    settings = fix.SessionSettings(cfg_filename)

    # StoreFactory: dónde y cómo se guardan los mensajes/secuencias
    store_factory = fix.FileStoreFactory(settings)

    # LogFactory: dónde se registran los mensajes FIX en crudo
    log_factory = fix.FileLogFactory(settings)  # o fix.ScreenLogFactory(settings)

    # SocketInitiator: cliente FIX que se conectará al servidor
    initiator = fix.SocketInitiator(application, store_factory, settings, log_factory)

    # ---- Arrancar la sesión FIX ----
    print("Iniciando initiator FIX...")
    initiator.start()
    print("Initiator en marcha.")
    print("Tras el LOGON, se intentará enviar una orden NewOrderSingle de prueba.")
    print("Revisa los logs y la contraparte FIX para confirmar que la orden llegó.")
    print("Pulsa Ctrl+C para detener.\n")

    try:
        # Bucle principal: dejamos que QuickFIX maneje la sesión en hilos internos
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nDeteniendo initiator...")
    finally:
        # Paramos el initiator y cerramos la sesión correctamente
        initiator.stop()
        print("Initiator detenido. Fin.")


if __name__ == "__main__":
    main()
