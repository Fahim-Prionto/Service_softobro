from math import asin, cos, radians, sin, sqrt


def distance_m(lat1, lng1, lat2, lng2):
    """Haversine distance in metres."""
    lat1, lng1, lat2, lng2 = map(lambda x: radians(float(x)), (lat1, lng1, lat2, lng2))
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lng2 - lng1) / 2) ** 2
    return int(2 * 6371000 * asin(sqrt(a)))


def in_bangladesh(lat, lng):
    return 20.0 <= float(lat) <= 27.0 and 87.5 <= float(lng) <= 93.0
