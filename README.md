# RPG Maker AI Translation System

Hệ thống dịch thuật chuyên nghiệp cho game **RPG Maker** sử dụng **Local LLM** (Ollama / vLLM) hoặc **OpenAI API**. Được thiết kế theo kiến trúc Plugin-based, hỗ trợ mở rộng dễ dàng.

---

## Bắt đầu nhanh (3 bước)

> Dành cho người dùng lần đầu. Chỉ cần 3 bước là có thể dịch game.

### Bước 1 — Chuẩn bị file game và config

```bash
# Tạo thư mục data và copy file game vào
mkdir data
cp /path/to/game/data/Map*.json ./data/
```

Mở `config/settings.yaml` và chỉnh 2 dòng quan trọng:
```yaml
engine:
  model: "llama3:8b"        # Tên model muốn dùng

translation:
  source_lang: "ja"         # "ja" (Nhật) hoặc "en" (Anh)
```

### Bước 2 — Setup (chỉ chạy 1 lần)

**Windows (PowerShell):**
```powershell
.\scripts\start.ps1 setup
```

**Linux / WSL:**
```bash
make setup
```

> Lệnh này tự động: build Docker image → khởi động Ollama → **pull model AI** (không cần thủ công).

### Bước 3 — Dịch game

**Windows:**
```powershell
.\scripts\start.ps1 translate
```

**Linux / WSL:**
```bash
make translate
```

Xong. Kết quả file JSON được ghi lại trong `./data/`.

---

## Cấu trúc thư mục

```
project-root/
│
├── core/
│   ├── base.py           # Abstract Base Classes: BaseTranslator, BaseInferenceEngine
│   ├── engine.py         # Inference engines: OllamaProvider, VLLMProvider, OpenAIProvider
│   └── scanner.py        # Pre-scan & Glossary builder
│
├── translators/
│   ├── rpgmaker.py       # RPGMakerTranslator — tích hợp Escape Code protection
│   └── other_tool.py     # Placeholder để thêm translator mới
│
├── tools/
│   ├── __init__.py
│   └── RPG_Game_Translate.py   # Tool dịch gốc (Google/Argos, standalone)
│
├── utils/
│   ├── file_handler.py   # Đọc/ghi JSON, TXT; duyệt RPG Maker events
│   └── logger.py         # Cấu hình logging (console + rotating file)
│
├── config/
│   ├── models.py         # Pydantic AppSettings (type-safe config)
│   ├── settings.yaml     # Cấu hình chính
│   └── glossary.json     # Glossary tự động (được tạo lúc pre-scan)
│
├── scripts/
│   └── start.ps1         # Windows PowerShell helper script
│
├── data/                 # Đặt file Map*.json của game vào đây
├── logs/                 # Log file (tự động tạo)
├── Dockerfile
├── docker-compose.yml
├── Makefile              # Linux/WSL shortcuts
├── main.py               # Điểm chạy chính
└── requirements.txt
```

---

## Tính năng chính

### 1. Kiến trúc Plugin-based
- **`BaseTranslator`** — Interface ABC, mọi translator đều kế thừa từ đây.
- **`BaseInferenceEngine`** — Interface ABC cho AI back-end.
- Thêm engine hoặc translator mới mà **không cần sửa code hiện có**.

### 2. Inference Engines
| Provider | Mô tả | Mặc định |
|---|---|---|
| `OllamaProvider` | Local Ollama server | ✅ |
| `VLLMProvider` | Local vLLM (OpenAI-compatible) | — |
| `OpenAIProvider` | OpenAI / cloud API | — |

Chuyển đổi engine chỉ cần đổi `engine.provider` trong `config/settings.yaml`.

### 3. Escape Code Protection
Bảo vệ toàn bộ cú pháp RPG Maker trước khi gửi lên LLM:
- `\n`, `\c[N]`, `\i[N]`, `\v[N]`, `\{`, `\}`, `\!`, `\^`, `\<`, `\>`
- HTML-like tags: `<b>`, `<color=#fff>`, v.v.

Các token này được thay bằng placeholder `§0§`, `§1§`, `§NL§` — LLM giữ nguyên, hệ thống khôi phục sau dịch.

### 4. Pre-scan & Glossary
1. Quét toàn bộ file nguồn → trích xuất **danh từ riêng** (tên nhân vật, địa danh, item).
2. Gửi LLM phân loại và đề xuất bản dịch.
3. Lưu ra `config/glossary.json` để **chỉnh tay** trước khi dịch chính thức.
4. Tự động nhúng Glossary vào **System Prompt** mỗi lượt dịch.

