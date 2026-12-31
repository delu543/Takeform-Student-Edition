"""Compose a project-specific timeline with Metal or WebGPU and optional episode renderers."""

import bisect, math, subprocess as sp
from functools import lru_cache
from fractions import Fraction
import numpy as np
from .images import imread, imwrite
import cv2 as cv
from .runtime import ff, save, write, run, clock, seek
from . import safe, blocking
from .captions import display as display_caption
from .stage import W, H, Motion, Stage, ease, flow, words, transition, wh


class Frames:
    def __init__(
        self,
        src,
        offset,
        fps,
        fit="fill",
        flow=False,
        anchor=0.5,
        width=W,
        height=H,
        *,
        frames,
        start_frame=0,
    ):
        self.width, self.height, self.fps = width, height, fps
        self.channels = 4 if src.get("alpha") else 3
        if self.channels == 4 and flow:
            raise ValueError("透明布景按本期帧率渲染，无需光流")
        fmt = "bgra" if self.channels == 4 else "bgr24"
        self.rate = float(Fraction(src["rate"])) if flow else fps
        self.motion = Motion(width, height) if flow else None
        skip = math.floor(start_frame * self.rate / fps + 1e-7)
        self.last = skip - 1
        self.next = None
        self.buf = None
        w, h = width, height
        factor = max if fit == "fill" else min
        scale = factor(w / src["width"], h / src["height"])
        sw = max(2, round(src["width"] * scale / 2) * 2)
        sh = max(2, round(src["height"] * scale / 2) * 2)
        # Keep the exact source cadence. Drop pre-roll before scaling and piping RGB.
        trim = f"trim=start_frame={skip}," if skip else ""
        vf = f"fps={self.rate}:start_time=0:round=near,{trim}scale={sw}:{sh}:flags=lanczos+accurate_rnd:out_range=full,format={fmt},"
        vf += (
            f"crop={w}:{h}:{round((sw - w) * anchor)}:{(sh - h) // 2}"
            if fit == "fill"
            else f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
        )
        limit = math.ceil(max(0, frames - 1) * self.rate / fps) + 1
        self.proc = sp.Popen(
            ff(
                "-threads",
                3,
                "-ss",
                seek(src, offset),
                "-i",
                src["path"],
                "-an",
                "-map",
                "0:V:0",
                "-filter_threads",
                2,
                "-vf",
                vf,
                "-frames:v",
                str(limit - skip),
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-",
            ),
            stdout=sp.PIPE,
        )

    def get(self):
        x = np.empty((self.height, self.width, self.channels), np.uint8)
        count = self.proc.stdout.readinto(x)
        if count == 0:
            if self.proc.wait():
                raise ValueError("素材解码失败")
            return None
        if count != x.nbytes:
            raise ValueError("半帧")
        return x

    def read(self, j):
        pos = j * self.rate / self.fps
        k = math.floor(pos + 1e-7)
        if k < self.last:
            raise ValueError("视频只能按帧递增读取")
        while self.last < k:
            z = self.next if self.next is not None else self.get()
            self.next = None
            if z is None:
                if self.buf is None or k - self.last > 2:
                    raise ValueError("素材提前结束")
                return self.buf
            self.buf = z
            self.last += 1
        if self.motion and pos - k > 0.001:
            if self.next is None:
                self.next = self.get()
            if (
                self.next is not None
                and cv.absdiff(self.buf[::20, ::20], self.next[::20, ::20]).mean() < 38
            ):
                return self.motion(k, self.buf, self.next, pos - k)
        return self.buf

    def close(self):
        # This child owns only the raw decoder pipe. Do not drain the remaining source.
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()


def anim(x, u):
    if not isinstance(x, list):
        return x
    if len(x) < 2:
        raise ValueError("动画至少需要两帧")
    v = max(0, min(1, u)) * (len(x) - 1)
    i = min(int(v), len(x) - 2)
    return x[i] + (x[i + 1] - x[i]) * ease(v - i)


