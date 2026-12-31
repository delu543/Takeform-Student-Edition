"""Keep automated checks distinct from the director's picture and sound review."""

import base64, json, re, shutil, time, uuid
from pathlib import Path
from html import escape
from . import screening, safe, pitch, splices
from .project import checked, remap, validate
from .runtime import ROOT, code_id, clock, digest, save, load, read, write, signature

REVIEWS = ["words", "mute", "listen", "pause", "portrait", "sources", "exceptions"]


def uri(p):
    mime = "png" if p.suffix == ".png" else "jpeg"
    return "data:image/" + mime + ";base64," + base64.b64encode(p.read_bytes()).decode()


def guide(f, plan, cat):
    from PIL import Image

    shots = plan["scenes"]
    brief = plan["brief"]
    fps = plan["fps"]
    show = plan.get("title") or brief["thesis"] or shots[0]["beat"]
    credits = "\n".join(
        dict.fromkeys(
            f"{m['credit']}  ·  {m['rights']}" + ("  " + m["url"] if m["url"] else "")
            for m in cat.values()
        )
    )
    used = load(f / "master.json").get("sample_credits", [])
    credits = "\n".join([credits, *used])
    write(f / "sources.txt", credits + "\n")
    rows = []
    nav = []
    anchors = sorted(
        set(
            round(i * (len(shots) - 1) / min(5, max(1, len(shots) - 1)))
            for i in range(min(6, len(shots)))
        )
    )
    for i, s in enumerate(shots):
        at = s["at"]
        end = s["end"]
        name = escape(s["beat"])
        if i in anchors:
            nav.append(f'<button data-cue="{at}">{escape(s["beat"][:7])}</button>')
        soundtrack = (
            " · ".join(
                [
                    s.get("sound", ""),
                    *[
                        cat[x["src"]]["credit"]
                        + (" / " + x["why"] if x.get("why") else "")
                        for x in plan["music"] + plan["effects"]
                        if x["at"] < end and x["end"] > at
                    ],
                ]
            ).strip(" ·")
            or brief["sound"]
        )
        note = f"<p>{escape(s['why'])}</p>" if s.get("why") else ""
        audio = (
            f'<p class="sound"><em>声音</em>{escape(soundtrack)}</p>'
            if soundtrack
            else ""
        )
        rows.append(
            f"""<article id="q{i}" data-t="{at}"><button class="jump"><img src="{uri(f / "review" / f"scene{i}.jpg")}" alt=""><time>{clock(at)[3:-1]}<i> — {clock(end)[3:-1]}</i></time><b>{name}</b><span>▶</span></button>{note}{audio}</article>"""
        )
    proof = ""
    ratio = "1/1"
    pairs = load(f / "portraits.json")
    if pairs and plan.get("compare", True):
        i = next(iter(pairs))
        pic = f / f"before-{i}.png"
        with Image.open(pic) as z:
            ratio = f"{z.width}/{z.height}"
        proof = f"""<details id="proof"><summary>人像同帧对照　{clock(int(i) / fps)}</summary><p>左右拖动，比较同一时刻的原片和最终编码。</p><div class="ends"><span>原片</span><span>成片</span></div><div id="still"><img src="{uri(f / "after.png")}" alt="成片"><img src="{uri(pic)}" id="under" alt="原片"><div id="cutline"></div></div><input id="slice" aria-label="比较" type="range" value="50" min="0" max="100"></details>"""
    links = "".join(
        f'<a href="{escape(v["url"], quote=True)}" rel="noreferrer" target="_blank">{escape(v["credit"])}</a>'
        for v in cat.values()
        if v["url"].startswith(("https://", "http://"))
    )
    mapped = {
        "TITLE": escape(show),
        "GUIDES": json.dumps(safe.GUIDES, ensure_ascii=False),
        "MOBILE": json.dumps(
            load(f / "qc.json")["video"]["mobile"], ensure_ascii=False
        ).replace("<", r"\u003c"),
        "SEEK": "".join(nav),
        "PROOF": proof,
        "RATIO": ratio,
        "ROWS": "".join(rows),
        "LINKS": '<div class="links">' + links + "</div>",
        "STORY": "".join(
            "<p>" + escape(brief[k]) + "</p>"
            for k in ("thesis", "picture", "sound")
            if brief.get(k)
        ),
        "TIME": clock(shots[-1]["end"])[:-1],
        "FPS": str(fps),
        "CREDIT": escape(credits),
        "POSTER": uri(f / "review/scene0.jpg"),
    }
    write(
        f / "review.html",
        re.sub(
            r"%%([A-Z]+)%%", lambda m: mapped[m[1]], read(ROOT / "studio/viewer.html")
        ),
    )


def intent(p):
    return signature(
        [
            p / "edit.json",
            p / "episode.json",
            *([p / pitch.FILE] if (p / pitch.FILE).exists() else []),
            p / "sources.json",
            *sorted(
                x
                for x in (p / "scenes").rglob("*")
                if x.is_file() and "__pycache__" not in x.parts
            ),
        ]
    )


