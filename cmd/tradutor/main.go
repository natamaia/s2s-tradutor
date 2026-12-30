package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	frameAudioIn    byte = 0x01
	frameSubtitle   byte = 0x02
	frameAudioOut   byte = 0x03
	frameFlush      byte = 0x04
	frameTranscript byte = 0x05
	frameSyncTime   byte = 0x06
)

type subtitleEvent struct {
	Type     string  `json:"type,omitempty"`
	Time     string  `json:"time"`
	TimeSec  float64 `json:"time_sec"`
	En       string  `json:"en"`
	Pt       string  `json:"pt"`
	PtSpoken string  `json:"pt_spoken,omitempty"`
	AsrMs    float64 `json:"asr_ms"`
	MtMs     float64 `json:"mt_ms"`
	TtsMs    float64 `json:"tts_ms"`
}

type syncMultiWriter struct {
	mu      sync.Mutex
	writers []io.Writer
	file    *os.File
}

func (w *syncMultiWriter) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	for _, dst := range w.writers {
		if _, err := dst.Write(p); err != nil {
			return 0, err
		}
	}
	if w.file != nil {
		_ = w.file.Sync()
	}
	return len(p), nil
}

var termOut io.Writer = os.Stdout

func setupDebugLog(logDir, logFile string) (string, func()) {
	target := strings.TrimSpace(logFile)
	if target == "" && strings.TrimSpace(logDir) != "" {
		target = filepath.Join(logDir, fmt.Sprintf("tradutor-%s.log", time.Now().Format("20060102-150405")))
	}
	if target == "" {
		return "", func() {}
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		log.Printf("aviso: não foi possível criar diretório de log %s: %v", target, err)
		return "", func() {}
	}
	f, err := os.OpenFile(target, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o644)
	if err != nil {
		log.Printf("aviso: não foi possível abrir arquivo de log %s: %v", target, err)
		return "", func() {}
	}
	mw := &syncMultiWriter{
		writers: []io.Writer{os.Stdout, f},
		file:    f,
	}
	termOut = mw
	log.SetOutput(mw)
	return target, func() { _ = f.Close() }
}

type wsControlMsg struct {
	Cmd      string  `json:"cmd"`
	PwTarget string  `json:"pw_target,omitempty"`
	Text     string  `json:"text,omitempty"`
	Time     float64 `json:"time,omitempty"`
	Paused   *bool   `json:"paused,omitempty"`
	Clear    bool    `json:"clear,omitempty"`
}

type sseHub struct {
	mu      sync.Mutex
	clients map[chan []byte]struct{}
	wsPeers map[*wsConn]struct{}
}

func newSSEHub() *sseHub {
	return &sseHub{
		clients: make(map[chan []byte]struct{}),
		wsPeers: make(map[*wsConn]struct{}),
	}
}

func (h *sseHub) add() chan []byte {
	ch := make(chan []byte, 32)
	h.mu.Lock()
	h.clients[ch] = struct{}{}
	h.mu.Unlock()
	return ch
}

func (h *sseHub) remove(ch chan []byte) {
	h.mu.Lock()
	delete(h.clients, ch)
	close(ch)
	h.mu.Unlock()
}

func (h *sseHub) addWS(c *wsConn) {
	h.mu.Lock()
	h.wsPeers[c] = struct{}{}
	h.mu.Unlock()
}

func (h *sseHub) removeWS(c *wsConn) {
	h.mu.Lock()
	delete(h.wsPeers, c)
	h.mu.Unlock()
}

func (h *sseHub) broadcast(payload []byte) {
	h.mu.Lock()
	clients := make([]chan []byte, 0, len(h.clients))
	for ch := range h.clients {
		clients = append(clients, ch)
	}
	peers := make([]*wsConn, 0, len(h.wsPeers))
	for c := range h.wsPeers {
		peers = append(peers, c)
	}
	h.mu.Unlock()

	for _, ch := range clients {
		select {
		case ch <- payload:
		default:
		}
	}
	for _, c := range peers {
		_ = c.WriteText(payload)
	}
}

func writeFrame(w io.Writer, frameType byte, payload []byte) error {
	var header [5]byte
	header[0] = frameType
	binary.BigEndian.PutUint32(header[1:5], uint32(len(payload)))
	if _, err := w.Write(header[:]); err != nil {
		return err
	}
	if len(payload) > 0 {
		if _, err := w.Write(payload); err != nil {
			return err
		}
	}
	return nil
}

