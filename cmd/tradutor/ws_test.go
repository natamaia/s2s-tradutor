package main

import (
	"bufio"
	"crypto/rand"
	"encoding/binary"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeClientMaskedFrame(w io.Writer, opcode byte, payload []byte) error {
	var hdr [6]byte
	hdr[0] = 0x80 | opcode
	if len(payload) >= 126 {
		panic("helper suporta payloads < 126 bytes")
	}
	hdr[1] = 0x80 | byte(len(payload))
	if _, err := rand.Read(hdr[2:6]); err != nil {
		return err
	}
	if _, err := w.Write(hdr[:]); err != nil {
		return err
	}
	masked := make([]byte, len(payload))
	for i := range payload {
		masked[i] = payload[i] ^ hdr[2+(i%4)]
	}
	_, err := w.Write(masked)
	return err
}

func TestWebSocketHandshakeAndFrames(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ws, err := acceptWebSocket(w, r)
		if err != nil {
			t.Errorf("acceptWebSocket falhou: %v", err)
			return
		}
		defer ws.Close()

		op, payload, err := ws.ReadMessage()
		if err != nil {
			t.Errorf("ReadMessage falhou: %v", err)
			return
		}
		if op != wsOpBinary || string(payload) != "pcm-chunk" {
			t.Errorf("esperava binary 'pcm-chunk', recebeu op=%d payload=%q", op, payload)
		}
		if err := ws.WriteText([]byte(`{"type":"subtitle","pt":"olá"}`)); err != nil {
			t.Errorf("WriteText falhou: %v", err)
		}
	}))
	defer srv.Close()

	addr := strings.TrimPrefix(srv.URL, "http://")
	conn, err := net.Dial("tcp", addr)
	if err != nil {
		t.Fatalf("dial falhou: %v", err)
	}
	defer conn.Close()

	req := "GET /ws HTTP/1.1\r\n" +
		"Host: " + addr + "\r\n" +
		"Upgrade: websocket\r\n" +
		"Connection: Upgrade\r\n" +
		"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n" +
		"Sec-WebSocket-Version: 13\r\n\r\n"
	if _, err := conn.Write([]byte(req)); err != nil {
		t.Fatalf("write handshake falhou: %v", err)
	}

	br := bufio.NewReader(conn)
	statusLine, err := br.ReadString('\n')
	if err != nil || !strings.Contains(statusLine, "101") {
		t.Fatalf("esperava 101 Switching Protocols, recebeu %q (err=%v)", statusLine, err)
	}
	for {
		line, err := br.ReadString('\n')
		if err != nil {
			t.Fatalf("erro lendo headers: %v", err)
		}
		if line == "\r\n" {
			break
		}
	}

	if err := writeClientMaskedFrame(conn, wsOpBinary, []byte("pcm-chunk")); err != nil {
		t.Fatalf("writeClientMaskedFrame falhou: %v", err)
	}

	var srvHdr [2]byte
	if _, err := io.ReadFull(br, srvHdr[:]); err != nil {
		t.Fatalf("erro lendo resposta ws: %v", err)
	}
	length := int(srvHdr[1] & 0x7F)
	if length == 126 {
		var ext [2]byte
		_, _ = io.ReadFull(br, ext[:])
		length = int(binary.BigEndian.Uint16(ext[:]))
	}
	respPayload := make([]byte, length)
	if _, err := io.ReadFull(br, respPayload); err != nil {
		t.Fatalf("erro lendo payload ws: %v", err)
	}
	if string(respPayload) != `{"type":"subtitle","pt":"olá"}` {
		t.Fatalf("payload inesperado: %q", respPayload)
	}
}

func TestSetupDebugLog(t *testing.T) {
	dir := t.TempDir()
	prevOut := termOut
	defer func() { termOut = prevOut }()

	logPath, closeFn := setupDebugLog(dir, "")
	if logPath == "" || !strings.HasPrefix(logPath, filepath.Clean(dir)) {
		t.Fatalf("caminho de log inválido: %q", logPath)
	}
	_, _ = termOut.Write([]byte("00:00\n[EN] Hello\n[PT] Olá\n"))
	closeFn()

	data, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatalf("erro lendo arquivo de log: %v", err)
	}
	if !strings.Contains(string(data), "[PT] Olá") {
		t.Fatalf("conteúdo esperado não gravado no log: %q", string(data))
	}
}
