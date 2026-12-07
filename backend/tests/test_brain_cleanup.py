"""The Brain's cleanup pass: exact duplicates merge, everything else waits for a yes or no."""

from app import brain, brain_cleanup as bc
from tests.conftest import fake_embed


def _fact(con, page, claim, status="pending", as_of="2026-10-01"):
    brain.ensure_page(con, page)
    return brain.add_fact(con, page=page, claim=claim, as_of=as_of, source_kind="message",
                          origin="ingest", status=status)["id"]


def _status(con, fid):
    return con.execute("SELECT status, superseded_by FROM brain_facts WHERE id=?", (fid,)).fetchone()


def test_an_exact_duplicate_on_another_page_merges_into_the_confirmed_one(con):
    with con:
        a = _fact(con, "school", "Studies computer science", "pending")
        b = _fact(con, "me", "studies  Computer Science", "active")
        brain.set_verdict(con, b, "confirmed")
        assert bc.exact_duplicates(con) == 1
    assert tuple(_status(con, a)) == ("superseded", b)
    assert _status(con, b)["status"] == "active"


def test_near_duplicates_are_proposed_once_and_a_no_sticks(con):
    with con:
        a = _fact(con, "home", "Signed a lease near campus", as_of="2026-09-01")
        b = _fact(con, "money", "signed the lease near campus", as_of="2026-09-02")
        c = _fact(con, "fitness", "Lifts on Tuesdays")
        assert bc.near_duplicates(con, fake_embed, near=0.7) == 1
        assert bc.near_duplicates(con, fake_embed, near=0.7) == 0, "asked once"
        [p] = bc.open_proposals(con)
        assert (p["keep_id"], p["drop_id"]) == (a, b) and "home and money" in p["reason"]
        assert bc.decide(con, p["id"], False)["status"] == "declined"
        assert bc.near_duplicates(con, fake_embed, near=0.7) == 0, "a declined pair isn't asked again"
    assert _status(con, b)["status"] == "pending" and _status(con, c)["status"] == "pending"


def test_a_yes_retires_the_dropped_fact_and_the_keepers_x_brings_it_back(con):
    with con:
        old = _fact(con, "home", "Lives in Northside", as_of="2026-08-01")
        new = _fact(con, "home", "Lives at Elm Court", as_of="2026-10-01")
        pid = bc.propose(con, "supersede", new, old, "newer", "lint")
        assert bc.decide(con, pid, True)["status"] == "accepted"
        assert tuple(_status(con, old)) == ("superseded", new)
        brain.set_verdict(con, new, "rejected")
    assert _status(con, old)["status"] == "pending"


def test_a_proposal_whose_fact_was_ruled_on_answers_itself(con):
    with con:
        a = _fact(con, "home", "Has a cat")
        b = _fact(con, "me", "Owns a cat")
        bc.propose(con, "merge", a, b, "same", "cleanup")
        brain.set_verdict(con, b, "rejected")
        assert bc.open_proposals(con) == []
    assert con.execute("SELECT status FROM brain_proposals").fetchone()[0] == "moot"


def test_the_pass_and_the_route(router_client, dbfile):
    with brain.db.session() as con, con:
        a = _fact(con, "home", "Signed a lease near campus")
        b = _fact(con, "money", "Signed a lease, near campus.")
        _fact(con, "me", "Signed a lease near campus")
    stats = bc.run(fake_embed)
    assert stats["merged"] == 1 and stats["open"] >= 1
    client = router_client(brain.router)
    body = client.get("/api/brain").json()
    p = body["proposals"][0]
    assert {p["keep"]["id"], p["drop"]["id"]} <= {a, b} | {p["keep"]["id"]}
    assert client.post(f"/api/brain/proposals/{p['id']}", json={"accept": True}).json()["status"] == "accepted"
    assert client.post(f"/api/brain/proposals/{p['id']}", json={"accept": True}).status_code == 409
    assert client.post("/api/brain/proposals/9999", json={"accept": False}).status_code == 404
