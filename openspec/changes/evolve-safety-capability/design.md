## Context

改动理由见 proposal.md，硬件情况见 `docs/hardware/xtark-wireless-dap.md`。所有探针操作都要拿 `_probe_lock`，原因是 pyOCD 不是线程安全的（`server.py:64-113`）。

## Decisions

### D1 连接参数

- 每次连接都显式传入 `auto_unlock=False`，不提供开关。芯片有读保护时，就让连接失败，在报错里说明要人手动解锁（解锁会整片擦除）。
- 新增参数 `connect_mode`，取值 `halt` 或 `attach`，默认 `halt`。不开放 `pre-reset` 和 `under-reset`：OpenCTR 的调试口没有 NRST。
- 连接成功的返回值里写上 `connect_mode` 和 `auto_unlock: false`。

### D2 访问档位

- 读取方式：每次调用时读环境变量 `PYOCD_MCP_ACCESS`，取值 `observe`、`debug`、`flash`，没设时当作 `flash`，填了别的值就当作配置错误拒绝。
  - 档位由用户写在 MCP 服务配置里，AI 用工具参数改不了。
  - 每次读而不是启动时读一次，测试时可以直接设环境变量。
- 档位从低到高是 observe < debug < flash。调用超出档位时返回 `{"error": ..., "error_type": "access_denied", "tool": ..., "required": ..., "configured": ...}`，而且不碰探针。
- `observe` 档下，`pyocd_session_connect` 只接受 `connect_mode="attach"`；传 `halt` 也按 access_denied 拒绝。
- 每个工具所需的档位：
  - **observe（36 个）**：probe_list、probe_info、session_connect、session_disconnect、session_status、target_status、target_list_supported、register_read、register_read_all、memory_read、memory_dump、read_symbol、elf_attach、elf_symbols、elf_lookup、elf_info、elf_address_to_symbol、svd_attach、svd_attach_builtin、svd_list_peripherals、svd_list_registers、svd_list_fields、svd_read、svd_describe、breakpoint_list、watchpoint_list、debug_stack_overflow_check、debug_backtrace、debug_sample_variable、rtt_start、rtt_stop、rtt_read、rtt_status、flash_verify、project_load、project_init
  - **debug（20 个）**：target_halt、target_resume、target_step、target_reset、target_wait_halt、target_step_out、register_write、memory_write、memory_write_block、breakpoint_set、breakpoint_clear、breakpoint_clear_all、watchpoint_set、watchpoint_clear、watchpoint_clear_all、svd_write、svd_set_field、svd_update_fields、rtt_write、debug_fault_analyze

  debug_fault_analyze 起初归在 observe，实现时 Codex 发现它在目标没停时会调用 `halt()`，所以改归 debug。
  - **flash（2 个）**：flash_program、flash_erase

  （上面的名字都省略了前缀 `pyocd_`。）

### D3 擦除

- `chip_erase` 改成必填，不再有默认值。
- 新增 `addresses`，类型 `list[str]`，写法和 pyOCD FlashEraser 一样，比如 `"0x08004000"` 或 `"0x08004000-0x08008000"`。
- `chip_erase=false` 又没给 `addresses` 时直接报错，不调用擦除。

### D4 复位

`halt_after=False` 时，复位以后读真实状态。如果核还停着，就调用 resume，返回值里写 `resumed_after_reset: true`；`status` 一律填读回来的真实状态。

### D5 断开时的清理回执

清理断点、监视点时，每一项失败都把 `"<什么>: <异常信息>"` 加进 `cleanup_errors` 列表，接着清理下一项，最后照常关闭会话。`cleanup_errors` 为空时，返回值里也要带上这个空列表。

### D6 探针能力

- `pyocd_probe_info` 的返回值新增 `dap` 和 `com_port` 两个字段。
- **`dap`**：用 pyOCD 探针内部 link 的 `identify` 读 DAP_Info，包含协议版本（0x04）、固件版本（0x09）、最大包数（0xFE）、最大包大小（0xFF）、能力位原始字节，以及按 Arm 现行定义解码出来的名字：
  - Info0：bit0 SWD、bit1 JTAG、bit2 SWO UART、bit3 SWO Manchester、bit4 Atomic Commands、bit5 Test Domain Timer、bit6 SWO Streaming、bit7 UART Communication Port；
  - Info1：bit0 USB COM Port。
  - 不用 pyOCD 自带的那套掩码，它已经过时了。
- **`com_port`**：用 `serial.tools.list_ports.comports()` 找出 `serial_number` 和探针 unique_id 相同（不分大小写）的端口，返回端口名；没找到就返回 null。
- **探针从哪来**：会话已经连着就用会话的探针；没连时临时 open，读完就 close，整个过程都拿着 `_probe_lock`。
- 不是 CMSIS-DAP 的探针，`dap` 返回 null。

### D7 依赖

用 `uv lock --upgrade-package pyocd` 只把 pyOCD 升到 0.46.1，再用 `uv add pyserial` 加上 pyserial。mcp 和 fastmcp 不动。

## 实现时补充的两条（2026-12-02 审查时确认）

- **attach 连接不开故障向量捕获。** 开了的话目标一出故障就会被停核，违背 observe 档"不停核"的承诺。`halt` 连接照旧开启。
- **`pyocd_debug_sample_variable` 带 `halt_on_read=true` 时需要 debug 档。** 这个工具默认读数时不停核，所以留在 observe 档；但带 `halt_on_read=true` 时每次读都会停核，这一种用法要 debug 档。这一点是 Codex 实现时指出的。

## Risks

- 塔克探针的序列号和虚拟串口的 USB 序列号未必一样，要等上板确认。对不上时 `com_port` 返回 null，不去猜。
- pyOCD 0.44.1 之后复位行为有变化（复位后不再隐式恢复内核），D4 已经按读回的真实状态处理。
