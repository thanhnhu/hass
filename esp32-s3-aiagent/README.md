# Trợ lý giọng nói tiếng Việt (ESP32-S3 + Home Assistant + voice-router)

Micro ESP32-S3 nghe wake word, Home Assistant chuyển giọng nói thành chữ, **voice-router** trên
Oracle quyết định trả lời, điều khiển nhà hay giao việc cho **Claude Code**. OpenClaw và Ollama
đã được thay bằng voice-router (chỉ disable, chưa xoá).

```
INMP441 ──I2S──► ESP32-S3 ("Hey Jarvis") ──ESPHome API──► HA Assist pipeline "Trợ lý tiếng Việt" (TV Box)
                                                           ├─ STT: stt-proxy (Oracle :10301) → Gemini, Whisper :10300 dự phòng
                                                           ├─ Agent: conversation.voice_router (integration Wyoming)
                                                           │        └─► voice-router (Oracle 100.92.183.123:10310)
                                                           └─ TTS: VieNeu "Mỹ Duyên" (Oracle :10210) hoặc Piper (:10200)
                                                                    ──► loa trên board (MAX98357A)
Nhạc YouTube ──► loa Bluetooth của TV Box (media_player.tvbox_bluetooth); loa này chưa kết nối thì ra loa trên board

voice-router
  ├─ "Jarvis ơi, ..."         ──► claude-runner (127.0.0.1:8790) ──► Claude Code (chạy nền)
  │                                   └─ xong: loa trên board đọc tóm tắt (không đọc được thì gửi Telegram)
  ├─ Lệnh nhanh (regex)       ──► HA REST: máy lọc, điều hoà, nhiệt độ phòng
  ├─ Giá vàng / nhạc          ──► PNJ API / music-stream trên TV Box
  └─ Còn lại                  ──► LLM + tools (call_service, get_state, play_music, gold_price, lottery_results)
                                   Gemini 3.5 Flash-Lite → Gemini 3.1 Flash-Lite → OpenRouter free → (Claude, đang tắt)
```

## Thư mục

| Đường dẫn | Nội dung | Triển khai tới |
|---|---|---|
| `aiagent.yaml` | Firmware ESPHome: micro I2S (WS=GPIO6, SCK=GPIO5, SD=GPIO4), loa MAX98357A (BCLK=GPIO7, LRC=GPIO15, DIN=GPIO16), Hey Jarvis, Assist, đèn, nút BOOT, OTA | Board `192.168.2.13` (DHCP) |
| `sounds/wake.wav`, `sounds/wake-my-duyen.wav`, `sounds/beep.wav` | "Dạ, em nghe." bằng hai giọng (board tự chọn theo pipeline đang dùng) và tiếng tít (48 kHz mono), nhúng vào firmware | — |
| `oracle/voice-router/router.py` | Router: Wyoming cho HA (:10310), HTTP cho bot Telegram và claude-runner (:8787), chuỗi LLM fallback, tools HA | `/opt/voice-router/` |
| `oracle/voice-router/voice-router.env.example` | Mẫu cấu hình (key, chuỗi model, giới hạn quyền) | `/etc/voice-router.env` (root, 600) |
| `oracle/claude-runner/runner.py` | Chạy Claude Code cho lệnh "Jarvis ơi", báo kết quả qua HA hoặc Telegram | `/opt/claude-runner/` |
| `oracle/telegram-bot/bot.py` | Bot Telegram: nhắn tin điều khiển nhà và giao việc cho Claude Code | `/opt/telegram-bot/` |
| `oracle/stt-proxy/stt_proxy.py` | Server Wyoming STT: Gemini chép lời, Whisper chạy song song làm dự phòng | `/opt/stt-proxy/` |
| `oracle/vieneu-tts/vieneu_tts.py` | Server Wyoming TTS dùng VieNeu-TTS v3 Nano (giọng Mỹ Duyên) | `/opt/vieneu-tts/` |
| `oracle/claude-runner/CLAUDE.md` | Bối cảnh và quy tắc cho Claude Code khi chạy bằng giọng nói | `/home/ubuntu/voice-claude/` |
| `oracle/*.py`, `oracle/*.sh` | Script cũ của giai đoạn OpenClaw/Ollama (tham khảo, rollback) | — |
| `ha/packages/voice_local_vi.yaml`, `ha/custom_sentences/vi/nha.yaml` | Intent local tiếng Việt của HA (điều hoà) | `/config/` của HA |
| `tvbox/music-stream/` | API tìm và stream nhạc YouTube (Oracle bị YouTube chặn IP), báo loa Bluetooth có đang kết nối không | TV Box `:8788` |
| `tvbox-speaker.*` | MPD làm cầu nối loa Bluetooth của TV Box | TV Box |
| `compose.yaml` | Tuỳ chọn chạy Whisper + Piper ngay trên TV Box | Không dùng hiện tại |