def build(p):
    p, owner = checked(p)
    pitch.require(p)
    if not (p / screening.LEDGER).exists():
        screening.anchor(p)
    with screening.lock(p):
        pitch.require(p)
        return _build(p, owner)


def _build(p, owner):
    fingerprint = intent(p)
    from .picture import preflight

    plan, cat, seq, total = validate(p)
    preflight(plan, cat)
    from . import motion, reuse, repertoire
    list(motion.requests(plan, cat))  # Validate any authored ROI before rendering.
    ledger, candidate = screening.preflight(p, plan, seq, total)
    revision = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    f = p / "builds" / revision
    f.mkdir()
    print(str(f), flush=True)
    from .direction import record

    record(f, plan, cat, seq, project=p)
    save(f / "edit.json", plan)
    save(f / "sources.json", cat)
    usage = reuse.inspect(p, candidate=f)
    repertoire.require_fresh(usage["music"])
    save(f / "reuse.json", usage)
    save(f / "mapped.json", load(remap(p)))
    for script in ("draw.py", "score.py"):
        source = p / "scenes" / script
        if source.is_file() and not source.is_symlink():
            shutil.copyfile(source, f / script)
    from .accelerate import produce
    from .picture import pack
    from .quality import audit

    stats = produce(p, plan, cat, seq, total, f)
    # Check actual mixer output, including cache hits, before creating review state.
    report_hash = splices.check_report(f)
    save(f / "timing.json", stats)
    pack(plan, f)
    audit(f, plan, seq, total)
    save(f / "motion.json", motion.audit(f, plan, cat))
    guide(f, plan, cat)
    if intent(p) != fingerprint:
        raise ValueError("渲染时工程已改变，请用新版本复核")
    save(
        f / "verified.json",
        dict(
            episode=owner["id"],
            revision=revision,
            engine=code_id(),
            input=fingerprint,
            artifacts={splices.REPORT: report_hash} | {
                x: digest(f / x)
                for x in [
                    "film.mp4",
                    "captions.srt",
                    "sources.txt",
                    "review.html",
                    "qc.json",
                ]
            },
        ),
    )
    report = screening.register(p, f, ledger, candidate)
    print("验片", report)
    return f


def check_cuts(p, folder, seal, validated=None):
    """Both release and the delivered shortcut must prove the actual report is clear."""
    splices.check_report(folder, seal)
    if splices.REPORT not in seal["artifacts"]:
        # Old reviews did not seal this file. Re-measure the current, validated
        # source instead of trusting an editable empty array or rewriting history.
        _, cat, seq, _ = validated or validate(p)
        splices.require_clear([r["alert"] for r in splices.inspect(seq, cat) if r["alert"]])


def release(p, revision):
    p, meta = checked(p)
    with screening.lock(p):
        return _release(p, meta, revision)


def _release(p, meta, revision):
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{6}", revision):
        raise ValueError("请传本期完整构建编号")
    f = p / "builds" / revision
    seal = load(f / "verified.json")
    if (
        f.resolve() != f
        or seal["episode"] != meta["id"]
        or seal["revision"] != revision
        or intent(p) != seal["input"]
    ):
        raise ValueError("工程、版本或剪辑决定已改变，请重建")
    check_cuts(p, f, seal, validate(p))  # Also verify the media behind the catalog.
    active = screening.state(p)["rounds"][-1]
    if active.get("protocol") == 3:
        review = active.get("review")
    else:
        review = load(f / "review.json")
        if any(
            not isinstance(review.get(k), str) or len(review[k].strip()) < 4
            for k in REVIEWS
        ):
            raise ValueError("逐项完成实际验片并记录到 review.json")
    for file in ["film.mp4", "captions.srt", "sources.txt", "review.html", "qc.json"]:
        if digest(f / file) != seal["artifacts"][file]:
            raise ValueError("交付文件与验片版本不同")
    receipt = screening.receipt(screening.authorize(p, f))
    if active.get("finish"):
        from . import repertoire

        repertoire.require_fresh(repertoire.inspect(p, load(f / "edit.json"), load(f / "sources.json")))
    out = Path(meta["workspace"]) / "outputs" / meta["id"] / revision
    if out.resolve() != out:
        raise ValueError("交付目录不允许越过符号链接")
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise FileExistsError(out)
    from .runtime import verify

    verify(
        f / "film.mp4"
    )  # j reuses a matching file-content receipt if already verified.
    # Copy only playback files. Never export the raw sound, full transcript or local file paths.
    tmp = f / ("handoff-" + uuid.uuid4().hex[:6])
    tmp.mkdir()
    for file in ("film.mp4", "captions.srt", "sources.txt", "review.html"):
        shutil.copyfile(f / file, tmp / file)
        if digest(tmp / file) != seal["artifacts"][file]:
            raise IOError("拷贝校验失败")
    # Media verification and the copy can take a while. Only make the
    # handoff visible if the same report is still present.
    splices.check_report(f, seal)
    tmp.rename(out)
    save(
        f / "released.json",
        dict(directory=str(out), review=review, **receipt),
    )
    return out
