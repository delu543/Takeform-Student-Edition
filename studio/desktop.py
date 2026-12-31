"""Local backends for Windows speech, optical flow and geometry-only QC."""

import os
from pathlib import Path

import cv2 as cv
import numpy as np

from .runtime import BASE


def transcribe(samples, folder, language, cue, intervals):
    from contextlib import chdir
    from faster_whisper import WhisperModel

    # Before any rendering workers start, let native readers open ASCII names
    # relative to the verified model folder, even under a Unicode workspace.
    with chdir(folder):
        model = WhisperModel(
            ".", device="cpu", compute_type="float32",
            cpu_threads=min(6, os.cpu_count() or 2), local_files_only=True,
        )
    # Decode repeated takes on either side of a long silence separately.
    # Intervals are 10 ms analysis ticks, still relative to the audio origin.
    spans = []
    cursor = 0
    for lo, hi in intervals:
        if hi - lo >= 125 or (lo - cursor >= 1800 and hi - lo >= 50):
            if lo > cursor + 2:
                spans.append((cursor, int(lo) + 23))
            cursor = int(hi) - 23
    if len(samples) - cursor * 160 > 4000 or not spans:
        spans.append((cursor, (len(samples) + 159) // 160))

    rows = []
    for lo, hi in spans:
        parts, report = model.transcribe(
            samples[lo*160:hi*160], word_timestamps=True, beam_size=5,
            condition_on_previous_text=False, language=language, initial_prompt=cue,
            vad_filter=False,
        )
        language = language or report.language
        offset = lo / 100
        for seg in parts:
            if not seg.text.strip():
                continue
            rows.append(dict(
                id=len(rows), text=seg.text, start=seg.start + offset, end=seg.end + offset,
                avg_logprob=float(seg.avg_logprob), no_speech_prob=float(seg.no_speech_prob),
                words=[dict(word=w.word, start=w.start + offset, end=w.end + offset,
                            probability=float(w.probability)) for w in seg.words or []],
            ))
    return dict(text="".join(r["text"] for r in rows), language=language, segments=rows)


class Motion:
    """Two-way DIS flow. Discount disoccluded pixels using round-trip error."""

    def __init__(self, w, h):
        self.size = (w, h)
        factor = min(1., 960 / max(w,h))
        self.proxy = (max(32, round(w*factor)), max(32, round(h*factor)))
        self.scale = np.float32(self.size) / np.float32(self.proxy)
        self.grid = np.dstack(np.meshgrid(np.arange(w,dtype="f"), np.arange(h,dtype="f")))
        self.small = np.dstack(np.meshgrid(*(np.arange(v,dtype="f") for v in self.proxy)))
        self.dis = cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self.key = None

    def solve(self, p, q):
        a, b = [cv.resize(cv.cvtColor(v, cv.COLOR_BGR2GRAY), self.proxy,
                          interpolation=cv.INTER_AREA) for v in (p, q)]
        f = self.dis.calc(a, b, None)
        g = self.dis.calc(b, a, None)

        def field(x, y):
            reverse = cv.remap(y, self.small+x, None, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)
            error = np.sum((x+reverse)**2, axis=2)
            tolerance = 1.5 + .02*np.sum(x*x+reverse*reverse, axis=2)
            confidence = .025 + .975 / (1 + error/tolerance)
            return cv.resize(x*self.scale, self.size), cv.resize(confidence, self.size)

        return field(f,g), field(g,f)

    def __call__(self, k, p, q, a):
        if p.shape != q.shape or p.shape != (*self.size[::-1], 3) or p.dtype != q.dtype or p.dtype != np.uint8:
            raise ValueError("expected BGR uint8 pair")
        if self.key != k:
            self.fields = self.solve(p, q)
            self.key = k

        def warp(image, field, t):
            flow, confidence = field
            coords = self.grid - flow*t
            def sample(x):
                return cv.remap(x, coords, None, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)
            return sample(image), sample(confidence)*(1-t)

        left, lw = warp(p, self.fields[0], a)
        right, rw = warp(q, self.fields[1], 1-a)
        return cv.blendLinear(left, right, lw, rw)


def regions(folder=None):
    folder = Path(folder or BASE / "runtime/4.1/vision")
    # Use bytes so OpenCV's native filesystem codec cannot lose a Chinese path.
    data = (folder / "face_detection_yunet_2023mar.onnx").read_bytes()
    face = cv.FaceDetectorYN_create("onnx", np.frombuffer(data, np.uint8), np.empty(0, np.uint8),
                                    (544,960), .75, .3, 500)
    data = (folder / "text_detection_cn_ppocrv3_2023may.onnx").read_bytes()
    text = cv.dnn.TextDetectionModel_DB(cv.dnn.readNetFromONNX(np.frombuffer(data, np.uint8)))
    text.setInputSize((416,736))
    text.setInputMean((123.675,116.28,103.53))
    text.setInputScale(1/255/np.array([.229,.224,.225]))
    text.setBinaryThreshold(.3)
    text.setPolygonThreshold(.5)
    text.setUnclipRatio(2.)
    text.setMaxCandidates(200)

    def detect(frame):
        small = cv.resize(frame, (540,960), interpolation=cv.INTER_AREA)
        _, faces = face.detect(cv.copyMakeBorder(small,0,0,0,4,cv.BORDER_REPLICATE))
        boxes = []
        if faces is not None:
            for x,y,w,h in faces[:,:4]:
                boxes.append((True, [round(float(i)*2) for i in (x,y,x+w,y+h)]))
        for quad in text.detect(small)[0]:
            x,y,w,h = cv.boundingRect(np.asarray(quad, np.int32))
            boxes.append((False, [2*x,2*y,2*(x+w),2*(y+h)]))
        return boxes
    return detect
