# 当前在用的下载器：塔克创新无线 DAP 调试下载器 V2.0

**来源**：
- 用户 2026-12-02 提供的《无线 DAP 调试下载器用户手册 V2.0》（下面写作「手册 p 页码」）；
- 塔克创新企业产品宣传册 2024.1（写作「宣传册 p 页码」）。

本文档里的说法都还没有上板核对。上板以后，把实测结果补到最后一节。

## 硬件和固件

- **型号**：烟台塔克电子（XTARK）无线 DAP 调试下载器 V2.0，2024-08-10 发布。板上丝印 `DAPLINK-WIRELESS Powered By Horco`，主控是乐鑫官方 ESP32-S3 模组（手册 p2–p3）。
- **协议**：基于 CMSIS-DAP，走 USB HID，免驱（手册 p4）。也就是 CMSIS-DAP v1（HID），没有 v2 的 bulk 端点。
- **功能**：支持 SWD、JTAG、虚拟串口（手册 p3–p4）。插上电脑后，设备管理器里会出现一个「USB 串行设备（COMx）」和一个「USB Composite Device」（手册 p8–p9）。
- **在 MDK 里显示的信息**（手册 p10）：
  - 适配器名 `CMSIS-DAP-Wireless-MuseLab`，Serial No `924316424`，Firmware Version `1.0`；
  - Max Clock 10MHz；
  - 目标的 SW-DP IDCODE 是 `0x1BA01477`；
  - 复位方式选 `SYSRESETREQ`。
- **工作模式**（手册 p5–p6）：
  - 有线（指示灯红）、无线发射端 Host（蓝）、无线接收端 Slave（绿）三种，出厂默认有线；
  - 用按键 A、B 切换，设置可以存进 Flash；
  - 无线信道 1–13，两端信道一致才能通信；不同信道可以同时用好几套（手册 p11）。
- **无线性能**：大约是有线 FS+HID DAP 的两倍速度，距离 30 m 以上（手册 p3）。
- **接口引脚**：5V、3V3、GND、CLK、DIO、TX、RX、RST、TDI、TDO（手册 p5）。**没有单独的 SWO 引脚**。
- **供电**：接收端可以给目标板供 5V 或 3.3V，也可以从目标板取电（手册 p4）。有线连 OpenCTR 控制器时必须断开 5V 线，否则会因为供电不足损坏（手册 p8）。

## 常配的目标板：塔克 OpenCTR 控制器

- **DEBUG 口 J6 的引脚**：5V、3.3V、UART1_TX（PA9）、UART1_RX（PA10）、GND、BOOT0、PA13（SWDIO）、PA14（SWCLK）（手册 p7）。**没有 NRST，也没有引出 PB3/SWO**。
- **接线**：DIO、CLK、GND、5V 对接；控制器的 UART1-TX 接下载器的 RX，UART1-RX 接 TX（手册 p7）。
- **型号**：OpenCTR H60 用 STM32F407VET6，B20 用 STM32F103RCT6（宣传册 p18、p7）。

## 对 pyocd-debug-mcp 的影响

- **SWO**：探针没有 SWO 脚，OpenCTR 也没引出 PB3，所以这套硬件上不做 SWO。
- **不停核看日志**，有两条路：
  - RTT，走 SWD，无线模式下会慢；
  - 虚拟串口：目标的 UART1 → 接收端 RX/TX → 无线 → 发射端在电脑上的 COM 口。
- **复位**：OpenCTR 的调试口没接 NRST，只能软件复位（SYSRESETREQ），`under-reset`、`pre-reset` 这两种连接方式用不了。
- **跑着的机器人**：一停核，平衡车会倒、电机会失控，所以需要一种只读档位：用 `attach` 连上、不停核。
- **速度**：HID v1 再加无线，传输慢，超时要放宽。

## 待上板确认

- pyOCD 能不能直接认出这个探针，`pyocd list` 里显示的名字和序列号是什么。
- DAP_Info 的能力位（0xF0）具体是什么，协议版本字符串是什么。
- 虚拟串口的 USB 序列号是否和 CMSIS-DAP 的 unique_id 相同，这决定按序列号找 COM 口能不能成。
- 电脑端设的波特率会不会透传到接收端的 TX/RX。
- 无线模式下 RTT 的实际读速。