@lru_cache(maxsize=512)
def caption_lines(text, size, face, width, tracking=0):
    """Keep a centred reading axis. Prefer a clause boundary to a tiny single line."""
    from .stage import font
    face = font(face, round(size))
    def measure(line):
        return face.getlength(line, tracking)
    if "|" in text:
        return text.split("|", 1)
    if len(text) < 4 or measure(text) <= width * 1.08:
        return (text,)
    legal = []
    for i in range(1, len(text)):
        a, b = text[:i].rstrip(), text[i:].lstrip()
        if not a or not b or b[0] in "，。？！：、…）”.,?!%" or a[-1] in "（“":
            continue
        if text[i-1:i+1].isascii() and text[i-1:i+1].isalnum():
            continue
        penalty = 0 if a[-1] in "，。？！：、" or text[i-1:i+1].strip() != text[i-1:i+1] else size * .55
        legal.append((max(measure(a), measure(b)) + penalty, a, b))
    return min(legal)[1:] if legal else (text,)


def title(stage, txt, g, t, style):
    k = style.get("font", "B")
    s = style.get("size", 77)
    c = style.get("color", wh)
    shadow = style.get("shadow", 0.8)
    if "limit" in style and len(txt) > style["limit"]:
        raise ValueError("超过本期自定字数 " + txt[:20])
    punch = style.get("mode") == "punch" and "|" in txt
    y = style.get("y", safe.BASELINE)
    tracking = style.get("tracking", 0)
    bottom = y + (s * .85 + 36 if punch else s * .6 + 16)
    auto = "x" not in style
    width = style.get("width", safe.lane(bottom)[1] if auto else safe.span(style["x"], bottom))
    rows = caption_lines(txt, s, k, width, tracking)
    x = style.get("x", safe.CENTER)
    if auto:
        from .stage import font
        measured = max(font(k, round(s)).getlength(row, tracking) for row in rows)
        # A stable axis through the whole subtitle, even on the entrance frame.
        x = safe.lane(bottom, width if punch else min(width, measured + 16))[0]
    side = style.get("side", int(punch and "x" in style and x != safe.CENTER))
    if style.get("mode") == "off":
        return
    if punch:
        lo, hi = txt.split("|", 1)
        words(
            stage,
            lo,
            x,
            y - 128,
            style.get("small", 62),
            style.get("small_font", k),
            c,
            1,
            side,
            -1,
            width,
            shade=shadow,
        )
        z = ease(t - style.get("delay", g * 0.43), -0.02, 0.125)
        words(
            stage,
            hi,
            x,
            y + 36 * (1 - z),
            s * 1.44,
            k,
            style.get("focus", c),
            z,
            side,
            -3,
            width,
            shade=shadow,
        )
    else:
        for i, line in enumerate(rows):
            words(stage, line, x, y + 16 * (1 - ease(t, 0, 0.09)) -
                  (len(rows) - 1 - i) * round(style.get("leading", 1.18) * s),
                  s, k, c, 0.84 + 0.16 * ease(t, 0, 0.1), side, tracking, width, shade=shadow)


