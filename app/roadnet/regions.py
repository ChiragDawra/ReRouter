"""Regions ReRouter can download from OpenStreetMap.

A region is a bounding box (south, west, north, east) in degrees. The default covers
Chandigarh, Mohali, Panchkula, Zirakpur, Banur and Rajpura, so Chitkara University sits inside it.
Add your own region here and run `python scripts/fetch_network.py --region <key>`.
"""

REGIONS = {
    "tricity": {
        "name": "Chandigarh Tricity & Rajpura",
        "bbox": (30.45, 76.56, 30.80, 76.93),
        "center": (30.66, 76.76),
        "zoom": 12,
        "timezone": "Asia/Kolkata",
        # Quick-pick places. Each entry is a list of names to try in the offline place search;
        # the first one found in the downloaded data is used, missing ones are skipped.
        "landmarks": [
            ["Chitkara University"],
            ["ISBT Sector 43", "Inter State Bus Terminal Sector 43", "ISBT 43", "Sector 43 Bus Stand"],
            ["Elante Mall", "Nexus Elante", "Elante"],
            ["PGIMER", "Post Graduate Institute of Medical Education and Research"],
            ["Chandigarh International Airport", "Shaheed Bhagat Singh International Airport", "Chandigarh Airport"],
            ["Sukhna Lake"],
            ["Rajpura Junction", "Rajpura Railway Station", "Rajpura"],
            ["Chandigarh Railway Station", "Chandigarh Junction"],
        ],
    },
    "chandigarh": {
        "name": "Chandigarh city",
        "bbox": (30.66, 76.70, 30.79, 76.85),
        "center": (30.735, 76.775),
        "zoom": 13,
        "timezone": "Asia/Kolkata",
        "landmarks": [
            ["ISBT Sector 43", "Inter State Bus Terminal Sector 43", "ISBT 43"],
            ["Elante Mall", "Nexus Elante", "Elante"],
            ["PGIMER", "Post Graduate Institute of Medical Education and Research"],
            ["Sukhna Lake"],
            ["Rock Garden", "Nek Chand Rock Garden"],
            ["Chandigarh Railway Station", "Chandigarh Junction"],
        ],
    },
}

DEFAULT_REGION = "tricity"