## Firmware

Build và nạp OTA từ VPS Oracle (không dùng Windows/WSL), chạy trong thư mục `hass` trên Windows:

```bash
scp esp32-s3-aiagent/aiagent.yaml oracle:build/esp32-s3-aiagent-2026.9.1/     # kèm sounds/, secrets.yaml nếu có đổi
ssh oracle 'cd ~/build/esp32-s3-aiagent-2026.9.1 && ~/esphome-2026.9.1-venv/bin/esphome run aiagent.yaml --device 192.168.2.13 --no-logs'
```

Đang dùng ESPHome **2026.9.1**. Bản 2026.12.1 (`~/esphome-venv`) cũng build được nhưng chuyển sang ESP-IDF 6, chưa nạp thử.
Bản lùi trong thư mục build: `rollback-before-greeting.ota.bin` (trước khi có câu "Dạ, em nghe" giọng Mỹ Duyên).
Nạp: `esphome upload aiagent.yaml --file rollback-before-greeting.ota.bin --device 192.168.2.13`.

IP do DHCP cấp và đã đổi qua lại giữa `.12` và `.13` (MAC `30:30:F9:5B:C4:88`); nên đặt DHCP reservation trên
router. Đổi IP làm HA mất board, mà không có HA thì board **không nghe wake word**. Nếu OTA báo `No route to host`,
tìm IP mới bằng `arp -a | grep -i 30-30-f9-5b-c4-88`.

WiFi của board yếu (log: `Probe Request Unsuccessful`, `No networks found`), nên OTA hay lỗi giữa chừng
(`Unknown error from ESP`) hoặc treo ở cổng 3232. Khi board đang cắm USB (COM9), nạp qua dây chắc hơn:

```bash
# build như trên (esphome compile), rồi trên Windows (pip install esptool trong một venv):
python -m esptool --chip esp32s3 --port COM9 --baud 921600 write-flash 0x0 .esphome/build/esphome-esp32-s3/build/firmware.factory.bin
```

### Wake word

- Mô hình `hey_jarvis` chỉ học giọng tiếng Anh nên kén cách đọc. Đo ngày 2026-12-22: 20 giọng Anh tổng hợp đều đạt 1,00;
  "Hây Cha-vít" bằng giọng Việt tổng hợp gần 0. Một câu gọi thật ghi từ mic (máy chép thành "Hi Chá Vê") đạt 0,53;
  chậm và trầm hơn 8% thì 0,95, nhanh và cao hơn 8% thì 0,02. Vì vậy có lúc gọi mãi không được, trông như bị treo.
  Âm lượng, khuếch đại và tiếng ồn vừa phải hầu như không ảnh hưởng.
- **Cách gọi chắc nhất**: chậm, rõ, có âm "s" ở cuối ("hây CHA-vis").
- **Bước đặc trưng 8 ms** thay cho 10 ms (đặt trong `on_boot`) làm mô hình nghe mọi thứ chậm hơn 20%: hai câu gọi thật
  trong nhà tăng từ 0,58 và 0,71 lên 0,85 và 0,89.
- Ngưỡng `hey_jarvis` là **0,35**. Số lần nhận nhầm trong 3 giờ tiếng Việt đọc liên tục: 3 ở 0,75; 9 ở 0,5; 11 ở 0,35;
  16 ở 0,3. Trong 37 phút ghi ở nhà thì không nhầm lần nào. Khi ngưỡng còn 0,5, tối 2026-12-22 có ba lần gọi hụt với điểm
  cao nhất 0,45 đến 0,48.
- Cách sửa tận gốc (chưa làm): huấn luyện một mô hình riêng bằng giọng Việt trên Oracle.
- Mô hình tiếng Việt có sẵn duy nhất tìm được là ["alo Bống"](https://huggingface.co/tuyentinh22/alo-bong-wakeword) (CC BY-NC 4.0,
  chỉ dùng phi thương mại). Đo ngày 2026-12-22 với 33 giọng Việt tổng hợp: ở ngưỡng tác giả đề nghị (0,875) chỉ nhận 0 đến 9%,
  nên không đưa vào firmware. Chưa thử bằng giọng người thật.