def material(row, stage, host, t, at, end, idx, readers, cat, fps, lens=None):
    delta = round(t * fps) - round(at * fps)
    u = delta / max(1, round(end * fps) - round(at * fps) - 1)
    opts = {k: anim(v, u) for k, v in row.get("pose", {}).items()}
    if "plane" in row and lens is not None:
        if "src" not in row or "part" in row:
            raise ValueError(
                "plane 用于视频或图片，三维物件使用 ctx['lens'].plane 取坐标"
            )
        config = row["plane"]
        if not {"w", "h"}.intersection(opts) and not row.get("core"):
            opts.setdefault("cx", 0.5)
        pose = lens.plane(
            opts.get("x", 540),
            opts.get("y", 960),
            opts.get("w", W),
            opts.get("h", H),
            **config,
        )
        for name in ("rot", "blur", "sh", "sy", "sp"):
            if name in opts:
                pose[name] = opts[name]
        opts.update(pose)
    if "part" in row:
        from .props import place
        place(stage, cat[row["src"]], row["part"], core=row.get("core", True),
              pins=row.get("pins"), **opts)
        return
    core = row.get("core", row.get("bleed") is False)
    full = ("src" in row or "svg" in row) and not core and (
        row.get("bleed") or not {"w", "h"}.intersection(opts))
    x = opts.pop("x", safe.CENTER)
    y = opts.pop("y", 960 if full else 900)
    if "cover" in row:
        from .editorial import mount
        anchor = [anim(v, u) for v in row["cover"]]
        opts = mount(cat[row["src"]], anchor, dict(opts, x=x, y=y))
        x, y = opts.pop("x"), opts.pop("y")
    elif full:
        opts.setdefault("w", W)
        opts.setdefault("h", H)
    if "focus" in row:
        stage.guard.protect(row["focus"])
    if row.get("pins"):
        opts["pins"] = {k: [anim(v, u) for v in point] for k, point in row["pins"].items()}
    if "clip" in row:
        opts["clip"] = tuple(anim(v, u) for v in row["clip"])
    if "subject" in row:
        opts["subject"] = [anim(v, u) for v in row["subject"]]
    if "subject" in row or row.get("pins"):
        if full and "cx" not in opts and "cover" not in row:
            # Preserve the anchor's fraction of available pan travel.
            src = cat[row["src"]]
            visible = min(1, opts["w"] * src["height"] / (opts["h"] * src["width"]))
            opts["cx"] = visible / 2 + row.get("anchor", .5) * (1 - visible)
    if "text" in row:
        msg = row["text"]
        font = row.get("font", "B")
        color = row.get("color", wh)
        sz = opts.pop("size", 110)
        # A travelled line must not change size as it crosses the button boundary.
        pose = row.get("pose", {})
        def high(name, default):
            value = pose.get(name, default)
            return max(value) if isinstance(value, list) else value
        bottom = high("y", y) + high("size", sz)
        if "x" not in pose and not opts.get("side"):
            from .stage import font as typeface
            advance = typeface(font, round(high("size", sz))).getlength(msg, high("tr", 0))
            x, limit = safe.lane(bottom, (advance + 18) * high("stretch", 1))
            opts.setdefault("width", limit)
        else:
            opts.setdefault("width", safe.WIDTH)
        if "cascade" in row:
            flow(
                stage,
                msg,
                x,
                y,
                round(sz),
                font,
                color,
                t - at,
                span=row["cascade"],
                **opts,
            )
        else:
            words(stage, msg, x, y, sz, font, color, **opts)
    elif "svg" in row:
        if stage.dry and not core:
            return
        stage.vector(row["svg"], x, y, core=core, **opts)
    elif "bar" in row:
        stage.rect(x, y, c=row["bar"], bleed=not core, **opts)
    else:
        if "speaker" in row:
            img = host
            opts.setdefault("w", 288)
            if row.get("speaker") == "circle":
                opts.setdefault("h", opts["w"])
                opts["r"] = opts["w"] * 0.5
        else:
            src = cat[row["src"]]
            if opts.get("a", 1) >= .001:
                stage.media.add("spatial" if src.get("rig") else src["kind"])
            if idx not in readers:
                subject_size = None
                if "subject" in row or row.get("pins") or "cover" in row:
                    factor = min(1, max(W / src["width"], H / src["height"]))
                    subject_size = [max(2, 2*round(src[k]*factor/2)) for k in ("width", "height")]
                if stage.dry:
                    w, h = subject_size or row.get(
                        "decode", [W, round(W * src["height"] / src["width"] / 2) * 2]
                    )
                    if src["kind"] == "image":
                        w, h = src["width"], src["height"]
                    readers[idx] = np.broadcast_to(np.uint8(0), (h, w, 3))
                elif src["kind"] == "image":
                    m = imread(src["path"], cv.IMREAD_UNCHANGED)
                    if m is None:
                        raise ValueError("无法加载图片，请转为标准 PNG")
                    if m.ndim == 2:
                        m = cv.cvtColor(m, cv.COLOR_GRAY2BGR)
                    readers[idx] = m
                else:
                    width, height = subject_size or row.get(
                        "decode", [W, round(W * src["height"] / src["width"] / 2) * 2]
                    )
                    # A 4K landscape insert should deliver up to 1920 real vertical pixels.
                    # Crop before RGB crosses the pipe. Keep field of view for an animated pan.
                    if full and "decode" not in row and not subject_size:
                        if not {"cx", "cy"}.intersection(row.get("pose", {})):
                            width, height = W, H
                        else:
                            scale = min(1, max(W/src["width"], H/src["height"]))
                            width, height = (2*round(src[k]*scale/2) for k in ("width", "height"))
                    # Centre-fill portrait plates discard both sides of a wide frame.
                    # Preserve the exact luma scale, anchor and motion search border.
                    if (
                        row.get("bleed") and not subject_size
                        and row.get("motion") == "flow"
                        and "cx" not in row.get("pose", {})
                        and set(row.get("pose", {})) <= {"z", "cy", "a"}
                        and width > height
                        and width / height <= src["width"] / src["height"]
                    ):
                        crop = 4 * math.ceil((height * W / H + 256) / 4)
                        if width > crop and (width - crop) % 4 == 0:
                            width = crop
                    readers[idx] = Frames(
                        src,
                        row.get("offset", 0),
                        fps,
                        flow=row.get("motion") == "flow",
                        width=width,
                        height=height,
                        anchor=row.get("anchor", .5),
                        frames=round(end * fps) - round(at * fps),
                        start_frame=delta,
                    )
            r = readers[idx]
            img = r if isinstance(r, np.ndarray) else r.read(delta)
            if not isinstance(r, np.ndarray):
                opts["dyn"] = True
        stage.p(img, x, y, bleed=not core, **opts)


