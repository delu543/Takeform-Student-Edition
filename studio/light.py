"""Independent first review, then a producer's complete pass before handoff."""

from pathlib import Path
import shutil
import time
import uuid
from . import brief, compass, contrast, craft, inspection
from .runtime import digest, load, save, signature
from . import screening as gate


def side(f, r):
    return f / r.get("audit_dir", ".")


def seal(dest):
    return signature(
        [
            dest / name
            for name in (
                "qc.json",
                "layout.json",
                "audio-hashes.json",
                "trace.npy",
                "craft.json",
                "portraits-score.json",
                "sync.json",
                "levels.txt",
            )
        ]
        + list(dest.glob("render-crc.json"))
        + list(dest.glob("overview.jpg"))
        + list(dest.glob("art.json"))
        + list(dest.glob("attention.json"))
        + list(dest.glob("placements.json"))
        + list(dest.glob("media.json"))
        + sorted((dest / "brief").glob("*"))
        + sorted((dest / "acceptance").glob("*.jpg"))
    )


def proof(r):
    return gate.stamp({k: v for k, v in r.items() if k not in ("receipt", "submitted")})


def issues(r):
    gate.require(
        "review" in r and r.get("receipt") == proof(r), "本版尚未审完或回执已改变"
    )
    found = {}
    rows = r.get("carry_veto", []) + r["review"]["issues"]
    if "producer" in r:
        gate.require(independent(r) and not rows and r["producer"]["by"] != r["by"],
                     "制作者不得覆盖独立审片意见")
        rows += r["producer"]["review"]["issues"]
    for i, row in enumerate(rows):
        found[f"{r['revision']}/check/{row['axis']}/{i + 1}"] = row
    return found


def public(r):
    if "review" not in r or needs_producer(r):
        return dict(stage="review", mode=r["mode"], role=role(r), **r["counts"])
    pending = issues(r)
    return dict(
        stage="rework" if pending else "clear",
        mode=r["mode"],
        issues=pending,
        repairs={k: dict(at=None, change="") for k in pending},
    )


def role(r):
    if needs_producer(r):
        return "producer" if r["mode"] == "first" else "editor"
    return "critic" if independent(r) else "editor"


def independent(r):
    return r.get("mode") == "first" or r.get("fresh", False)


def reopen(previous, before, after):
    """A rejected first cut or a changed argument cannot be self-cleared."""
    if not previous.get("finish") or issues(previous):
        return True

    def order(sequence):
        return [(c["src"], c["start"], c["stop"], c["frames"], c.get("dialogue"))
                for c in sequence]

    return order(before) != order(after)


def needs_producer(r):
    return (r.get("finish") and independent(r) and "review" in r
            and not issues(r) and "producer" not in r)


def history(r, previous, used):
    gate.require(
        r["mode"] == ("edit" if previous else "first")
        and r["parent"] == (previous["seal"] if previous else None),
        "审片范围不符",
    )
    pending = issues(r)
    gate.require(not needs_producer(r), "制作者尚未完成全片复核")
    if independent(r):
        gate.require(r["by"] not in used, "初版必须独立检查")
        used.add(r["by"])
    else:
        gate.require(
            r["by"] not in {v["actor"] for v in r["roles"].values()}, "身份冲突"
        )
    return pending


def ensure(f, r):
    if "legacy" in r:
        gate.require(
            digest(side(f, r) / "legacy.json") == r["legacy"], "迁移前的记录已改变"
        )
    gate.require(seal(side(f, r)) == r["media_seal"], "验片结果或样片已改变")
    card = load(side(f, r) / "brief/manifest.json")
    gate.require(("finish" in card) == bool(r.get("finish")), "全片复核记录与本轮不符")
    if r.get("finish"):
        gate.require(card.get("fresh", False) == r.get("fresh", False),
                     "独立复核范围与封存版本不符")


