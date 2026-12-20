"""The eight ledger states the one-field edit fuzz test (test_trust_fuzz.py) starts from. Each builder drives the REAL CLI
in a throwaway repo and returns {name: eid}; everything is committed when it returns."""
from conftest import git
from test_review12 import _bug, tomb
from test_review13 import DISC, FIXD, T_D, _shop


def _commit_all(repo, msg):
    git(repo.path, "add", "-A")
    git(repo.path, "commit", "-qm", msg)


def s_open(repo):
    return {"eid": _shop(repo, "so")}


def s_fixed(repo):
    return {"eid": _shop(repo, "sf", fixed=True)}


def s_wontfix(repo):
    eid = _shop(repo, "sw")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "kept on purpose").rc == 0
    repo.commit("wontfix")
    return {"eid": eid}


def s_duplicate(repo):
    a = _shop(repo, "sa")
    b = _shop(repo, "sb", files={"other.py": "X = 1\n"}, test="import other\n\ndef test_t():\n    assert other.X == 2\n")
    r = repo.ledger("close", b, "--as", "duplicate", "--of", a, "--reason", "same cause")
    assert r.rc == 0, r.text
    repo.commit("duplicate")
    return {"eid": b, "other": a}


def s_tomb_fixed(repo):
    eid = _shop(repo, "tf", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone")
    return {"eid": eid}


def s_tomb_removal(repo):
    eid = _shop(repo, "tr")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    r = tomb(repo, eid, rm)
    assert r.rc == 0, r.text
    repo.commit("tombstone (removed)")
    return {"eid": eid}


def s_tomb_wontfix(repo):
    eid = _shop(repo, "tw")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "kept on purpose").rc == 0
    repo.commit("wontfix")
    r = repo.ledger("tombstone", eid, "--reason", "retired")
    assert r.rc == 0, r.text
    repo.commit("tombstone (wontfix)")
    return {"eid": eid}


def s_restored(repo):
    eid = _shop(repo, "sr", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone")
    r = repo.ledger("restore", eid)
    assert r.rc == 0, r.text
    repo.commit("restored")
    return {"eid": eid}


def s_attested(repo):
    eid = _shop(repo, "at", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone")
    r = repo.ledger("reattest", eid)
    assert r.rc == 0, r.text
    repo.commit("attestation")
    return {"eid": eid}


SCENARIOS = {"open": s_open, "closed-fixed": s_fixed, "closed-wontfix": s_wontfix, "closed-duplicate": s_duplicate,
             "fixed-tombstone": s_tomb_fixed, "removal-tombstone": s_tomb_removal, "wontfix-tombstone": s_tomb_wontfix,
             "restored": s_restored, "attested-tombstone": s_attested}
