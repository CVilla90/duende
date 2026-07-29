import calc


def test_add():
    assert calc.add(2, 3) == 5


def test_subtract():
    assert calc.subtract(7, 3) == 4


def test_multiply():
    assert calc.multiply(4, 5) == 20


def test_average():
    assert calc.average([2, 4, 6]) == 4


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError:
                print(f"FAIL {name}")
                failed += 1
    raise SystemExit(1 if failed else 0)
