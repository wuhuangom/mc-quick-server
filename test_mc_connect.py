# -*- coding: utf-8 -*-
"""
MC 服务器联机连通性自检脚本（纯标准库，模拟真实 MC 客户端 Status Ping 握手）
用法：
  python test_mc_connect.py           # 默认检测 25565 端口
  python test_mc_connect.py 25566     # 指定其他端口
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mc_quick_server as m


from mc_status import mc_status_ping


def _extract_desc(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_extract_desc(x) for x in node)
    if isinstance(node, dict):
        return str(node.get("text") or "") + _extract_desc(node.get("extra") or [])
    return ""


def check_target(label: str, host: str, port: int) -> bool:
    print(f"\n[{label}] 正在测试 {host}:{port} ...")
    try:
        info = mc_status_ping(host, port)
        ver_obj = info.get("version") or {}
        ver = ver_obj.get("name", "未知")
        proto = ver_obj.get("protocol", "?")
        players = info.get("players") or {}
        online = players.get("online", 0)
        max_p = players.get("max", "?")
        desc = _extract_desc(info.get("description", ""))
        print(f"  [通过] 握手成功！延迟={info['_latency_ms']} ms")
        print(f"         版本={ver} (协议={proto}) | 在线={online}/{max_p} | 简介={desc}")
        return True
    except ConnectionRefusedError:
        print("  [未监听] 端口拒绝连接 —— 请确认 MC 服务器已启动且出现「开服成功」。")
        return False
    except Exception as e:
        print(f"  [失败] {e}")
        return False


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
        if not 1 <= port <= 65535:
            print(f"端口无效：{port}（需在 1～65535 之间）")
            return
    else:
        port = 25565
    print("============================================================")
    print(f" MC 联机连通性自检（目标端口：{port}）")
    print("============================================================")

    active_radmin, cached_radmin, lan_ip = m.detect_radmin_and_lan_ips()
    fw_ok = m.check_firewall_rule(port)

    print(f"Radmin VPN 运行中 IP : {active_radmin or '未运行'}")
    if cached_radmin:
        print(f"Radmin VPN 历史网卡 IP: {cached_radmin}（客户端窗口未打开）")
    print(f"本机局域网 IP         : {lan_ip or '未检测到'}")
    print(f"Windows 防火墙 TCP {port}: {'已放行' if fw_ok else '未放行（建议点一键放行防火墙）'}")

    targets: list[tuple[str, str]] = [("本机回环", "127.0.0.1")]
    if lan_ip:
        targets.append(("局域网 IP", lan_ip))
    radmin_to_test = active_radmin or cached_radmin
    if radmin_to_test:
        targets.append(("Radmin VPN IP", radmin_to_test))

    passed = 0
    for label, host in targets:
        if check_target(label, host, port):
            passed += 1

    print("\n============================================================")
    print(f" 汇总：{passed}/{len(targets)} 个地址 MC 握手通过")
    print("============================================================")


if __name__ == "__main__":
    main()