- Chẩn đoán: mỗi giây log có dòng `mic_level` với `wake=on/off`, điểm cao nhất `jarvis=` và RAM trong còn trống
  `heap=<hiện tại>/<thấp nhất>` (kB). Có tiếng gọi mà điểm thấp là do phát âm; `wake=off` lúc rảnh mới là bộ nghe bị tắt
  (tự bật lại sau tối đa 30 giây). Điểm trong dòng `Detected` là lúc vừa vượt ngưỡng, chưa phải điểm cao nhất.
  Xem log: `ssh oracle 'PYTHONUNBUFFERED=1 ~/esphome-venv/bin/aioesphomeapi-logs 192.168.2.13'`.

### Hội thoại

| Bước | Điều xảy ra |
|---|---|
| Nói "Hey Jarvis", bấm nút **BOOT** trên board, hoặc bật công tắc **Nghe lệnh** trong HA | Loa đáp "Dạ, em nghe." (nút/công tắc thì kêu "tít"); micro mở **ngay**, nên nói liền "Hey Jarvis, bật ..." cũng được |
| Nói câu lệnh / câu hỏi | Đèn vàng trong lúc xử lý, xanh lá trong lúc loa trả lời |
| Loa đọc xong | Tiếng "tít", đèn xanh dương: micro đã mở, **nói tiếp không cần "Hey Jarvis"** |
| Chưa ai nói (hoặc micro chỉ nghe thấy chính "Dạ, em nghe") | Micro lặng lẽ mở lại, tối đa **30 giây** kể từ lúc mở; hết 30 giây thì kết thúc, đèn tắt, quay về chờ "Hey Jarvis" |
| Loa vừa đọc kết quả của Claude | Cũng "tít" rồi mở micro, **nói tiếp không cần "Hey Jarvis"**. Thông báo khác của HA chỉ mở lại micro nếu lúc đó đang trong hội thoại |
| Tắt công tắc Nghe lệnh | Wake word bật lại ngay (không chờ HA đóng pipeline khoảng 5 giây) |

- **Nút BOOT (GPIO0)**: bấm để bắt đầu nghe (kêu "tít"), bấm lần nữa để dừng. Không giữ nút lúc board
  đang khởi động lại (GPIO0 là chân strapping, giữ lúc reset sẽ vào chế độ nạp firmware).
- **Đèn trạng thái** (LED RGB trên board): xanh dương = đang nghe, vàng = đang nghĩ, xanh lá = đang
  trả lời, đỏ = lỗi, tắt = chờ wake word. Firmware khai báo cả GPIO48 (DevKitC-1 v1.0) và GPIO38 (v1.1),
  nhưng chip chỉ còn một kênh RMT nên đèn khai báo sau (GPIO38) báo `Channel creation failed`; nếu đèn
  trên board không sáng thì board là v1.1, đổi thứ tự hai khai báo hoặc bỏ GPIO48.
- **Loa trên board**: module ESP32-S3 **N16R8** (16 MB flash, 8 MB PSRAM octal, bật trong firmware vì media player
  cần) + mạch khuếch đại **MAX98357A** (bản QFN) + loa 3 W 4 đến 8 Ω, trên bus I2S riêng với micro:

  | MAX98357A | ESP32-S3 | | MAX98357A | ESP32-S3 |
  |---|---|---|---|---|
  | VIN | 5V | | BCLK | GPIO7 |
  | GND | GND | | LRC | GPIO15 |
  | SD, GAIN | để trống (mono, 9 dB) | | DIN | GPIO16 |

  Dây loa nối vào `+`/`−` của MAX98357A, không nối GND. GPIO35 đến 37 bị PSRAM octal chiếm, không dùng.
- **Âm thanh**: câu trả lời phát qua media player của board (`media_player.bedroom_esphome_esp32_s3_loa_esp32`, HA stream
  FLAC 48 kHz); "Dạ, em nghe" và tiếng tít nhúng trong firmware (`sounds/`), phát tức thì. ESP biết chính xác lúc
  phát xong nên mở micro đúng lúc. Player có hai đường riêng, giọng nói (`announcement_pipeline`) và nhạc
  (`media_pipeline`), trộn bằng `mixer`: nhạc phát trên loa này tự tạm dừng khi có người gọi hoặc có thông báo, xong thì
  phát tiếp, và wake word vẫn nghe trong lúc phát nhạc.
