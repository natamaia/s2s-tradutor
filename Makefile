VENV := .venv
PYTHON := $(VENV)/bin/python
BIN := bin/tradutor

.PHONY: build-go test-go models worker bench run-extension run-browser run-url docker-up docker-down

build-go:
	mkdir -p bin
	go build -o $(BIN) ./cmd/tradutor

test-go:
	go test -v ./cmd/tradutor

models:
	$(PYTHON) scripts/download_models.py

worker:
	OMP_NUM_THREADS=8 $(PYTHON) worker/server.py --host 127.0.0.1 --port 18765

bench:
	OMP_NUM_THREADS=8 $(PYTHON) worker/bench.py

run-extension: build-go
	./$(BIN) --mode extension --worker 127.0.0.1:18765 --http 127.0.0.1:8080

run-browser: build-go
	./$(BIN) --mode pipewire --worker 127.0.0.1:18765 --http 127.0.0.1:8080

run-url: build-go
	@test -n "$(URL)" || (echo "Uso: make run-url URL=https://www.youtube.com/watch?v=..." && exit 1)
	./$(BIN) --mode url --url "$(URL)" --worker 127.0.0.1:18765 --http 127.0.0.1:8080

docker-up:
	docker compose up -d --build worker

docker-down:
	docker compose down
