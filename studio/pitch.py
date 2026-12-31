"""One recording, one director's idea. Only a subsequent reply can authorise it."""

import hashlib
import json
import secrets

from . import screening
from .project import checked
from .runtime import digest, load, save

FILE = "analysis/director.json"
QUESTION = "这个方向可以吗？"


def token(p, draft):
    # Existing projects signed the list itself. Don't rewrite their evidence.
    content = (["vision-v1", draft["vision"]] if "vision" in draft else draft["lines"])
    identity = [p.name, load(p / "sources.json")["host"]["sha256"],
                draft["original"], draft["nonce"], content]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]


def state(p):
    if not (p / FILE).exists():
        return dict(stage="listen", project=str(p),
                    next="听原声、读全稿，想清楚作者想纠正什么、为何在意，pitch 后等本人确认。")
    draft = load(p / FILE)
    if (draft["token"] != token(p, draft) or
            screening.original(p) != draft["original"]):
        raise ValueError("本期原声或构想已变化，请重新听审并提出方向")
    ready = draft.get("confirmed") == draft["token"]
    if "vision" in draft:
        content = dict(vision=draft["vision"], message=draft["vision"] + "\n\n" + QUESTION)
    else:
        content = dict(lines=draft["lines"], message="\n".join(draft["lines"]))
    return dict(stage="direct" if ready else "await_confirmation", project=str(p),
                **content, token=draft["token"],
                next="沿确认的立场和叙事自由创作。" if ready else
                "只发 message 并结束本轮。收到本人对本次构想的明确同意后再 confirm。")


def propose(project, vision):
    p, _ = checked(project)
    if not isinstance(vision, str):
        raise ValueError("请用自然语言简述本期导演构想")
    vision = vision.replace("\r\n", "\n").strip()
    while vision.endswith(QUESTION):
        vision = vision[:-len(QUESTION)].rstrip()
    if not vision or any(not (c.isprintable() or c in "\n\t　") for c in vision):
        raise ValueError("请写清本期想表达什么、作者的立场和整体推进")
    with screening.lock(p):
        draft = dict(original=screening.original(p), nonce=secrets.token_hex(12),
                     vision=vision)
        draft["token"] = token(p, draft)
        save(p / FILE, draft)
        return state(p)


def confirm(project, reply):
    """The operator records a subsequent affirmative reply, never infers one."""
    p, _ = checked(project)
    with screening.lock(p):
        pending = state(p)
        if pending["stage"] != "await_confirmation" or reply != pending["token"]:
            raise ValueError("确认只适用于本期最新待定提案")
        host = load(p / "sources.json")["host"]
        if digest(host["path"]) != host["sha256"]:
            raise ValueError("口播原件已变化，请将新原件单独导入")
        save(p / FILE, dict(load(p / FILE), confirmed=reply))
        return state(p)


def require(p):
    if state(p)["stage"] != "direct":
        raise ValueError("等待本人明确确认导演构想，暂不制作。用 go 查看当前状态。")