- **Không mở micro khi loa đang đọc**: lượt nào không có giọng nói thật thì kết thúc hội thoại. Trước đây
  micro mở lại ngay, thu chính tiếng loa, Whisper chép thành câu bịa và câu trả lời mới cắt ngang câu cũ.
- Đang bật Nghe lệnh mà vẫn nói "Hey Jarvis": router bỏ phần wake word ở đầu câu (cả biến thể Whisper
  như "Hi Chá Vê"); nếu chỉ có wake word thì trả lời "Dạ, em nghe."
- `vad_threshold` đã bị ESPHome bỏ, không dùng lại.
- **Đổi giọng đọc**: có hai pipeline, "Trợ lý tiếng Việt" (Piper, giọng cũ) và "Trợ lý tiếng Việt (Mỹ Duyên)" (VieNeu). Nói
  "đổi giọng Mỹ Duyên", "đổi giọng cũ" hoặc "đổi giọng"; hoặc trong HA chọn ở `select.esphome_assistant` (trang thiết bị của board,
  mục Assistant). Thông báo của Claude dùng cùng giọng đang chọn. Mỹ Duyên bắt đầu nói chậm hơn: 1,2 đến 3,1 giây tuỳ độ dài câu
  đầu khi Oracle đang bận (Chrome mở sẵn), Piper 0,25 đến 1 giây.
- Giọng Piper là `vi_VN-vais1000-medium`. Giọng mặc định của Piper trên Oracle
  (`vi_VN-25hours_single-low`) không có ký hiệu thanh điệu, đọc tiếng Việt không dấu, nghe như tiếng nước ngoài. Vì vậy
  mọi chỗ gọi `tts.speak` phải ghi rõ giọng; router lấy từ pipeline đang chọn, không đọc được thì dùng `TTS_LANGUAGE`, `TTS_VOICE`.

## voice-router

### Cách định tuyến một câu nói

0. **Câu Whisper bịa từ tạp âm** ("subscribe", "đăng ký kênh", "hẹn gặp lại trong video", chữ Trung/Nhật...)
   → trả lời rỗng, loa im lặng, không cắt câu đang phát.
1. **"Jarvis ơi, ..."** (cả các biến thể Whisper hay nghe sai như "Cờ-lốt ơi", "Clô ơi") → giao cho Claude Code.
2. **Lệnh nhanh** cho thiết bị dùng nhiều, phản hồi tức thì và vẫn chạy khi hết quota LLM.
   Câu có dạng hỏi ("đang bật hay tắt", "tắt chưa", "bao nhiêu", "mấy") hoặc phủ định ("đừng")
   **không bao giờ** đi đường này, để câu hỏi không bị hiểu thành lệnh.
3. **Giá vàng, tỉ giá đô la (Vietcombank), phát/dừng nhạc** → xử lý trực tiếp. "Giá đồ la", "tiền đô"
   (Whisper nghe sai) cũng nhận; ngoại tệ khác thì Gemini gọi tool `exchange_rate`.
4. **Còn lại** → LLM với danh sách thiết bị lấy trực tiếp từ HA và các tool. LLM hiểu nhiều cách nói
   ("nóng quá", "cho mát chút") và tự gọi service.

### Thiết bị LLM được thấy và điều khiển

- Mặc định: mọi entity thuộc các domain điều khiển được (light, switch, fan, climate, cover, script,
  input_*, select, number, media_player, ...) cùng sensor/weather để đọc. Bỏ qua entity bị ẩn,
  disable, entity cấu hình/chẩn đoán và các entity khớp `HA_EXCLUDE`.
- `HA_EXPOSED_ONLY=1` để chỉ dùng entity đã expose trong *Settings → Voice assistants → Expose*.
- Alias tiếng Việt đặt trong HA (entity → Voice assistants → Aliases) được đưa vào prompt.
- Không bao giờ điều khiển: lock, alarm, button (ví dụ nút reboot router), update, và entity đang `unavailable`.

### Chuỗi LLM và hết quota

Gemini thường trả lời trong khoảng 1 giây nhưng thỉnh thoảng mất 8 đến 15 giây. Model chưa trả lời sau
`HEDGE_AFTER` (3 giây) thì router hỏi thêm model kế tiếp và dùng câu trả lời về trước. Chỉ đua bước hỏi model,
công cụ (điều khiển thiết bị) chỉ chạy một lần; các vòng sau dùng model đã thắng.

