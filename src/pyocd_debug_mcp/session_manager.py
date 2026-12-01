"""
pyocd-debug-mcp session manager.

Manages the lifecycle of pyOCD debug sessions, ensuring only one session
is active at a time and providing safe access to the target.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from pyocd.core.helpers import ConnectHelper
from pyocd.core.session import Session
from pyocd.core.target import Target
from pyocd.debug.elf.symbols import ELFSymbolProvider
from pyocd.flash.file_programmer import FileProgrammer

logger = logging.getLogger(__name__)


@dataclass
class SessionInfo:
    """Information about the current debug session."""

    probe_id: str
    target_type: str
    frequency: int
    elf_path: Optional[str] = None
    svd_path: Optional[str] = None


class SessionManager:
    """Singleton manager for pyOCD debug sessions.

    Ensures only one session is active at a time, provides safe access
    to the target, and handles cleanup on disconnect.
    """

    _instance: Optional[SessionManager] = None
    _lock = threading.Lock()

    def __new__(cls) -> SessionManager:
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._session: Optional[Session] = None
        self._info: Optional[SessionInfo] = None
        self._elf_provider: Optional[ELFSymbolProvider] = None
        self._svd_device = None
        self._breakpoint_registry: list[dict] = []
        self._initialized = True

    @property
    def is_connected(self) -> bool:
        return self._session is not None

    @property
    def session(self) -> Session:
        if self._session is None:
            raise RuntimeError("No active debug session. Call pyocd.session.connect first.")
        return self._session

    @property
    def target(self) -> Target:
        return self.session.target

    @property
    def info(self) -> Optional[SessionInfo]:
        return self._info

    @property
    def elf_provider(self) -> Optional[ELFSymbolProvider]:
        return self._elf_provider

    @property
    def svd_device(self):
        return self._svd_device

    def connect(
        self,
        target_type: str,
        probe_id: Optional[str] = None,
        frequency: int = 4_000_000,
        auto_fix_memory_map: bool = True,
        connect_mode: str = "halt",
    ) -> SessionInfo:
        """Connect to a debug probe and open a session."""
        if self._session is not None:
            raise RuntimeError(
                "Session already active. Disconnect first with pyocd.session.disconnect."
            )

        options = {
            "frequency": frequency,
            "target_override": target_type,
            "auto_unlock": False,
            "connect_mode": connect_mode,
        }

        # blocking=False: with no probe attached pyOCD would otherwise wait forever for one
        kwargs = {"options": options, "return_first": True, "blocking": False}
        if probe_id:
            kwargs["unique_id"] = probe_id

        try:
            session = ConnectHelper.session_with_chosen_probe(**kwargs)
            if session is None:
                raise RuntimeError(
                    "No debug probe found. Check the USB connection, and that no other tool "
                    "(Keil, EIDE, another pyOCD) is using the probe."
                )

            try:
                session.open()
            except Exception as e:
                raise RuntimeError(
                    f"{e} If the target is read-protected, unlock it manually. "
                    "Unlocking will mass erase the chip."
                ) from e
            if session.target.is_locked():
                session.close()
                raise RuntimeError(
                    "Target is read-protected. Unlock it manually. "
                    "Unlocking will mass erase the chip."
                )
            self._session = session

            if auto_fix_memory_map:
                self._fix_peripheral_memory_map()

            # Enable Vector Catch for all fault types so the CPU auto-halts
            # on HardFault/BusFault/MemManage/UsageFault instead of spinning
            # in a dead-loop handler. This is critical for crash detection.
            if connect_mode == "halt":
                self._enable_fault_vector_catch()

            self._info = SessionInfo(
                probe_id=session.probe.unique_id or "unknown",
                target_type=target_type,
                frequency=frequency,
            )

            logger.info(
                "Connected to %s via probe %s @ %d Hz",
                target_type,
                self._info.probe_id,
                frequency,
            )
            return self._info

        except Exception:
            self._session = None
            self._info = None
            raise

    def disconnect(self, *, resume_on_disconnect: bool = True) -> dict:
        """Close the current debug session and release the probe.

        Args:
            resume_on_disconnect: If True (default), clear all breakpoints/
                watchpoints and resume the target before closing, so the MCU
                continues normal operation after the debug session ends.

        Returns:
            A dict describing what cleanup actions were taken.
        """
        cleanup_errors: list[str] = []
        if self._session is None:
            return {"status": "no_session", "cleanup_errors": cleanup_errors}

        actions: list[str] = []
        target_state = "unknown"

        if resume_on_disconnect:
            try:
                tgt = self._session.target
                # Clear hardware breakpoints
                from .tools.breakpoint import _active_breakpoints
                bp_count = 0
                for addr in list(_active_breakpoints):
                    try:
                        tgt.remove_breakpoint(addr)
                        bp_count += 1
                    except Exception as e:
                        cleanup_errors.append(f"remove_breakpoint(0x{addr:08X}): {e}")
                _active_breakpoints.clear()
                if bp_count:
                    actions.append(f"cleared {bp_count} breakpoint(s)")

                # Clear watchpoints
                from .tools.watchpoint import _active_watchpoints
                wp_count = 0
                for addr in list(_active_watchpoints):
                    try:
                        wp_info = _active_watchpoints[addr]
                        tgt.remove_watchpoint(
                            addr,
                            wp_info.get("size", 4),
                            Target.WatchpointType[wp_info.get(
                                "access_type", "WRITE"
                            ).upper()],
                        )
                        wp_count += 1
                    except Exception as e:
                        cleanup_errors.append(f"remove_watchpoint(0x{addr:08X}): {e}")
                _active_watchpoints.clear()
                if wp_count:
                    actions.append(f"cleared {wp_count} watchpoint(s)")

                # Resume target so MCU runs normally
                try:
                    state = tgt.get_state()
                    if state == Target.State.HALTED:
                        tgt.resume()
                        actions.append("target resumed")
                        target_state = "running"
                    else:
                        target_state = str(state).split(".")[-1].lower()
                except Exception as e:
                    actions.append(f"resume failed: {e}")
                    cleanup_errors.append(f"resume target: {e}")
                    target_state = "unknown"
            except Exception as e:
                actions.append(f"cleanup error: {e}")
                cleanup_errors.append(f"prepare target for disconnect: {e}")
        else:
            actions.append("target left in current state (resume_on_disconnect=False)")
            try:
                tgt = self._session.target
                state = tgt.get_state()
                target_state = str(state).split(".")[-1].lower()
            except Exception as e:
                cleanup_errors.append(f"read target state: {e}")
                target_state = "unknown"

        try:
            self._session.close()
            actions.append("session closed")
        except Exception as e:
            logger.warning("Error closing session: %s", e)
            actions.append(f"session close error: {e}")
            cleanup_errors.append(f"close session: {e}")
        finally:
            self._session = None
            self._info = None
            self._elf_provider = None
            self._svd_device = None
            self._breakpoint_registry.clear()
            self._cleanup_tool_state()
            logger.info("Session disconnected.")

        return {
            "status": "disconnected",
            "target_state": target_state,
            "actions": actions,
            "cleanup_errors": cleanup_errors,
        }

    @staticmethod
    def _cleanup_tool_state() -> None:
        """Clear module-level mutable state in tool modules on disconnect."""
        try:
            from .tools.breakpoint import _active_breakpoints
            _active_breakpoints.clear()
        except Exception:
            pass
        try:
            from .tools.watchpoint import _active_watchpoints
            _active_watchpoints.clear()
        except Exception:
            pass
        try:
            from .tools import rtt as rtt_tools
            rtt_tools.stop()
        except Exception:
            pass

    # Default mask: all faults except CORE_RESET (which would halt on every reset)
    # Includes SECURE_FAULT for ARMv8-M TrustZone targets (harmless RAZ/WI on v6-M/v7-M)
    _FAULT_VC_MASK = (
        Target.VectorCatch.HARD_FAULT       # HardFault
        | Target.VectorCatch.BUS_FAULT      # BusFault
        | Target.VectorCatch.MEM_FAULT      # MemManage
        | Target.VectorCatch.INTERRUPT_ERR  # Fault during exception entry
        | Target.VectorCatch.STATE_ERR      # UsageFault: invalid state
        | Target.VectorCatch.CHECK_ERR      # UsageFault: checking error
        | Target.VectorCatch.COPROCESSOR_ERR  # UsageFault: no coprocessor
        | Target.VectorCatch.SECURE_FAULT   # SecureFault (ARMv8-M only, ignored on others)
    )

    # ─── Breakpoint registry (for reset restore) ─────────────────────────

    def register_breakpoint(self, address: int, symbol: str | None, bp_type: str) -> None:
        """Register a breakpoint for auto-restore after reset."""
        # Avoid duplicates
        self._breakpoint_registry = [
            bp for bp in self._breakpoint_registry if bp["address"] != address
        ]
        self._breakpoint_registry.append({
            "address": address,
            "symbol": symbol,
            "bp_type": bp_type,
        })

    def unregister_breakpoint(self, address: int) -> None:
        """Remove a breakpoint from the registry."""
        self._breakpoint_registry = [
            bp for bp in self._breakpoint_registry if bp["address"] != address
        ]

    def clear_breakpoint_registry(self) -> None:
        """Clear all breakpoint registry entries."""
        self._breakpoint_registry.clear()

    def restore_breakpoints(self) -> dict:
        """Re-arm all registered breakpoints after a target reset.

        Returns a dict with restored count, failed list, etc.
        """
        if not self._breakpoint_registry:
            return {"breakpoints_restored": 0}

        from .tools.breakpoint import _active_breakpoints, _BP_TYPE_MAP

        restored = 0
        failed = []
        target = self.target

        for bp in self._breakpoint_registry:
            addr = bp["address"]
            bp_type_str = bp["bp_type"]
            pyocd_type = _BP_TYPE_MAP.get(bp_type_str, Target.BreakpointType.HW)
            try:
                target.set_breakpoint(addr, pyocd_type)
                # Update module-level tracking
                _active_breakpoints[addr] = {
                    "address": f"0x{addr:08X}",
                    "symbol": bp.get("symbol"),
                    "type": bp_type_str,
                }
                restored += 1
            except Exception as e:
                failed.append({
                    "address": f"0x{addr:08X}",
                    "error": str(e),
                })
                logger.warning("Failed to restore breakpoint at 0x%08X: %s", addr, e)

        result = {"breakpoints_restored": restored}
        if failed:
            result["failed"] = failed
        return result

    def _enable_fault_vector_catch(self) -> None:
        """Enable Vector Catch for all fault types.

        When enabled, the CPU auto-halts in Debug state upon entering any
        fault handler (HardFault, BusFault, MemManage, UsageFault).
        Without this, a faulted CPU just spins in the handler's infinite
        loop and pyOCD sees it as RUNNING, not HALTED.
        """
        try:
            self.target.set_vector_catch(self._FAULT_VC_MASK)
            logger.info(
                "Vector Catch enabled for faults (mask=0x%03X)", self._FAULT_VC_MASK
            )
        except Exception as e:
            logger.warning("Failed to enable Vector Catch: %s", e)

    def enable_vector_catch(self, include_reset: bool = False) -> dict:
        """Public API to (re-)enable fault vector catches.

        Args:
            include_reset: Also catch core reset vector (default False).

        Returns:
            dict with enabled mask info.
        """
        mask = self._FAULT_VC_MASK
        if include_reset:
            mask |= Target.VectorCatch.CORE_RESET
        self.target.set_vector_catch(mask)
        return {"vector_catch_mask": f"0x{mask:03X}", "include_reset": include_reset}

    def attach_elf(self, elf_path: str) -> dict:
        """Attach an ELF file for symbol resolution."""
        path = Path(elf_path)
        if not path.exists():
            raise FileNotFoundError(f"ELF file not found: {elf_path}")

        self.target.elf = str(path)
        self._elf_provider = ELFSymbolProvider(self.target.elf)

        if self._info:
            self._info.elf_path = str(path)

        logger.info("ELF attached: %s", path.name)
        return {"elf_path": str(path), "status": "attached"}

    def attach_svd(self, svd_path: str) -> dict:
        """Attach an SVD file for peripheral register access."""
        path = Path(svd_path)
        if not path.exists():
            raise FileNotFoundError(f"SVD file not found: {svd_path}")

        try:
            from cmsis_svd.parser import SVDParser

            parser = SVDParser.for_xml_file(str(path))
            self._svd_device = parser.get_device()
        except ImportError:
            # Fallback: try pyocd's built-in SVD support if available
            from xml.etree import ElementTree

            tree = ElementTree.parse(str(path))
            self._svd_device = tree.getroot()

        if self._info:
            self._info.svd_path = str(path)

        logger.info("SVD attached: %s", path.name)
        return {"svd_path": str(path), "status": "attached"}

    def flash_program(self, file_path: str, erase: bool = True) -> dict:
        """Program a firmware file (hex/bin/elf) to the target."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Firmware file not found: {file_path}")

        suffix = path.suffix.lower()
        if suffix not in (".hex", ".bin", ".elf", ".axf"):
            raise ValueError(f"Unsupported firmware format: {suffix}. Use .hex, .bin, .elf, or .axf")

        programmer = FileProgrammer(self.session)
        programmer.program(str(path), erase=erase)

        logger.info("Flash programmed: %s (erase=%s)", path.name, erase)
        return {"file": str(path), "format": suffix, "erase": erase, "status": "programmed"}

    def _fix_peripheral_memory_map(self) -> None:
        """Auto-inject peripheral address space to fix SVD read failures.

        Many CMSIS-Pack .pdsc files only define Flash and RAM regions,
        omitting peripheral address space. This causes GDB/pyOCD to reject
        reads to 0x40000000+ addresses. We add it automatically.
        """
        try:
            from pyocd.core.memory_map import DeviceRegion

            target = self.session.target
            memory_map = target.memory_map

            # Check if peripheral region already exists
            for region in memory_map:
                if hasattr(region, "start") and region.start == 0x40000000:
                    return

            periph_region = DeviceRegion(
                name="Peripheral",
                start=0x40000000,
                end=0x5FFFFFFF,
            )
            memory_map.add_region(periph_region)

            ppb_region = DeviceRegion(
                name="PPB",
                start=0xE0000000,
                end=0xE00FFFFF,
            )
            memory_map.add_region(ppb_region)

            logger.info("Auto-injected peripheral memory regions (0x40000000-0x5FFFFFFF, PPB)")
        except Exception as e:
            logger.warning("Failed to fix peripheral memory map: %s", e)


# Global singleton
session_mgr = SessionManager()
