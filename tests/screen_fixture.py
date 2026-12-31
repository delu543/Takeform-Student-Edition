"""No real sessions or customer material. Synthetic review identities only."""

from unittest.mock import patch
from studio import screening as gate


def voice(name):
    return patch.object(gate, "actor", return_value=name)


def answer(pack, *, issues=()):
    return dict(
        pack["form"],
        at=3.25,
        best="story",
        evidence="Visible hand on the first cut",
        exceptions={k: "observed in the original" for k in pack["form"]["exceptions"]},
        issues=list(issues),
    )


def synthetic_pass(data, label):
    """Only for generated fixtures. Exercise evidence boundaries and distinct roles."""
    for name, item in data["judgment"].items():
        item.update(at=0.5, evidence=f"{label} synthetic observation for {name}")
    for key in data["reasons"]:
        data["reasons"][key] = f"{label} synthetic reason for {key}"
    data["coverage"].update(view="frames", audio="full")
    for i, row in enumerate(data["coverage"]["spans"]):
        row.update(at=row["start"], picture=f"{label} visual fixture {i}",
                   sound=f"{label} sound fixture {i}")
    return data
