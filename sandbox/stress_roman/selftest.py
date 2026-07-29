from roman import int_to_roman, roman_to_int

for n in range(1, 4000):
    r = int_to_roman(n)
    assert roman_to_int(r) == n, f"Round-trip failed for {n}: {r}"

print("ALL OK")