Thứ tự: `GEMINI_MODELS` (gọi thẳng Google, free tier) → `OPENROUTER_MODELS` (model `:free`) →
`OPENROUTER_PAID_MODELS` (để trống = tắt). Model trả lỗi 429/quota bị bỏ qua `QUOTA_COOLDOWN` giây
(mặc định 15 phút); lỗi 503 tạm thời được thử lại một lần. Nếu một thiết bị **đã được điều khiển**
mà model lỗi giữa chừng, router không chuyển sang model khác, để tránh bật/tắt hai lần.

Bật Claude (trả phí qua credit OpenRouter, không cần API key Anthropic):

```bash
sudo sed -i 's#^OPENROUTER_PAID_MODELS=.*#OPENROUTER_PAID_MODELS=anthropic/claude-haiku-5.5#' /etc/voice-router.env
sudo systemctl restart voice-router
```

**Giới hạn tiền OpenRouter:** OpenRouter là trả trước, số dư $0 thì không bị trừ gì. Đặt *Credit limit*
cho key ở *Settings → Keys* để key tự ngừng khi tiêu tới mức đó. Không bật *Auto Top-Up*
(*Settings → Credits*); đây là tính năng duy nhất tự trừ tiền thẻ.

### Thêm khả năng mới

Thêm một tool: khai báo trong `TOOLS`, xử lý trong `run_tool`, viết test trong `test_router.py`.
Có thể nhờ luôn bằng giọng nói: *"Jarvis ơi, thêm tool giá xăng vào router"*.

### Vận hành

```bash
ssh oracle
sudo journalctl -u voice-router -f              # mỗi câu: route, thời gian, tool đã gọi
cd /opt/voice-router && sudo python3 -B -m unittest test_router
sudo systemctl restart voice-router
```

Test trên máy Windows: `cd oracle/voice-router && PYTHONIOENCODING=utf-8 python -m unittest test_router`.

### Nhạc YouTube

- "Phát / mở / tìm (và phát) bài X (trên YouTube) (để phát)", "cho em nghe X" đi đường nhanh, không qua
  LLM. "Phát bài gì nghe coi?" (không có tên bài) thì để LLM gợi ý.
- `tvbox/music-stream` tìm trong tab **Bài hát** của YouTube Music trước (tìm YouTube thường hay ra chương
  trình TV trùng tên), không đủ thì bù bằng YouTube kèm chữ "bài hát"; lấy **3 nguồn**, không kiểm tra
  trước (tìm mất khoảng 7 giây). Router trả lời "đang tìm" ngay và phát `/stream/<id1>?alt=<id2>,<id3>`.
- Khi phát, nguồn nào không ra tiếng trong 20 giây thì music-stream tự chuyển sang nguồn kế tiếp. Router
  theo dõi loa tối đa 80 giây (`watch_music`, gọi `update_entity` mỗi 3 giây): cả 3 nguồn đều hỏng thì loa
  nói "Xin lỗi, em không tìm được bài ...". Đổi bài hoặc "dừng nhạc" thì ngừng theo dõi lượt cũ.
- **Chọn loa**: trước mỗi bài router hỏi `/speaker` của music-stream (đọc trạng thái kết nối từ BlueZ, địa chỉ loa lấy trong
  `mpd.conf`). Loa Bluetooth chưa kết nối thì phát ra loa trên board và nói thêm "Loa Bluetooth chưa kết nối nên em phát ở
  loa này."; không hỏi được thì vẫn dùng loa Bluetooth. Loa còn lại được dừng trước để hai bài không chạy cùng lúc.
- Loa board không báo vị trí đang phát, nên khi nhạc ra loa này router theo dõi qua `/stream-state/<id>` của music-stream.
- music-stream cần tài khoản hệ thống thật (`useradd --system --no-create-home --shell /usr/sbin/nologin music-stream`):
  D-Bus từ chối tài khoản tạm của `DynamicUser`, khi đó `/speaker` không đọc được BlueZ.
  Test: `cd tvbox/music-stream && python3 -B -m unittest test_music_stream`.
- Câu trả lời có "tìm bài" (router luôn dùng cụm này cho lệnh nhạc) thì kết thúc hội thoại và bật lại wake word,
  không mở micro thu lời bài hát.
