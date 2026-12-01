"""Verify the safety and capability changes without connected hardware."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pyocd.core.target import Target
from pyocd.flash import eraser

from pyocd_debug_mcp import server, session_manager
from pyocd_debug_mcp.tools import breakpoint, probe


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", ["observe", "invalid"])
async def test_halt_requires_debug_access(monkeypatch, configured):
    monkeypatch.setenv("PYOCD_MCP_ACCESS", configured)
    halt = Mock()
    monkeypatch.setattr(server.target, "halt", halt)

    async with Client(server.mcp) as client:
        response = await client.call_tool("pyocd_target_halt", {})

    result = json.loads(response.content[0].text)
    assert result["error_type"] == "access_denied"
    assert result["tool"] == "pyocd_target_halt"
    assert result["required"] == "debug"
    assert result["configured"] == configured
    halt.assert_not_called()


@pytest.mark.asyncio
async def test_observe_cannot_connect_with_halt(monkeypatch):
    monkeypatch.setenv("PYOCD_MCP_ACCESS", "observe")
    choose_probe = Mock()
    monkeypatch.setattr(session_manager.ConnectHelper, "session_with_chosen_probe", choose_probe)

    async with Client(server.mcp) as client:
        response = await client.call_tool(
            "pyocd_session_connect", {"target_type": "hc32f460", "connect_mode": "halt"},
        )

    result = json.loads(response.content[0].text)
    assert result["error_type"] == "access_denied"
    assert result["required"] == "debug"
    assert result["configured"] == "observe"
    choose_probe.assert_not_called()


@pytest.mark.asyncio
async def test_connect_passes_mode_and_disables_auto_unlock(monkeypatch):
    monkeypatch.setenv("PYOCD_MCP_ACCESS", "observe")
    monkeypatch.setattr(session_manager.session_mgr, "_session", None)
    monkeypatch.setattr(session_manager.session_mgr, "_info", None)
    fake_target = Mock()
    fake_target.is_locked.return_value = False
    fake_target.memory_map = []
    session = Mock(target=fake_target, probe=SimpleNamespace(unique_id="test-probe"))
    choose_probe = Mock(return_value=session)
    monkeypatch.setattr(session_manager.ConnectHelper, "session_with_chosen_probe", choose_probe)

    async with Client(server.mcp) as client:
        response = await client.call_tool(
            "pyocd_session_connect", {"target_type": "hc32f460", "connect_mode": "attach"},
        )

    options = choose_probe.call_args.kwargs["options"]
    assert options["auto_unlock"] is False
    assert options["connect_mode"] == "attach"
    result = json.loads(response.content[0].text)
    assert result["status"] == "connected"
    assert result["connect_mode"] == "attach"
    assert result["auto_unlock"] is False
    fake_target.set_vector_catch.assert_not_called()


@pytest.mark.asyncio
async def test_flash_erase_requires_an_explicit_mode_and_sector_addresses(monkeypatch):
    monkeypatch.setenv("PYOCD_MCP_ACCESS", "flash")
    flash_eraser = Mock()
    monkeypatch.setattr(eraser, "FlashEraser", flash_eraser)

    async with Client(server.mcp) as client:
        with pytest.raises(ToolError, match="chip_erase"):
            await client.call_tool("pyocd_flash_erase", {})
        response = await client.call_tool("pyocd_flash_erase", {"chip_erase": False})

    assert "addresses is required" in json.loads(response.content[0].text)["error"]
    flash_eraser.assert_not_called()


@pytest.mark.asyncio
async def test_reset_resumes_a_halted_target_and_reports_the_readback(monkeypatch):
    monkeypatch.setenv("PYOCD_MCP_ACCESS", "debug")
    target = Mock()
    target.get_state.side_effect = [Target.State.HALTED, Target.State.SLEEPING]
    monkeypatch.setattr(session_manager.session_mgr, "_session", SimpleNamespace(target=target))

    async with Client(server.mcp) as client:
        response = await client.call_tool("pyocd_target_reset", {"halt_after": False})

    target.reset.assert_called_once_with()
    target.resume.assert_called_once_with()
    result = json.loads(response.content[0].text)
    assert result["resumed_after_reset"] is True
    assert result["status"] == "sleeping"


@pytest.mark.asyncio
async def test_disconnect_reports_failed_breakpoint_removal_and_closes(monkeypatch):
    target = Mock()
    target.get_state.return_value = Target.State.RUNNING
    target.remove_breakpoint.side_effect = [RuntimeError("probe removal failed"), None]
    session = Mock(target=target)
    monkeypatch.setattr(session_manager.session_mgr, "_session", session)
    monkeypatch.setattr(breakpoint, "_active_breakpoints", {0x1000: {}, 0x2000: {}})

    async with Client(server.mcp) as client:
        response = await client.call_tool("pyocd_session_disconnect", {})

    result = json.loads(response.content[0].text)
    assert result["cleanup_errors"] == ["remove_breakpoint(0x00001000): probe removal failed"]
    assert result["status"] == "disconnected"
    assert target.remove_breakpoint.call_count == 2
    session.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_observe_cannot_halt_while_sampling(monkeypatch):
    monkeypatch.setenv("PYOCD_MCP_ACCESS", "observe")
    target = Mock()
    monkeypatch.setattr(session_manager.session_mgr, "_session", SimpleNamespace(target=target))

    async with Client(server.mcp) as client:
        response = await client.call_tool(
            "pyocd_debug_sample_variable", {"address": "0x20000000", "halt_on_read": True},
        )

    result = json.loads(response.content[0].text)
    assert result["error_type"] == "access_denied"
    assert result["required"] == "debug"
    target.halt.assert_not_called()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (bytes([0x83, 0x01]), ["SWD", "JTAG", "UART Communication Port", "USB COM Port"]),
        (bytes([0x01]), ["SWD"]),
    ],
)
def test_decode_capabilities(raw, expected):
    assert probe.decode_capabilities(raw) == expected
