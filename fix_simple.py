cat > fix_tester_order_simplefix.py <<'PY'
#!/usr/bin/env python3
"""
FIX tester (Logon + NewOrderSingle) usando *simplefix*.

Cliente FIX minimalista (sin engine):
- Construye/parsea mensajes con simplefix
- TCP con socket + select
- Manejo básico de seq (34), Heartbeat (0) y TestRequest (1)
"""

from __future__ import annotations

import logging
import os
import select
import socket
import sys
import time
from dataclasses import dataclass
from typing import Optional

from simplefix import FixMessage, FixParser

SOH = b"\x01"


def setup_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("fix_tester")
    if logger.handlers:
        return logger

    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    fmt = logging.Formatter(
        fmt="%(asctime)s %(levelname)s %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    log_file = os.getenv("FIX_TESTER_LOGFILE", "").strip()
    if log_file:
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)

    return logger


def utc_timestamp() -> str:
    return time.strftime("%Y%m%d-%H:%M:%S", time.gmtime())


def ask(prompt: str, default: Optional[str] = None) -> str:
    if default is not None:
        txt = input(f"{prompt} [{default}]: ").strip()
        return txt if txt else default
    return input(f"{prompt}: ").strip()


@dataclass(frozen=True)
class FixConfig:
    host: str
    port: int
    begin_string: str
    sender_comp_id: str
    target_comp_id: str
    heart_bt_int: int
    username: Optional[str] = None
    password: Optional[str] = None

    symbol: Optional[str] = None
    side: Optional[str] = None  # 1=Buy 2=Sell
    quantity: Optional[float] = None
    price: Optional[float] = None

    account: Optional[str] = None
    security_id: Optional[str] = None
    security_id_source: Optional[str] = None
    currency: Optional[str] = None


class SimpleFixClient:
    def __init__(self, cfg: FixConfig, logger: logging.Logger) -> None:
        self.cfg = cfg
        self.log = logger

        self.sock: Optional[socket.socket] = None
        self.parser = FixParser()

        self.out_seq = 1
        self.in_expected_seq = 1

        self.last_rx = time.time()
        self.last_tx = 0.0
        self.order_sent = False
        self.running = False

    def connect(self) -> None:
        self.log.info("Conectando a %s:%s ...", self.cfg.host, self.cfg.port)
        s = socket.create_connection((self.cfg.host, self.cfg.port), timeout=10)
        s.setblocking(False)
        self.sock = s
        self.log.info("TCP conectado.")

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def _send_bytes(self, raw: bytes) -> None:
        assert self.sock is not None
        view = memoryview(raw)
        while view:
            _, w, _ = select.select([], [self.sock], [], 5)
            if not w:
                raise TimeoutError("Timeout enviando bytes al socket")
            sent = self.sock.send(view)
            view = view[sent:]
        self.last_tx = time.time()

    def _send_message(self, msg: FixMessage) -> None:
        raw = msg.encode()
        self._send_bytes(raw)
        self.log.info(">>> %s", raw.replace(SOH, b"|").decode("ascii", errors="replace"))

    def _recv_available(self) -> None:
        assert self.sock is not None
        while True:
            r, _, _ = select.select([self.sock], [], [], 0)
            if not r:
                return
            try:
                data = self.sock.recv(4096)
            except BlockingIOError:
                return
            if not data:
                raise ConnectionError("Conexión cerrada por el servidor.")
            self.last_rx = time.time()
            self.parser.append_buffer(data)

    def _base_message(self, msg_type: str) -> FixMessage:
        m = FixMessage()
        m.append_pair(8, self.cfg.begin_string)
        m.append_pair(35, msg_type)
        m.append_pair(49, self.cfg.sender_comp_id)
        m.append_pair(56, self.cfg.target_comp_id)
        m.append_pair(34, str(self.out_seq))
        m.append_pair(52, utc_timestamp())
        self.out_seq += 1
        return m

    def send_logon(self) -> None:
        m = self._base_message("A")
        m.append_pair(98, "0")
        m.append_pair(108, str(self.cfg.heart_bt_int))
        if self.cfg.username:
            m.append_pair(553, self.cfg.username)
        if self.cfg.password:
            m.append_pair(554, self.cfg.password)
        self._send_message(m)

    def send_logout(self, text: str = "Client logout") -> None:
        m = self._base_message("5")
        m.append_pair(58, text)
        self._send_message(m)

    def send_heartbeat(self, test_req_id: Optional[str] = None) -> None:
        m = self._base_message("0")
        if test_req_id:
            m.append_pair(112, test_req_id)
        self._send_message(m)

    def send_test_order(self) -> None:
        if not (self.cfg.symbol and self.cfg.side and self.cfg.quantity and self.cfg.price):
            self.log.warning("No hay datos suficientes para enviar orden de prueba.")
            return

        cl_ord_id = f"TEST-{int(time.time())}"
        m = self._base_message("D")
        m.append_pair(11, cl_ord_id)
        m.append_pair(21, "1")
        m.append_pair(55, self.cfg.symbol)
        m.append_pair(54, self.cfg.side)
        m.append_pair(60, utc_timestamp())
        m.append_pair(40, "2")
        m.append_pair(38, str(self.cfg.quantity))
        m.append_pair(44, str(self.cfg.price))
        m.append_pair(59, "0")

        if self.cfg.account:
            m.append_pair(1, self.cfg.account)
        if self.cfg.security_id:
            m.append_pair(48, self.cfg.security_id)
        if self.cfg.security_id_source:
            m.append_pair(22, self.cfg.security_id_source)
        if self.cfg.currency:
            m.append_pair(15, self.cfg.currency)

        self._send_message(m)
        self.order_sent = True
        self.log.info("Orden de prueba enviada. ClOrdID=%s", cl_ord_id)

    def _get_tag(self, msg: FixMessage, tag: int) -> Optional[str]:
        try:
            v = msg.get(tag)
        except Exception:
            return None
        if v is None:
            return None
        if isinstance(v, bytes):
            return v.decode("ascii", errors="replace")
        return str(v)

    def _handle_incoming(self, msg: FixMessage) -> None:
        raw = msg.encode()
        self.log.info("<<< %s", raw.replace(SOH, b"|").decode("ascii", errors="replace"))

        msg_type = self._get_tag(msg, 35) or "?"
        seq = self._get_tag(msg, 34)
        if seq and seq.isdigit():
            seq_i = int(seq)
            if seq_i != self.in_expected_seq:
                self.log.warning(
                    "MsgSeqNum entrante inesperado: recibido=%s esperado=%s. "
                    "Este tester no implementa ResendRequest completo.",
                    seq_i, self.in_expected_seq,
                )
                self.in_expected_seq = seq_i + 1
            else:
                self.in_expected_seq += 1

        if msg_type == "A":
            self.log.info("LOGON confirmado por servidor.")
            if not self.order_sent:
                self.send_test_order()
        elif msg_type == "1":
            test_req_id = self._get_tag(msg, 112)
            self.log.info("TestRequest recibido (112=%s). Respondiendo Heartbeat.", test_req_id)
            self.send_heartbeat(test_req_id=test_req_id)
        elif msg_type == "5":
            self.log.info("Logout recibido. Cerrando.")
            self.running = False

    def run(self) -> None:
        self.connect()
        self.running = True
        self.send_logon()

        try:
            while self.running:
                self._recv_available()
                while True:
                    msg = self.parser.get_message()
                    if msg is None:
                        break
                    self._handle_incoming(msg)

                now = time.time()
                if (now - self.last_tx) >= self.cfg.heart_bt_int:
                    self.send_heartbeat()

                if (now - self.last_rx) >= (2 * self.cfg.heart_bt_int + 5):
                    self.log.warning("No se recibe tráfico desde hace %.1fs.", now - self.last_rx)

                time.sleep(0.05)

        except KeyboardInterrupt:
            self.log.info("Ctrl+C. Enviando Logout...")
            try:
                self.send_logout("User requested stop")
            except Exception:
                pass
        finally:
            self.close()
            self.log.info("Fin.")