func readFrame(r io.Reader) (byte, []byte, error) {
	var header [5]byte
	if _, err := io.ReadFull(r, header[:]); err != nil {
		return 0, nil, err
	}
	length := binary.BigEndian.Uint32(header[1:5])
	if length > 64*1024*1024 {
		return 0, nil, fmt.Errorf("frame excede limite de 64MB: %d", length)
	}
	payload := make([]byte, length)
	if length > 0 {
		if _, err := io.ReadFull(r, payload); err != nil {
			return 0, nil, err
		}
	}
	return header[0], payload, nil
}

func resolveYouTubeStream(ctx context.Context, rawURL string) (string, error) {
	cmd := exec.CommandContext(ctx, "yt-dlp", "-f", "bestaudio", "-g", "--no-playlist", rawURL)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return "", fmt.Errorf("yt-dlp falhou: %w (%s)", err, strings.TrimSpace(stderr.String()))
	}
	lines := strings.Split(strings.TrimSpace(string(out)), "\n")
	if len(lines) == 0 || strings.TrimSpace(lines[0]) == "" {
		return "", errors.New("yt-dlp não retornou URL de stream")
	}
	return strings.TrimSpace(lines[0]), nil
}

func startAudioSource(ctx context.Context, mode, url, pwTarget string, realtime bool) (io.ReadCloser, *exec.Cmd, error) {
	switch mode {
	case "url":
		if strings.TrimSpace(url) == "" {
			return nil, nil, errors.New("informe --url para o modo url")
		}
		streamURL, err := resolveYouTubeStream(ctx, url)
		if err != nil {
			return nil, nil, err
		}
		args := []string{
			"-hide_banner", "-loglevel", "error",
			"-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "3",
		}
		if realtime {
			args = append(args, "-re")
		}
		args = append(args, "-i", streamURL, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1")
		cmd := exec.CommandContext(ctx, "ffmpeg", args...)
		cmd.Stderr = os.Stderr
		stdout, err := cmd.StdoutPipe()
		if err != nil {
			return nil, nil, err
		}
		if err := cmd.Start(); err != nil {
			return nil, nil, err
		}
		return stdout, cmd, nil

	case "pipewire":
		args := []string{
			"-a", "--rate", "16000", "--channels", "1", "--format", "s16",
			"-P", "stream.capture.sink=true",
		}
		if strings.TrimSpace(pwTarget) != "" {
			args = append(args, "--target", pwTarget)
		}
		args = append(args, "-")
		cmd := exec.CommandContext(ctx, "pw-record", args...)
		cmd.Stderr = os.Stderr
		stdout, err := cmd.StdoutPipe()
		if err != nil {
			return nil, nil, err
		}
		if err := cmd.Start(); err != nil {
			return nil, nil, err
		}
		return stdout, cmd, nil

	default:
		return nil, nil, fmt.Errorf("modo inválido %q (use 'extension', 'pipewire' ou 'url')", mode)
	}
}

func startPlayback(ctx context.Context, sampleRate int) (io.WriteCloser, *exec.Cmd, error) {
	cmd := exec.CommandContext(
		ctx,
		"pw-play",
		"-a",
		"--rate", fmt.Sprintf("%d", sampleRate),
		"--channels", "1",
		"--format", "s16",
		"-",
	)
	cmd.Stderr = os.Stderr
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, nil, err
	}
	if err := cmd.Start(); err != nil {
		return nil, nil, err
	}
	return stdin, cmd, nil
}

type workerSession struct {
	workerAddr string
	playAudio  bool
	outRate    int
	logPath    string
	hub        *sseHub

	mu          sync.Mutex
	transcript  string
	hasSyncTime bool
	syncTimeSec float64
	activeConn  net.Conn
	history     []subtitleEvent
}

func (s *workerSession) setSyncTime(sec float64, paused *bool, clear bool) {
	if sec < 0 {
		sec = 0
	}
	s.mu.Lock()
	s.hasSyncTime = true
	s.syncTimeSec = sec
	conn := s.activeConn
	s.mu.Unlock()
	if conn != nil {
		msg := map[string]any{"time": sec}
		if paused != nil {
			msg["paused"] = *paused
		}
		if clear {
			msg["clear"] = true
		}
		payload, _ := json.Marshal(msg)
		_ = writeFrame(conn, frameSyncTime, payload)
	}
}

