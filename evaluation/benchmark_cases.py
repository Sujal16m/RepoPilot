"""24 small Python examples with ONE known bug each (plus one correct function as a false-positive trap).

Each case: code (buggy module `target.py`), bug_function, fix_old/fix_new (reference fix), test (ground truth:
`test_bug_*` fails on the buggy code, `test_clean_*` must pass before and after the fix), optional extra files.
"""
from __future__ import annotations

CASES: list[dict] = []


def case(cid, category, code, bug_function, fix_old, fix_new, test, extra=None):
    CASES.append({"id": cid, "category": category, "code": code.lstrip("\n"), "bug_function": bug_function,
                  "fix_old": fix_old, "fix_new": fix_new, "test": "from target import *\n\n" + test.lstrip("\n"),
                  "extra_files": extra or {}})


case("c01", "off-by-one", '''
def sum_first_n(nums, n):
    """Sum of the first n numbers."""
    return sum(nums[:n - 1])


def clean_double(nums):
    return [x * 2 for x in nums]
''', "sum_first_n", "nums[:n - 1]", "nums[:n]", '''
def test_bug_sum():
    assert sum_first_n([1, 2, 3, 4], 3) == 6


def test_clean_double():
    assert clean_double([1, 2]) == [2, 4]
''')

case("c02", "incorrect condition", '''
def is_adult(age):
    """People aged 18 or older are adults."""
    return age > 18


def clean_is_minor(age):
    return age < 18
''', "is_adult", "age > 18", "age >= 18", '''
def test_bug_adult_boundary():
    assert is_adult(18) is True


def test_clean_minor():
    assert clean_is_minor(10) and not clean_is_minor(18)
''')

case("c03", "division by zero", '''
def average(nums):
    """Average of numbers; 0.0 for an empty list."""
    return sum(nums) / len(nums)


def clean_total(nums):
    return sum(nums)
''', "average", "    return sum(nums) / len(nums)", "    return sum(nums) / len(nums) if nums else 0.0", '''
def test_bug_empty_average():
    assert average([]) == 0.0


def test_clean_total():
    assert clean_total([1, 2]) == 3
''')

case("c04", "incorrect return value", '''
def clamp(x, lo, hi):
    """Limit x to the range [lo, hi]."""
    if x < lo:
        return lo
    if x > hi:
        return lo
    return x


def clean_abs(x):
    return -x if x < 0 else x
''', "clamp", "    if x > hi:\n        return lo", "    if x > hi:\n        return hi", '''
def test_bug_clamp_high():
    assert clamp(15, 0, 10) == 10


def test_clean_abs():
    assert clean_abs(-3) == 3
''')

case("c05", "incorrect list indexing", '''
def last_element(items):
    """Last element of a non-empty list."""
    return items[len(items)]


def clean_first(items):
    return items[0]
''', "last_element", "items[len(items)]", "items[-1]", '''
def test_bug_last():
    assert last_element([1, 2, 3]) == 3


def test_clean_first():
    assert clean_first([4, 5]) == 4
''')

case("c06", "logic error", '''
def is_leap_year(y):
    """Gregorian leap-year rule."""
    return y % 4 == 0 and y % 100 == 0 or y % 400 == 0


def clean_century(y):
    return y // 100 + 1
''', "is_leap_year", "y % 4 == 0 and y % 100 == 0 or y % 400 == 0", "y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)", '''
def test_bug_leap():
    assert is_leap_year(2024) is True
    assert is_leap_year(1900) is False


def test_clean_century():
    assert clean_century(1999) == 20
''')

case("c07", "off-by-one", '''
def count_up(n):
    """Return [1, 2, ..., n]."""
    return list(range(n))


def clean_square(n):
    return n * n
''', "count_up", "list(range(n))", "list(range(1, n + 1))", '''
def test_bug_count_up():
    assert count_up(3) == [1, 2, 3]


def test_clean_square():
    assert clean_square(4) == 16
''')

