from flask import Flask, render_template, request
import requests
import sqlite3
import os
import pandas as pd
import folium
from folium.plugins import MarkerCluster, HeatMap
from datetime import datetime

app = Flask(__name__)

DB_NAME = "searches.db"

# ---------------------------
# Database helpers
# ---------------------------
def init_db():
    if not os.path.exists(DB_NAME):
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute("""
            CREATE TABLE searches (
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
    c.execute("INSERT INTO searches (keyword, created_at) VALUES (?, ?)", (keyword, datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()

def get_recent_searches(limit=6):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT keyword, created_at FROM searches ORDER BY id DESC LIMIT ?", (limit,))
    rows = c.fetchall()
    conn.close()
    return rows

init_db()

# ---------------------------
# Nominatim geocoding (for radius searches)
# ---------------------------
def get_coordinates(place):
    geo_url = "https://nominatim.openstreetmap.org/search"
    params = {"q": place, "format": "json", "limit": 1}
    headers = {"User-Agent": "earthquake-flask-app/1.0 (+https://example.com)"}
    try:
        r = requests.get(geo_url, params=params, headers=headers, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if data:
                return float(data[0]["lat"]), float(data[0]["lon"])
    except Exception as e:
        print("Geocoding error:", e)
    return None, None

# ---------------------------
# USGS feed selection helper
# ---------------------------
FEED_MAP = {
    "1h": "all_hour",   # last hour
    "24h": "all_day",   # last 24 hours
    "7d": "all_week",   # last 7 days
    "30d": "all_month"  # last 30 days
}

def fetch_usgs_feed(feed_key):
    """Return parsed JSON from USGS summary feed (feed_key in FEED_MAP values)."""
    feed_name = FEED_MAP.get(feed_key, "all_day")
    url = f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{feed_name}.geojson"
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print("Error fetching USGS feed:", e)
        return {"features": []}

def fetch_usgs_nearby(lat, lon, maxradiuskm=500, starttime=None, endtime=None, minmagnitude=None, limit=200):
    """Use the USGS fdsnws API to find earthquakes near coordinates."""
    base = "https://earthquake.usgs.gov/fdsnws/event/1/query"
    params = {"format": "geojson", "latitude": lat, "longitude": lon, "maxradiuskm": maxradiuskm, "limit": limit}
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
        min_mag = request.form.get("min_mag", "")
        max_mag = request.form.get("max_mag", "")
        use_radius = request.form.get("use_radius") == "on"
        radius_km = request.form.get("radius_km", "500")

        # Save keyword to DB if not empty (for history)
        if keyword:
            save_search(keyword)

        # parse filters safely
        try:
            min_mag_f = float(min_mag) if min_mag not in (None, "") else None
        except:
            min_mag_f = None
        try:
            max_mag_f = float(max_mag) if max_mag not in (None, "") else None
        except:
            max_mag_f = None
        try:
            radius_km_f = float(radius_km) if radius_km not in (None, "") else 500
        except:
            radius_km_f = 500

        # --- Branch 1: Radius-based geocoded search (nearby) ---
        if use_radius and keyword:
            lat, lon = get_coordinates(keyword)
            if lat is None:
                context["message"] = f"Could not geocode '{keyword}'. Try a different place name."
                return render_template("index.html", **context)

            # For time filtering with fdsnws we can supply starttime — choose start based on time_range
            now = datetime.utcnow()
            if time_range == "1h":
                start = (now - pd.Timedelta(hours=1)).isoformat()
            elif time_range == "7d":
                start = (now - pd.Timedelta(days=7)).isoformat()
            elif time_range == "30d":
                start = (now - pd.Timedelta(days=30)).isoformat()
            else:
                start = (now - pd.Timedelta(days=1)).isoformat()  # default 24h
            end = now.isoformat()

            data = fetch_usgs_nearby(lat, lon, maxradiuskm=radius_km_f, starttime=start, endtime=end, minmagnitude=min_mag_f)
            features = data.get("features", [])

            # filter max magnitude if present
            if max_mag_f is not None:
                features = [f for f in features if (f["properties"]["mag"] is None) or (f["properties"]["mag"] <= max_mag_f)]

            # Build markers and heat points
            markers = []
            heat_points = []
            for f in features:
                mag = f["properties"]["mag"]
                place = f["properties"]["place"]
                coords = f["geometry"]["coordinates"]
                lon_q, lat_q = coords[0], coords[1]
                markers.append({"place": place, "mag": mag, "lat": lat_q, "lon": lon_q})
                # weight heat by magnitude if available
                heat_points.append([lat_q, lon_q, mag if mag is not None else 1])

            context["earthquakes"] = markers

            # Create folium map centered at the geocoded place
            m = folium.Map(location=[lat, lon], zoom_start=6)
            folium.Marker([lat, lon], popup=f"Search center: {keyword}", icon=folium.Icon(color="blue")).add_to(m)

            if markers:
                mc = MarkerCluster().add_to(m)
                for item in markers:
                    popup = f"{item['place']} — Mag {item['mag']}"
                    folium.CircleMarker(
                        location=[item["lat"], item["lon"]],
                        radius=4 + (item["mag"] if item["mag"] else 0),
                        popup=popup,
                        color="red",
                        fill=True,
                        fill_opacity=0.7
                    ).add_to(mc)

                # Add heatmap layer if enough points
                if len(heat_points) >= 2:
                    HeatMap(heat_points, radius=15, blur=10, max_zoom=6).add_to(m)

            context["map_html"] = m._repr_html_()
            return render_template("index.html", **context)

        # --- Branch 2: Keyword / feed-based search (no geocoding) ---
        # Use USGS quick feed for chosen time range
        feed_key = time_range if time_range in FEED_MAP else "24h"
        feed_data = fetch_usgs_feed(feed_key)
        features = feed_data.get("features", [])

        # If user provided keyword => filter by place text (with aliases)
        keyword_lower = keyword.lower()
        aliases = {
            "japan": ["japan", "honshu", "hokkaido", "kyushu", "shikoku", "okinawa"],
            "india": ["india", "andaman", "nicobar", "kashmir", "gujarat"],
            "turkey": ["turkey", "türkiye", "anatolia", "istanbul"]
        }
        expanded = [keyword_lower]
        if keyword_lower in aliases:
            expanded += aliases[keyword_lower]

        results = []
        heat_points = []
        for f in features:
            mag = f["properties"]["mag"]
            place = f["properties"]["place"]
            coords = f["geometry"]["coordinates"]
            lon_q, lat_q = coords[0], coords[1]

            # magnitude filters
            if mag is None:
                continue
            if min_mag_f is not None and mag < min_mag_f:
                continue
            if max_mag_f is not None and mag > max_mag_f:
                continue

            # if keyword empty -> accept all, else match expanded keywords in place
            if keyword == "" or any(k in place.lower() for k in expanded):
                results.append({"place": place, "mag": mag, "lat": lat_q, "lon": lon_q})
                heat_points.append([lat_q, lon_q, mag])

        context["earthquakes"] = results

        # Build folium map showing all results; center at world or mean coordinate
        if results:
            mean_lat = sum([r["lat"] for r in results]) / len(results)
            mean_lon = sum([r["lon"] for r in results]) / len(results)
            m = folium.Map(location=[mean_lat, mean_lon], zoom_start=2)
            mc = MarkerCluster().add_to(m)
            for r in results:
                popup = f"{r['place']} — Mag {r['mag']}"
                folium.CircleMarker(
                    location=[r["lat"], r["lon"]],
                    radius=3 + (r["mag"] if r["mag"] else 0),
                    popup=popup,
                    color="darkred",
                    fill=True,
                    fill_opacity=0.7
                ).add_to(mc)

            if len(heat_points) >= 2:
                HeatMap(heat_points, radius=12, blur=8).add_to(m)

            context["map_html"] = m._repr_html_()
        else:
            context["message"] = "No earthquakes matched your search/filters."

    # add recent searches
    context["recent"] = get_recent_searches()
    return render_template("index.html", **context)


# ---------------------------
# Run app
# ---------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
