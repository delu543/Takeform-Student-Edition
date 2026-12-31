"""Full-frame AVFoundation or FFmpeg audit. Model-facing stills are selected separately."""

import math
import subprocess
from .images import imread, imwrite
import cv2 as cv
import numpy as np
from .runtime import libs, load, save, ff


def frames(movie, fps, wanted):
    reader = libs() / "scan"
    native = reader.is_file()
    if not native:
        # Check presentation stamps independently of decoder ordering (B frames).
        from fractions import Fraction
        from .runtime import probe
        meta = probe(movie, ["-select_streams", "v:0", "-show_packets",
                            "-show_entries", "stream=time_base:packet=pts"])
        base = Fraction(meta["streams"][0]["time_base"])
        stamps = sorted(int(row["pts"]) for row in meta["packets"])
        if not stamps or any(pts*base*fps != i for i, pts in enumerate(stamps)):
            raise ValueError("成片逐帧时钟不连续")
    cmd = (
        [str(reader), str(movie), str(fps), ",".join(map(str, sorted(wanted)))]
        if native
        else ff(
            "-xerror",
            "-i",
            movie,
            "-an",
            "-pix_fmt",
            "nv12",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        )
    )
    size = 1080 * 1920
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            i = 0
            while True:
                buf = proc.stdout.read(135 * 240 if native else size * 3 // 2)
                if not buf:
                    break
                if native:
                    tile = np.frombuffer(buf, np.uint8).reshape(240, 135)
                else:
                    y = np.frombuffer(buf, np.uint8, size).reshape(1920, 1080)
                    tile = cv.resize(y, (135, 240), interpolation=cv.INTER_AREA)
                picture = None
                if i in wanted:
                    raw = proc.stdout.read(size * 3 // 2) if native else buf
                    y = np.frombuffer(raw, np.uint8, size).reshape(1920, 1080)
                    uv = np.frombuffer(raw, np.uint8, offset=size).reshape(960, 540, 2)
                    # TV-range 709. OpenCV's default NV12 conversion assumes 601.
                    u, v = cv.split(cv.resize(uv, (1080, 1920)))
                    matrix = np.array(
                        [
                            [1.164384, 2.112402, 0],
                            [1.164384, -0.213249, -0.532909],
                            [1.164384, 0, 1.792741],
                        ],
                        np.float32,
                    )
                    bias = -matrix @ np.array([16, 128, 128], np.float32)
                    picture = cv.transform(
                        cv.merge((y, u, v)), np.column_stack((matrix, bias))
                    )
                yield i, tile, picture
                i += 1
        finally:
            proc.stdout.close()
        if proc.wait() or (not native and i != len(stamps)):
            raise ValueError("视频解码或逐帧时钟校验失败")


def score(a, b, frame):
    def energy(im):
        return cv.Laplacian(cv.cvtColor(im, cv.COLOR_BGR2GRAY), cv.CV_32F).std()

    diff = b.astype("f") - a
    psnr = 20 * math.log10(255 / max(0.001, float((diff**2).mean() ** 0.5)))
    ratio = float((energy(b) + 1e-5) / (energy(a) + 1e-5))
    colors = np.round(diff.mean(axis=(0, 1))[::-1], 2)
    return [frame, round(psnr, 2), round(ratio, 3), colors.tolist()]


def scan(folder, plan, total, warnings, target=None):
    from .craft import picture
    from . import art
    from .quality import cadence, runs, require

    target = target or folder
    fps = plan["fps"]
    probes = {int(k): v for k, v in load(folder / "portraits.json").items()}
    path = target / "review"
    path.mkdir()
    marks = {art.scene_frame(s, fps): j for j, s in enumerate(plan["scenes"])}
    from . import safe

    # Reuse the existing decode. Probe every scene, explicit inspection points
    # and long holds. Keep only numerical findings in the local QC record.
    phone = dict(marks)
    for j, shot in enumerate(plan["scenes"]):
        lo, hi = round(shot["at"] * fps), round(shot["end"] * fps)
        for k in range(lo + fps, hi, 3 * fps):
            phone[k] = j
        for t in shot.get("inspect", []):
            if lo <= round(t * fps) < hi:
                phone[round(t * fps)] = j
    if phone:
        phone[0], phone[total - 1] = 0, len(plan["scenes"]) - 1
    detect = safe.detector() if phone else None
    findings = []
    from . import acceptance
    picks = acceptance.select(plan, total)
    samples_dir = target / "acceptance"
    samples_dir.mkdir(exist_ok=True)
    wanted = probes.keys() | phone.keys() | picks.keys()
    stats, scores, samples = [], [], []
    prior = None
    # Keep a tiny per-frame signature on disk, never full RGB frames or dense sheets.
    from .attention import Meter
    from .sequence import tone

    attention = Meter(folder, plan)
    traces = np.empty((total, 48, 27), np.uint8)
    for i, y, v in frames(folder / "film.mp4", fps, wanted):
        require(i < total, "编码多帧")
        attention.feed(i, y)
        if i in picks:
            stamp = samples_dir / f"{i:09d}.jpg"
            require(imwrite(str(stamp), acceptance.guides(v), [cv.IMWRITE_JPEG_QUALITY, 95]),
                    "安全框验收图保存失败")
        if i in probes:
            x, top, r, z = probes[i]
            b = v[top:z, x:r]
            row = score(imread(str(folder / f"before-{i}.png")), b, i)
            scores.append(row)
            if row[1] < 34 or max(map(abs, row[3])) > 4 or row[2] < 0.8:
                warnings.append(f"原片对照异常 {i/fps:.2f}s")
            if len(scores) == 1:
                require(imwrite(str(target / "after.png"), b), "人像对照保存失败")
        if i in phone:
            shot = plan["scenes"][phone[i]]
            at = round(i / fps, 4)
            host = shot["base"] == "host" and "focus" not in shot
            findings.extend(safe.risks(at, detect(v), host))
            if y.max() > 48 and (
                max(y[:3].max(), y[-3:].max()) <= 20
                or max(y[:, :3].max(), y[:, -3:].max()) <= 20
            ):
                findings.append([at, "成对暗边，核对是否满幅"])
        if i in marks:
            attention.tones[marks[i]] = tone(v)
            require(
                imwrite(
                    str(path / f"scene{marks[i]}.jpg"),
                    cv.resize(v, (270, 480), interpolation=cv.INTER_AREA),
                ),
                "章节图保存失败",
            )
        lo, hi = cv.minMaxLoc(y)[:2]
        stats.append(
            [
                cv.meanStdDev(y)[1].item() * 255 / 219,
                0 if prior is None else cv.mean(cv.absdiff(prior, y))[0] * 255 / 219,
                hi,
            ]
        )
        traces[i] = cv.resize(y, (27, 48), interpolation=cv.INTER_AREA)
        if i % max(1, round(fps / 2)) == 0:
            samples.append(cv.resize(y, (126, 224), interpolation=cv.INTER_AREA))
        prior = y
    require(
        len(stats) == total and len(probes) == len(scores), "解码总帧或人像对照数量异常"
    )
    arr = np.asarray(stats)
    black = runs(arr[:, 2] <= 21, 1, fps)
    flat = runs(arr[:, 0] < 1.7, 3, fps)
    hold = runs(arr[:, 1] < 0.04, max(2, round(fps * 0.45)), fps)
    repeats = cadence(arr[:, 1], fps)
    # Catch a brief freeze between strong changes, below the long-hold threshold.
    stalls = [
        [t, length]
        for t, length in runs(arr[:, 1] < 0.04, max(3, round(fps * 0.1)), fps)
        if length < round(fps * 0.45)
        and round(t * fps) > 1
        and round(t * fps) + length < total
        and min(arr[round(t * fps) - 1, 1], arr[round(t * fps) + length, 1]) > 1.25
    ]
    if not probes:
        warnings.append("缺少净出镜同帧对照，核查有无人像")
    from .desk import sheet
    sheet(sorted(samples_dir.glob("*.jpg")), target / "overview.jpg")
    save(target / "portraits-score.json", scores)
    np.save(target / "trace.npy", traces, allow_pickle=False)
    save(target / "layout.json", picture(folder, samples))
    return dict(
        frames=total,
        attention=attention.finish(target),
        art=art.inspect(plan, load(folder / "sources.json") if marks else {}, target),
        mobile=dict(probes=len(phone), risks=findings),
        comparisons=len(scores),
        flat=flat,
        black=black,
        holds=hold,
        stalls=stalls,
        cadence=repeats,
        pins=0,
        sheets=0,
    )