def layers(stage, s, i, fps, raw, readers, cat):
    t, a, b = i / fps, s["at"], s["end"]
    for j, r in enumerate(s.get("layers", [])):
        x, y = r.get("at", a), r.get("end", b)
        if round(x * fps) <= i < round(y * fps):
            role = next(k for k in ("text", "speaker", "bar", "src", "svg") if k in r)
            stage.guard.kind = f"图层 {j + 1} · {role}"
            lens = blocking.Lens(blocking.Track(s), t) if "plane" in r else None
            material(r, stage, raw, t, x, y, j, readers, cat, fps, lens)


def subtitle(stage, s, i, fps, plan, on):
    captions, t = plan["captions"], i / fps
    c = bisect.bisect_right(on, i) - 1
    if c >= 0 and i < round(captions[c][1] * fps):
        lo, hi, _, *extras = captions[c]
        stage.guard.kind = "字幕"
        title(
            stage,
            display_caption(captions[c]),
            hi - lo,
            t - lo,
            {
                **plan.get("style", {}),
                **s.get("style", {}),
                **(extras[0] if extras else {}),
            },
        )


def draw_context(p, plan, s, folder, clock, stage, cat, i, first, end, trans, original, plate):
    from .props import place
    guard = stage.guard
    from .fusion import still

    references = set(plan.get("references", [])) | set(s.get("references", []))

    def prop(key, part=0, view=0, **options):
        if key not in references:
            raise ValueError("请在 references 登记本期自绘物件 " + key)
        place(stage, cat[key], part, view, **options)

    t = i / plan["fps"]
    return dict(
        safe=safe.BOX,
        safe_notch=safe.NOTCH,
        protect=guard.protect,
        lane=safe.lane,
        pin=stage.pins.get,
        still=lambda key, *args, **kw: still(stage, cat, references, key, *args, **kw),
        circle=guard.circle,
        contour=guard.contour,
        prop=prop,
        time=t,
        local=t - s["at"],
        u=(i - first) / max(1, end - first - 1),
        lens=blocking.Lens(blocking.Track(s), t),
        frame=i,
        host=original,
        plan=plan,
        scene=s,
        project=p,
        build=folder,
        beats=clock,
        previous=plate if i - first < trans else None,
        blend=min(1, (i - first + 1) / trans) if trans else 1,
    )


def layout(p, plan, cat, seq):
    """Measure pure motion paths in the confirmed project without fabricating video."""
    from .techniques import beats, extension
    from tempfile import TemporaryDirectory
    from pathlib import Path

    reports = []
    clock = beats(plan, cat, seq)
    plugin = None
    with TemporaryDirectory(dir=p) as tmp:
        def measure(s, first, end):
            nonlocal plugin
            report = dict(start=s["at"], frames=end - first)
            reports.append(report)
            draw = s.get("draw")
            if s.get("render") or (draw and (s.get("uses_host", True)
                                            or s.get("transition") == "custom")):
                report["pixel_pass"] = "自绘依赖图像，仅在实际渲染时检查该部分"
                draw = None
            if draw and plugin is None:
                plugin = extension(p, "draw.py")
            trans = (round(s.get("duration", .18) * plan["fps"])
                     if first and s.get("transition", "cut") != "cut" else 0)

            def pose(stage, i):
                if draw:
                    stage.guard.kind = "自绘主体"
                    ctx = draw_context(p, plan, s, Path(tmp), clock, stage, cat,
                                       i, first, end, trans, None, None)
                    plugin[draw](stage, ctx)
            return report, pose

        preflight(plan, cat, measure=measure)
    for row in reports:
        if "clearance_px" in row:
            row["clearance_px"] = math.floor(row["clearance_px"] * 100) / 100
    return dict(outside=sum("first_out_s" in r for r in reports), scenes=reports,
                note="余量为负请调整。rail_y 可上移，rail_x 可左移。像素合成仍须实检。")


