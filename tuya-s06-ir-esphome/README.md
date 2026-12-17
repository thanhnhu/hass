# Tuya IR S06 chạy ESPHome

Thay firmware Tuya trên S06 (**CB3S / BK7231N**) bằng ESPHome, chỉ làm **proxy IR** giống `esp-12f/esp-12f.init.yaml`:
`infrared.esphome_s06_ir_ir_transmitter` và `infrared.esphome_s06_ir_ir_receiver`.
Điều hoà và quạt đều thêm bằng integration **AR Smart IR** (controller `Infrared`), không có mã hay service riêng trong firmware.

Thư mục [`../tuya-s06-ir/`](../tuya-s06-ir/) (integration `tuya_ir` + `local_key`) giữ nguyên, không dùng nữa sau khi chuyển.

## Pin (lấy từ backup của chính máy này)

`D:\Softwares\Why\HASS\Tuya S06\Backup\Template-GPIO description.txt`: Button **P6**, WiFi LED **P8**, IR Receiver **P7**, IR Transmitter **P26**.
Firmware dùng cả bốn: TX/RX cho IR, `light` `LED` (P8, bật/tắt từ HA; đảo `inverted` nếu ngược) và binary sensor `Button` (P6, inverted, pullup).

## Build (trên oracle, theo [CLAUDE.md](../CLAUDE.md))

```bash
cd ~/build/tuya-s06-ir-esphome          # source đồng bộ từ thư mục này
cp secrets.example.yaml secrets.yaml    # rồi điền wifi thật (2.4 GHz)
~/esphome-venv/bin/esphome compile tuya-s06-ir.yaml
# file nạp dây: .esphome/build/esphome-s06-ir/.pioenvs/esphome-s06-ir/firmware.uf2
```

Lấy `.uf2` về Windows để nạp dây (USB-UART gắn vào máy này).

## Nạp lần đầu bằng dây (một lần)

Không có OTA từ firmware Tuya sang ESPHome, và `tuya-cloudcutter` không dùng được (xem README gốc).

1. USB-UART có mức tín hiệu **3.3 V** (đo chân TX so với GND, phải ~3.3 V; CH341A hay ra 5 V và có thể làm hỏng chip). CH341A phải chuyển jumper sang chế độ UART thì Windows mới hiện cổng COM.
2. Mở nắp, nối chéo: adapter `TX` → `RX1`, adapter `RX` → `TX1`, `GND` → `GND`. **Không nối VCC/3V3**: cấp nguồn cho S06 bằng cáp USB riêng của nó (không cấp hai nguồn cùng lúc).
3. Cài `ltchiptool` trong venv riêng trên Windows (`pip install ltchiptool`).
4. Vào bootloader: khi ltchiptool đang chờ, rút cáp USB nguồn của S06 rồi cắm lại (hoặc chập `CEN` xuống `GND` ~0.2 giây). Nút bấm trên máy (P6) không reset được chip.
5. Nạp `firmware.uf2` ("Write Flash" hoặc `ltchiptool flash write firmware.uf2`), rồi rút nguồn cắm lại.

Bản dump firmware Tuya gốc đã có ở `D:\Softwares\Why\HASS\Tuya S06\Backup\backup_BK7231N_QIO_*.bin` (2 MiB), dùng để quay lại nếu cần.
Từ lần sau cập nhật OTA từ oracle: `~/esphome-venv/bin/esphome run tuya-s06-ir.yaml --device <IP>`.

## Sau khi nạp (phía Home Assistant)

- Thêm thiết bị ESPHome `esphome-s06-ir`.
- Thêm điều hoà / quạt bằng AR Smart IR, controller `Infrared`, entity `infrared.esphome_s06_ir_ir_transmitter`.
- Script `ir_gui_ma` trong `tuya-s06-ir/ha-package-tuya-ir.yaml` còn gọi `tuya_ir.send_code` cho quạt: đổi sang entity AR Smart IR mới rồi mới gỡ `tuya_ir`.

## Mã remote quạt Asia

Các mã IR học từ remote quạt Asia (2026-12-17) nằm trong [asia-fan-codes.json](asia-fan-codes.json): 4 mã
(Pronto + raw µs). Tên nút chỉ là suy ra từ thứ tự bấm (đầu = bật, cuối = tắt), chưa phát thử vào quạt.
Remote có 6 nút: bắt được nút 1, 2, 3 và 6 (mã 1 đến 4); **nút 4 và 5 không phát ra tín hiệu nào mắt thu thấy** (đã thử 2 lượt trên cả S06 và hub). Cần kiểm tra bằng camera điện thoại xem hai nút này có phát IR không. Cách dùng sau này: tạo codeset
AR Smart IR (`ar_smart_ir_import/fan/`, `commandsEncoding: Pronto`, controller `Infrared`) hoặc thêm `button`
phát raw vào firmware S06.
