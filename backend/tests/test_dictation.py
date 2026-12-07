"""The dictation dictionary (app/dictation.py): only unsure words, only close matches, never a real word."""

from types import SimpleNamespace as NS

import pytest

from app import dictation

VOCAB = ["Varness", "Quillanberg", "Pelko", "Fernlake", "Kim", "Riley", "Justin"]


@pytest.fixture(autouse=True)
def words_list(monkeypatch):
    monkeypatch.setattr(dictation, "_common", {"just", "were", "kin", "report", "the", "about"})


@pytest.mark.parametrize("heard,meant", [
    ("Varnis", "Varness"), ("Quiliannage", "Quillanberg"), ("Pelka", "Pelko"), ("Fernlaik", "Fernlake"),
])
def test_an_unsure_misheard_name_is_fixed(heard, meant):
    text, fixes = dictation.correct([("Text", 0.99), (heard, 0.8), ("tonight.", 0.99)], VOCAB)
    assert text == f"Text {meant} tonight." and fixes[0]["to"] == meant


def test_a_sure_word_is_left_alone():
    assert dictation.correct([("Varnis", 0.95)], VOCAB)[1] == []


def test_a_real_word_is_never_turned_into_a_name():
    for w in ["just", "were", "kin", "report"]:
        assert dictation.correct([(w, 0.3)], VOCAB)[1] == [], w


def test_punctuation_and_possessives_survive():
    assert dictation.correct([("(Varnis's,", 0.5)], VOCAB)[0] == "(Varness's,"
    assert dictation.correct([("Riley’s", 0.5)], VOCAB)[1] == [], "already right"


def test_short_words_and_other_initials_dont_match():
    assert dictation.correct([("Kin", 0.3), ("Darnes", 0.3)], VOCAB)[1] == []


def test_words_are_rebuilt_from_tokens_with_the_lowest_confidence():
    def tok(t, c):
        return NS(text=t, confidence=c)
    result = NS(sentences=[NS(tokens=[tok(" Text", 0.99), tok(" Var", 0.95), tok("nis", 0.7),
                                      tok(" now", 0.99), tok(".", 0.99)])])
    assert dictation.words(result) == [("Text", 0.99), ("Varnis", 0.7), ("now.", 0.99)]


def test_terms_come_from_brain_people_and_projects(con, monkeypatch):
    con.execute("INSERT INTO brain_pages (slug, title, kind, aliases, created_at, updated_at)"
                " VALUES ('people/alex', 'Alex Varness', 'person', '[\"Alex (roommate)\"]', 'x', 'x')")
    con.commit()
    monkeypatch.setattr(dictation, "_cache", None)
    from app import console_profiles
    monkeypatch.setattr(console_profiles, "list_projects",
                        lambda: [{"name": "fernlake"}, {"name": "varness-project"}, {"name": "quartzline"}])
    got = dictation.terms()
    assert {"Alex", "Varness", "Fernlake", "Quartzline", "Kestrel"} <= set(got)
    assert "Project" not in got and "roommate" not in got