def preflight(plan, cat, *, measure=None):
    """Use exactly the render poses and glyph metrics. No video decode or GPU draw."""
    fps = plan["fps"]
    on = [round(c[0] * fps) for c in plan["captions"]]
    raw = np.broadcast_to(np.uint8(0), (H, W, 3))
    for s in plan["scenes"]:
        safe.scene(s)
        actor = blocking.Cast(s)
        readers = {}
        first, end = round(s["at"] * fps), round(s["end"] * fps)
        if measure:
            report, pose = measure(s, first, end)
        for i in range(first, end):
            stage = Stage(i / fps, dry=True)
            stage.guard = safe.Ruler(i / fps, report) if measure else safe.Guard(i / fps)
            if "focus" in s:
                stage.guard.protect(s["focus"])
            layers(stage, s, i, fps, raw, readers, cat)
            if measure:
                pose(stage, i)
            actor.paint(stage, raw, i / fps)
            subtitle(stage, s, i, fps, plan, on)
    return safe.BOX


def frames(
    p,
    plan,
    cat,
    seq,
    total,
    folder,
    *,
    sample=None,
    indices=None,
    portraits=None,
    under=None,
    overlaps=None,
    placements=None,
    media=None,
):
    fps = plan["fps"]
    cur = None
    scene = None
    plate_out = None
    outgoing_type = ()
    plate = None
    readers = {}
    host = None
    captions = plan["captions"]
    on = [round(c[0] * fps) for c in captions]
    shots = plan["scenes"]
    ins = [round(x["at"] * fps) for x in shots]
    transitions = {i for i, s in zip(ins, shots) if s.get("transition", "cut") != "cut"}
    starts = [s["frame"] for s in seq]
    samples = {}
    descriptors = {} if portraits is None else portraits
    # Only original director code in this per-episode file may extend the renderer.
    from .techniques import extension, beats

    plugin = (
        extension(p, "draw.py")
        if any(s.get("draw") or s.get("render") for s in shots)
        else {}
    )
    clock = beats(plan, cat, seq)

    def clear():
        for r in readers.values():
            if isinstance(r, Frames):
                r.close()
        readers.clear()

    try:
        for i in (
            indices
            if indices is not None
            else range(total)
            if sample is None
            else sorted(sample)
        ):
            t = i / fps
            cut = seq[bisect.bisect_right(starts, i) - 1]
            s = shots[bisect.bisect_right(ins, i) - 1]
            needs_source = (
                s["base"] != "stage"
                or blocking.cast_spec(s)["mode"] != "off"
                or "roi" in s
                or any("speaker" in row for row in s.get("layers", ()))
                or (s.get("draw") or s.get("render"))
                and s.get("uses_host", True)
            )
            if needs_source and cur is not cut:
                if host:
                    host.close()
                host = Frames(
                    cat[cut["src"]],
                    cut["start"],
                    fps,
                    cut.get("fit", "fill"),
                    cut.get("motion") == "flow" and cut["src"] != "host",
                    cut.get("anchor", 0.5),
                    frames=cut["frames"],
                    start_frame=i - cut["frame"],
                )
                cur = cut
            raw = host.read(i - cur["frame"]) if needs_source else None
            if s is not scene:
                plate = plate_out
                prior_type = outgoing_type
                clear()
                scene = s
                safe.scene(s, preview=sample is not None)
                director, actor = blocking.Track(s), blocking.Cast(s)
                first = round(s["at"] * fps)
                end = round(s["end"] * fps)
                trans = (
                    round(s.get("duration", 0.18) * fps)
                    if s.get("transition", "cut") != "cut" and first
                    else 0
                )
                if trans > end - first:
                    raise ValueError("转场超过镜头长度")
                # An unobstructed face can still be checked inside a layered shot.
                overlay = s.get("layers") or s.get("draw") or s.get("render")
                if s["base"] == "host" and (not overlay or "roi" in s):
                    samples.update(
                        {
                            min(
                                end - 1, first + trans + int((end - first - trans) * u)
                            ): s.get("roi", [108, 275, 972, 1190])
                            for u in (0.18, 0.38, 0.65, 0.89)
                            if first + trans < end
                        }
                    )
            stage = Stage(t)
            if (
                placements is not None
                and raw is not None
                and i % max(1, round(fps / 4)) == 0
            ):

                def record(img, x, y, w, h, r, z, a):
                    if a >= 0.2 and np.shares_memory(raw, img):
                        if cut["src"] != "host":
                            src = cat[cut["src"]]
                            stage.media.add("spatial" if src.get("rig") else src["kind"])
                            return
                        stage.media.add("host")
                        shape = (
                            "circle"
                            if min(w, h) * 0.47 <= r and abs(w - h) < 3
                            else ("close" if z > 1.08 else "full")
                            if w >= 1079 and h >= 1919
                            else "split"
                            if h > 1.2 * w
                            else "inset"
                        )
                        placements.setdefault(i, []).append(
                            [shape, *[round(float(v), 1) for v in (x, y, w, h, a)]]
                        )

                stage.observer = record
            if s["base"] == "stage":
                bg = s.get("bg", 0)
                if isinstance(bg, str):
                    stage.rect(540, 960, W, H, bg)
                else:
                    stage.bg(bg)
            else:
                stage.p(raw, dyn=True)
            guard = stage.guard = safe.Guard(t)
            if "focus" in s:
                guard.protect(s["focus"])
            layers(stage, s, i, fps, raw, readers, cat)
            if s.get("draw") or s.get("render"):
                original = raw.view() if raw is not None else None
                if original is not None:
                    original.flags.writeable = False
                ctx = draw_context(p, plan, s, folder, clock, stage, cat, i, first, end,
                                   trans, original, plate)
                guard.kind = "自绘主体"
                if s.get("draw"):
                    plugin[s["draw"]](stage, ctx)
                if under is not None and i in under and s.get("render"):
                    # Capture before the final custom pass. Never run a stateful plugin twice.
                    under[i] = stage.finish(lettering=False)
                if s.get("render"):
                    pixels = plugin[s["render"]](stage.finish(), ctx)
                    if (
                        not isinstance(pixels, np.ndarray)
                        or pixels.shape != (H, W, 3)
                        or pixels.dtype != np.uint8
                    ):
                        raise ValueError("render 应返回本帧 1080×1920 BGR uint8")
                    observer, submitted = stage.observer, stage.media
                    stage = Stage(t)
                    stage.observer = observer
                    stage.media = submitted | {"custom"}
                    stage.p(np.ascontiguousarray(pixels), dyn=True)
            stage.guard = guard
            if s.get("lighting") is not None:
                blocking.Lens(director, t).light(stage, **s["lighting"])
            actor.paint(stage, raw, t)
            if media is not None and i % max(1, round(fps / 4)) == 0:
                # Subtitles and transition plates are separate from authored layers.
                media[i] = sorted(stage.media)
            if under is not None and i in under and under[i] is None:
                under[i] = stage.finish(lettering=False)
            stage.guard = None
            if i - first < trans and s.get("transition") != "custom":
                transition(
                    stage,
                    plate,
                    s["transition"],
                    (i - first + 1) / trans,
                    plan["accent"],
                )
            # Titles baked into the outgoing image survive even without its subtitles.
            split = len(guard.type_boxes)
            if i + 1 == end and end in transitions:
                plate_out = stage.finish()
                outgoing_type = tuple(guard.type_boxes)
            stage.guard = guard
            subtitle(stage, s, i, fps, plan, on)
            if overlaps is not None:
                risk = guard.caption_risk(split, prior_type if i - first + 1 < trans else ())
                if risk:
                    overlaps[i] = risk
            last = stage.finish()
            if sample is None and i in samples:
                x, y, r, z = samples[i]
                if not 0 <= x < r <= W or not 0 <= y < z <= H:
                    raise ValueError("无效人像对照范围")
                if not imwrite(str(folder / f"before-{i}.png"), raw[y:z, x:r]):
                    raise IOError("人像比对写入失败")
                descriptors[str(i)] = [x, y, r, z]
            yield last
    finally:
        clear()
        if host:
            host.close()
    if sample is None and portraits is None:
        save(folder / "portraits.json", descriptors)


