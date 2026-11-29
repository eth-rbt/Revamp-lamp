#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
npm pack @mediapipe/tasks-vision@0.10.22-rc.20250304 --pack-destination "$temp" >/dev/null
tar -xzf "$temp"/mediapipe-tasks-vision-*.tgz -C "$temp"
mkdir "$temp/vendor"
cp "$temp/package/vision_bundle.mjs" "$temp/vendor/"
cp -R "$temp/package/wasm" "$temp/vendor/"
root=https://storage.googleapis.com/mediapipe-models
curl --fail --location --retry 2 \
  "$root/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task" \
  -o "$temp/vendor/gesture_recognizer.task"
curl --fail --location --retry 2 \
  "$root/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task" \
  -o "$temp/vendor/pose_landmarker_lite.task"
curl --fail --location --retry 2 \
  "$root/face_landmarker/face_landmarker/float16/1/face_landmarker.task" \
  -o "$temp/vendor/face_landmarker.task"
curl --fail --location --retry 2 \
  "$root/object_detector/efficientdet_lite0/float16/1/efficientdet_lite0.tflite" \
  -o "$temp/vendor/efficientdet_lite0.tflite"
mkdir -p web/vendor
cp -R "$temp/vendor/." web/vendor/