def register(p, f, s, r, hashes, dest=None):
    dest = dest or f
    start = time.monotonic()
    prev = prior = None
    if s["rounds"]:
        last = s["rounds"][-1]
        prev = p / "builds" / last["revision"]
        prior = side(prev, last)
        gate.require(
            prev.resolve() == prev
            and gate.evidence(prev) == last["seal"]
            and digest(prev / "film.mp4") == last["film"],
            "对照版本与基准不符",
        )
        if last.get("protocol") == 3:
            ensure(prev, last)
    # Legacy builds have immutable craft.json. New audits go to a separate folder.
    plan = load(f / "edit.json")
    save(
        dest / "craft.json",
        dict(
            **craft.sound(f),
            **load(dest / "layout.json"),
            manual_type=list(craft.lettering(plan)),
        ),
    )
    result = brief.build(f, dest, r["repairs"], prev, prior)
    fresh = bool(prev and reopen(last, load(prev / "mapped.json")["sequence"],
                                 load(f / "mapped.json")["sequence"]))
    if fresh:
        save(dest / "brief/manifest.json", dict(result, fresh=True))
    qc = load(dest / "qc.json")
    counts = dict(
        boards=result["boards"],
        frames=result["frames"],
        listen_s=round(sum(b - a for a, b in result["audio"]), 2),
        exceptions=result["exceptions"],
    )
    r.update(
        protocol=3,
        finish=True,
        fresh=fresh,
        revision=f.name,
        film=qc["sha256"],
        streams=hashes,
        mode=result["mode"],
        parent=s["rounds"][-1]["seal"] if prev else None,
        counts=counts,
        media_seal=seal(dest),
        seal=gate.evidence(f),
        verify_s=qc["seconds"],
        samples_s=round(time.monotonic() - start, 3),
        ready=time.time(),
    )
    s["rounds"].append(r)
    save(p / gate.LEDGER, s)
    return public(r)


def review_workspace(f, folder, ticket, *, prepare):
    """A private working copy per ticket. Extra frames never enter the sealed pack."""
    work = f / ("screen-" + ticket[:24])
    if prepare:
        work.mkdir(exist_ok=True, mode=0o700)
    gate.require(work.is_dir() and not work.is_symlink(), "请先用 screen 获取本次审片目录")
    for source in folder.iterdir():
        target = work / source.name
        gate.require(not target.is_symlink(), "审片材料不能是符号链接")
        if prepare and not target.exists():
            with source.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        gate.require(
            target.is_file() and digest(target) == digest(source),
            f"工作副本已改变，请核对 {source.name} 与封存材料",
        )
    return work


def review(f, s, r, who, request, data):
    gate.require(request == role(r) and ("review" not in r or needs_producer(r)),
                 "角色不符或意见已封存")
    ensure(f, r)
    if request == "critic":
        gate.require(
            who not in (s["owner"], r["author"]) and who not in reviewers(s)
            and all(who != v["author"] for v in s["rounds"]),
            "首版只能由独立会话审片",
        )
    else:
        blocked = reviewers(s)
        gate.require(who not in blocked, "改版由制作者本地确认，勿派复审")
    folder = side(f, r) / "brief"
    card = load(folder / "manifest.json")
    parts = [who, r["media_seal"], r["seal"], r["revision"]]
    if r.get("finish"):
        parts.append(request)
    ticket = gate.stamp(parts)
    form = dict(
        ticket=ticket,
        at=None,
        evidence="",
        best="",
        exceptions={k: "" for k in card["exceptions"]},
        issues=[],
    )
    compare = card.get("comparisons", {})
    if r.get("finish"):
        form.update(inspection.form(r["duration"], card["finish"]["flags"]))
    if compare:
        form["observations"] = {k: dict(at=None, evidence="") for k in compare}
    if data is None:
        work = review_workspace(f, folder, ticket, prepare=True)
        pack = dict(
            comparisons=compare,
            role=request,
            seconds=r["duration"],
            folder=str(work),
            scratch=str(work),
            opinion=str(work / "opinion.json"),
            movie=str(f / "film.mp4"),
            boards=sorted(x.name for x in folder.glob("*.jpg")),
            listen={f"sound-{i}.wav": w for i, w in enumerate(card["audio"])},
            exceptions=card["exceptions"],
            cues=card["cues"],
            form=form,
        )
        if card["audio"]:
            pack["sound_review"] = ("先听作者的态度、叙事分量和转折。用听到的具体一句说明配乐或留白"
                                    "怎样改变了判断和呼吸。复听弱字、剪口、音量突变和尾音，失配记入 sound 问题。")
        if r.get("finish"):
            pack["finish"] = dict(
                report=str(work / "inspection.json"), questions=inspection.QUESTIONS,
                flags=card["finish"]["flags"], project=str(f.parent.parent),
                guide="按范围原速通听并看画面。可用 reel 补看，实际复核后逐项写出具体影响。"
            )
        if request != "editor":
            pack["constraints"] = load(f / "edit.json").get(
                "constraints", s.get("constraints", [])
            )

        else:
            pack["changes"] = brief.spread(card["changed"], 8)
            pack["repairs"] = brief.spread([v["at"] for v in r["repairs"].values()], 8)
        return pack
    gate.require(
        isinstance(data, dict)
        and data.keys() == form.keys()
        and data["ticket"] == ticket,
        "回执与版本或会话不符",
    )
    review_workspace(f, folder, ticket, prepare=False)
    if compare:
        from .spotlight import check

        check(compare, data["observations"])
    gate.moment(data, 0, r["duration"])
    gate.detail(data["evidence"])
    gate.require(
        data["best"] in compass.AXES and isinstance(data["issues"], list),
        "审片字段不完整",
    )
    gate.require(
        isinstance(data["exceptions"], dict)
        and data["exceptions"].keys() == form["exceptions"].keys(),
        "逐类说明新增异常",
    )
    for text in data["exceptions"].values():
        gate.detail(text)
    if request == "editor":
        gate.require(
            any(
                a - 0.51 <= data["at"] <= b + 0.51
                for a, b in card["changed"] + card["audio"]
            ),
            "观察须落在本次变更或衔接处",
        )
    for row in data["issues"]:
        gate.moment(row, 0, r["duration"])
        gate.require(
            row.get("axis") in compass.AXES
            and set(row) - {"source"} == {"axis", "at", "evidence", "change"},
            "问题字段不符",
        )
        if "source" in row:
            gate.moment(
                dict(at=row["source"]), 0, load(f / "sources.json")["host"]["duration"]
            )
        gate.detail(row["evidence"])
        gate.detail(row["change"])
        row["decision"] = "revise"
    if r.get("finish") and not data["issues"]:
        inspection.check(data, r["duration"], card["finish"]["flags"])
    if needs_producer(r):
        r["producer"] = dict(review=data, by=who, submitted=time.time())
    else:
        r.update(review=data, by=who, submitted=time.time())
    r["receipt"] = proof(r)
    save(f.parent.parent / gate.LEDGER, s)
    return dict(submitted=request, **public(r))


