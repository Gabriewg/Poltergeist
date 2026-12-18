# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wake-on-LAN: MACs das placas de rede e pacote magico.

O servidor so' anuncia os MACs das placas fisicas (Ethernet/Wi-Fi) no
`SCREEN` e na descoberta UDP; quem envia o pacote magico e' o app (ou
qualquer outro cliente na mesma rede local), porque o PC desligado nao tem
como responder. O PC precisa de Wake-on-LAN ligado na BIOS/UEFI e no driver
da placa (veja o README).
"""

from __future__ import annotations

import re
import sys

MAC_RE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")

# Descricoes que nao sao placas fisicas capazes de acordar o PC.
_VIRTUAL_TOKENS = (
    "virtual",
    "vmware",
    "vbox",
    "hyper-v",
    "vethernet",
    "tap-",
    "wintun",
    "wireguard",
    "tailscale",
    "zerotier",
    "loopback",
    "bluetooth",
    "wan miniport",
    "npcap",
    "pseudo",
    "tunnel",
    "teredo",
    "isatap",
)

# Tipos MIB_IF_TYPE_ETHERNET e IEEE80211 (Wi-Fi).
_IF_TYPES = (6, 71)


def normalize_mac(text: object) -> str | None:
    """Devolve `aa:bb:cc:dd:ee:ff` ou None para MAC invalido/não-unicast."""
    if not isinstance(text, str):
        return None
    limpo = text.strip().lower().replace("-", ":")
    if not MAC_RE.match(limpo):
        return None
    if limpo in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
        return None
    try:
        primeiro = int(limpo[:2], 16)
    except ValueError:
        return None
    if primeiro & 1:
        return None
    return limpo


def build_magic_packet(mac: object) -> bytes:
    """Monta o pacote magico de 102 bytes (6xFF + 16x MAC)."""
    normalizado = normalize_mac(mac)
    if normalizado is None:
        raise ValueError(f"MAC invalido: {mac!r}")
    endereco = bytes(int(parte, 16) for parte in normalizado.split(":"))
    return b"\xff" * 6 + endereco * 16


def adapter_usable(if_type: int, description: str) -> bool:
    """Diz se a placa pode acordar o PC (fisica, Ethernet ou Wi-Fi)."""
    if if_type not in _IF_TYPES:
        return False
    texto = (description or "").lower()
    return not any(token in texto for token in _VIRTUAL_TOKENS)


if sys.platform == "win32":
    import ctypes

    class _IP_ADDR_STRING(ctypes.Structure):
        pass

    _IP_ADDR_STRING._fields_ = [
        ("Next", ctypes.POINTER(_IP_ADDR_STRING)),
        ("IpAddress", ctypes.c_char * 16),
        ("IpMask", ctypes.c_char * 16),
        ("Context", ctypes.c_ulong),
    ]

    class _IP_ADAPTER_INFO(ctypes.Structure):
        pass

    _IP_ADAPTER_INFO._fields_ = [
        ("Next", ctypes.POINTER(_IP_ADAPTER_INFO)),
        ("ComboIndex", ctypes.c_ulong),
        ("AdapterName", ctypes.c_char * 260),
        ("Description", ctypes.c_char * 132),
        ("AddressLength", ctypes.c_uint),
        ("Address", ctypes.c_ubyte * 8),
        ("Index", ctypes.c_ulong),
        ("Type", ctypes.c_uint),
        ("DhcpEnabled", ctypes.c_uint),
        ("CurrentIpAddress", ctypes.POINTER(_IP_ADDR_STRING)),
        ("IpAddressList", _IP_ADDR_STRING),
        ("GatewayList", _IP_ADDR_STRING),
        ("DhcpServer", _IP_ADDR_STRING),
        ("HaveWmi", ctypes.c_int),
    ]


def _win_local_macs() -> list[str]:
    import ctypes

    iphlpapi = ctypes.windll.iphlpapi
    tamanho = ctypes.c_ulong(0)
    ERROR_BUFFER_OVERFLOW = 111
    ERROR_NO_DATA = 232
    iphlpapi.GetAdaptersInfo(None, ctypes.byref(tamanho))
    if tamanho.value == 0:
        return []
    buffer = ctypes.create_string_buffer(tamanho.value)
    resultado = iphlpapi.GetAdaptersInfo(
        ctypes.cast(buffer, ctypes.POINTER(_IP_ADAPTER_INFO)),
        ctypes.byref(tamanho),
    )
    if resultado == ERROR_NO_DATA:
        return []
    if resultado == ERROR_BUFFER_OVERFLOW:
        buffer = ctypes.create_string_buffer(tamanho.value)
        resultado = iphlpapi.GetAdaptersInfo(
            ctypes.cast(buffer, ctypes.POINTER(_IP_ADAPTER_INFO)),
            ctypes.byref(tamanho),
        )
    if resultado != 0:
        return []

    macs: list[str] = []
    ponteiro = ctypes.cast(buffer, ctypes.POINTER(_IP_ADAPTER_INFO))
    while ponteiro:
        info = ponteiro.contents
        descricao = info.Description.decode("mbcs", errors="replace")
        if adapter_usable(int(info.Type), descricao) and info.AddressLength >= 6:
            bruto = bytes(info.Address[:6])
            mac = normalize_mac(":".join(f"{b:02x}" for b in bruto))
            if mac and mac not in macs:
                macs.append(mac)
        ponteiro = info.Next
    return macs


def local_macs() -> list[str]:
    """MACs das placas fisicas do PC; lista vazia se nao der para ler."""
    if sys.platform != "win32":
        return []
    try:
        return _win_local_macs()
    except Exception:  # noqa: BLE001 - WOL e' opcional, nunca derruba o boot
        return []
