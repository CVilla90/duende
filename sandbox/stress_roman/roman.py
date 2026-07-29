def int_to_roman(n: int) -> str:
    """Convert integer 1–3999 to standard Roman numeral string."""
    val_sym = [
        (1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'),
        (100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'),
        (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')
    ]
    parts: list[str] = []
    for val, sym in val_sym:
        while n >= val:
            parts.append(sym)
            n -= val
    return ''.join(parts)


def roman_to_int(s: str) -> int:
    """Convert a standard Roman numeral string back to integer."""
    roman_vals = {
        'I': 1, 'V': 5, 'X': 10, 'L': 50,
        'C': 100, 'D': 500, 'M': 1000
    }
    total = 0
    prev = 0
    for ch in reversed(s):
        val = roman_vals[ch]
        if val < prev:
            total -= val
        else:
            total += val
        prev = val
    return total