def reviewers(s):
    return (
        {v["actor"] for r in s["rounds"] for v in r["roles"].values()}
        | {r["by"] for r in s["rounds"] if independent(r) and "by" in r}
        | set(s.get("retired", []))
    )


def upgrade(folder):
    """Continue a pending legacy edit, without faking a second signature or changing any file of the old round."""
    from .quality import audit

    f = Path(folder).absolute()
    p, _ = gate.checked(f.parent.parent)
    with gate.lock(p):
        s = gate.state(p)
        old = gate.current(p, f, s)
        gate.require(gate.actor() in {old["author"], s["owner"]}, "仅制作者能切换")
        gate.require(
            old.get("protocol") == 2
            and gate.public(old)["stage"] == "review"
            and not (f / "released.json").exists(),
            "仅迁移未完成的旧候选",
        )
        s["rounds"].pop()
        gate.require(gate.history(s) == old["pending"], "原有返工链不符")
        carry = list(old.get("carry_veto", []))
        for name, v in old["roles"].items():
            if "cross" in v:
                carry.extend(contrast.findings(v, old["first"]))
            elif "source" in v:
                missing = contrast.compare(
                    load(f / "mapped.json")["sequence"],
                    load(f / "edit.json")["fps"],
                    load(f / "sources.json")["host"]["duration"],
                    v["source"]["picks"],
                    v["source"]["echo"],
                )["absent"]
                picks = contrast.nominees(v["source"]["picks"], v["source"]["echo"])
                for k in missing:
                    carry.append(
                        dict(
                            axis="story",
                            source=picks[k]["at"],
                            decision="refine",
                            evidence=picks[k]["evidence"],
                            change="核对已提名但未保留的原声",
                        )
                    )
            if "final" in v:
                gate.require(
                    v["receipt"] == gate.signed(name, old, v), "旧意见校验失败"
                )
                for group in ("tests", "followups"):
                    for key, issue in v["final"][group].items():
                        if issue["decision"] != "pass":
                            prior = (
                                old["pending"].get(key, {})
                                if group == "followups"
                                else {}
                            )
                            carry.append(
                                {**prior, **issue, "axis": prior.get("axis", key)}
                            )
        # Retain the old ledger entry intact alongside new evidence. No signoff by proxy.
        r = {k: old[k] for k in ("author", "pending", "repairs", "duration", "first")}
        dest = f / ("audit-" + uuid.uuid4().hex[:10])
        dest.mkdir()
        save(dest / "legacy.json", old)
        r.update(
            roles={},
            carry_veto=carry,
            audit_dir=dest.name,
            legacy=digest(dest / "legacy.json"),
        )
        seen = reviewers(s)
        s.setdefault("retired", []).extend(
            v["actor"] for v in old["roles"].values() if v["actor"] not in seen
        )
        audit(
            f,
            load(f / "edit.json"),
            load(f / "mapped.json")["sequence"],
            load(f / "qc.json")["video"]["frames"],
            dest,
        )
        return register(p, f, s, r, old["streams"], dest)
