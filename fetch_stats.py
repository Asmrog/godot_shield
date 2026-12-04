import os
import requests
import csv
from datetime import datetime


REPO = "Asmrog/godot_shield"
TOKEN = os.environ.get("TRAFFIC_TOKEN")

if not TOKEN:
    print("Error: TRAFFIC_TOKEN environment variable not set.")
    exit(1)

HEADERS = {
    "Authorization": f"token {TOKEN}",
    "Accept": "application/vnd.github.v3+json"
}

def fetch_traffic():
    print(f"Fetching traffic data for {REPO}...")
    
    try:
       
        views_res = requests.get(f"https://api.github.com/repos/{REPO}/traffic/views", headers=HEADERS)
        views_res.raise_for_status()
        views_data = views_res.json()

       
        clones_res = requests.get(f"https://api.github.com/repos/{REPO}/traffic/clones", headers=HEADERS)
        clones_res.raise_for_status()
        clones_data = clones_res.json()

        date_str = datetime.now().strftime("%Y-%m-%d")
        
        total_views = views_data.get("count", 0)
        unique_visitors = views_data.get("uniques", 0)
        total_clones = clones_data.get("count", 0)
        unique_cloners = clones_data.get("uniques", 0)

        file_path = "traffic.csv"
        file_exists = os.path.isfile(file_path)

        with open(file_path, mode="a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(["Date", "Total Views", "Unique Visitors", "Total Clones", "Unique Cloners"])
            writer.writerow([date_str, total_views, unique_visitors, total_clones, unique_cloners])
        
        print(f"✅ Successfully saved traffic data for {date_str}")

    except Exception as e:
        print(f"❌ Error fetching data: {e}")
        exit(1)

if __name__ == "__main__":
    fetch_traffic()