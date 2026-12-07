# Earthquake Monitor

A Flask web application that searches and visualizes recent earthquakes using data from the USGS Earthquake Hazards Program.

## Live Website

[Open Earthquake Monitor](https://earthquake-app-mukund.onrender.com/)

## Features

- Search by place keyword, with aliases for Japan, India and Turkey
- Time ranges: last hour, 24 hours, 7 days and 30 days
- Minimum and maximum magnitude filters
- Radius search around a geocoded place
- Interactive map with clustered markers and a heat map
- Recent search history stored in SQLite
- Optional 30-second auto-refresh

## Technologies

Python, Flask, Folium, Pandas, Requests, SQLite, HTML/CSS, Gunicorn, Render

## Data sources

- USGS Earthquake feeds and event API
- OpenStreetMap Nominatim geocoding

## Run locally

```bash
cd Earthquake
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000

## Limitation

On the free Render plan, local files such as the SQLite database are temporary, so search history can reset after a restart or redeploy.