def encoder(fps, dest):
    return ff(
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        "1080x1920",
        "-r",
        fps,
        "-i",
        "-",
        "-an",
        "-filter_threads",
        2,
        "-vf",
        safe.OUTPUT,
        "-c:v",
        "libx264",
        "-crf",
        "18.6",
        "-maxrate",
        "14M",
        "-bufsize",
        "20M",
        "-threads",
        6,
        "-preset",
        "fast",
        "-profile:v",
        "high",
        "-level:v",
        "4.2",
        "-x264-params",
        f"keyint={2 * fps}:min-keyint=12:ref=3:aq-mode=3:aq-strength=0.89:bframes=3",
        "-video_track_timescale",
        fps * 1000,
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        dest,
    )


def picture(p, plan, cat, seq, total, folder):
    import zlib

    # The raw fingerprint catches a changed glyph or hue in a low-contrast shot.
    # It never substitutes for decoding the movie or the SHA-256 delivery seal.
    marks = []
    fps = plan["fps"]
    dest = folder / "picture.mp4"
    args = encoder(fps, dest)
    proc = sp.Popen(args, stdin=sp.PIPE)
    try:
        for j, frame in enumerate(frames(p, plan, cat, seq, total, folder), 1):
            marks.append(zlib.crc32(memoryview(frame)))
            proc.stdin.write(memoryview(frame))
            if j % (fps * 10) == 0:
                print(j, "/", total, flush=True)
    finally:
        proc.stdin.close()
        rc = proc.wait()
    if rc:
        raise RuntimeError(f"视频编码失败 {rc}")
    save(folder / "render-crc.json", marks)


