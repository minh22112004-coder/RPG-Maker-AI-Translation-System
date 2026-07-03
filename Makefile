# RPG Maker AI Translation System — Makefile
# Dành cho Linux / WSL / macOS
# Dùng: make <target>

.PHONY: help setup translate scan skip-scan reset new-game logs stop clean

# Màu cho output
CYAN  := \033[36m
RESET := \033[0m

help: ## Hiển thị danh sách lệnh
	@echo ""
	@echo "  RPG Maker AI Translation System"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  $(CYAN)make %-18s$(RESET) %s\n", $$1, $$2}'
	@echo ""

# ---------------------------------------------------------------------------
# Setup & Build
# ---------------------------------------------------------------------------

setup: ## [Lần đầu] Build image + khởi động server + pull model tự động
	@echo "$(CYAN)[1/2] Building translator image...$(RESET)"
	docker compose build translator-app
	@echo "$(CYAN)[2/2] Starting inference server and pulling model...$(RESET)"
	docker compose up inference-server ollama-init -d --wait
	@echo "$(CYAN)✓ Setup complete. Run 'make translate' to start.$(RESET)"

# ---------------------------------------------------------------------------
# Translation workflows
# ---------------------------------------------------------------------------

translate: ## Scan → tạo glossary → dịch toàn bộ (workflow đầy đủ)
	docker compose run --rm translator-app

scan: ## Chỉ tạo Glossary, chưa dịch (để chỉnh tay trước)
	docker compose run --rm translator-app --scan-only
	@echo "$(CYAN)✓ Glossary saved to config/glossary.json — Edit it before running 'make skip-scan'$(RESET)"

skip-scan: ## Dịch ngay với glossary hiện có (bỏ qua pre-scan)
	docker compose run --rm translator-app --skip-scan

async: ## Dịch song song async (nhanh hơn, khuyến nghị với vLLM)
	docker compose run --rm translator-app --async-mode --skip-scan

new-game: ## Bắt đầu game mới: xóa glossary cũ → scan → dịch
	docker compose run --rm translator-app --reset-glossary
	@echo "$(CYAN)✓ New game translation complete.$(RESET)"

reset: ## Xóa glossary cũ + tạo lại, chưa dịch
	docker compose run --rm translator-app --reset-glossary --scan-only
	@echo "$(CYAN)✓ Glossary rebuilt. Run 'make skip-scan' to translate.$(RESET)"

# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------

logs: ## Xem log real-time của inference server
	docker logs -f rpg_inference_server

logs-app: ## Xem log của lần dịch gần nhất
	@cat logs/translate.log 2>/dev/null || echo "No log file found."

models: ## Xem danh sách model đã pull
	docker exec rpg_inference_server ollama list

# ---------------------------------------------------------------------------
# Maintenance
# ---------------------------------------------------------------------------

stop: ## Dừng tất cả service
	docker compose down

clean: ## Dừng service + xóa container (giữ lại model và data)
	docker compose down --remove-orphans
	docker image prune -f

pull-model: ## Pull/update model (MODEL=tên_model, mặc định llama3:8b)
	docker exec rpg_inference_server ollama pull $(or $(MODEL),llama3:8b)
