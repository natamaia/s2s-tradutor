# S2S Tradutor Local (EN → PT-BR)

Pipeline local de tradução simultânea fala-para-fala para aulas em inglês (YouTube e plataforma `skills.google.com`), otimizado para rodar **100% em CPU** (Intel Core i5-12450H com AVX2/AVX-VNNI, 23 GiB RAM, sem GPU NVIDIA).

## Arquitetura (Go + Python)

```
[skills.google.com / YouTube]
   ├── Modo PipeWire (pw-record monitor do navegador) ──┐
   └── Modo URL (yt-dlp + ffmpeg PCM 16kHz mono)     ──┴──► [Orquestrador Go]
                                                                │  ▲
                                              TCP Binário       │  │ Legendas (SSE :8080)
                                                                ▼  │ Áudio PT-BR (pw-play)
                                                          [Worker Python INT8]
                                                           1. Silero VAD (ONNX)
                                                           2. faster-whisper (distil-small.en INT8)
                                                           3. CTranslate2 (NLLB-200-600M INT8)
                                                           4. Piper TTS (pt_BR-faber-medium ONNX)
```

## Modos de Uso

### 1. Nativo na máquina (recomendado para menor latência de áudio)
```bash
# Baixar os modelos quantizados (~900 MB no total)
make models

# Terminal 1: subir o worker de IA
make worker

# Terminal 2 (Opção A): traduzir o áudio que está tocando no navegador (skills.google.com)
make run-browser

# Terminal 2 (Opção B): traduzir diretamente por link do YouTube
make run-url URL="https://www.youtube.com/watch?v=SEU_VIDEO"
```

Abra `http://127.0.0.1:8080` para acompanhar as legendas bilíngues (EN → PT-BR) em tempo real.

### 2. Híbrido: Worker em Docker + Go nativo no host
Melhor equilíbrio entre isolamento das dependências Python/IA e acesso direto ao PipeWire sem fricção (`127.0.0.1:18765`):
```bash
make models
make docker-up
make run-browser
```

### 3. Tudo em Docker (`--profile full-docker`)
O `docker-compose.yml` inclui o perfil `full-docker` montando `/run/user/1000/pipewire-0` e `/run/user/1000/pulse`:
```bash
docker compose --profile full-docker up --build
```

## Extensões de Navegador (`skills.google.com`)

### 1. Google Chrome (`extension/chrome/`)
1. Suba o worker e o orquestrador Go em modo extensão:
   ```bash
   make worker        # Terminal 1 (ou make docker-up)
   make run-extension # Terminal 2 (expõe ws://127.0.0.1:8080/ws)
   ```
2. Abra `chrome://extensions/`, ative o **Modo do desenvolvedor** e clique em **Carregar sem compactação**, selecionando a pasta `extension/chrome` deste projeto.
3. Na aba da aula em `skills.google.com`, clique no ícone da extensão e depois em **Capturar e Traduzir Aba**:
   - Usa `chrome.tabCapture` + `offscreen` + `AudioWorklet` (PCM 16kHz mono).
   - Controle o slider **Volume original da aba** (`0%` muta o inglês para você ouvir apenas a dublagem em português via `pw-play`, ou deixe ~15% de fundo).
   - Exibe legendas bilíngues flutuantes sobre o vídeo.

### 2. Mozilla Firefox (`extension/firefox/`)
O Firefox MV3 não possui as APIs `chrome.tabCapture` nem `offscreen`, por isso a extensão oferece dois caminhos:
1. Abra `about:debugging#/runtime/this-firefox`, clique em **Carregar extensão temporária...** e selecione `extension/firefox/manifest.json` neste projeto.
2. **Capturar via PipeWire (Linux - Recomendado):** a extensão envia `start_pipewire` para o orquestrador Go capturar o áudio via `pw-record` e recebe as legendas de volta para o overlay na página.
3. **Captura Web (`getDisplayMedia`):** alternativa abrindo uma aba dedicada quando o portal do sistema fornecer faixa de áudio.

## Alternativa Apenas Go (sem Python em runtime)
Se preferir eliminar Python completamente no futuro, o mesmo orquestrador Go (`cmd/tradutor/main.go`) pode acionar binários nativos via pipes/HTTP local:
- **ASR + VAD:** `whisper-cli` (`whisper.cpp` compilado com AVX2/AVX-VNNI) ou `sherpa-onnx` (bindings Go via CGO)
- **Tradução:** `llama-server` (`llama.cpp` com modelo GGUF Q4_K_M de 1.5B–3B)
- **TTS:** binário `piper` CLI em streaming
