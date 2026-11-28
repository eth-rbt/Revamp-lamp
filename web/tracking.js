const modelRoot = "/assets/vendor";
const clamp = n => Math.max(0, Math.min(1, n));
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

export const defaultRegion = {left: .18, top: .14, right: .82, bottom: .86};
export const emptyInput = () => ({
  handPresent: false, posePresent: false, handInRegion: false, poseInRegion: false,
  proximity: 0, pinch: 0, motion: 0, gesture: "None", x: .5, y: .5,
});
export const inside = (p, region) => !!p && p.x >= region.left && p.x <= region.right &&
  p.y >= region.top && p.y <= region.bottom;

async function loadTasks() {
  const {FilesetResolver, GestureRecognizer, PoseLandmarker} = await import(modelRoot + "/vision_bundle.mjs");
  const files = await FilesetResolver.forVisionTasks(modelRoot + "/wasm");
  const gesture = await GestureRecognizer.createFromOptions(files, {
    baseOptions: {modelAssetPath: modelRoot + "/gesture_recognizer.task", delegate: "CPU"},
    runningMode: "VIDEO", numHands: 1,
  });
  try {
    const pose = await PoseLandmarker.createFromOptions(files, {
      baseOptions: {modelAssetPath: modelRoot + "/pose_landmarker_lite.task", delegate: "CPU"},
      runningMode: "VIDEO", numPoses: 1,
    });
    return {gesture, pose};
  } catch (error) {
    gesture.close();
    throw error;
  }
}

export class Tracking {
  constructor(video, canvas, onFrame, onError) {
    this.video = video;
    this.canvas = canvas;
    this.onFrame = onFrame;
    this.onError = onError;
    this.region = {...defaultRegion};
    this.version = 0;
    this.context = canvas.getContext("2d");
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  async start() {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Use the trusted HTTPS workshop link to enable the camera.");
    const version = ++this.version;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: false, video: {facingMode: "user", width: {ideal: 640}, height: {ideal: 360}, frameRate: {ideal: 30}},
    });
    if (version !== this.version) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    this.video.srcObject = stream;
    await this.video.play();
    this.loading ||= loadTasks().catch(error => {
      this.loading = null;
      throw error;
    });
    const tasks = await this.loading;
    if (version !== this.version) return;
    this.tasks = tasks;
    this.previous = null;
    this.lastVideoTime = -1;
    this.lastPoseTime = 0;
    this.pose = [];
    this.tick();
  }

  stop() {
    this.version++;
    cancelAnimationFrame(this.animation);
    this.video.srcObject?.getTracks().forEach(track => track.stop());
    this.video.srcObject = null;
    this.points = [];
    this.draw();
  }

  viewport() {
    const {width, height} = this.canvas.getBoundingClientRect();
    const aspect = this.video.srcObject && this.video.videoWidth
      ? this.video.videoWidth / this.video.videoHeight : width / height;
    const w = Math.min(width, height * aspect);
    const h = w / aspect;
    return {width, height, w, h, left: (width - w) / 2, top: (height - h) / 2};
  }

  point(event) {
    const box = this.canvas.getBoundingClientRect();
    const view = this.viewport();
    return {x: clamp((event.clientX - box.x - view.left) / view.w),
            y: clamp((event.clientY - box.y - view.top) / view.h)};
  }

  draw() {
    const v = this.viewport();
    const scale = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.round(v.width * scale);
    const height = Math.round(v.height * scale);
    if (!width || !height) return;
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }
    const c = this.context;
    c.setTransform(scale, 0, 0, scale, 0, 0);
    c.clearRect(0, 0, v.width, v.height);
    const x = p => v.left + p * v.w;
    const y = p => v.top + p * v.h;
    const r = this.region;
    c.strokeStyle = "#d7c7ff";
    c.lineWidth = 1.5;
    c.setLineDash([6, 5]);
    c.strokeRect(x(r.left), y(r.top), (r.right - r.left) * v.w, (r.bottom - r.top) * v.h);
    c.fillStyle = "#e4dbff";
    for (const point of this.points || []) {
      c.beginPath();
      c.arc(x(point.x), y(point.y), 2.7, 0, Math.PI * 2);
      c.fill();
    }
  }

  tick = () => {
    try {
      if (this.video.readyState >= 2 && this.video.currentTime !== this.lastVideoTime) {
        this.lastVideoTime = this.video.currentTime;
        const now = performance.now();
        const hands = this.tasks.gesture.recognizeForVideo(this.video, now);
        if (now - this.lastPoseTime >= 66) {
          this.pose = this.tasks.pose.detectForVideo(this.video, now).landmarks[0] || [];
          this.lastPoseTime = now;
        }
        const mirror = p => ({x: 1 - p.x, y: p.y});
        const hand = (hands.landmarks[0] || []).map(mirror);
        const shoulders = this.pose.slice(11, 13).filter(p => p.visibility > .55).map(mirror);
        const poseCenter = shoulders.length === 2
          ? {x: (shoulders[0].x + shoulders[1].x) / 2, y: (shoulders[0].y + shoulders[1].y) / 2}
          : null;
        const tracked = hand[9] || poseCenter;
        const motion = tracked && this.previous?.point && this.previous.hand === !!hand.length
          ? clamp(distance(tracked, this.previous.point) * 216 / Math.max(16, now - this.previous.time)) : 0;
        this.previous = {point: tracked, hand: !!hand.length, time: now};
        this.points = [...hand, ...shoulders];
        this.draw();
        this.onFrame({
          handPresent: !!hand.length, posePresent: !!poseCenter,
          handInRegion: inside(hand[9], this.region), poseInRegion: inside(poseCenter, this.region),
          proximity: hand.length ? clamp((distance(hand[0], hand[9]) - .045) / .20) : 0,
          pinch: hand.length ? clamp(distance(hand[4], hand[8]) / Math.max(.02, distance(hand[0], hand[9]))) : 0,
          motion, gesture: hands.gestures[0]?.[0]?.categoryName || "None",
          x: tracked?.x ?? .5, y: tracked?.y ?? .5,
        }, now);
      }
      if (this.video.srcObject) this.animation = requestAnimationFrame(this.tick);
    } catch {
      this.stop();
      this.onError("Tracking could not run on this device. Try pointer input or restart the camera.");
    }
  };
}
