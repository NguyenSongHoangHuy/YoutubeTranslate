class PCM extends AudioWorkletProcessor {
  buffer = new Int16Array(1600);
  index = 0;
  process([channels]) {
    if (!channels.length) return true;
    for (let i = 0; i < channels[0].length; i++) {
      let value = 0;
      for (const channel of channels) value += channel[i];
      this.buffer[this.index++] = Math.max(-1, Math.min(1, value / channels.length)) * 32767;
      if (this.index === this.buffer.length) {
        this.port.postMessage(this.buffer.buffer);
        this.index = 0;
      }
    }
    return true;
  }
}
registerProcessor("pcm", PCM);
