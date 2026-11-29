const modelRoot = "/assets/vendor";
const clamp = n => Math.max(0, Math.min(1, n));
const signed = n => Math.max(-1, Math.min(1, n));
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

export const defaultRegion = {left: .18, top: .14, right: .82, bottom: .86};
export const emptyInput = () => ({
  handPresent: false, posePresent: false, handInRegion: false, poseInRegion: false,
  proximity: 0, pinch: 0, motion: 0, dance: 0, gesture: "None", x: .5, y: .5,
  facePresent: false, faceX: .5, faceY: .5, headYaw: 0, headPitch: 0, eyesClosed: false,
  lookingAt: -1, objects: [],
});
export const inside = (p, region) => !!p && p.x >= region.left && p.x <= region.right &&
  p.y >= region.top && p.y <= region.bottom;

async function loadTasks() {
  const {FilesetResolver, GestureRecognizer, PoseLandmarker, FaceLandmarker, ObjectDetector} =
    await import(modelRoot + "/vision_bundle.mjs");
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
    return {gesture, pose, vision: {FaceLandmarker, ObjectDetector}, files};
  } catch (error) {
    gesture.close();
    throw error;
  }
}

// Models that load only when a behavior asks for them, to spare phones the work.
const EXTRAS = {
  face: ({vision, files}) => vision.FaceLandmarker.createFromOptions(files, {
    baseOptions: {modelAssetPath: modelRoot + "/face_landmarker.task", delegate: "CPU"},
    runningMode: "VIDEO", numFaces: 1, outputFaceBlendshapes: true, outputFacialTransformationMatrixes: true,
  }),
  objects: ({vision, files}) => vision.ObjectDetector.createFromOptions(files, {
    baseOptions: {modelAssetPath: modelRoot + "/efficientdet_lite0.tflite", delegate: "CPU"},
    runningMode: "VIDEO", scoreThreshold: .3, maxResults: 6,
  }),
};

// Head direction from the face's rotation matrix, whose third column is the way the face points
// (x to the right of the unmirrored image, y up, z toward the camera). Angles are divided by
// 45 degrees: 1 is a strong turn. Mesh depth is the fallback; its up/down reading is rough.
function readFace(result, aspect) {
  const mesh = result.faceLandmarks?.[0];
  if (!mesh) return null;
  const turn = result.facialTransformationMatrixes?.[0]?.data;
  let yaw;
  let pitch;
  if (turn) {
    yaw = Math.atan2(turn[8], turn[10]);
    pitch = Math.atan2(-turn[9], Math.hypot(turn[8], turn[10]));
  } else {
    const span = (a, b) => ({x: (mesh[b].x - mesh[a].x) * aspect, y: mesh[b].y - mesh[a].y,
      z: (mesh[b].z - mesh[a].z) * aspect});
    const eyes = span(33, 263);
    const spine = span(10, 152);
    yaw = Math.atan2(eyes.z, eyes.x);
    pitch = Math.atan2(spine.z, spine.y);
  }
  const blink = name => result.faceBlendshapes?.[0]?.categories.find(c => c.categoryName === name)?.score || 0;
  return {
    x: 1 - mesh[1].x, y: mesh[1].y,
    // Positive yaw faces the right of the mirrored view; positive pitch looks down.
    yaw: signed(-yaw / (Math.PI / 4)),
    pitch: signed(pitch / (Math.PI / 4)),
    eyesClosed: blink("eyeBlinkLeft") > .5 && blink("eyeBlinkRight") > .5,
    points: [1, 33, 263, 152, 10].map(i => ({x: 1 - mesh[i].x, y: mesh[i].y})),
  };
}

// Which lamp the head points at. A located lamp remembers the head direction captured while it
// blinked; one placed by hand is guessed from where it sits in the view relative to the face.
// The lamp already looked at keeps a wider margin, so the edge of the range does not flicker.
export function lookedAt(face, spots, count, previous = -1) {
  if (!face) return -1;
  const known = spots.slice(0, count);
  // Up and down counts for less: a screen or lamp usually sits a little below the camera.
  if (!known.some(Boolean)) return Math.hypot(face.yaw, face.pitch * .6) < (previous === 0 ? .52 : .42) ? 0 : -1;
  let best = -1;
  let nearest = Infinity;
  known.forEach((spot, i) => {
    if (!spot) return;
    const yaw = spot.yaw ?? signed((spot.x - face.x) * 2);
    const pitch = spot.pitch ?? signed((spot.y - face.y) * 2);
    const gap = Math.hypot(face.yaw - yaw, face.pitch - pitch) / (i === previous ? 1.3 : 1);
    if (gap < Math.min(nearest, .36)) {
      best = i;
      nearest = gap;
    }
  });
  return best;
}