- Thông báo từ bên ngoài phát trên loa board (kết quả Claude, thông báo HA), không phải câu trả lời của lượt hiện
  tại hay tiếng "Dạ, em nghe"/tít: firmware tắt micro và wake word trong lúc đọc (micro ngay cạnh loa tưởng giọng đọc là
  lệnh mới), đọc xong mở lại.
- **Thông báo chờ người nói xong**: router chỉ đọc khi `binary_sensor.bedroom_esphome_esp32_s3_dang_noi_chuyen` tắt (chờ tối đa
  `ANNOUNCE_WAIT` 60 giây), nên kết quả của Claude không còn làm mất câu lệnh đang nói. Thông báo do automation của HA gọi
  thẳng `tts.speak` thì không qua router và vẫn chen ngang được.
- Router đưa kết quả Claude trong 30 phút gần nhất vào prompt, nên hỏi tiếp về kết quả đó ("con số đó là bao nhiêu") được trả
  lời theo đúng nội dung thay vì bịa.
- HA báo tiếng ồn không có chữ là lỗi `stt-no-text-recognized`; firmware bỏ qua lỗi này và nghe tiếp cho đủ 30 giây.
- Mỗi lượt nghe có giới hạn 60 giây (`va_watchdog`). Đã gặp một lượt kẹt nhiều phút chờ HA nhận kết quả
  Whisper; trong lúc kẹt wake word tắt và Nghe lệnh bị bỏ qua. "Hey Jarvis" cũng tự dừng lượt cũ nếu còn chạy.
- Đang phát nhạc mà gọi "Hey Jarvis": nhạc trên loa board tạm dừng rồi phát tiếp sau khi nói chuyện xong (trừ khi đổi bài
  hoặc "dừng nhạc"); nhạc trên loa Bluetooth vẫn chạy. Nhạc to (nhất là bài có lời hát liên tục) át giọng, wake word khó
  nhận hơn: bấm nút BOOT, nói gần board hơn hoặc giảm âm lượng nhạc.
- yt-dlp là file PyInstaller, mỗi lần chạy giải nén khoảng 40 MB vào `/tmp/_MEI*`. Bị kill thì thư mục này
  bị bỏ lại; trước đây rác làm đầy `/tmp` riêng của service (370 MB), sau đó mọi lần tìm đều trả 404 và nhạc
  phát 1 đến 2 giây rồi tắt. Giờ service dừng yt-dlp bằng SIGTERM và xoá `_MEI*` cũ hơn 30 phút.
  Kiểm tra: `nsenter -t $(systemctl show -p MainPID --value music-stream) -m df -h /tmp`.

## Nhận dạng giọng nói (stt-proxy)

Pipeline "Trợ lý tiếng Việt" dùng `stt.gemini_stt_proxy` (integration Wyoming trỏ tới `100.92.183.123:10301`).
HA chỉ cho một STT engine, không có dự phòng, nên `stt-proxy` nói giao thức Wyoming giống Whisper và tự lo việc đó:

- Gửi âm thanh cho Gemini (`gemini-3.5-flash-lite`, khoảng 1 đến 3 giây) **và** Whisper local cùng lúc. Sau 2,5 giây
  chưa xong thì hỏi thêm `gemini-3.1-flash-lite`. Gemini trả lời
  trong 8 giây thì dùng Gemini; Gemini lỗi, chậm hoặc hết quota (429, bỏ qua Gemini 15 phút) thì dùng kết quả Whisper.
- Lý do: Whisper `small` nghe tiếng Việt kém ("bật máy lọc không khí" thành "bựng mấy do không thể") và hay bịa câu
  "Hãy subscribe..." từ tiếng ồn. Gemini chép đúng hơn nhiều.
- **Gemini cũng từng bịa lệnh từ tiếng ồn** ("Bật tivi", "Tắt điều hòa"; tối 2026-12-22 TV tự bật vì vậy). Nguyên nhân là câu nhắc có
  chữ "loa thông minh trong nhà" và đòi trả chuỗi rỗng. Giờ câu nhắc trung tính, bắt trả `[không có lời nói]`; đoạn ghi quá nhỏ
  (dưới `STT_MIN_LEVEL` 250, không tính 0,5 giây đầu có tiếng "tít") thì bỏ qua, không hỏi Gemini. Cần bản ghi để thử lại
  thì tạm đặt `assist_pipeline: debug_recording_dir:` trong cấu hình HA (đã tắt và xoá bản ghi ngày 2026-12-22). Test: `cd oracle/stt-proxy && python3 -B -m unittest test_stt_proxy`.