func (s *workerSession) setTranscript(raw string) {
	s.mu.Lock()
	s.transcript = raw
	conn := s.activeConn
	s.mu.Unlock()
	if conn != nil && strings.TrimSpace(raw) != "" {
		_ = writeFrame(conn, frameTranscript, []byte(raw))
	}
}

func (s *workerSession) recordHistory(ev subtitleEvent) {
	s.mu.Lock()
	s.history = append(s.history, ev)
	s.mu.Unlock()
}

func (s *workerSession) exportHistoryText(skillsOnly bool) string {
	s.mu.Lock()
	items := append([]subtitleEvent(nil), s.history...)
	s.mu.Unlock()
	var sb strings.Builder
	for _, ev := range items {
		ts := ev.Time
		if ts == "" {
			ts = "00:00"
		}
		if skillsOnly {
			fmt.Fprintf(&sb, "%s\n%s\n", ts, ev.Pt)
		} else {
			fmt.Fprintf(&sb, "%s\n[EN] %s\n[PT] %s\n\n", ts, ev.En, ev.Pt)
		}
	}
	return sb.String()
}

func (s *workerSession) openWorker(ctx context.Context) (net.Conn, func(), error) {
	conn, err := net.DialTimeout("tcp", s.workerAddr, 5*time.Second)
	if err != nil {
		return nil, nil, fmt.Errorf("falha ao conectar no worker em %s: %w", s.workerAddr, err)
	}

	s.mu.Lock()
	s.activeConn = conn
	savedTranscript := s.transcript
	hasSync := s.hasSyncTime
	syncSec := s.syncTimeSec
	s.mu.Unlock()
	if strings.TrimSpace(savedTranscript) != "" {
		_ = writeFrame(conn, frameTranscript, []byte(savedTranscript))
	}
	if hasSync {
		payload, _ := json.Marshal(map[string]float64{"time": syncSec})
		_ = writeFrame(conn, frameSyncTime, payload)
	}

	var playWriter io.WriteCloser
	var playCmd *exec.Cmd
	if s.playAudio {
		playWriter, playCmd, err = startPlayback(ctx, s.outRate)
		if err != nil {
			s.mu.Lock()
			if s.activeConn == conn {
				s.activeConn = nil
			}
			s.mu.Unlock()
			_ = conn.Close()
			return nil, nil, fmt.Errorf("falha ao iniciar pw-play: %w", err)
		}
	}

	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		reader := bufio.NewReaderSize(conn, 64*1024)
		for {
			ftype, payload, err := readFrame(reader)
			if err != nil {
				if !errors.Is(err, io.EOF) && ctx.Err() == nil {
					log.Printf("leitura do worker encerrada: %v", err)
				}
				return
			}
			switch ftype {
			case frameSubtitle:
				var ev subtitleEvent
				if err := json.Unmarshal(payload, &ev); err == nil {
					ev.Type = "subtitle"
					if ev.Time == "" {
						ev.Time = "00:00"
					}
					s.recordHistory(ev)
					enriched, _ := json.Marshal(ev)
					if ev.PtSpoken != "" && ev.PtSpoken != ev.Pt {
						fmt.Fprintf(termOut, "\n%s\n[EN]  %s\n[PT]  %s\n[TTS] %s\n      (ASR: %.0fms | MT: %.0fms | TTS: %.0fms)\n",
							ev.Time, ev.En, ev.Pt, ev.PtSpoken, ev.AsrMs, ev.MtMs, ev.TtsMs)
					} else {
						fmt.Fprintf(termOut, "\n%s\n[EN] %s\n[PT] %s\n     (ASR: %.0fms | MT: %.0fms | TTS: %.0fms)\n",
							ev.Time, ev.En, ev.Pt, ev.AsrMs, ev.MtMs, ev.TtsMs)
					}
					s.hub.broadcast(enriched)
				}
			case frameAudioOut:
				if playWriter != nil && len(payload) > 0 {
					if _, err := playWriter.Write(payload); err != nil {
						log.Printf("erro ao enviar áudio para pw-play: %v", err)
					}
				}
			}
		}
	}()

	cleanup := func() {
		s.mu.Lock()
		if s.activeConn == conn {
			s.activeConn = nil
		}
		s.mu.Unlock()
		_ = writeFrame(conn, frameFlush, nil)
		if tcpConn, ok := conn.(*net.TCPConn); ok {
			_ = tcpConn.CloseWrite()
		}
		wg.Wait()
		_ = conn.Close()
		if playWriter != nil {
			_ = playWriter.Close()
		}
		if playCmd != nil {
			_ = playCmd.Wait()
		}
	}
	return conn, cleanup, nil
}