def pack(plan, folder):
    text = ";FFMETADATA1\n"
    for s in plan["scenes"]:
        nm = "".join(
            "\\" + c if c in "\\;#=" else " " if c == "\n" else c for c in s["beat"]
        )
        text += f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={round(s['at'] * 1000)}\nEND={round(s['end'] * 1000)}\ntitle={nm}\n"
    write(folder / "chapter.ffmeta", text)
    write(
        folder / "captions.srt",
        "\ufeff"
        + "".join(
            f"{i}\n{clock(a, ',')} --> {clock(b, ',')}\n{msg.replace('|', '')}\n\n"
            for i, (a, b, msg, *_) in enumerate(plan["captions"], 1)
        ),
    )
    run(
        *ff(
            "-i",
            folder / "picture.mp4",
            "-i",
            folder / "mix.wav",
            "-f",
            "ffmetadata",
            "-i",
            folder / "chapter.ffmeta",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map_metadata",
            "2",
            "-map_chapters",
            "2",
            "-c:v",
            "copy",
            "-aspect:v",
            "9:16",
            "-c:a",
            "aac",
            "-b:a",
            "224k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            folder / "film.mp4",
        )
    )


def handles(plan, wanted):
    """Include outgoing frames when an excerpt starts mid-transition."""
    fps, shots = plan["fps"], plan["scenes"]
    starts = [round(s["at"] * fps) for s in shots]
    all_frames = set(wanted)
    for frame in wanted:
        i = bisect.bisect_right(starts, frame) - 1
        while (
            i > 0
            and shots[i].get("transition", "cut") != "cut"
            and frame - starts[i] < round(shots[i].get("duration", 0.18) * fps)
        ):
            frame = starts[i] - 1
            all_frames.add(frame)
            i -= 1
    return all_frames


def proof(p, times, *, beats=False):
    """Render director-selected instants on the real stage, including transition plates."""
    import uuid
    from .project import validate

    plan, cat, seq, total = validate(p, preview=True)
    fps = plan["fps"]
    shots = plan["scenes"]
    wanted = (
        {round(t * fps) for t in times}
        if times
        else {
            min(round(s["end"] * fps) - 1, round((s["at"] + s["end"]) * 0.5 * fps))
            for s in shots
        }
    )
    if beats:
        from .direction import review_map

        anchors = review_map(plan, cat, seq)["proof"]
        wanted = {round(t * fps) for t in times} | {row["frame"] for row in anchors}
    if not wanted or min(wanted) < 0 or max(wanted) >= total:
        raise ValueError("请给出成片内的取样秒数")
    all_frames = handles(plan, wanted)
    folder = p / "proof" / uuid.uuid4().hex[:12]
    folder.mkdir(parents=True)
    save(
        folder / "samples.json",
        dict(requested=sorted(wanted), with_handles=sorted(all_frames), fps=fps),
    )
    for frame, img in zip(
        sorted(all_frames),
        frames(p, plan, cat, seq, total, folder, sample=all_frames),
        strict=True,
    ):
        if frame in wanted and not imwrite(str(folder / f"{frame:08d}.png"), img):
            raise IOError("试帧保存失败")
    return folder
