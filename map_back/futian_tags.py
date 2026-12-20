"""Recover routing and structure tags omitted from the registration GeoJSON."""
import json
import sys
from pathlib import Path

import osmium

if __name__ == "__main__":
    root, output = map(Path, sys.argv[1:])
    source = root / "flood_research/registration/roads.geojson"
    ids = {f["id"] for f in json.loads(source.read_text("utf8"))["features"]
           if f["properties"]["highway"].removesuffix("_link") in
           ("motorway", "trunk", "primary", "secondary", "tertiary")}
    result = {}
    pbf = root / "shenzhen/raw/registration/guangdong_fr.osm.pbf"
    for way in osmium.FileProcessor(str(pbf), osmium.osm.WAY):
        if way.id in ids:
            result[way.id] = [dict(way.tags), [str(n.ref) for n in way.nodes]]
    assert len(result) == len(ids)
    output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    print(len(result), "OSM ways")