def main() -> None:
    logger = setup_logging(os.getenv("FIX_TESTER_LOGLEVEL", "INFO"))

    print("\n=== FIX tester (simplefix) ===\n")

    host = ask("Host", os.getenv("FIX_HOST", "127.0.0.1"))
    port_str = ask("Port", os.getenv("FIX_PORT", "9876"))
    begin_string = ask("BeginString (FIX.4.2 / FIX.4.4)", os.getenv("FIX_BEGINSTRING", "FIX.4.4"))
    sender_comp = ask("SenderCompID (49)", os.getenv("FIX_SENDERCOMPID", "CLIENT1"))
    target_comp = ask("TargetCompID (56)", os.getenv("FIX_TARGETCOMPID", "SERVER1"))
    heart_bt_str = ask("HeartBtInt (108)", os.getenv("FIX_HEARTBTINT", "30"))

    username = ask("Username (553) [opcional]", os.getenv("FIX_USERNAME", "")).strip() or None
    password = ask("Password (554) [opcional]", os.getenv("FIX_PASSWORD", "")).strip() or None

    symbol = ask("Symbol (55) [para enviar NewOrderSingle]", os.getenv("FIX_SYMBOL", ""))
    side = ask("Side (54) 1=Buy 2=Sell", os.getenv("FIX_SIDE", "1"))
    qty_str = ask("Quantity (38)", os.getenv("FIX_QTY", "1"))
    price_str = ask("Price (44)", os.getenv("FIX_PRICE", "1"))

    account = ask("Account (1) [opcional]", os.getenv("FIX_ACCOUNT", "")).strip() or None
    security_id = ask("SecurityID (48) [opcional]", os.getenv("FIX_SECURITYID", "")).strip() or None
    security_id_source = ask("SecurityIDSource (22) [opcional]", os.getenv("FIX_SECURITYIDSOURCE", "")).strip() or None
    currency = ask("Currency (15) [opcional]", os.getenv("FIX_CURRENCY", "")).strip() or None

    try:
        port = int(port_str)
        heart_bt = int(heart_bt_str)
        qty = float(qty_str)
        price = float(price_str)
    except ValueError:
        print("❌ Port, HeartBtInt, Quantity y Price deben ser numéricos.")
        return

    cfg = FixConfig(
        host=host,
        port=port,
        begin_string=begin_string,
        sender_comp_id=sender_comp,
        target_comp_id=target_comp,
        heart_bt_int=heart_bt,
        username=username,
        password=password,
        symbol=symbol or None,
        side=side or None,
        quantity=qty,
        price=price,
        account=account,
        security_id=security_id,
        security_id_source=security_id_source,
        currency=currency,
    )

    SimpleFixClient(cfg, logger).run()


if __name__ == "__main__":
    main()