- Đổi lại: âm thanh gửi lên Google, cần Internet, tốn thêm một request Gemini mỗi câu nói (chung quota free).
- Quay về Whisper hẳn: trong HA, Settings → Voice assistants → Trợ lý tiếng Việt → Speech-to-text chọn `faster-whisper`.
- Log: `sudo journalctl -u stt-proxy -f` (mỗi câu ghi Gemini hay Whisper, thời gian, nội dung).
- Bot Telegram cũng dùng Gemini cho tin nhắn thoại (Whisper dự phòng); cần `ffmpeg` trên VPS cho đường Whisper.

## Claude Code bằng giọng nói ("Jarvis ơi")

| Câu nói | Kết quả |
|---|---|
| "Jarvis ơi, cài giúp mình htop" | Giao việc và trả lời ngay; khi xong, **loa trên board đọc kết quả** (loa lỗi thì gửi Telegram, rồi app HA) |
| "Jarvis ơi, xong chưa" | Tiến độ việc đang chạy, hoặc kết quả việc gần nhất |
| "Jarvis ơi, dừng lại" | Huỷ việc đang chạy |
| "Jarvis ơi, việc mới: ..." | Bắt đầu phiên mới (không có "việc mới" thì nối tiếp ngữ cảnh trong 30 phút) |
| "Jarvis ơi" rồi ngừng | Router hỏi lại; câu kế tiếp được giao cho Claude |

Câu không bắt đầu bằng "Jarvis ơi" tự quay về router, không cần chuyển chế độ. "Jarvis ơi" nhận cả cách Whisper
chép sai (Javis, Gia vít, Chá vê...); "Claude ơi" (Cloth, Cloud, Cờ-lốt...) vẫn dùng được. "Hey Jarvis" ở đầu câu
là wake word, không phải lệnh cho Claude. Ngoài ra Gemini tự gọi tool `ask_claude` khi cần tra web mà không có
tool riêng (ví dụ giá xăng), thay vì trả lời "không làm được".

- Chạy dưới user `ubuntu` (sudo không mật khẩu), `bypassPermissions`, **không có bước duyệt**,
  mỗi lần một việc, tối đa 20 phút. Dùng hạn mức của gói claude.ai đã đăng nhập.
- Lớp chặn: một số lệnh phá hoại bị chặn (`--disallowedTools`), Claude không nhận token HA của
  runner, và `CLAUDE.md` yêu cầu backup trước khi sửa, không tắt router/SSH, không reboot.
  Đây chỉ là lớp cản cơ bản, không bảo vệ tuyệt đối.
- Thông báo kết quả Claude: hỏi bằng giọng nói thì **loa trên board đọc tóm tắt** (tối đa khoảng 4 câu, dòng
  `TÓM TẮT:` của Claude); chỉ khi loa không phát được mới gửi Telegram (`TELEGRAM_NOTIFY_CHAT`), rồi app HA.
  Hỏi từ Telegram thì chỉ trả lời trong chat đó.
- Claude Code bị đăng xuất hoặc hết hạn đăng nhập (`Not logged in`, `Failed to authenticate`...): runner báo
  `logged_in: false` (kiểm tra cả lúc khởi động bằng `claude auth status`), router không giao việc cho Claude nữa
  ("Jarvis ơi" thì loa báo cần đăng nhập lại; Gemini thì tự trả lời). Đăng nhập lâu dài: `claude setup-token` rồi
  đặt `CLAUDE_CODE_OAUTH_TOKEN=...` trong `/etc/claude-runner.env`.
- Kết quả bằng tiếng Anh (thường là thông báo lỗi) không đọc ra loa, vì giọng Việt đọc tiếng Anh không ai hiểu: loa chỉ nói
  một câu tiếng Việt ngắn, nội dung gửi qua Telegram.
- Cấu hình: `/etc/claude-runner.env` (`HA_URL`, `HA_TOKEN`, `RUNNER_TOKEN` trùng với voice-router,
  tuỳ chọn `CLAUDE_MODEL`, `TASK_TIMEOUT`, `NOTIFY_SERVICE`, `ROUTER_URL`). Runner nhờ router đọc qua `POST /announce`.
- Đăng nhập lần đầu hoặc khi hết hạn: `ssh oracle` rồi `claude auth login` (hoặc mở `claude`, gõ `/login`).
- Log: `sudo journalctl -u claude-runner -f`.

