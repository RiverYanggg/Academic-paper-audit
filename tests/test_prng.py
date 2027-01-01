import numpy as np
import pytest
from auditcore import prng


def _hit(y):
    return prng.search(prng.hp_templates(np.asarray(y, float), 0) + prng.raw_templates(np.asarray(y, float), 0))


@pytest.mark.parametrize(
    "make",
    [
        lambda: np.random.RandomState(42).normal(0, 1, 120),
        lambda: np.random.default_rng(7).normal(3, 0.2, 120),
        lambda: np.random.default_rng(0).random(100),
        lambda: np.linspace(0, 5, 150) ** 0.5 + np.random.RandomState(3).normal(0, 0.05, 150),
    ],
)
def test_prng_found(make):
    h = min(_hit(make()), key=lambda h: h.logp)
    assert h.logp < -20


def test_prng_no_false_hit():
    g = np.random.default_rng(987654321987)
    for _ in range(6):
        assert not _hit(np.cumsum(g.normal(size=150)))
        assert not _hit(g.standard_t(5, 150))


def test_r_stream():
    assert prng.stream("R", "uniform", 1, 3) == pytest.approx([0.2655087, 0.3721239, 0.5728534], abs=1e-6)


@pytest.mark.parametrize("start", [0, 3000, 8192 - 120])  # 随机流的开头、中间和最末尾
def test_position_is_exact_and_threads_do_not_matter(start):
    y = np.random.default_rng(7).normal(size=8192)[start : start + 120]
    banks = prng.default_banks("hp", seeds=[7, 42]) + prng.default_banks("raw", seeds=[7, 42])
    templates = prng.hp_templates(y, 0) + prng.raw_templates(y, 0)
    one, four = (prng.search(templates, banks=banks, workers=w) for w in (1, 4))
    assert one == four
    h = min(one, key=lambda h: h.logp)
    assert (h.gen, h.seed, h.offset) == ("pcg64", 7, start)