export class Tracking {
  constructor(video, canvas, onFrame, onError, onNote = () => {}) {
    this.video = video;
    this.canvas = canvas;
    this.onFrame = onFrame;
    this.onError = onError;
    this.onNote = onNote;
    this.region = {...defaultRegion};
    this.zones = 0;
    this.lamps = 1;
    this.spots = [];
    this.wants = new Set(["hand", "body"]);
    this.extras = {};
    this.failed = {};
    this.face = null;
    this.objects = [];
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
    this.loadExtras();
    this.previous = null;
    this.lastVideoTime = -1;
    this.lastPoseTime = this.lastFaceTime = this.lastObjectTime = 0;
    this.face = null;
    this.objects = [];
    this.pose = [];
    this.body = null;
    this.dance = 0;
    this.tick();
  }

  stop() {
    this.version++;
    cancelAnimationFrame(this.animation);
    this.video.srcObject?.getTracks().forEach(track => track.stop());
    this.video.srcObject = null;
    this.points = [];
    this.face = null;
    this.looked = -1;
    this.objects = [];
    this.draw();
  }

  // Say which inputs the running behavior reads: "hand", "body", "face", "objects".
  want(names) {
    this.wants = new Set(names);
    if (!this.wants.has("face")) this.face = null;
    if (!this.wants.has("objects")) this.objects = [];
    this.loadExtras();
  }

  loadExtras() {
    if (!this.tasks) return;
    for (const name of Object.keys(EXTRAS)) {
      if (!this.wants.has(name) || this.extras[name]) continue;
      this.failed[name] = false;
      this.extras[name] = EXTRAS[name](this.tasks).then(task => {
        this.tasks[name] = task;
        this.onNote();
      }).catch(() => {
        this.extras[name] = null;
        this.failed[name] = true;
        this.onNote();
      });
    }
  }

  ready(name) {
    return !!this.tasks?.[name];
  }

  // A small greyscale frame, for spotting which pixels change when a lamp blinks.
  // A small copy of the current frame: brightness per pixel, and tint (red minus blue) for telling
  // a lamp's own color apart from everything else that changes in the picture.
  sample(width = 128, height = 72) {
    if (!this.video.srcObject || this.video.readyState < 2) return null;
    this.scratch ||= document.createElement("canvas").getContext("2d", {willReadFrequently: true});
    this.scratch.canvas.width = width;
    this.scratch.canvas.height = height;
    this.scratch.drawImage(this.video, 0, 0, width, height);
    const {data} = this.scratch.getImageData(0, 0, width, height);
    const grey = new Float32Array(width * height);
    const tint = new Float32Array(width * height);
    for (let i = 0; i < grey.length; i++) {
      grey[i] = (data[i * 4] * 2 + data[i * 4 + 1] * 5 + data[i * 4 + 2]) / 8;
      tint[i] = data[i * 4] - data[i * 4 + 2];
    }
    return {grey, tint, width, height};
  }