case("c08", "missing edge-case handling", '''
def first_word(text):
    """First word of a string, or '' if there is none."""
    return text.split()[0]


def clean_upper(text):
    return text.upper()
''', "first_word", "    return text.split()[0]", "    words = text.split()\n    return words[0] if words else \"\"", '''
def test_bug_first_word_empty():
    assert first_word("") == ""


def test_clean_upper():
    assert clean_upper("a") == "A"
''')

case("c09", "incorrect return value", '''
def percent(part, total):
    """What percentage of total is part."""
    return part / total


def clean_half(x):
    return x / 2
''', "percent", "return part / total", "return part / total * 100", '''
def test_bug_percent():
    assert percent(1, 4) == 25


def test_clean_half():
    assert clean_half(4) == 2
''')

case("c10", "logic error", '''
def area_rectangle(w, h):
    """Area of a rectangle."""
    return w + h


def clean_perimeter(w, h):
    return 2 * (w + h)
''', "area_rectangle", "return w + h", "return w * h", '''
def test_bug_area():
    assert area_rectangle(3, 4) == 12


def test_clean_perimeter():
    assert clean_perimeter(1, 2) == 6
''')

case("c11", "incorrect condition", '''
def is_even(n):
    """True when n is even."""
    return n % 2 == 1


def clean_is_positive(n):
    return n > 0
''', "is_even", "n % 2 == 1", "n % 2 == 0", '''
def test_bug_even():
    assert is_even(4) is True and is_even(3) is False


def test_clean_positive():
    assert clean_is_positive(1)
''')

case("c12", "off-by-one", '''
def second_half(items):
    """Elements from the middle (inclusive) to the end."""
    return items[len(items) // 2 + 1:]


def clean_head(items):
    return items[:1]
''', "second_half", "len(items) // 2 + 1:", "len(items) // 2:", '''
def test_bug_second_half():
    assert second_half([1, 2, 3, 4]) == [3, 4]


def test_clean_head():
    assert clean_head([1, 2]) == [1]
''')

case("c13", "division by zero", '''
def safe_divide(a, b):
    """a / b, or None when b is zero."""
    return a / b


def clean_negate(x):
    return -x
''', "safe_divide", "    return a / b", "    if b == 0:\n        return None\n    return a / b", '''
def test_bug_divide_zero():
    assert safe_divide(1, 0) is None


def test_clean_negate():
    assert clean_negate(2) == -2
''')

case("c14", "incorrect condition", '''
def find_min(nums):
    """Smallest number in a non-empty list."""
    best = nums[0]
    for n in nums:
        if n > best:
            best = n
    return best


def clean_max(nums):
    return max(nums)
''', "find_min", "if n > best:", "if n < best:", '''
def test_bug_min():
    assert find_min([3, 1, 2]) == 1


def test_clean_max():
    assert clean_max([1, 5]) == 5
''')

case("c15", "logic error", '''
def factorial(n):
    """n! for n >= 0."""
    result = 0
    for i in range(2, n + 1):
        result *= i
    return result


def clean_triple(x):
    return 3 * x
''', "factorial", "result = 0", "result = 1", '''
def test_bug_factorial():
    assert factorial(5) == 120


def test_clean_triple():
    assert clean_triple(2) == 6
''')

case("c16", "logic error", '''
def is_palindrome(s):
    """Case-insensitive palindrome check."""
    return s == s[::-1]


def clean_reverse(s):
    return s[::-1]
''', "is_palindrome", "return s == s[::-1]", "return s.lower() == s.lower()[::-1]", '''
def test_bug_palindrome_case():
    assert is_palindrome("Level") is True


def test_clean_reverse():
    assert clean_reverse("ab") == "ba"
''')

