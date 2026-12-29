"""Minecraft Java server status query shared by the desktop and CLI."""
import json
import socket
import struct
import time


def _pack_varint(value: int) -> bytes:
    if value < 0:
        value &= 0xFFFFFFFF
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


def _read_varint(sock: socket.socket, deadline: float | None = None) -> int:
    num = 0
    for i in range(5):
        if deadline is not None:
            sock.settimeout(max(0.05, deadline - time.perf_counter()))
        b = sock.recv(1)
        if not b:
            raise ConnectionError("连接提前关闭")
        val = b[0]
        num |= (val & 0x7F) << (7 * i)
        if not (val & 0x80):
            return num
    raise ValueError("VarInt 过长")


def _recv_exact(sock: socket.socket, n: int, deadline: float | None = None) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        if deadline is not None:
            sock.settimeout(max(0.05, deadline - time.perf_counter()))
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("读取响应中断")
        buf.extend(chunk)
    return bytes(buf)


def mc_status_ping(host: str, port: int, timeout: float = 4.0) -> dict:
    """发送 Minecraft Java Edition Server List Ping 并解析 JSON 状态"""
    if not 1 <= int(port) <= 65535:
        raise ValueError("端口号无效")
    clean_host = host.strip()
    if clean_host.startswith("[") and clean_host.endswith("]"):
        clean_host = clean_host[1:-1]
    t0 = time.perf_counter()
    deadline = t0 + timeout
    with socket.create_connection((clean_host, int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        host_bytes = clean_host.encode("utf-8")
        # 协议握手包（next_state = 1 表示请求状态）
        handshake_data = (
            _pack_varint(0x00)
            + _pack_varint(763)  # 通用查询协议号，大多数 MC 版本兼容
            + _pack_varint(len(host_bytes))
            + host_bytes
            + struct.pack(">H", int(port))
            + _pack_varint(1)
        )
        sock.sendall(_pack_varint(len(handshake_data)) + handshake_data)
        # Status Request 包
        sock.sendall(b"\x01\x00")

        packet_size = _read_varint(sock, deadline)  # 包总长度
        if not 0 < packet_size <= 4 * 1024 * 1024:
            raise ValueError("服务器状态数据长度异常")
        packet_id = _read_varint(sock, deadline)
        if packet_id != 0x00:
            raise ValueError(f"意外响应包 ID: {packet_id}")
        json_len = _read_varint(sock, deadline)
        if not 0 < json_len < packet_size:
            raise ValueError("服务器状态数据长度异常")
        raw_json = _recv_exact(sock, json_len, deadline).decode("utf-8", errors="replace")
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        info = json.loads(raw_json)
        if not isinstance(info, dict):
            raise ValueError("状态响应格式无效")
        info["_latency_ms"] = latency_ms
        return info

def parse_address(value):
    """Canonical host and port for the UI, status query and both launch protocols."""
    import ipaddress
    import re
    text = str(value or "").strip()
    match = re.fullmatch(r"(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9.-]{1,253})(?::([0-9]{1,5}))?", text)
    if not match:
        raise ValueError("请输入有效的域名、IPv4 或 [IPv6] 地址，可附带端口")
    host, port = match[1].lower(), int(match[2] or "25565")
    if not 1 <= port <= 65535:
        raise ValueError("端口需在 1～65535 之间")
    if host.startswith("["):
        host = str(ipaddress.IPv6Address(host[1:-1]))
    elif re.fullmatch(r"[0-9.]+", host):
        host = str(ipaddress.IPv4Address(host))
    elif not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                 for label in host.rstrip(".").split(".")) or host.endswith(".."):
        raise ValueError("域名格式无效")
    return host, port