  // A small JPEG of the current frame as base64, for the activity model.
  snapshot(width = 256) {
    if (!this.video.srcObject || this.video.readyState < 2 || !this.video.videoWidth) return "";
    this.still ||= document.createElement("canvas").getContext("2d");
    this.still.canvas.width = width;
    this.still.canvas.height = Math.round(width * this.video.videoHeight / this.video.videoWidth);
    this.still.drawImage(this.video, 0, 0, width, this.still.canvas.height);
    return this.still.canvas.toDataURL("image/jpeg", .6).split(",")[1] || "";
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
    c.strokeStyle = "#ffffff";
    c.lineWidth = 1.5;
    c.setLineDash([6, 5]);
    c.strokeRect(x(r.left), y(r.top), (r.right - r.left) * v.w, (r.bottom - r.top) * v.h);
    const spots = this.spots.slice(0, this.lamps);
    if (spots.some(Boolean)) {
      // Lamps the camera has located: a numbered ring each, filled when the head points at it.
      const looked = this.looked ?? -1;
      c.setLineDash([]);
      c.font = "600 11px system-ui, sans-serif";
      c.textAlign = "center";
      spots.forEach((spot, i) => {
        if (!spot) return;
        // The ring being dragged is drawn larger, with a heavier line.
        const held = i === this.held;
        c.lineWidth = held ? 3 : 1.5;
        c.beginPath();
        c.arc(x(spot.x), y(spot.y), held ? 18 : 15, 0, Math.PI * 2);
        c.fillStyle = i === looked || held ? "#ffffff" : "#00000088";
        c.fill();
        c.stroke();
        c.fillStyle = i === looked || held ? "#000000" : "#ffffff";
        c.fillText(String(i + 1), x(spot.x), y(spot.y) + 4);
      });
    } else if (this.zones > 1) {
      // One slice of the view per lamp, so people can see which lamp a hand is over.
      c.setLineDash([2, 6]);
      c.font = "600 11px system-ui, sans-serif";
      c.textAlign = "center";
      c.fillStyle = "#ffffffcc";
      for (let i = 0; i < this.zones; i++) {
        if (i) {
          c.beginPath();
          c.moveTo(x(i / this.zones), v.top);
          c.lineTo(x(i / this.zones), v.top + v.h);
          c.stroke();
        }
        c.fillText(String(i + 1), x((i + .5) / this.zones), v.top + 14);
      }
    }
    c.setLineDash([]);
    c.textAlign = "left";
    c.font = "600 11px system-ui, sans-serif";
    c.fillStyle = "#ffffff";
    for (const object of this.objects) {
      const b = object.box;
      c.strokeRect(x(b.left), y(b.top), (b.right - b.left) * v.w, (b.bottom - b.top) * v.h);
      c.fillText(object.name, x(b.left) + 4, y(b.top) + 13);
    }
    if (this.face) {
      // A line from the nose showing where the head points.
      c.beginPath();
      c.moveTo(x(this.face.x), y(this.face.y));
      c.lineTo(x(this.face.x) + this.face.yaw * 46, y(this.face.y) + this.face.pitch * 46);
      c.stroke();
    }
    for (const point of [...(this.points || []), ...(this.face?.points || [])]) {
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
        // Face and object models are heavy: while one runs, skip hand or body unless it is used.
        const heavy = this.wants.has("face") || this.wants.has("objects");
        const hands = !heavy || this.wants.has("hand")
          ? this.tasks.gesture.recognizeForVideo(this.video, now) : {landmarks: [], gestures: []};
        if (heavy && !this.wants.has("body")) {
          this.pose = [];
          this.body = null;
          this.dance = 0;
        } else if (now - this.lastPoseTime >= 66) {
          this.pose = this.tasks.pose.detectForVideo(this.video, now).landmarks[0] || [];
          // Dance: how fast shoulders, elbows, wrists and hips travel, held over about a second.
          const joints = [11, 12, 13, 14, 15, 16, 23, 24].map(i => this.pose[i])
            .map(p => p && p.visibility > .5 ? p : null);
          const elapsed = Math.max(.016, (now - this.lastPoseTime) / 1000);
          let moved = 0;
          let counted = 0;
          joints.forEach((p, i) => {
            const before = this.body?.[i];
            if (p && before) {
              moved += distance(p, before);
              counted++;
            }
          });
          const speed = counted >= 2 ? moved / counted / elapsed : 0;
          this.dance += (clamp(speed / .45) - this.dance) * (1 - Math.exp(-elapsed / (speed > .2 ? .5 : 1.2)));
          this.body = joints;
          this.lastPoseTime = now;
        }
        if (this.tasks.face && this.wants.has("face") && now - this.lastFaceTime >= 66) {
          this.face = readFace(this.tasks.face.detectForVideo(this.video, now),
            this.video.videoWidth / this.video.videoHeight);
          this.lastFaceTime = now;
        }
        if (this.tasks.objects && this.wants.has("objects") && now - this.lastObjectTime >= 300) {
          const w = this.video.videoWidth;
          const h = this.video.videoHeight;
          this.objects = this.tasks.objects.detectForVideo(this.video, now).detections.map(found => {
            const b = found.boundingBox;
            return {name: found.categories[0]?.categoryName || "", box: {
              left: clamp(1 - (b.originX + b.width) / w), right: clamp(1 - b.originX / w),
              top: clamp(b.originY / h), bottom: clamp((b.originY + b.height) / h)}};
          }).filter(found => found.name);
          this.lastObjectTime = now;
        }
        const face = this.face;
        this.looked = lookedAt(face, this.spots, this.lamps, this.looked);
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
          motion, dance: Math.round(this.dance * 1000) / 1000,
          gesture: hands.gestures[0]?.[0]?.categoryName || "None",
          x: tracked?.x ?? .5, y: tracked?.y ?? .5,
          facePresent: !!face, faceX: face?.x ?? .5, faceY: face?.y ?? .5,
          headYaw: Math.round((face?.yaw || 0) * 100) / 100, headPitch: Math.round((face?.pitch || 0) * 100) / 100,
          eyesClosed: !!face?.eyesClosed, lookingAt: this.looked,
          objects: [...new Set(this.objects.map(found => found.name))],
        }, now);
      }
      if (this.video.srcObject) this.animation = requestAnimationFrame(this.tick);
    } catch {
      this.stop();
      this.onError("Tracking could not run on this device. Try pointer input or restart the camera.");
    }
  };
}
