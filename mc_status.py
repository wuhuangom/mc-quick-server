"""Minecraft Java server status query shared by the desktop and CLI."""
import json
import socket
import struct
import time


def _pack_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _read_varint(sock: socket.socket) -> int:
    num = 0
    for i in range(5):
        b = sock.recv(1)
        if not b:
            raise ConnectionError("连接提前关闭")
        val = b[0]
        num |= (val & 0x7F) << (7 * i)
        if not (val & 0x80):
            return num
    raise ValueError("VarInt 过长")


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("读取响应中断")
        buf.extend(chunk)
    return bytes(buf)


def mc_status_ping(host: str, port: int, timeout: float = 4.0) -> dict:
    """发送 Minecraft Java Edition Server List Ping 并解析 JSON 状态"""
    t0 = time.perf_counter()
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        host_bytes = host.encode("utf-8")
        # 协议握手包（next_state = 1 表示请求状态）
        handshake_data = (
            _pack_varint(0x00)
            + _pack_varint(763)  # 通用查询协议号，大多数 MC 版本兼容
            + _pack_varint(len(host_bytes))
            + host_bytes
            + struct.pack(">H", port)
            + _pack_varint(1)
        )
        sock.sendall(_pack_varint(len(handshake_data)) + handshake_data)
        # Status Request 包
        sock.sendall(b"\x01\x00")

        packet_size = _read_varint(sock)  # 包总长度
        packet_id = _read_varint(sock)
        if packet_id != 0x00:
            raise ValueError(f"意外响应包 ID: {packet_id}")
        json_len = _read_varint(sock)
        if not 0 < json_len < packet_size <= 1024 * 1024:
            raise ValueError("服务器状态数据长度异常")
        raw_json = _recv_exact(sock, json_len).decode("utf-8", errors="replace")
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        info = json.loads(raw_json)
        info["_latency_ms"] = latency_ms
        return info
