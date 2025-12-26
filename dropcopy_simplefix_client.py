#!/usr/bin/env python3
"""
DROP COPY (SEN) client using simplefix, designed to comply with the core session rules
described in "ESPECIFICACIONES TÉCNICAS DROP COPY" (FIX 4.2 over TCP).

Key features added vs a basic "FIX lite" script:
- Forces FIX.4.2 (BeginString 8=FIX.4.2)
- Correct BodyLength (9) and CheckSum (10) generation for outgoing messages
- Strict inbound sequence tracking (34) with automatic ResendRequest (35=2) on gaps
- Handles SequenceReset (35=4) with GapFillFlag(123)=Y and NewSeqNo(36)
- Handles TestRequest (35=1) -> Heartbeat (35=0) with TestReqID(112)
- Persists session state (in/out seq numbers) to survive restarts
- Logs inbound/outbound messages in human-readable format (SOH -> '|')

This is still NOT a full QuickFIX engine (no persistent message store for resend, no full
admin message replay). But it is a "correct Drop Copy consumer" baseline:
you receive application messages (ExecutionReport 35=8) and keep the session healthy.

Usage (example):
  python dropcopy_simplefix_client.py --host 10.30.13.251 --port 5003 --sender FIRM01 --target SEN01

Env vars supported:
  FIX_HOST, FIX_PORT, FIX_SENDER_COMP_ID, FIX_TARGET_COMP_ID, FIX_HEARTBTINT,
  FIX_STATE_FILE, FIX_LOG_FILE, FIX_INBOX_FILE
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

import simplefix

SOH = b"\x01"


# ---------------------------
# Helpers: timestamps & FIX encoding
# ---------------------------

def utc_timestamp() -> str:
    # FIX standard: YYYYMMDD-HH:MM:SS (UTC)
    return time.strftime("%Y%m%d-%H:%M:%S", time.gmtime())


def _to_bytes(v) -> bytes:
    if v is None:
        return b""
    if isinstance(v, bytes):
        return v
    return str(v).encode("ascii", errors="strict")


def compute_checksum(raw_without_checksum: bytes) -> str:
    """
    CheckSum(10): sum of bytes modulo 256, formatted as 3 ASCII digits.
    """
    csum = sum(raw_without_checksum) % 256
    return f"{csum:03d}"


def build_fix_message(pairs: Tuple[Tuple[int, str], ...]) -> bytes:
    """
    Build a FIX message with proper 8/9/10 fields.
    `pairs` must include tag 8 (BeginString) and tag 35 (MsgType) and all other fields EXCEPT 9 and 10.
    The function will insert tag 9 as the 2nd field and tag 10 at the end.

    IMPORTANT ordering requirement (per spec / many FIX servers):
      8 first, 9 second, 35 third.
    """
    # Convert to list for checks
    pairs_list = list(pairs)
    tags = [t for t, _ in pairs_list]

    if 8 not in tags:
        raise ValueError("BeginString(8) is required")
    if 35 not in tags:
        raise ValueError("MsgType(35) is required")
    if 9 in tags or 10 in tags:
        raise ValueError("Do not include BodyLength(9) or CheckSum(10); they are computed")

    # Ensure ordering: 8 first, 35 should be third after 9 is inserted
    # We'll rebuild in a safe order:
    begin_string = next(v for t, v in pairs_list if t == 8)
    msg_type = next(v for t, v in pairs_list if t == 35)

    # Keep all other pairs in original order excluding 8 and 35, then prepend header fields
    others = [(t, v) for (t, v) in pairs_list if t not in (8, 35)]

    # Start building without 9 and 10 to compute BodyLength
    # Header: 8, 35 then others (but 35 must be third after 9 is inserted)
    pre_body = [(8, begin_string), (35, msg_type)] + others

    # Serialize pre_body fields (without 9,10)
    serialized_no_9_10 = b"".join(_to_bytes(t) + b"=" + _to_bytes(v) + SOH for t, v in pre_body)

    # BodyLength is length from after "9=...<SOH>" up to and including the SOH before tag 10.
    # In practice: length of everything after BeginString + BodyLength field.
    # Standard formula: bytes of fields starting at tag 35 through last field before 10.
    # Since we have serialized_no_9_10 = "8=...<SOH>35=...<SOH>...".
    # Remove the first field "8=...<SOH>" and compute length of remaining bytes.
    first_field = _to_bytes(8) + b"=" + _to_bytes(begin_string) + SOH
    if not serialized_no_9_10.startswith(first_field):
        raise RuntimeError("Internal error computing BodyLength")

    body_part = serialized_no_9_10[len(first_field):]  # starts at 35=
    body_len = len(body_part)

    # Build final without checksum first:
    header = first_field + b"9=" + str(body_len).encode("ascii") + SOH
    raw_without_checksum = header + body_part

    # Append checksum:
    checksum = compute_checksum(raw_without_checksum)
    full = raw_without_checksum + b"10=" + checksum.encode("ascii") + SOH
    return full


def pretty_fix(raw: bytes) -> str:
    # Replace SOH with | for human reading
    return raw.replace(SOH, b"|").decode("ascii", errors="replace")


# ---------------------------
# State persistence
# ---------------------------

@dataclass
class SessionState:
    out_seq: int = 1  # client->server (admin msgs)
    in_expected_seq: int = 1  # server->client expected next
    last_rx_ts: float = 0.0

    def to_dict(self) -> Dict:
        return {
            "out_seq": self.out_seq,
            "in_expected_seq": self.in_expected_seq,
            "last_rx_ts": self.last_rx_ts,
        }

    @staticmethod
    def from_dict(d: Dict) -> "SessionState":
        return SessionState(
            out_seq=int(d.get("out_seq", 1)),
            in_expected_seq=int(d.get("in_expected_seq", 1)),
            last_rx_ts=float(d.get("last_rx_ts", 0.0)),
        )


def load_state(path: Path) -> SessionState:
    if not path.exists():
        return SessionState()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return SessionState.from_dict(data)
    except Exception:
        # Corrupt/partial state: start fresh
        return SessionState()


def save_state(path: Path, state: SessionState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state.to_dict(), indent=2), encoding="utf-8")


# ---------------------------
# FIX Drop Copy client
# ---------------------------

@dataclass(frozen=True)
class FixConfig:
    host: str
    port: int
    sender_comp_id: str
    target_comp_id: str
    heart_bt_int: int = 30
    state_file: Path = Path("fix_session_state.json")
    inbox_file: Optional[Path] = Path("dropcopy_inbox.jsonl")  # store decoded messages for audit
    log_file: Optional[Path] = Path("dropcopy_client.log")


class DropCopyClient:
    def __init__(self, cfg: FixConfig, logger: logging.Logger):
        self.cfg = cfg
        self.log = logger
        self.sock: Optional[socket.socket] = None
        self.parser = simplefix.FixParser()

        self.state = load_state(cfg.state_file)
        self.state.last_rx_ts = time.time()

        self.running = False
        self.last_tx_ts = 0.0

    # ---- Connection ----

    def connect(self) -> None:
        self.log.info("Connecting to %s:%s ...", self.cfg.host, self.cfg.port)
        s = socket.create_connection((self.cfg.host, self.cfg.port), timeout=10)
        s.setblocking(False)
        self.sock = s
        self.log.info("TCP connected.")

    def close(self) -> None:
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        finally:
            self.sock = None

    # ---- Outbound message builders ----

    def _base_pairs(self, msg_type: str) -> list[tuple[int, str]]:
        # FIX 4.2 required header fields (client->server)
        pairs: list[tuple[int, str]] = [
            (8, "FIX.4.2"),
            (35, msg_type),
            (49, self.cfg.sender_comp_id),
            (56, self.cfg.target_comp_id),
            (34, str(self.state.out_seq)),
            (52, utc_timestamp()),
        ]
        self.state.out_seq += 1
        return pairs

    def send_logon(self) -> None:
        """
        Logon (35=A):
          - 98 EncryptMethod=0
          - 108 HeartBtInt (5..120 per spec)
        Sequence number rules are strict in the spec:
          - Start-of-day seq should be 1
          - For reconnection: 34 should be the next expected by the server for inbound.
        We persist out_seq to keep continuity on restart.
        """
        hb = int(self.cfg.heart_bt_int)
        if hb < 5 or hb > 120:
            raise ValueError("HeartBtInt must be between 5 and 120 seconds (per spec)")

        pairs = self._base_pairs("A")
        pairs += [
            (98, "0"),
            (108, str(hb)),
        ]
        self._send_pairs(tuple(pairs), label="LOGON")

    def send_logout(self, text: Optional[str] = None) -> None:
        pairs = self._base_pairs("5")
        if text:
            pairs.append((58, text))
        self._send_pairs(tuple(pairs), label="LOGOUT")

    def send_heartbeat(self, test_req_id: Optional[str] = None) -> None:
        pairs = self._base_pairs("0")
        if test_req_id:
            pairs.append((112, test_req_id))
        self._send_pairs(tuple(pairs), label="HEARTBEAT")

    def send_test_request(self, test_req_id: str) -> None:
        pairs = self._base_pairs("1")
        pairs.append((112, test_req_id))
        self._send_pairs(tuple(pairs), label="TEST_REQUEST")

    def send_resend_request(self, begin_seq: int, end_seq: int = 0) -> None:
        """
        ResendRequest (35=2):
          7=BeginSeqNo (>=1)
          16=EndSeqNo (0 means "up to most recent")
        """
        if begin_seq < 1:
            begin_seq = 1
        pairs = self._base_pairs("2")
        pairs += [(7, str(begin_seq)), (16, str(end_seq))]
        self._send_pairs(tuple(pairs), label=f"RESEND_REQUEST {begin_seq}->{end_seq}")

    # ---- Low-level send ----

    def _send_pairs(self, pairs: Tuple[Tuple[int, str], ...], label: str = "") -> None:
        if not self.sock:
            raise RuntimeError("Socket not connected")

        raw = build_fix_message(pairs)
        self._send_raw(raw)
        self.last_tx_ts = time.time()

        self.log.info(">>> %s %s", label, pretty_fix(raw))
        save_state(self.cfg.state_file, self.state)

    def _send_raw(self, raw: bytes) -> None:
        assert self.sock is not None
        view = memoryview(raw)
        while view:
            try:
                sent = self.sock.send(view)
                view = view[sent:]
            except BlockingIOError:
                time.sleep(0.01)

    # ---- Receive + parse ----

    def _recv_available(self) -> None:
        assert self.sock is not None
        while True:
            try:
                chunk = self.sock.recv(4096)
            except BlockingIOError:
                break
            if not chunk:
                raise ConnectionError("Remote closed connection")
            self.parser.append_buffer(chunk)

    def _handle_message(self, msg: simplefix.FixMessage) -> None:
        # Update last RX
        self.state.last_rx_ts = time.time()

        # Try to get raw for logging (simplefix can encode message)
        raw = msg.encode()
        self.log.info("<<< %s", pretty_fix(raw))

        # Optionally persist decoded messages for audit (jsonl)
        if self.cfg.inbox_file:
            self._append_inbox(msg)

        msg_type = msg.get(35)
        seq_str = msg.get(34) or ""
        poss_dup = (msg.get(43) or "").upper() == "Y"

        # Handle admin messages
        if msg_type == "1":  # TestRequest
            test_req_id = msg.get(112) or ""
            self.log.info("Received TestRequest(35=1) TestReqID=%s -> sending Heartbeat", test_req_id)
            self.send_heartbeat(test_req_id=test_req_id)
            # continue sequence handling after responding

        elif msg_type == "5":  # Logout
            self.log.warning("Received Logout(35=5). Closing.")
            self.running = False
            return

        elif msg_type == "4":  # SequenceReset
            # GapFillFlag(123)=Y implies messages were skipped; update expected seq to NewSeqNo(36)
            gap_fill = (msg.get(123) or "").upper() == "Y"
            new_seq = msg.get(36)
            if gap_fill and new_seq:
                try:
                    new_seq_int = int(new_seq)
                    self.log.warning("SequenceReset(GapFill) received: setting in_expected_seq=%s", new_seq_int)
                    self.state.in_expected_seq = new_seq_int
                    save_state(self.cfg.state_file, self.state)
                except ValueError:
                    pass
            # For other SequenceReset variants, we still proceed with seq logic below.

        # ---- Strict inbound sequence logic (per spec) ----
        # If msg lacks 34, we can't validate sequence. Most server messages will include it.
        try:
            seq = int(seq_str) if seq_str else None
        except ValueError:
            seq = None

        if seq is not None:
            expected = self.state.in_expected_seq
            if seq < expected:
                # Spec: server would close if client sends seq < expected. Here it's inbound.
                # For inbound duplicates (PossDup=Y), accept but do NOT move expected backwards.
                if poss_dup:
                    self.log.warning("Inbound duplicate (PossDup=Y) seq=%s expected=%s (accepted)", seq, expected)
                else:
                    self.log.error("Inbound seq too low (seq=%s expected=%s). You may be out of sync.", seq, expected)
                # Keep expected unchanged
            elif seq > expected:
                # Gap detected: request resend from expected to 0
                self.log.warning("Inbound gap detected (seq=%s expected=%s). Sending ResendRequest.", seq, expected)
                self.send_resend_request(begin_seq=expected, end_seq=0)
                # Do not advance expected until gap is resolved; however server may still send gap-fill + resent messages.
            else:
                # seq == expected -> accept and increment expected
                self.state.in_expected_seq += 1
                save_state(self.cfg.state_file, self.state)

        # ---- Application messages (Drop Copy) ----
        if msg_type == "8":  # ExecutionReport is the core business message for Drop Copy
            self._handle_execution_report(msg, poss_dup=poss_dup)

        elif msg_type == "3":  # Reject
            self.log.error("Received Reject(35=3) Text=%s RefTagID=%s", msg.get(58), msg.get(371))

    def _handle_execution_report(self, msg: simplefix.FixMessage, poss_dup: bool) -> None:
        """
        Drop Copy reports orders and trades using ExecutionReport (35=8).
        The PDF lists key tags such as:
          150 ExecType, 39 OrdStatus, 11 ClOrdID, 37 OrderID, 55 Symbol, 54 Side,
          31 LastPx, 32 LastShares, 6 AvgPx, 17 ExecID, 20 ExecTransType, etc.
        """
        exec_type = msg.get(150)
        ord_status = msg.get(39)
        clordid = msg.get(11)
        orderid = msg.get(37)
        symbol = msg.get(55)
        side = msg.get(54)
        last_px = msg.get(31)
        last_shares = msg.get(32)
        avg_px = msg.get(6)
        exec_id = msg.get(17)
        exec_trans_type = msg.get(20)
        text = msg.get(58)

        note = " (POSS_DUP)" if poss_dup else ""
        self.log.info(
            "EXEC_REPORT%s ExecType=%s OrdStatus=%s ClOrdID=%s OrderID=%s Symbol=%s Side=%s LastPx=%s LastShares=%s AvgPx=%s ExecID=%s ExecTransType=%s Text=%s",
            note, exec_type, ord_status, clordid, orderid, symbol, side, last_px, last_shares, avg_px, exec_id, exec_trans_type, text
        )

    def _append_inbox(self, msg: simplefix.FixMessage) -> None:
        """
        Persist a JSON line with commonly used tags + full tag map.
        Helpful for audit/ETL/backoffice pipelines.
        """
        path = Path(self.cfg.inbox_file) if self.cfg.inbox_file else None
        if not path:
            return

        # Build dict of tags -> value (as strings)
        # simplefix exposes message.pairs (bytes/str) in some versions; to be safe, we parse raw:
        raw = msg.encode()
        parts = raw.split(SOH)
        tagmap: Dict[str, str] = {}
        for p in parts:
            if not p:
                continue
            try:
                k, v = p.split(b"=", 1)
                tagmap[k.decode("ascii", "replace")] = v.decode("ascii", "replace")
            except Exception:
                continue

        record = {
            "ts_utc": utc_timestamp(),
            "MsgType": tagmap.get("35"),
            "MsgSeqNum": tagmap.get("34"),
            "PossDupFlag": tagmap.get("43"),
            "SenderCompID": tagmap.get("49"),
            "TargetCompID": tagmap.get("56"),
            "ExecType": tagmap.get("150"),
            "OrdStatus": tagmap.get("39"),
            "ClOrdID": tagmap.get("11"),
            "OrderID": tagmap.get("37"),
            "Symbol": tagmap.get("55"),
            "Side": tagmap.get("54"),
            "LastPx": tagmap.get("31"),
            "LastShares": tagmap.get("32"),
            "AvgPx": tagmap.get("6"),
            "ExecID": tagmap.get("17"),
            "raw_pretty": pretty_fix(raw),
            "tags": tagmap,
        }

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ---- Main loop ----

    def run(self) -> None:
        if not self.sock:
            self.connect()

        self.running = True
        self.send_logon()

        hb = int(self.cfg.heart_bt_int)
        self.log.info("Running main loop. HeartBtInt=%ss", hb)

        try:
            while self.running:
                # Receive & process all available messages
                try:
                    self._recv_available()
                except ConnectionError as e:
                    self.log.error("Connection error: %s", e)
                    break

                while True:
                    msg = self.parser.get_message()
                    if not msg:
                        break
                    self._handle_message(msg)

                # Send heartbeat if idle
                now = time.time()
                if now - self.last_tx_ts >= hb:
                    self.send_heartbeat()

                # Detect no RX: SEN may send TestRequest if idle > hb+1; if fully silent too long, session may be down.
                if now - self.state.last_rx_ts >= (2 * hb + 2):
                    self.log.warning("No inbound traffic for ~%ss. Connection may be stale.", int(now - self.state.last_rx_ts))

                time.sleep(0.05)

        finally:
            # Try to logout politely (best effort)
            try:
                if self.sock:
                    self.send_logout(text="Client shutting down")
            except Exception:
                pass
            self.close()
            save_state(self.cfg.state_file, self.state)
            self.log.info("Stopped.")


# ---------------------------
# Logging setup
# ---------------------------

def setup_logging(log_file: Optional[Path]) -> logging.Logger:
    logger = logging.getLogger("dropcopy")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    if log_file:
        try:
            log_file = Path(log_file)
            log_file.parent.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(fmt)
            logger.addHandler(fh)
        except Exception:
            # Don't fail if file logging is not possible
            logger.warning("Could not create log file handler for %s", log_file)

    return logger


# ---------------------------
# CLI
# ---------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="SEN Drop Copy FIX 4.2 client using simplefix")
    p.add_argument("--host", default=os.getenv("FIX_HOST", "10.30.13.251"))
    p.add_argument("--port", type=int, default=int(os.getenv("FIX_PORT", "5003")))
    p.add_argument("--sender", default=os.getenv("FIX_SENDER_COMP_ID", "FIRM01"))
    p.add_argument("--target", default=os.getenv("FIX_TARGET_COMP_ID", "SEN"))
    p.add_argument("--hb", type=int, default=int(os.getenv("FIX_HEARTBTINT", "30")), help="HeartBtInt (5..120)")
    p.add_argument("--state-file", default=os.getenv("FIX_STATE_FILE", "fix_session_state.json"))
    p.add_argument("--log-file", default=os.getenv("FIX_LOG_FILE", "dropcopy_client.log"))
    p.add_argument("--inbox-file", default=os.getenv("FIX_INBOX_FILE", "dropcopy_inbox.jsonl"))
    p.add_argument("--reset-seq", action="store_true", help="Reset sequence numbers to 1 (start-of-day).")
    return p.parse_args()


def main() -> int:
    args = parse_args()

    cfg = FixConfig(
        host=args.host,
        port=args.port,
        sender_comp_id=args.sender,
        target_comp_id=args.target,
        heart_bt_int=args.hb,
        state_file=Path(args.state_file),
        inbox_file=Path(args.inbox_file) if args.inbox_file else None,
        log_file=Path(args.log_file) if args.log_file else None,
    )

    log = setup_logging(cfg.log_file)

    if args.reset_seq:
        # Start-of-day: seq should be 1. Provide explicit knob.
        log.warning("Resetting session state (seq numbers -> 1) due to --reset-seq")
        st = SessionState(out_seq=1, in_expected_seq=1, last_rx_ts=time.time())
        save_state(cfg.state_file, st)

    client = DropCopyClient(cfg, log)
    try:
        client.run()
    except KeyboardInterrupt:
        log.info("KeyboardInterrupt. Exiting.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
