## Why

2026-12-02，Codex（gpt-6.2-astra）、Gemini（gemini-4-carbon-high）和 Claude 讨论了三轮，结论是先补安全，再把"AI 自己跑完一次板上测试"这条路打通。讨论原文和汇总在 `C:\Users\dxt98\.ai-ask\talks\20261202-pyocd-mcp-evolve\`。这是那次讨论定下的第一件。

现有代码里查出几处会真的伤到板子或误导 AI 的地方（都已核对）：

- 连接时没有关掉 pyOCD 的 `auto_unlock`，它默认是 True（`session_manager.py:102-105`、pyOCD `core/options.py:36`）。连到一颗有读保护的芯片，会自动整片擦除来解锁。
- `pyocd_flash_erase` 不带参数时默认整片擦除（`server.py:328`）。选扇区擦除又不给地址时，什么都没擦，却返回 "erased"（pyOCD `flash/eraser.py:80`）。
- 不停核复位后，返回值写死成 "running"（`tools/target.py:95-96`），没有读真实状态。
- 断开会话时，清断点和监视点的异常被 `except: pass` 吞掉了（`session_manager.py:173-201`）。
- `pyocd_probe_info` 只返回名字，AI 不知道探针有哪些能力，也不知道它的虚拟串口是哪个 COM 口。

用户现在用的探针是塔克无线 DAP 调试下载器（见 `docs/hardware/xtark-wireless-dap.md`）。它常接在跑着的机器人上，一停核平衡车就会倒，所以需要一种用 `attach` 连上、不停核的只读档位。

## What Changes

- 连接时显式传 `auto_unlock=False`。新增参数 `connect_mode`，可选 `halt` 或 `attach`，默认 `halt`，和现在的行为一样。
- 新增访问档位，由环境变量 `PYOCD_MCP_ACCESS` 决定：
  - 取值 `observe`、`debug`、`flash`，默认 `flash`，和现在的行为一样；
  - 档位在 MCP 服务的配置里设，工具参数改不了；
  - 超出档位的调用会被拒绝，并返回 `error_type: access_denied`；
  - `observe` 档下只能用 `attach` 连接。
- `pyocd_flash_erase` 的 `chip_erase` 改成必填。新增 `addresses` 参数；选扇区擦除时必须给地址。
- 不停核复位以后读真实状态；如果还停着，就恢复运行，并在返回值里写明。
- 断开会话时，清理失败的每一项都写进返回值的 `cleanup_errors`，其余项照常清理。
- `pyocd_probe_info` 返回 DAP_Info：协议版本、固件版本、包大小和包数、能力位（按 Arm 现行定义解码），以及按 USB 序列号匹配到的 COM 口。
- pyOCD 从 0.44.0 升到 0.46.1，只升它一个；新增依赖 pyserial。

## Non-goals

- **SWO**：这个探针没有 SWO 脚，OpenCTR 也没引出 PB3。
- **串口收发**：下一个变更单独做 serial-mcp。
- **早停原语**（RTT、半主机）：第三个变更。
- **工具改名合并**、**所有错误统一成结构化格式**：以后再做。
- **mcp、fastmcp 升大版本**：以后单独升。

## Impact

- 代码：`server.py`、`session_manager.py`、`tools/target.py`、`tools/probe.py`、`tools/flash.py`（如果擦除逻辑在这个文件里）、`pyproject.toml`、`uv.lock`、`README.md`。
- API 变化：
  - `pyocd_flash_erase` 不带 `chip_erase` 调用会报参数错误，**不兼容**旧调用；
  - `pyocd_session_connect` 多了 `connect_mode`；
  - `pyocd_target_reset` 和 `pyocd_session_disconnect` 的返回值多了字段；
  - `pyocd_probe_info` 的返回值多了 `dap` 和 `com_port`。
- 工具数量不变，还是 58 个。