case("c17", "mutable default argument", '''
def append_item(item, items=[]):
    """Return a list containing item (a fresh list each call unless one is given)."""
    items.append(item)
    return items


def clean_length(items):
    return len(items)
''', "append_item", "def append_item(item, items=[]):\n    \"\"\"Return a list containing item (a fresh list each call unless one is given).\"\"\"\n    items.append(item)",
     "def append_item(item, items=None):\n    \"\"\"Return a list containing item (a fresh list each call unless one is given).\"\"\"\n    if items is None:\n        items = []\n    items.append(item)", '''
def test_bug_shared_default():
    append_item(1)
    assert append_item(2) == [2]


def test_clean_length():
    assert clean_length([1]) == 1
''')

case("c18", "incorrect return value", '''
def has_duplicates(items):
    """True if any element appears more than once."""
    return len(set(items)) == len(items)


def clean_unique(items):
    return sorted(set(items))
''', "has_duplicates", "len(set(items)) == len(items)", "len(set(items)) != len(items)", '''
def test_bug_duplicates():
    assert has_duplicates([1, 1]) is True
    assert has_duplicates([1, 2]) is False


def test_clean_unique():
    assert clean_unique([2, 1, 1]) == [1, 2]
''')

case("c19", "incorrect condition", '''
def grade(score):
    """90 and above is an A."""
    if score > 90:
        return "A"
    return "B"


def clean_pass(score):
    return score >= 50
''', "grade", "score > 90", "score >= 90", '''
def test_bug_grade_boundary():
    assert grade(90) == "A"


def test_clean_pass():
    assert clean_pass(50)
''')

case("c20", "logic error", '''
def merge_counts(a, b):
    """Add up counts from two dicts."""
    result = dict(a)
    for key, value in b.items():
        result[key] = value
    return result


def clean_total_count(d):
    return sum(d.values())
''', "merge_counts", "result[key] = value", "result[key] = result.get(key, 0) + value", '''
def test_bug_merge():
    assert merge_counts({"a": 1}, {"a": 2, "b": 1}) == {"a": 3, "b": 1}


def test_clean_total():
    assert clean_total_count({"a": 2, "b": 1}) == 3
''')

case("c21", "logic error (multi-file)", '''
from helper import TAX_RATE


def price_with_tax(price):
    """Price including tax."""
    return price * TAX_RATE


def clean_net(price):
    return price
''', "price_with_tax", "return price * TAX_RATE", "return price * (1 + TAX_RATE)", '''
def test_bug_tax():
    assert abs(price_with_tax(100) - 120) < 1e-9


def test_clean_net():
    assert clean_net(5) == 5
''', extra={"helper.py": "TAX_RATE = 0.2\n"})

case("c22", "missing normalisation (multi-file)", '''
from helper import normalize


def same_user(a, b):
    """User names are equal ignoring case and surrounding spaces."""
    return a == b


def clean_display(name):
    return normalize(name).title()
''', "same_user", "return a == b", "return normalize(a) == normalize(b)", '''
def test_bug_same_user():
    assert same_user(" Bob", "bob") is True


def test_clean_display():
    assert clean_display(" ann ") == "Ann"
''', extra={"helper.py": "def normalize(name):\n    return name.strip().lower()\n"})

case("c23", "incorrect calculation (multi-file)", '''
from helper import discount_rate


def order_total(price, qty):
    """Total price after the quantity discount."""
    return price * qty * discount_rate(qty)


def clean_subtotal(price, qty):
    return price * qty
''', "order_total", "price * qty * discount_rate(qty)", "price * qty * (1 - discount_rate(qty))", '''
def test_bug_total():
    assert abs(order_total(10, 10) - 90) < 1e-9


def test_clean_subtotal():
    assert clean_subtotal(2, 3) == 6
''', extra={"helper.py": "def discount_rate(qty):\n    return 0.1 if qty >= 10 else 0.0\n"})

case("c24", "wrong method use", '''
def remove_item(items, value):
    """Return a copy of items without the first occurrence of value."""
    result = list(items)
    result.pop(value)
    return result


def clean_count(items):
    return len(items)
''', "remove_item", "result.pop(value)", "result.remove(value)", '''
def test_bug_remove():
    assert remove_item(["a", "b", "c"], "b") == ["a", "c"]


def test_clean_count():
    assert clean_count([1]) == 1
''')
