from datetime import date


def parse_ym(s):
    try:
        y, m = (int(x) for x in str(s).split("-"))
        date(y, m, 1)
        return y, m
    except (ValueError, TypeError):
        return None


def month_bounds(y, m):
    return date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
