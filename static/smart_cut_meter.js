/* 智慧剪輯聽 YouTube 影片用的音量計：每 50 毫秒回報一次平均音量（只算大小，不保留聲音）。由 smart_cut.js 載入。 */
registerProcessor('smart-meter', class extends AudioWorkletProcessor {
    constructor() { super(); this.sum = 0; this.n = 0; }
    process(inputs) {
        const ch = inputs[0], len = ch.length ? ch[0].length : 128;
        for (let i = 0; i < len && ch.length; i++) {
            let x = 0;
            for (const c of ch) x += c[i];
            x /= ch.length; this.sum += x * x;
        }
        this.n += len;
        if (this.n >= sampleRate / 20) { this.port.postMessage(this.sum / this.n); this.sum = 0; this.n = 0; }
        return true;
    }
});
