from inventory import last_item, total_value


def test_last_item():
    assert last_item([1, 2, 3]) == 3
    assert last_item([]) is None


def test_total_small_order():
    assert total_value([{"price": 2.0, "qty": 3}]) == 6.0