## Telegram

Bot `@kevin_openclaw_telegram_bot` (dùng lại token của OpenClaw) chạy service `telegram-bot` trên Oracle
(`/opt/telegram-bot/bot.py`, cấu hình `/etc/telegram-bot.env`). Tin nhắn đi qua cùng router với giọng nói
(`source=telegram`): điều khiển nhà, hỏi đáp, giá vàng, xổ số, nhạc. Trả lời được dài hơn giọng nói, và không
lọc câu kiểu "subscribe" (bộ lọc đó chỉ dành cho Whisper).

| Lệnh | Tác dụng |
|---|---|
| tin nhắn thường | Như nói với loa |
| tin nhắn thoại | Gemini chép thành chữ (Whisper làm dự phòng), bot gửi lại câu nghe được rồi xử lý như tin chữ |
| `/claude <việc>` hoặc "Jarvis ơi, ..." | Giao cho Claude Code; kết quả nhắn lại trong chat (không đọc ra loa) |
| `/status`, `/cancel` | Tiến độ / huỷ việc Claude đang làm |
| `/new` | Quên ngữ cảnh hội thoại (mặc định nhớ 8 tin trong 30 phút) |

**Quyền:** chỉ chat ID trong `TELEGRAM_ALLOWED_CHATS` được điều khiển. Chat lạ chỉ nhận lại chat ID của
mình và được ghi log (`journalctl -u telegram-bot`). Cấu hình cũ của OpenClaw để `allowFrom: ["*"]` (ai cũng
điều khiển được), không dùng lại. Khi bot khởi động, tin nhắn tồn đọng bị bỏ để không chạy lệnh cũ.

```bash
sudo sed -i 's/^TELEGRAM_ALLOWED_CHATS=.*/TELEGRAM_ALLOWED_CHATS=<chat_id>/' /etc/telegram-bot.env
sudo systemctl restart telegram-bot
```

Chỉ một chương trình được nhận tin của bot tại một thời điểm: nếu bật lại OpenClaw thì phải tắt `telegram-bot`.

## Rollback về OpenClaw / Ollama

Bản cũ còn nguyên, chỉ bị disable. Code cũ xem trong lịch sử git; cấu hình cũ có hậu tố `.bak-<thời gian>` cạnh file gốc
(`/etc/voice-router.env`, `/etc/systemd/system/voice-router.service`).

```bash
sudo docker update --restart=unless-stopped oracle-openclaw && sudo docker start oracle-openclaw
sudo systemctl enable --now ollama           # rồi đặt LOCAL_ENABLED=1 nếu muốn làm fallback cuối
sudo systemctl disable --now claude-runner   # tắt "Claude ơi"
```

Muốn HA dùng lại OpenClaw thì phải cài lại Extended OpenAI Conversation (đã gỡ ngày 2026-12-22), thêm entry với Base URL
`http://100.92.183.123:18789/v1`, API key là gateway token của OpenClaw.

## Kết nối HA với voice-router

HA nối tới router bằng integration **Wyoming** có sẵn (`100.92.183.123`, cổng `10310`), entity `conversation.voice_router`. Wyoming
chỉ gửi câu nói và mã hội thoại, nên router tự nhớ hội thoại (10 phút).

Cách nối cũ qua Extended OpenAI Conversation đã gỡ ngày 2026-12-22. Backup cấu hình HA khi còn dùng nó:
`/opt/homeassistant/backups/config-20261222-220825-before-voice-router.tar.gz`.

## Security

- `secrets.yaml` và các file env trên VPS không nằm trong Git; env trên VPS chỉ root đọc được.
- voice-router (8787, 10310) chỉ nghe trên Tailscale và Docker bridge, chưa có xác thực (riêng `/announce` cần `RUNNER_TOKEN`); đặt
  `ROUTER_TOKEN` nếu cần khoá cổng 8787 (Wyoming không có xác thực).
- claude-runner chỉ nghe `127.0.0.1` và bắt buộc bearer token.
- Whisper/Piper/VieNeu (10300/10200/10210) và music-stream (8788) không xác thực; giới hạn bằng firewall.
- ESPHome API/OTA trong `aiagent.yaml` chưa có encryption/password; chỉ dùng trong LAN tin cậy.
- iptables trên Oracle vẫn còn rule ACCEPT cổng 11434 (Ollama). Rule này vô hại khi Ollama tắt,
  nên xoá nếu bật lại Ollama.
