class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    // 1600 amostras @ 16kHz = 100ms (3200 bytes s16le)
    this.bufferSize = 1600;
    this.buffer = new Float32Array(this.bufferSize);
    this.offset = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;

    const ch0 = input[0];
    const ch1 = input.length > 1 ? input[1] : null;

    for (let i = 0; i < ch0.length; i++) {
      const sample = ch1 ? (ch0[i] + ch1[i]) * 0.5 : ch0[i];
      this.buffer[this.offset++] = sample;

      if (this.offset >= this.bufferSize) {
        this.flush();
      }
    }
    return true;
  }

  flush() {
    const pcm16 = new Int16Array(this.bufferSize);
    for (let i = 0; i < this.bufferSize; i++) {
      const s = Math.max(-1, Math.min(1, this.buffer[i]));
      pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    this.port.postMessage(pcm16.buffer, [pcm16.buffer]);
    this.offset = 0;
  }
}

registerProcessor('pcm-processor', PCMProcessor);