func startHTTPServer(ctx context.Context, addr string, sess *workerSession) {
	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_, _ = io.WriteString(w, subtitleHTML)
	})
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"status":"ok"}`)
	})
	mux.HandleFunc("/transcript", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "use POST", http.StatusMethodNotAllowed)
			return
		}
		body, err := io.ReadAll(io.LimitReader(r.Body, 2*1024*1024))
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		sess.setTranscript(string(body))
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"ok":true}`)
	})
	mux.HandleFunc("/export", func(w http.ResponseWriter, r *http.Request) {
		skillsOnly := r.URL.Query().Get("format") == "skills"
		filename := "transcricao-s2s.txt"
		if skillsOnly {
			filename = "transcricao-google-skills.txt"
		}
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename=%q`, filename))
		_, _ = io.WriteString(w, sess.exportHistoryText(skillsOnly))
	})
	mux.HandleFunc("/debug-log", func(w http.ResponseWriter, r *http.Request) {
		if sess.logPath == "" {
			http.Error(w, "log em arquivo desabilitado", http.StatusNotFound)
			return
		}
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename=%q`, filepath.Base(sess.logPath)))
		http.ServeFile(w, r, sess.logPath)
	})
	mux.HandleFunc("/events", func(w http.ResponseWriter, r *http.Request) {
		flusher, ok := w.(http.Flusher)
		if !ok {
			http.Error(w, "streaming não suportado", http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		w.Header().Set("Cache-Control", "no-cache")
		w.Header().Set("Connection", "keep-alive")

		ch := sess.hub.add()
		defer sess.hub.remove(ch)

		for {
			select {
			case <-r.Context().Done():
				return
			case <-ctx.Done():
				return
			case msg := <-ch:
				_, _ = fmt.Fprintf(w, "data: %s\n\n", msg)
				flusher.Flush()
			}
		}
	})
	mux.HandleFunc("/ws", func(w http.ResponseWriter, r *http.Request) {
		ws, err := acceptWebSocket(w, r)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		defer ws.Close()

		sess.hub.addWS(ws)
		defer sess.hub.removeWS(ws)
		log.Printf("extensão conectada via WebSocket (%s)", r.RemoteAddr)

		var (
			wmu       sync.Mutex
			wConn     net.Conn
			wCleanup  func()
			pwCancel  context.CancelFunc
			pwDone    chan struct{}
		)

		ensureWorker := func() error {
			wmu.Lock()
			defer wmu.Unlock()
			if wConn != nil {
				return nil
			}
			c, cleanup, err := sess.openWorker(ctx)
			if err != nil {
				return err
			}
			wConn = c
			wCleanup = cleanup
			return nil
		}

		stopPipeWire := func() {
			if pwCancel != nil {
				pwCancel()
				<-pwDone
				pwCancel = nil
				pwDone = nil
			}
		}

		closeWorker := func() {
			stopPipeWire()
			wmu.Lock()
			c := wCleanup
			wConn = nil
			wCleanup = nil
			wmu.Unlock()
			if c != nil {
				c()
			}
		}
		defer closeWorker()

		_ = ws.WriteText([]byte(`{"type":"status","state":"connected"}`))

		for {
			op, payload, err := ws.ReadMessage()
			if err != nil {
				break
			}
			switch op {
			case wsOpBinary:
				if len(payload) == 0 {
					continue
				}
				if err := ensureWorker(); err != nil {
					_ = ws.WriteText([]byte(fmt.Sprintf(`{"type":"error","message":%q}`, err.Error())))
					continue
				}
				wmu.Lock()
				c := wConn
				wmu.Unlock()
				if c != nil {
					if err := writeFrame(c, frameAudioIn, payload); err != nil {
						_ = ws.WriteText([]byte(fmt.Sprintf(`{"type":"error","message":%q}`, err.Error())))
					}
				}
			case wsOpText:
				var ctrl wsControlMsg
				if err := json.Unmarshal(payload, &ctrl); err != nil {
					continue
				}
				switch ctrl.Cmd {
				case "ping":
					_ = ws.WriteText([]byte(`{"type":"pong"}`))
				case "set_transcript":
					sess.setTranscript(ctrl.Text)
					_ = ws.WriteText([]byte(`{"type":"status","state":"transcript_updated"}`))
				case "sync_time":
					sess.setSyncTime(ctrl.Time, ctrl.Paused, ctrl.Clear)
				case "start_pipewire":
					if err := ensureWorker(); err != nil {
						_ = ws.WriteText([]byte(fmt.Sprintf(`{"type":"error","message":%q}`, err.Error())))
						continue
					}
					stopPipeWire()
					pwCtx, cancel := context.WithCancel(ctx)
					pwCancel = cancel
					pwDone = make(chan struct{})
					reader, cmd, err := startAudioSource(pwCtx, "pipewire", "", ctrl.PwTarget, true)
					if err != nil {
						cancel()
						close(pwDone)
						pwCancel = nil
						_ = ws.WriteText([]byte(fmt.Sprintf(`{"type":"error","message":%q}`, err.Error())))
						continue
					}
					_ = ws.WriteText([]byte(`{"type":"status","state":"pipewire_recording"}`))
					go func(r io.ReadCloser, p *exec.Cmd, done chan struct{}) {
						defer close(done)
						defer r.Close()
						buf := make([]byte, 3200)
						for {
							n, rerr := io.ReadFull(r, buf)
							if n > 0 {
								wmu.Lock()
								c := wConn
								wmu.Unlock()
								if c != nil {
									_ = writeFrame(c, frameAudioIn, buf[:n])
								}
							}
							if rerr != nil {
								break
							}
						}
						if p != nil && p.Process != nil {
							_ = p.Process.Kill()
							_ = p.Wait()
						}
					}(reader, cmd, pwDone)
				case "stop_pipewire", "stop":
					closeWorker()
					_ = ws.WriteText([]byte(`{"type":"status","state":"idle"}`))
				}
			}
		}
		log.Printf("extensão desconectada (%s)", r.RemoteAddr)
	})

	srv := &http.Server{Addr: addr, Handler: mux}
	go func() {
		<-ctx.Done()
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdownCtx)
	}()
	log.Printf("Servidor HTTP + WebSocket pronto em http://%s (WS: ws://%s/ws)", addr, addr)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Printf("erro no servidor HTTP: %v", err)
	}
}

