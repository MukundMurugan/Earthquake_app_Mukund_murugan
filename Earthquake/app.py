from flask import Flask, render_template, request
import requests
import sqlite3
import os
import pandas as pd
import folium
from folium.plugins import MarkerCluster, HeatMap
from datetime import datetime, timezone

app = Flask(__name__)

DB_NAME = "searches.db"
USER_AGENT = "earthquake-monitor-student-project/1.0"


def utc_now():
    return datetime.now(timezone.utc)


# ---------------------------
# Database helpers
# ---------------------------
def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS searches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            keyword TEXT,
            created_at TEXT
        )
    """)
    conn.commit()
    conn.close()


def save_search(keyword):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "INSERT INTO searches (keyword, created_at) VALUES (?, ?)",
        (keyword, utc_now().isoformat())
    )
    conn.commit()
    conn.close()


def get_recent_searches(limit=6):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "SELECT keyword, created_at FROM searches ORDER BY id DESC LIMIT ?",
        (limit,)
    )
    rows = c.fetchall()
    conn.close()
    return [
        (keyword, created_at[:16].replace("T", " ") + " UTC")
        for keyword, created_at in rows
    ]


init_db()


# ---------------------------
# Nominatim geocoding
# ---------------------------
def get_coordinates(place):
    url = "https://nominatim.openstreetmap.org/search"
    params = {"q": place, "format": "json", "limit": 1}
    headers = {"User-Agent": USER_AGENT}
    try:
        r = requests.get(url, params=params, headers=headers, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if data:
                return float(data[0]["lat"]), float(data[0]["lon"])
    except Exception as e:
        print("Geocoding error:", e)
    return None, None


# ---------------------------
# USGS helpers
# ---------------------------
FEED_MAP = {
    "1h": "all_hour",
    "24h": "all_day",
    "7d": "all_week",
    "30d": "all_month"
}


def fetch_usgs_feed(feed_key):
    feed_name = FEED_MAP.get(feed_key, "all_day")
    url = f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{feed_name}.geojson"
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print("Error fetching USGS feed:", e)
        return {"features": []}


def fetch_usgs_nearby(lat, lon, maxradiuskm=500, starttime=None,
                      endtime=None, minmagnitude=None, limit=200):
    base = "https://earthquake.usgs.gov/fdsnws/event/1/query"
    params = {
        "format": "geojson",
        "latitude": lat,
        "longitude": lon,
        "maxradiuskm": maxradiuskm,
        "limit": limit
    }
    if starttime:
        params["starttime"] = starttime
    if endtime:
        params["endtime"] = endtime
    if minmagnitude is not None:
        params["minmagnitude"] = minmagnitude
    try:
        resp = requests.get(base, params=params, timeout=12)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print("Error fetching nearby quakes:", e)
        return {"features": []}


def to_float(value, default=None):
    try:
        return float(value) if value not in (None, "") else default
    except ValueError:
        return default


# ---------------------------
# Main route
# ---------------------------
@app.route("/", methods=["GET", "POST"])
def index():
    context = {
        "earthquakes": [],
        "map_html": None,
        "message": None,
        "recent": get_recent_searches()
    }

    if request.method == "POST":
        keyword = request.form.get("keyword", "").strip()
        time_range = request.form.get("time_range", "24h")
        min_mag_f = to_float(request.form.get("min_mag", ""))
        max_mag_f = to_float(request.form.get("max_mag", ""))
        use_radius = request.form.get("use_radius") == "on"
        radius_km_f = to_float(request.form.get("radius_km", "500"), 500)

        if keyword:
            save_search(keyword)

        # Branch 1: radius search
        if use_radius and keyword:
            lat, lon = get_coordinates(keyword)
            if lat is None:
                context["message"] = f"Could not find '{keyword}'. Try a different place name."
                context["recent"] = get_recent_searches()
                return render_template("index.html", **context)

            now = utc_now()
            delta = {
                "1h": pd.Timedelta(hours=1),
                "7d": pd.Timedelta(days=7),
                "30d": pd.Timedelta(days=30)
            }.get(time_range, pd.Timedelta(days=1))

            fmt = "%Y-%m-%dT%H:%M:%S"
            data = fetch_usgs_nearby(
                lat, lon,
                maxradiuskm=radius_km_f,
                starttime=(now - delta).strftime(fmt),
                endtime=now.strftime(fmt),
                minmagnitude=min_mag_f
            )
            features = data.get("features", [])

            if max_mag_f is not None:
                features = [
                    f for f in features
                    if f["properties"]["mag"] is None
                    or f["properties"]["mag"] <= max_mag_f
                ]

            markers = []
            heat_points = []
            for f in features:
                mag = f["properties"]["mag"]
                place = f["properties"]["place"]
                lon_q, lat_q = f["geometry"]["coordinates"][:2]
                markers.append({"place": place, "mag": mag, "lat": lat_q, "lon": lon_q})
                heat_points.append([lat_q, lon_q, mag if mag is not None else 1])

            context["earthquakes"] = markers

            m = folium.Map(location=[lat, lon], zoom_start=6)
            folium.Marker(
                [lat, lon],
                popup=f"Search center: {keyword}",
                icon=folium.Icon(color="blue")
            ).add_to(m)

            if markers:
                mc = MarkerCluster().add_to(m)
                for item in markers:
                    folium.CircleMarker(
                        location=[item["lat"], item["lon"]],
                        radius=4 + (item["mag"] if item["mag"] else 0),
                        popup=f"{item['place']} — Mag {item['mag']}",
                        color="red",
                        fill=True,
                        fill_opacity=0.7
                    ).add_to(mc)
                if len(heat_points) >= 2:
                    HeatMap(heat_points, radius=15, blur=10, max_zoom=6).add_to(m)
            else:
                context["message"] = (
                    f"No earthquakes found within {int(radius_km_f)} km of "
                    f"'{keyword}' for the selected time range."
                )

            context["map_html"] = m._repr_html_()
            context["recent"] = get_recent_searches()
            return render_template("index.html", **context)

        # Branch 2: keyword search
        feed_key = time_range if time_range in FEED_MAP else "24h"
        features = fetch_usgs_feed(feed_key).get("features", [])

        keyword_lower = keyword.lower()
        aliases = {
            "japan": ["japan", "honshu", "hokkaido", "kyushu", "shikoku", "okinawa"],
            "india": ["india", "andaman", "nicobar", "kashmir", "gujarat"],
            "turkey": ["turkey", "türkiye", "anatolia", "istanbul"]
        }
        expanded = [keyword_lower] + aliases.get(keyword_lower, [])

        results = []
        heat_points = []
        for f in features:
            mag = f["properties"]["mag"]
            place = f["properties"]["place"] or ""
            lon_q, lat_q = f["geometry"]["coordinates"][:2]

            if mag is None:
                continue
            if min_mag_f is not None and mag < min_mag_f:
                continue
            if max_mag_f is not None and mag > max_mag_f:
                continue

            if keyword == "" or any(k in place.lower() for k in expanded):
                results.append({"place": place, "mag": mag, "lat": lat_q, "lon": lon_q})
                heat_points.append([lat_q, lon_q, mag])

        context["earthquakes"] = results

        if results:
            mean_lat = sum(r["lat"] for r in results) / len(results)
            mean_lon = sum(r["lon"] for r in results) / len(results)
            m = folium.Map(location=[mean_lat, mean_lon], zoom_start=2)
            mc = MarkerCluster().add_to(m)
            for r in results:
                folium.CircleMarker(
                    location=[r["lat"], r["lon"]],
                    radius=3 + r["mag"],
                    popup=f"{r['place']} — Mag {r['mag']}",
                    color="darkred",
                    fill=True,
                    fill_opacity=0.7
                ).add_to(mc)
            if len(heat_points) >= 2:
                HeatMap(heat_points, radius=12, blur=8).add_to(m)
            context["map_html"] = m._repr_html_()
        else:
            context["message"] = "No earthquakes matched your search/filters."

    context["recent"] = get_recent_searches()
    return render_template("index.html", **context)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)