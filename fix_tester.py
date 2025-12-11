import quickfix as fix
import logging
import os
import time


# -------------------------
# 1. Aplicación QuickFIX
# -------------------------

class TestFixApplication(fix.Application):
    """
    Implementación mínima de quickfix.Application para probar conexión.
    Solo loguea los eventos más importantes.
    """

    def __init__(self):
        super().__init__()
        self.logger = logging.getLogger(self.__class__.__name__)

    def onCreate(self, sessionID):
        self.logger.info("Sesión creada: %s", sessionID)

    def onLogon(self, sessionID):
        self.logger.info(">>> LOGON recibido: %s", sessionID)

    def onLogout(self, sessionID):
        self.logger.info(">>> LOGOUT recibido: %s", sessionID)

    def toAdmin(self, message, sessionID):
        self.logger.debug("toAdmin (%s): %s", sessionID, message)

    def fromAdmin(self, message, sessionID):
        self.logger.debug("fromAdmin (%s): %s", sessionID, message)

    def toApp(self, message, sessionID):
        self.logger.info("toApp (%s): %s", sessionID, message)

    def fromApp(self, message, sessionID):
        self.logger.info("fromApp (%s): %s", sessionID, message)


# -------------------------
# 2. Helper para preguntar datos
# -------------------------

def ask(prompt: str, default: str | None = None) -> str:
    if default is not None:
        text = input(f"{prompt} [{default}]: ")
        text = text.strip()
        return text if text else default
    return input(f"{prompt}: ").strip()


# -------------------------
# 3. Generar archivo de config
# -------------------------

CONFIG_TEMPLATE = """
[DEFAULT]
ConnectionType=initiator
ReconnectInterval=60
HeartBtInt={heart_bt}
StartTime=00:00:00
EndTime=23:59:59
UseDataDictionary=N
FileStorePath=store
FileLogPath=log
ResetOnLogon=Y
ResetOnLogout=Y
ResetOnDisconnect=Y

[SESSION]
BeginString={begin_string}
SenderCompID={sender_comp}
TargetCompID={target_comp}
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
# 4. Main
# -------------------------

def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )

    print("=== Tester FIX con QuickFIX/Python ===")
    print("Introduce los datos de la sesión FIX (o Enter para usar el valor por defecto)\n")

    host = ask("Host FIX", "127.0.0.1")
    port_str = ask("Puerto FIX", "9876")
    begin_string = ask("BeginString (versión FIX)", "FIX.4.4")
    sender_comp = ask("SenderCompID (tu ID FIX)", "CLIENT1")
    target_comp = ask("TargetCompID (ID del servidor)", "SERVER")
    heart_bt_str = ask("HeartBtInt (segundos)", "30")

    try:
        port = int(port_str)
        heart_bt = int(heart_bt_str)
    except ValueError:
        print("Puerto y HeartBtInt deben ser numéricos.")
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
    application = TestFixApplication()
    settings = fix.SessionSettings(cfg_filename)
    store_factory = fix.FileStoreFactory(settings)
    log_factory = fix.FileLogFactory(settings)  # o fix.ScreenLogFactory(settings)
    initiator = fix.SocketInitiator(application, store_factory, settings, log_factory)

    print("Iniciando initiator FIX...")
    initiator.start()
    print("Initiator en marcha.")
    print("Si la conexión y credenciales son correctas deberías ver un LOGON en los logs.")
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