### 5. Batch Processing + Retry Logic
- Gộp nhiều strings thành 1 request (giảm số lần gọi API).
- **Retry** tự động nếu LLM trả về sai định dạng.
- **Fallback** sang dịch từng dòng nếu batch thất bại.

### 6. Async Parallel Translation
- `translate_batch_async()` sử dụng `asyncio` + `Semaphore`.
- Tối ưu cho **vLLM** và các backend hỗ trợ xử lý song song.

---

## Cài đặt

```bash
pip install -r requirements.txt
```

---

## Cấu hình (`config/settings.yaml`)

```yaml
engine:
  provider: "ollama"               # "ollama" | "vllm" | "openai"
  base_url: "http://localhost:11434"
  model: "llama3:8b"

translation:
  source_lang: "ja"                # "ja" hoặc "en"
  target_lang: "vi"
  batch_size: 10
  max_retries: 3

paths:
  data_folder: "D:/path/to/game/data"
  file_pattern: "Map*.json"
  glossary_file: "config/glossary.json"

scanner:
  enabled: true
  rebuild_if_exists: false
```

---

## Cách sử dụng

### Dịch toàn bộ (theo config)
```bash
python main.py
```

### Pre-scan — chỉ tạo Glossary, chưa dịch
```bash
python main.py --scan-only
# Chỉnh sửa config/glossary.json ...
python main.py --skip-scan
```

### Dịch file cụ thể
```bash
python main.py --files Map001.json Map002.json
```

### Async mode (khuyến nghị với vLLM)
```bash
python main.py --async-mode
```

### Dùng config khác
```bash
python main.py --config path/to/other_settings.yaml
```

### Bắt đầu dịch game mới (reset glossary)
```bash
# Xóa glossary cũ, scan lại và dịch luôn
python main.py --reset-glossary

# Hoặc chỉ tạo glossary mới trước, chỉnh tay rồi mới dịch
python main.py --reset-glossary --scan-only
# Chỉnh config/glossary.json ...
python main.py --skip-scan
```

---

## Hướng dẫn chạy từng bước (Docker)

### Yêu cầu host
- Docker Engine ≥ 24
- NVIDIA Driver ≥ 527 (Windows) hoặc NVIDIA Container Toolkit (Linux/Ubuntu)
- GPU NVIDIA (đã kiểm tra với RTX 5060)

---

### Bước 1 — Cấu hình trước khi build

Mở `config/settings.yaml` và chỉnh các mục quan trọng:

```yaml
engine:
  model: "llama3:8b"          # Tên model bạn sẽ pull ở Bước 3

paths:
  data_folder: "/app/data"    # Trong Docker dùng đường dẫn này
  start_file: "Map001.json"
  end_file:   "Map346.json"

translation:
  source_lang: "ja"           # "ja" hoặc "en"
  target_lang: "vi"
```

> **Lưu ý:** Khi chạy Docker, `data_folder` trỏ vào volume `/app/data`. Copy file game vào folder `data/` ở project root trước khi build.

---

### Bước 2 — Build và khởi động Ollama server

```bash
# Chỉ khởi động inference-server trước (chạy ngầm)
docker compose up inference-server -d
```

Kiểm tra server đã sẵn sàng:
```bash
docker logs rpg_inference_server
# Chờ đến khi thấy: "Listening on 0.0.0.0:11434"
```

---

### Bước 3 — Pull model AI vào Ollama

> Model chỉ cần pull **một lần**, được lưu vào volume `ollama_models`.

```bash
# Pull model (ví dụ llama3:8b ~ 4.7GB)
docker exec -it rpg_inference_server ollama pull llama3:8b

# Kiểm tra model đã có chưa
docker exec -it rpg_inference_server ollama list
```

Một số model gợi ý cho dịch thuật RPG:
| Model | VRAM cần | Chất lượng |
|---|---|---|
| `llama3:8b` | ~6GB | Tốt, nhanh |
| `llama3:70b` | ~48GB | Rất tốt |
| `qwen2.5:7b` | ~6GB | Tốt với tiếng Nhật |
| `gemma3:12b` | ~10GB | Tốt |

---

## Hướng dẫn chạy từng bước (Docker)

### Yêu cầu host
- Docker Engine ≥ 24
- NVIDIA Driver ≥ 527 (Windows) hoặc [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html) (Linux/Ubuntu)
- GPU NVIDIA (đã kiểm tra với RTX 5060 — 8GB VRAM)

