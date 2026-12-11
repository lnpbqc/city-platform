"""Generate the Wong Tai Sin pilot with map_back's GIS environment."""
import argparse
import re
import csv
import json
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from shapely.geometry import LineString, box, mapping
from shapely.ops import transform

# Original OSM ways flagged during the 2026-12-11 audit of extreme depths.
REVIEW_WAYS = {
    294923493, 561219898, 561312061, 561312065, 1120727257, 1120940585,
    1121028749, 1121169293, 1132725264, 1426458114, 1497631967, 1590344533,
    1590344534, 1590344535, 1590344536, 1590344537, 1590410404,
}

REGIONS = {
    "wong-tai-sin": (114.187, 22.337, 114.204, 22.348),
    "kwun-tong": (114.216, 22.306, 114.234, 22.321),
    "mong-kok": (114.161, 22.313, 114.177, 22.328),
    "diamond-hill": (114.197, 22.333, 114.212, 22.344),
}
MAIN_ROAD_WEIGHTS = {"tertiary": 1.1, "secondary": 1.3, "primary": 1.5, "trunk": 1.5, "motorway": 1.5}
WEIGHTS = {**MAIN_ROAD_WEIGHTS, **{f"{road}_link": weight for road, weight in MAIN_ROAD_WEIGHTS.items()}}


def post_event_date(tags):
    # Earliest possible date for an imprecise year or month.
    for key in ("opening_date", "start_date"):
        value = tags.get(key, "")
        if re.fullmatch(r"[0-9]{4}(-[0-9]{2}){0,2}", value):
            earliest = (value + "-01-01")[:10]
            if earliest > "2023-09-08":
                return f"{key}={value}"
    return ""


def depths(line, raster, values):
    """Split each projected edge at every raster grid crossing."""
    total = peak = covered = 0.
    for start, end in zip(line.coords, list(line.coords)[1:]):
        start = np.array(start)
        delta = np.array(end) - start
        length = np.linalg.norm(delta)
        if not length:
            continue
        cuts = [0., 1.]
        for axis, origin in enumerate((raster.bounds.left, raster.bounds.bottom)):
            lo, hi = sorted((start[axis], end[axis]))
            step = raster.res[axis]
            grid = origin + np.arange(np.floor((lo-origin)/step)+1, np.ceil((hi-origin)/step))*step
            if grid.size:
                cuts.extend((grid-start[axis])/delta[axis])
        cuts = np.unique(cuts)
        for lo, hi in zip(cuts, cuts[1:]):
            row, col = raster.index(*(start + delta*((lo+hi)/2)))
            depth = float(values[row, col])
            total += length*(hi-lo)*depth
            covered += length*(hi-lo)
            peak = max(peak, depth)
    return total/covered, peak


