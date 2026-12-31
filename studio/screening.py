"""Local, round-based editorial review. Technical success never grants release."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
from . import compass, contrast, light
from .project import checked, timeline
from .runtime import load, save, digest, signature
from .narrative import trace_story

ROLES = ("viewer", "director")  # read-only 2.x signatures

LEDGER = "analysis/screening.json"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def actor():
    # A local guard against inadvertent self-approval, not remote attestation.
    who = os.environ.get("CODEX_THREAD_ID", "").strip()
    require(who, "审片须使用可区分的独立 Codex 会话")
    return hashlib.sha256(who.encode()).hexdigest()


def lock(p):
    return compass.locked(p / "analysis/screening.lock")


def state(p):
    if not (p / LEDGER).is_file():
        raise ValueError("先分析原声，在 edit.json 填写 story，再运行 anchor")
    s = load(p / LEDGER)
    require(s["episode"] == p.name, "审片工程不符")
    return s


def original(p):
    folder = p / "analysis/host"
    if (folder / "audio").exists():  # 7.x signed projects
        clips = sorted((folder / "audio").glob("*.mp3"))
        require(clips, "旧工程原声片段缺失")
        return signature([folder / "listen.txt", *clips])
    return signature([folder / name for name in ("raw.wav", "listen.txt", "asr.json", "breaths.json")])


def anchor(p):
    p, _ = checked(p)
    with lock(p):
        plan = load(p / "edit.json")
        basis = compass.compass(plan.get("profile", "mixed"))
        if (p / LEDGER).exists():
            return basis
        sources = load(p / "sources.json")
        seq, _ = timeline(plan, sources)
        require(trace_story(plan, sources, seq), "先给不可丢失的原声标记 story")
        constraints = plan.get("constraints", [])
        require(
            isinstance(constraints, list)
            and all(isinstance(x, str) and x.strip() for x in constraints),
            "constraints 只写本期明确表达要求",
        )
        save(
            p / LEDGER,
            dict(
                episode=p.name,
                owner=actor(),
                basis={"mode": basis["mode"]},
                story=plan["story"],
                constraints=constraints,
                host=sources["host"]["sha256"],
                original=original(p),
                rounds=[],
            ),
        )
        return basis


def moment(row, lo, hi):
    t = row.get("at") if isinstance(row, dict) else None
    require(
        type(t) in (int, float) and lo <= t < hi,
        f"请在 {lo:g} 至 {hi:g} 秒内给出实际时间点",
    )


def detail(value):
    require(
        isinstance(value, str) and bool(value.strip()),
        "请写出可定位的具体观察与影响",
    )


def stamp(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def signed(role, r, seat):
    if "delta" in r:
        return stamp(
            [
                role,
                r["seal"],
                r["delta"],
                r["repairs"],
                r["pending"],
                seat["actor"],
                seat["focus"],
                seat["final"],
            ]
        )
    parts = [role, r["seal"], seat["actor"], seat["cold"]]
    if r.get("protocol") == 2:
        parts.extend([r["repairs"], seat["source"], seat["absent"], seat["cross"]])
    return stamp(parts + [seat["final"]])


def issues(r):
    if r.get("protocol") == 3:
        return light.issues(r)
    require(
        all("final" in r["roles"].get(k, {}) for k in ROLES),
        "两位审片人都须完成初看与复核",
    )
    found = {}
    for i, item in enumerate(r.get("carry_veto", [])):
        found[f'{r["revision"]}/retired/{item["axis"]}/{i+1}'] = item
    for role in ROLES:
        seat = r["roles"][role]
        form = seat["final"]
        require(
            seat["receipt"] == signed(role, r, seat),
            "回执与原审片意见不符",
        )
        if r.get("protocol") == 2 and "delta" not in r:
            for item in contrast.findings(seat, r["first"]):
                found[f'{r["revision"]}/{role}/{item["axis"]}/{len(found)+1}'] = item
        for group in ("tests", "followups"):
            for key, item in form[group].items():
                if item["decision"] != "pass":
                    axis = key if group == "tests" else r["pending"][key]["axis"]
                    tag = f'{r["revision"]}/{role}/{axis}'
                    # A re-opened problem and a new finding on the same axis
                    # must both survive. Do not grow identifiers recursively.
                    problem = dict(axis=axis, **item)
                    if group == "followups" and "source" in r["pending"][key]:
                        problem["source"] = r["pending"][key]["source"]
                    found[f"{tag}/{len(found)+1}"] = problem
    return found


def history(s):
    """Replay the veto chain before accepting another cut or handing off files."""
    pending = {}
    used = {s["owner"], *s.get("retired", []), *(r["author"] for r in s["rounds"])}
    previous = None
    for r in s["rounds"]:
        if "delta" in r:
            require(
                previous
                and pending
                and r["delta"]["base"] == previous["revision"]
                and r["delta"]["parent"] == previous["seal"],
                "局部复核的前一版不符",
            )
        require(
            r["pending"] == pending
            and r["first"] == (not pending)
            and r["repairs"].keys() == pending.keys(),
            "返工清单与上一轮不符",
        )
        if r.get("protocol") == 3:
            pending = light.history(r, previous, used)
            previous = r
            continue
        pending = issues(r)
        for role, seat in r["roles"].items():
            same = "delta" in r and seat["actor"] == previous["roles"][role]["actor"]
            require(same or seat["actor"] not in used, "审片身份重复")
            used.add(seat["actor"])
        previous = r
    return pending


def preflight(p, plan, seq, total):
    s = state(p)
    who = actor()
    require(
        who not in light.reviewers(s),
        "审片人不得接管制作",
    )
    cat = load(p / "sources.json")
    require(
        cat["host"]["sha256"] == s["host"] and original(p) == s["original"],
        "锁定的主口播或试听资料改变",
    )
    require(
        set(s.get("constraints", [])) <= set(plan.get("constraints", [])),
        "本期明确要求有遗漏",
    )
    for group in (s["story"], plan.get("story")):
        rows = trace_story(dict(plan, story=group), cat, seq)
        missed = [(g["label"], g["missing"]) for g in rows if g["missing"]]
        require(rows and not missed, f"恢复原声锚点后再构建 {missed}")
    pending = history(s)
    contrast.protect_repairs(
        s["rounds"], pending, seq, plan["fps"], cat["host"]["duration"]
    )
    repairs = plan.get("repairs", {})
    require(
        isinstance(repairs, dict) and repairs.keys() == pending.keys(),
        "请按 verdict 全部问题编号逐条填写本轮 repairs",
    )
    seconds = total / plan["fps"]
    for key, item in repairs.items():
        moment(item, 0, seconds)
        detail(item.get("change"))
        contrast.check_repair(
            pending[key], item, seq, plan["fps"], cat["host"]["duration"]
        )
    return s, dict(
        protocol=3,
        author=who,
        pending=pending,
        repairs=repairs,
        duration=seconds,
        first=not pending,
        roles={},
    )


def streams(f):
    # Hash encoded packets only. Repackaging and changing container tags don't count.
    result = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            f / "film.mp4",
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-",
        ],
        text=True,
    )
    rows = result.strip().splitlines()
    require(len(rows) == 2 and ",v," in rows[0] and ",a," in rows[1], "音画流校验失败")
    return rows


def evidence(f):
    return signature(
        [
            f / (name + ".json")
            for name in (
                "verified",
                "direction",
                "edit",
                "mapped",
                "craft",
                "qc",
                "sources",
            )
        ]
        + sorted((f / "listen").glob("*.mp3"))
        + sorted((f / "neutral").glob("*"))
        + sorted((f / "overview").glob("*"))
    )


def register(p, f, s, r):

    hashes = streams(f)
    require(
        not any(prev["streams"] == hashes for prev in s["rounds"]),
        "音画流与已审版本完全相同，不能仅换包装或回退旧片",
    )
    return light.register(p, f, s, r, hashes)


def current(p, f, s):
    require(
        s["rounds"]
        and f == p / "builds" / s["rounds"][-1]["revision"]
        and f.resolve() == f,
        "仅可审查或交付本期最新登记的候选片",
    )
    r = s["rounds"][-1]
    require(
        evidence(f) == r["seal"]
        and original(p) == s["original"]
        and digest(f / "film.mp4") == r["film"],
        "影片、审片证据或原声已改变",
    )
    return r


def public(r):
    if r.get("protocol") == 3:
        return light.public(r)
    if not all("final" in r["roles"].get(role, {}) for role in ROLES):
        return dict(stage="review", mode="legacy", command="upgrade-review")
    found = issues(r)
    return dict(
        stage="rework" if found else "clear",
        issues=found,
        repairs={k: dict(at=None, change="") for k in found},
    )


def authorize(p, f):
    s = state(p)
    r = current(p, f, s)
    if r.get("protocol") == 3:
        light.ensure(f, r)
    require(
        r.get("protocol") in (2, 3), "旧版复核没有原声提名，保留旧交付，续剪后重新构建"
    )
    require(
        not history(s),
        "审片尚未通过，请按 verdict 返工并检查改动",
    )
    require(
        actor() not in light.reviewers(s),
        "审片人不得签发交付",
    )
    return s


def observe(p, rev, feedback=None, mode=None, methods=None):
    p, _ = checked(p)
    require(Path(rev).name == rev and rev not in ("", ".."), "请使用本期交付编号")
    f = p / "builds" / rev
    require(f.resolve() == f and (f / "released.json").is_file(), "仅据已交付版本校准")
    verified = load(f / "verified.json")
    require(
        verified["episode"] == p.name and verified["revision"] == rev, "交付归属错误"
    )
    released = load(f / "released.json")
    require(
        digest(f / "film.mp4") == verified["artifacts"]["film.mp4"],
        "交付对应的成片已改变",
    )
    return compass.learn(
        p, mode or released.get("profile", "mixed"), feedback, methods
    )


def receipt(s):
    r = s["rounds"][-1]
    result = dict(
        profile=s["basis"]["mode"],
        strengths=(
            [s["rounds"][-1]["review"]["best"]]
            if s["rounds"][-1].get("protocol") == 3
            else sorted(
                {seat["final"]["best"] for seat in s["rounds"][-1]["roles"].values()}
            )
        ),
        rounds=len(s["rounds"]),
        focus=sorted(
            {
                q["axis"]
                for r in s["rounds"]
                for q in issues(r).values()
                if q["decision"] == "revise"
            }
        ),
        screening=s["rounds"][-1]["seal"],
    )
    if r.get("finish"):
        review = r.get("producer", {}).get("review", r["review"])
        coverage = review["coverage"]
        result["coverage"] = dict(view=coverage["view"], audio=coverage["audio"],
                                  spans=len(coverage["spans"]), seconds=r["duration"])
    return result


def run_review(folder, role=None, data=None):
    f = Path(folder).absolute()
    p, _ = checked(f.parent.parent)
    with lock(p):
        s = state(p)
        r = current(p, f, s)
        if role is None:
            return public(r)
        require(r.get("protocol") == 3, "2.x 记录只读，未完候选用 upgrade-review")
        return light.review(f, s, r, actor(), role, data)


def review_scope(folder):
    f = Path(folder).resolve(strict=True)
    p, _ = checked(f.parent.parent)
    require(f.parent == p / "builds", "只检查本期已登记的成片")
    r = next((r for r in state(p)["rounds"] if r["revision"] == f.name), None)
    require(
        r is not None
        and evidence(f) == r["seal"]
        and digest(f / "film.mp4") == r["film"],
        "版本或材料不一致",
    )
    if r.get("protocol") == 3:
        light.ensure(f, r)
        return dict(mode=r["mode"], **r["counts"])
    return dict(mode="legacy", windows=r.get("delta", {}).get("windows", []))
