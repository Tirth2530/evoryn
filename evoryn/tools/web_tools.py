"""Free, keyless real world data: OpenStreetMap places and breach intelligence."""
from __future__ import annotations

import hashlib

import httpx

UA = {"User-Agent": "EVORYN-agent/1.0 (hackathon; contact via github)"}


# --------------------------------------------------------------------------- OpenStreetMap


async def geocode(place: str) -> dict | None:
    async with httpx.AsyncClient(timeout=20, headers=UA) as c:
        r = await c.get("https://nominatim.openstreetmap.org/search",
                        params={"q": place, "format": "json", "limit": 1})
        r.raise_for_status()
        j = r.json()
    if not j:
        return None
    return {"lat": float(j[0]["lat"]), "lon": float(j[0]["lon"]), "display": j[0]["display_name"]}


# Map plain words to OSM tags
OSM_TAGS = {
    "mechanic": '["shop"="car_repair"]', "auto repair": '["shop"="car_repair"]', "car repair": '["shop"="car_repair"]',
    "brakes": '["shop"="car_repair"]', "phone": '["shop"="mobile_phone"]', "mobile phone": '["shop"="mobile_phone"]',
    "electronics": '["shop"="electronics"]', "pharmacy": '["amenity"="pharmacy"]', "dentist": '["amenity"="dentist"]',
    "doctor": '["amenity"="doctors"]', "clinic": '["amenity"="clinic"]', "locksmith": '["craft"="locksmith"]',
    "plumber": '["craft"="plumber"]', "electrician": '["craft"="electrician"]', "laundry": '["shop"="laundry"]',
    "police": '["amenity"="police"]', "bike": '["shop"="bicycle"]', "scooter": '["shop"="bicycle"]',
    "tire": '["shop"="tyres"]', "computer": '["shop"="computer"]', "lawyer": '["office"="lawyer"]',
}


def osm_tag_for(category: str) -> str:
    c = category.lower()
    for k, v in OSM_TAGS.items():
        if k in c:
            return v
    return f'["name"~"{category}",i]'


async def nearby(category: str, place: str, radius_m: int = 6000, limit: int = 8) -> dict:
    loc = await geocode(place)
    if not loc:
        return {"location": None, "places": []}
    tag = osm_tag_for(category)
    q = f"""[out:json][timeout:25];(node{tag}(around:{radius_m},{loc['lat']},{loc['lon']});
    way{tag}(around:{radius_m},{loc['lat']},{loc['lon']}););out center tags {limit * 3};"""
    async with httpx.AsyncClient(timeout=40, headers=UA) as c:
        r = await c.post("https://overpass-api.de/api/interpreter", data={"data": q})
        r.raise_for_status()
        els = r.json().get("elements", [])
    places = []
    for e in els:
        t = e.get("tags", {})
        if not t.get("name"):
            continue
        phone = t.get("phone") or t.get("contact:phone") or ""
        addr = " ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street"), t.get("addr:city")] if x)
        places.append({
            "name": t["name"], "phone": phone, "address": addr, "website": t.get("website") or t.get("contact:website", ""),
            "hours": t.get("opening_hours", ""), "osm": f"https://www.openstreetmap.org/{e['type']}/{e['id']}",
            "lat": e.get("lat") or e.get("center", {}).get("lat"), "lon": e.get("lon") or e.get("center", {}).get("lon"),
        })
    places.sort(key=lambda p: (not p["phone"], not p["address"]))
    return {"location": loc, "places": places[:limit]}


# --------------------------------------------------------------------------- breach intelligence


async def email_breaches(email_addr: str) -> dict:
    """XposedOrNot public API (no key). Returns breach names for an email address."""
    async with httpx.AsyncClient(timeout=20, headers=UA) as c:
        r = await c.get(f"https://api.xposedornot.com/v1/check-email/{email_addr}")
    if r.status_code == 404:
        return {"email": email_addr, "breaches": [], "source": "api.xposedornot.com", "status": 404}
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    raw = j.get("breaches") or []
    names = raw[0] if raw and isinstance(raw[0], list) else raw
    return {"email": email_addr, "breaches": names, "source": "api.xposedornot.com", "status": r.status_code}


async def password_pwned_count(password: str) -> int:
    """HaveIBeenPwned Pwned Passwords k-anonymity: only 5 hash chars ever leave the machine."""
    h = hashlib.sha1(password.encode()).hexdigest().upper()
    prefix, suffix = h[:5], h[5:]
    async with httpx.AsyncClient(timeout=20, headers=UA) as c:
        r = await c.get(f"https://api.pwnedpasswords.com/range/{prefix}")
        r.raise_for_status()
    for line in r.text.splitlines():
        s, _, n = line.partition(":")
        if s == suffix:
            return int(n)
    return 0
