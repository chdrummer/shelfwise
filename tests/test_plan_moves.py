import random

from app.plex_backend import plan_moves


def apply(current, moves):
    cur = list(current)
    for k, after in moves:
        cur.remove(k)
        cur.insert(cur.index(after) + 1 if after else 0, k)
    return cur


def test_already_in_order():
    assert plan_moves(list("abcde"), list("abcde")) == []


def test_one_out_of_place():
    m = plan_moves(list("abdce"), list("abcde"))
    assert len(m) == 1 and apply(list("abdce"), m) == list("abcde")


def test_reverse_and_random():
    want = [str(i) for i in range(500)]
    rev = list(reversed(want))
    assert apply(rev, plan_moves(rev, want)) == want
    rnd = random.Random(1)
    for _ in range(20):
        cur = want[:]
        rnd.shuffle(cur)
        assert apply(cur, plan_moves(cur, want)) == want


def test_extra_titles_left_alone():
    # add-only collections can hold titles the rule doesn't list
    cur = ["x", "c", "a", "y", "b"]
    out = apply(cur, plan_moves(cur, ["a", "b", "c"]))
    assert [k for k in out if k in "abc"] == ["a", "b", "c"]
