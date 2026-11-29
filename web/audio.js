// Microphone loudness, clap detection and speech recognition for behaviors.
const clamp = n => Math.max(0, Math.min(1, n));
export const normalize = text => String(text).toLowerCase().replace(/[^a-z0-9 ]+/g, " ").replace(/ +/g, " ").trim();
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

export class Ears {
  constructor(onChange) {
    this.onChange = onChange;
    this.speechSupported = !!Recognition;
    this.sound = false;
    this.speech = false;
    this.error = "";
    this.finals = [];
    this.interim = "";
    this.volume = 0;
    this.average = 0;
    this.clapUntil = 0;
  }

  get on() {
    return this.sound || this.speech;
  }

  async start({sound, speech}) {
    this.error = "";
    if (speech && !this.speech) this.startSpeech();
    if (sound && !this.sound) {
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw new Error("insecure");
        this.stream = await navigator.mediaDevices.getUserMedia({audio: true, video: false});
        this.context = new (window.AudioContext || window.webkitAudioContext)();
        await this.context.resume();
        this.analyser = this.context.createAnalyser();
        this.analyser.fftSize = 1024;
        this.samples = new Float32Array(this.analyser.fftSize);
        this.context.createMediaStreamSource(this.stream).connect(this.analyser);
        this.sound = true;
      } catch (error) {
        this.error = error.name === "NotAllowedError"
          ? "Microphone access was denied. Allow it in browser settings."
          : "The microphone could not start on this device.";
      }
    }
    this.onChange();
  }

  startSpeech() {
    if (!Recognition) {
      this.error = "This browser has no speech recognition. Type a phrase to try it.";
      return;
    }
    const recognition = this.recognition = new Recognition();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = navigator.language || "en-US";
    recognition.onresult = event => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const text = normalize(event.results[i][0].transcript);
        if (event.results[i].isFinal) this.say(text);
        else interim += " " + text;
      }
      this.interim = interim.trim();
      this.interimAt = performance.now();
    };
    recognition.onerror = event => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        this.speech = false;
        this.error = "Speech recognition was blocked. Allow the microphone, or type a phrase.";
        this.onChange();
      }
    };
    // Browsers end recognition after a pause; keep listening while the behavior needs it.
    recognition.onend = () => {
      if (this.speech && this.recognition === recognition) {
        setTimeout(() => {
          try {
            if (this.speech && this.recognition === recognition) recognition.start();
          } catch {}
        }, 250);
      }
    };
    try {
      recognition.start();
      this.speech = true;
    } catch {
      this.error = "Speech recognition could not start. Type a phrase to try it.";
    }
  }

  stop() {
    this.speech = false;
    try {
      this.recognition?.abort();
    } catch {}
    this.recognition = null;
    this.stream?.getTracks().forEach(track => track.stop());
    this.context?.close().catch(() => {});
    this.stream = this.context = this.analyser = null;
    this.sound = false;
    this.volume = 0;
    this.interim = "";
    this.onChange();
  }

  say(text) {
    text = normalize(text);
    if (!text) return;
    this.finals.push({text, at: performance.now()});
    if (this.finals.length > 8) this.finals.shift();
  }

  clap() {
    this.clapUntil = performance.now() + 220;
  }

  state(now) {
    if (this.analyser) {
      this.analyser.getFloatTimeDomainData(this.samples);
      let sum = 0;
      for (const sample of this.samples) sum += sample * sample;
      const level = clamp(Math.sqrt(sum / this.samples.length) * 6);
      if (level > .3 && level > this.average * 2.5 + .12) this.clapUntil = now + 220;
      this.average += (level - this.average) * .05;
      this.volume += (level - this.volume) * (level > this.volume ? .6 : .2);
    }
    this.finals = this.finals.filter(entry => now - entry.at < 12000);
    const heardLog = this.finals.map(entry => ({text: entry.text, age: (now - entry.at) / 1000}));
    if (this.interim && now - this.interimAt < 3000) heardLog.push({text: this.interim, age: 0});
    const latest = heardLog.at(-1);
    return {
      volume: Math.round(this.volume * 1000) / 1000, clap: now < this.clapUntil,
      speech: latest && latest.age < 5 ? latest.text : "", heardLog,
    };
  }
}