func main() {
	mode := flag.String("mode", "extension", "Modo de captura: 'extension' (Chrome/Firefox WebSocket), 'pipewire' ou 'url'")
	url := flag.String("url", "", "URL do vídeo do YouTube (usado quando --mode=url)")
	pwTarget := flag.String("pw-target", "", "Alvo opcional do PipeWire (vazio captura o monitor padrão)")
	workerAddr := flag.String("worker", "127.0.0.1:18765", "Endereço TCP do worker Python de IA")
	httpAddr := flag.String("http", "127.0.0.1:8080", "Endereço HTTP + WebSocket (extensão e legendas SSE)")
	realtime := flag.Bool("realtime", true, "No modo url, aplica -re no ffmpeg para acompanhar velocidade 1x")
	playAudio := flag.Bool("play", true, "Reproduz a voz traduzida localmente via pw-play")
	outRate := flag.Int("out-rate", 22050, "Taxa de amostragem PCM de saída do TTS (Piper pt_BR-faber-medium = 22050)")
	logDir := flag.String("log-dir", "logs", "Diretório para gravar arquivos de debug/log do terminal (vazio desabilita)")
	logFile := flag.String("log-file", "", "Caminho explícito do arquivo de log de terminal (sobrescreve --log-dir)")
	flag.Parse()

	logPath, closeLog := setupDebugLog(*logDir, *logFile)
	defer closeLog()
	if logPath != "" {
		log.Printf("Log de debug do terminal gravado em: %s", logPath)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	hub := newSSEHub()
	sess := &workerSession{
		workerAddr: *workerAddr,
		playAudio:  *playAudio,
		outRate:    *outRate,
		logPath:    logPath,
		hub:        hub,
	}

	if *mode == "extension" {
		if strings.TrimSpace(*httpAddr) == "" {
			log.Fatal("--http não pode ser vazio no modo extension")
		}
		startHTTPServer(ctx, *httpAddr, sess)
		return
	}

	if strings.TrimSpace(*httpAddr) != "" {
		go startHTTPServer(ctx, *httpAddr, sess)
	}

	conn, cleanupWorker, err := sess.openWorker(ctx)
	if err != nil {
		log.Fatal(err)
	}
	defer cleanupWorker()

	audioReader, srcCmd, err := startAudioSource(ctx, *mode, *url, *pwTarget, *realtime)
	if err != nil {
		log.Fatalf("falha ao iniciar captura (%s): %v", *mode, err)
	}
	defer func() {
		_ = audioReader.Close()
		if srcCmd != nil && srcCmd.Process != nil {
			_ = srcCmd.Process.Kill()
			_ = srcCmd.Wait()
		}
	}()

	log.Printf("captura iniciada (modo=%s) -> worker=%s", *mode, *workerAddr)

	buf := make([]byte, 3200)
	for {
		if ctx.Err() != nil {
			break
		}
		n, err := io.ReadFull(audioReader, buf)
		if n > 0 {
			if werr := writeFrame(conn, frameAudioIn, buf[:n]); werr != nil {
				log.Printf("erro ao enviar áudio ao worker: %v", werr)
				break
			}
		}
		if err != nil {
			if !errors.Is(err, io.EOF) && !errors.Is(err, io.ErrUnexpectedEOF) && ctx.Err() == nil {
				log.Printf("leitura de áudio encerrada: %v", err)
			}
			break
		}
	}
}

const subtitleHTML = `<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <title>S2S Tradutor - Legendas ao Vivo</title>
  <style>
    body { font-family: system-ui, sans-serif; background: #0f172a; color: #f8fafc; margin: 0; padding: 20px; }
    h1 { font-size: 1.1rem; color: #38bdf8; margin-bottom: 12px; }
    .toolbar { max-width: 900px; margin-bottom: 16px; background: #1e293b; padding: 12px; border-radius: 8px; }
    textarea { width: 100%; box-sizing: border-box; min-height: 76px; background: #0f172a; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; padding: 8px; font-size: 0.85rem; }
    .actions { display: flex; gap: 10px; align-items: center; margin-top: 8px; flex-wrap: wrap; }
    button, a.btn { background: #0284c7; color: #fff; border: 0; border-radius: 6px; padding: 7px 12px; font-size: 0.85rem; font-weight: 600; cursor: pointer; text-decoration: none; }
    a.btn { background: #334155; }
    #ctxStatus { font-size: 0.8rem; color: #94a3b8; }
    #log { display: flex; flex-direction: column; gap: 10px; max-width: 900px; }
    .card { background: #1e293b; border-left: 4px solid #38bdf8; padding: 12px 14px; border-radius: 8px; }
    .en { color: #94a3b8; font-size: 0.92rem; margin-bottom: 4px; }
    .pt { color: #f8fafc; font-size: 1.15rem; font-weight: 600; }
    .meta { color: #64748b; font-size: 0.78rem; margin-top: 6px; }
  </style>
</head>
<body>
  <h1>S2S Tradutor Local (EN &rarr; PT-BR)</h1>
  <div class="toolbar">
    <textarea id="txInput" placeholder="Cole aqui a transcrição original do Google Skills (opcional) para guiar siglas e vocabulário técnico no Whisper..."></textarea>
    <div class="actions">
      <button id="sendTx">Aplicar Transcrição de Contexto</button>
      <a class="btn" href="/export">Baixar Log Completo (.txt)</a>
      <a class="btn" href="/export?format=skills">Baixar Formato Google Skills (.txt)</a>
      <a class="btn" href="/debug-log">Baixar Debug Terminal (.log)</a>
      <span id="ctxStatus"></span>
    </div>
  </div>
  <div id="log"></div>
  <script>
    const logEl = document.getElementById('log');
    const txInput = document.getElementById('txInput');
    const ctxStatus = document.getElementById('ctxStatus');
    document.getElementById('sendTx').addEventListener('click', async () => {
      const res = await fetch('/transcript', { method: 'POST', body: txInput.value });
      ctxStatus.textContent = res.ok ? 'Contexto aplicado ao Whisper!' : 'Erro ao aplicar contexto.';
    });
    const es = new EventSource('/events');
    es.onmessage = (e) => {
      const d = JSON.parse(e.data);
      const card = document.createElement('div');
      card.className = 'card';
      card.innerHTML =
        '<div class="meta"></div><div class="en"></div><div class="pt"></div><div class="meta"></div>';
      const metas = card.querySelectorAll('.meta');
      metas[0].textContent = d.time || '00:00';
      card.querySelector('.en').textContent = d.en;
      card.querySelector('.pt').textContent = d.pt;
      metas[1].textContent =
        'ASR: ' + Math.round(d.asr_ms) + 'ms | MT: ' + Math.round(d.mt_ms) + 'ms | TTS: ' + Math.round(d.tts_ms) + 'ms';
      logEl.prepend(card);
      if (logEl.children.length > 50) logEl.removeChild(logEl.lastChild);
    };
  </script>
</body>
</html>`
