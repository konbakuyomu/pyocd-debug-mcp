"""Probe management tools: list and inspect connected debug probes."""

from __future__ import annotations

from pyocd.core.helpers import ConnectHelper
from pyocd.probe.cmsis_dap_probe import CMSISDAPProbe
from pyocd.probe.pydapaccess import DAPAccess
from serial.tools import list_ports

from ..session_manager import session_mgr


def decode_capabilities(capabilities: bytes) -> list[str]:
    """Decode the two defined CMSIS-DAP capability bytes."""
    names_by_byte = (
        (
            "SWD", "JTAG", "SWO UART", "SWO Manchester",
            "Atomic Commands", "Test Domain Timer", "SWO Streaming",
            "UART Communication Port",
        ),
        ("USB COM Port",),
    )
    return [
        name
        for value, names in zip(capabilities, names_by_byte)
        for bit, name in enumerate(names)
        if value & (1 << bit)
    ]


def list_probes() -> list[dict]:
    """List all connected CMSIS-DAP debug probes."""
    probes = ConnectHelper.get_all_connected_probes(blocking=False)
    result = []
    for p in probes:
        result.append(
            {
                "unique_id": p.unique_id or "unknown",
                "description": p.description or "",
                "vendor_name": getattr(p, "vendor_name", ""),
                "product_name": getattr(p, "product_name", ""),
            }
        )
    return result


def get_probe_info(unique_id: str) -> dict:
    """Get detailed info about a specific probe."""
    connected = session_mgr.is_connected
    probes = (
        [session_mgr.session.probe] if connected
        else ConnectHelper.get_all_connected_probes(blocking=False)
    )
    probe = next((p for p in probes if p.unique_id and unique_id in p.unique_id), None)
    if probe is None:
        raise ValueError(f"Probe not found: {unique_id}")

    dap = None
    link = probe._link if isinstance(probe, CMSISDAPProbe) else None
    if link is not None and not connected:
        link.open()
    try:
        if link is not None:
            capabilities = link.identify(DAPAccess.ID.CAPABILITIES)
            # pyOCD returns the capability bytes packed as a little-endian integer.
            raw = capabilities.to_bytes(max(1, (capabilities.bit_length() + 7) // 8), "little")
            dap = {
                "protocol_version": link.identify(DAPAccess.ID.CMSIS_DAP_PROTOCOL_VERSION),
                "firmware_version": link.identify(DAPAccess.ID.PRODUCT_FW_VERSION),
                "max_packet_count": link.identify(DAPAccess.ID.MAX_PACKET_COUNT),
                "max_packet_size": link.identify(DAPAccess.ID.MAX_PACKET_SIZE),
                "capabilities_raw": list(raw),
                "capabilities": decode_capabilities(raw),
            }
        result = {
            "unique_id": probe.unique_id,
            "description": probe.description or "",
            "vendor_name": getattr(probe, "vendor_name", ""),
            "product_name": getattr(probe, "product_name", ""),
            "dap": dap,
        }
    finally:
        if link is not None and not connected:
            link.close()

    serial_number = result["unique_id"].casefold()
    result["com_port"] = next(
        (port.device for port in list_ports.comports()
         if port.serial_number and port.serial_number.casefold() == serial_number),
        None,
    )
    return result
