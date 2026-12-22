"""距離と徒歩時間の計算。仕様 7.1。"""
import math

EARTH_RADIUS_M = 6_371_000


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """2 点間の直線距離（球面上の距離、ハーバーサイン式）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def round10(m: float) -> int:
    """10m 単位に丸める。"""
    return int(round(m / 10.0)) * 10


def walk_minutes(m: float, m_per_min: int = 80) -> int:
    """徒歩の目安（分）。80m/分で割って切り上げる。0m でも 1 分とする。"""
    return max(1, math.ceil(m / m_per_min))


def tile_xy(lat: float, lon: float, z: int) -> tuple[int, int]:
    """緯度経度を XYZ タイル番号にする。"""
    n = 2**z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    y = int((1.0 - math.log(math.tan(lat_r) + 1 / math.cos(lat_r)) / math.pi) / 2.0 * n)
    return x, y


DIRECTIONS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def bearing8(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    """地点 1 から地点 2 への方角を 8 方位で返す（停留所から宿へ「北東へ歩く」の案内に使う）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    deg = (math.degrees(math.atan2(x, y)) + 360) % 360
    return DIRECTIONS[int((deg + 22.5) // 45) % 8]