def jenks(values, classes):
    ordered = np.sort(values)
    count = len(ordered)
    sums = np.r_[0, ordered.cumsum()]
    squares = np.r_[0, (ordered**2).cumsum()]
    costs = np.full(count+1, np.inf)
    costs[0] = 0
    splits = {}
    for k in range(1, classes+1):
        next_costs = np.full(count+1, np.inf)
        for end in range(k, count+1):
            starts = np.arange(k-1, end)
            options = costs[starts]+squares[end]-squares[starts]-(sums[end]-sums[starts])**2/(end-starts)
            start = starts[options.argmin()]
            next_costs[end] = options.min()
            splits[k, end] = start
        costs = next_costs
    limits = []
    for k in range(classes, 0, -1):
        limits.append(float(ordered[count-1]))
        count = splits[k, count]
    return limits[::-1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--region", choices=[*REGIONS, "full-extent"], default="wong-tai-sin")
    args = parser.parse_args()
    full_extent = args.region == "full-extent"
    zero_only = 0
    features = []
    with rasterio.open(args.source/"HK_20230907_Maxflood_depth.tif") as raster:
        project = Transformer.from_crs(4326, raster.crs, always_xy=True).transform
        inverse = Transformer.from_crs(raster.crs, 4326, always_xy=True).transform
        if full_extent:
            window = box(*raster.bounds)
            bounds = transform(inverse, window).bounds
        else:
            bounds = REGIONS[args.region]
            window = box(*bounds)
        values = raster.read(1)
        with (args.source/"processed/hongkong_roads.geojson").open(encoding="utf8") as stream:
            for record in json.load(stream)["features"]:
                tags = record["properties"]
                category = tags["highway"]
                if category not in WEIGHTS:
                    continue
                structure = ""
                if tags.get("bridge", "no") != "no":
                    structure = "bridge"
                elif tags.get("tunnel", "no") != "no":
                    structure = "tunnel"
                elif tags.get("layer", "0") != "0":
                    structure = "layer"
                line = LineString(record["geometry"]["coordinates"])
                clipped = (transform(project, line) if full_extent else line).intersection(window)
                parts = getattr(clipped, "geoms", [clipped])
                for index, part in enumerate(parts):
                    if part.geom_type != "LineString" or part.is_empty:
                        continue
                    mean, peak = depths(part if full_extent else transform(project, part), raster, values)
                    if full_extent and peak == 0:
                        zero_only += 1
                    if full_extent:
                        part = transform(inverse, part)
                    props = dict(name=tags.get("name:zh") or tags.get("name") or "未命名道路", aliases=sorted({tags[k] for k in ("name","name:en","name:zh-Hans","name:zh-Hant") if tags.get(k)}), road_type=category,
                                 depth_m=round(mean,5), peak_m=round(peak,5), weight=WEIGHTS[category], score=round(mean*WEIGHTS[category],6))
                    # Preserve shared OSM nodes. Boundary cuts get private IDs.
                    nodes = {tuple(round(v, 7) for v in xy): node
                             for xy, node in zip(line.coords, tags["osm_node_ids"])}
                    props["nodes"] = [nodes.get(tuple(round(v, 7) for v in xy),
                                               f"{record['id']}-{index}-cut-{j}")
                                      for j, xy in enumerate(part.coords)]
                    props["oneway"] = tags.get("oneway", "yes" if category == "motorway" or tags.get("junction") == "roundabout" else "no")
                    props["access"] = tags.get("motorcar", tags.get("motor_vehicle", tags.get("vehicle", tags.get("access", "yes"))))
                    props["cover_type"] = tags.get("covered", "")
                    props["post_event"] = post_event_date(tags)
                    props["audit_flag"] = int(tags["osm_way_id"]) in REVIEW_WAYS
                    props["structure"] = structure
                    props["pending"] = bool(structure) or props["cover_type"] in ("yes", "limited") or bool(props["post_event"]) or props["audit_flag"]
                    features.append(dict(type="Feature", id=f"{record['id']}-{index}", properties=props, geometry=mapping(part)))
    if full_extent:
        limits = jenks([f["properties"]["score"] for f in features
                        if not f["properties"]["pending"]], 5)
    else:
        reference = args.output.with_name("full-extent.json")
        limits = json.loads(reference.read_text(encoding="utf8"))["limits"]

    for item in features:
        p = item["properties"]
        p["level"] = 0 if p["pending"] else int(np.searchsorted(limits[:4], p["score"]))+1
    observations = []
    with next(args.source.glob("Validation*.csv")).open(encoding="utf-8-sig") as stream:
        for row in csv.reader(stream):
            if not row or not row[0].isdigit():
                continue
            lon, lat, simulated, observed = map(float, row[1:5])
            if bounds[0] <= lon <= bounds[2] and bounds[1] <= lat <= bounds[3]:
                observations.append(dict(id=row[0], lon=lon, lat=lat, simulated=simulated, observed=observed))
    args.output.write_text(json.dumps(dict(type="FeatureCollection", observations=observations, bbox=bounds, limits=limits, features=features),
                                      ensure_ascii=False, separators=(",",":")), encoding="utf8")
    print(len(features), limits, "zero-only included:", zero_only)


if __name__ == "__main__":
    main()
