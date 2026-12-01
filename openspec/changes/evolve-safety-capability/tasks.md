> **实物验收用的板子**：塔克无线 DAP 加上用户手上的目标板（OpenCTR 或 HC32F4A0，等用户确认）。旧的回归工程 `hc32f4a0-mcptest-usart` 已经找不到了。

## 1. 依赖

- [x] 1.1 只把 pyOCD 升到 0.46.1（`uv lock --upgrade-package pyocd`），加上 pyserial，再 `uv sync --extra dev`

## 2. 连接与档位

- [x] 2.1 连接时传 `auto_unlock=False`，新增 `connect_mode`（halt、attach）（D1）
- [x] 2.2 读 `PYOCD_MCP_ACCESS`，按 D2 的表给 22 个 debug 档和 flash 档工具加上档位检查
- [x] 2.3 observe 档下只允许用 attach 连接

## 3. 行为修正

- [x] 3.1 `pyocd_flash_erase`：`chip_erase` 改成必填，新增 `addresses`（D3）
- [x] 3.2 不停核复位后读真实状态（D4）
- [x] 3.3 断开会话时返回 `cleanup_errors`（D5）

## 4. 探针能力

- [x] 4.1 `pyocd_probe_info` 返回 `dap` 和 `com_port`（D6）

## 5. 测试与文档

- [x] 5.1 单元测试，不需要硬件，全部通过
- [x] 5.2 README：写明档位、新参数、硬件文档的链接

## 6. 实物验收（等探针接上）

- [ ] 6.1 `pyocd_probe_info` 读出的能力位和 COM 口，和设备管理器里看到的一致
- [ ] 6.2 observe 档下用 attach 连上一块在跑的板子：调用前后 DWT_CYCCNT 一直在涨；halt、写内存、擦除这几类调用都被拒绝
- [ ] 6.3 flash 档下不带 `chip_erase` 调用擦除，报参数错误，芯片里的内容没变
- [ ] 6.4 不停核复位后，返回的状态和随后 `pyocd_target_status` 读到的一致
- [ ] 6.5 原有的烧录、断点、RTT 流程回归通过