---

### Lần đầu sử dụng

**Bước 1** — Copy file game và chỉnh config:
```bash
mkdir data
cp /path/to/game/data/Map*.json ./data/
```

Mở `config/settings.yaml`, chỉnh:
```yaml
engine:
  model: "llama3:8b"      # Model muốn dùng (xem bảng bên dưới)
translation:
  source_lang: "ja"        # "ja" hoặc "en"
```

**Bước 2** — Setup (build + pull model, **chỉ chạy 1 lần**):

| OS | Lệnh |
|---|---|
| Windows PowerShell | `.\scripts\start.ps1 setup` |
| Linux / WSL | `make setup` |

> `setup` tự động: build Docker image → khởi động Ollama → pull model. Không cần thủ công.

**Bước 3** — Dịch game:

| OS | Lệnh |
|---|---|
| Windows PowerShell | `.\scripts\start.ps1 translate` |
| Linux / WSL | `make translate` |

---

### Bảng lệnh đầy đủ

| Windows | Linux/WSL | Tác dụng |
|---|---|---|
| `start.ps1 setup` | `make setup` | Lần đầu: build + pull model |
| `start.ps1 translate` | `make translate` | Scan → glossary → dịch |
| `start.ps1 scan` | `make scan` | Chỉ tạo glossary |
| `start.ps1 skip-scan` | `make skip-scan` | Dịch với glossary hiện có |
| `start.ps1 async` | `make async` | Dịch song song (vLLM) |
| `start.ps1 new-game` | `make new-game` | Game mới: reset + scan + dịch |
| `start.ps1 reset` | `make reset` | Chỉ tạo lại glossary |
| `start.ps1 logs` | `make logs` | Xem log server real-time |
| `start.ps1 models` | `make models` | Xem model đã pull |
| `start.ps1 stop` | `make stop` | Dừng tất cả service |

---

### Model gợi ý cho dịch RPG

| Model | VRAM cần | Ghi chú |
|---|---|---|
| `llama3:8b` | ~6 GB | Nhanh, chất lượng tốt |
| `qwen2.5:7b` | ~6 GB | Tốt với tiếng Nhật |
| `gemma3:12b` | ~10 GB | Cân bằng tốc độ/chất lượng |
| `llama3:70b` | ~48 GB | Chất lượng cao nhất |

Đổi model: chỉnh `MODEL_NAME` trong `docker-compose.yml` và `engine.model` trong `settings.yaml`.

---

### Lệnh Docker thủ công (nếu không dùng script)

```bash
# Khởi động server + pull model
docker compose up inference-server ollama-init -d

# Dịch toàn bộ
docker compose run --rm translator-app

# Dịch file cụ thể
docker compose run --rm translator-app --skip-scan --files Map001.json Map002.json

# Dừng tất cả
docker compose down
```

> **Chú ý:** Để dùng **vLLM** thay Ollama, uncomment block `vllm-server` trong `docker-compose.yml` và đổi `engine.provider: "vllm"` trong settings.

---

## Mở rộng

### Thêm Inference Engine mới
1. Tạo class kế thừa `BaseInferenceEngine` trong `core/engine.py`.
2. Implement `complete()` và `complete_async()`.
3. Đăng ký vào `EngineFactory.REGISTRY`.

### Thêm Translator mới (game engine khác)
1. Tạo file mới trong `translators/` (ví dụ: `translators/wolfrpg.py`).
2. Kế thừa `BaseTranslator`, implement `translate()` và `translate_batch()`.

### Thêm standalone tool
- Bỏ script vào folder `tools/` (tương tự `tools/RPG_Game_Translate.py`).

---

## Công cụ gốc (`tools/RPG_Game_Translate.py`)

File tool dịch ban đầu sử dụng **Google Translate** hoặc **Argos** (offline), vẫn hoạt động độc lập:

```bash
# Dịch tất cả Map*.json trong MAP_FOLDER (cấu hình trong file)
python tools/RPG_Game_Translate.py

# Dịch file cụ thể
python tools/RPG_Game_Translate.py Map004.json
```

Logic xử lý Escape Code và batch processing từ tool này đã được **tích hợp và nâng cấp** vào `translators/rpgmaker.py`.

---

## Dependencies

| Package | Mục đích |
|---|---|
| `httpx` | HTTP client async/sync cho LLM API |
| `pydantic` | Validation cấu hình type-safe |
| `PyYAML` | Đọc `settings.yaml` |
| `deep-translator` | Google Translate (tool gốc) |
