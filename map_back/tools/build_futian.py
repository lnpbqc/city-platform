"""Build public scenario layers from local, read-only inputs. See docs/futian.md."""
import csv
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer

from build_wong_tai_sin_flood import WEIGHTS, REGIONS

EVENT = 67


def breaks(scores):
    """Exact 1D Jenks DP on weighted unique values, using monotone optimal splits."""
    x, counts = np.unique(scores, return_counts=True)
    n = len(x)
    if n < 5:
        raise ValueError("Need five distinct scores")
    w, s, q = (np.r_[0., np.cumsum(counts * x**i)] for i in range(3))
    cost = q - s*s / np.maximum(w, 1)
    prev = []
    for k in range(2, 6):
        dp = np.full(n + 1, np.inf)
        split = np.zeros(n + 1, dtype=int)
        # Evaluate all midpoints at each recursion depth in one vectorized batch.
        left, right, lo, hi = (np.array([v]) for v in (k, n, k-1, n-1))
        while len(left):
            mid = (left + right)//2
            size = np.minimum(mid-1, hi) - lo + 1
            offset = size.cumsum() - size
            j = np.repeat(mid, size)
            i = np.arange(len(j)) + np.repeat(lo - offset, size)
            options = cost[i] + q[j]-q[i] - (s[j]-s[i])**2/(w[j]-w[i])
            best = np.minimum.reduceat(options, offset)
            pick = np.minimum.reduceat(np.where(options == np.repeat(best, size), i, n), offset)
            dp[mid], split[mid] = best, pick
            left, right = np.r_[left, mid+1], np.r_[mid-1, right]
            lo, hi = np.r_[lo, pick], np.r_[pick, hi]
            keep = left <= right
            left, right, lo, hi = (v[keep] for v in (left, right, lo, hi))
        cost = dp
        prev.append(split)
    ends = [n]
    for split in reversed(prev):
        ends.append(split[ends[-1]])
    return x[np.array(ends[::-1])-1].tolist()


def pieces(coords, pixels, nodes, valid, way):
    """Split at masked gaps, keeping genuine OSM nodes only at original vertices."""
    points, refs, hits = [], [], []
    for j, (a, b) in enumerate(zip(pixels, pixels[1:])):
        delta = b-a
        length = np.linalg.norm(delta)
        if length < 1e-10:
            continue
        cuts = [0., 1.]
        for axis in (0, 1):
            lo, hi = sorted((a[axis], b[axis]))
            for boundary in range(int(np.floor(lo))+1, int(np.ceil(hi))):
                cuts.append((boundary-a[axis])/delta[axis])
        cuts = np.unique(cuts)
        for t, u in zip(cuts, cuts[1:]):
            col, row = np.floor(a+delta*((t+u)/2)).astype(int)
            if not (0 <= row < valid.shape[0] and 0 <= col < valid.shape[1] and valid[row,col]):
                if hits:
                    yield points, refs, hits
                    points, refs, hits = [], [], []
                continue
            # Store intermediate vertices only at original nodes or mask boundaries.
            def vertex(frac):
                p = coords[j] + frac*(coords[j+1]-coords[j])
                node = nodes[j] if frac == 0 else nodes[j+1] if frac == 1 else f"{way}/{j}/{frac}"
                return p.round(8).tolist(), node
            if not hits:
                p, node = vertex(t)
                points.append(p)
                refs.append(node)
            elif t:
                points.pop()
                refs.pop()
            p, node = vertex(u)
            points.append(p)
            refs.append(node)
            hits.append((row, col, length*(u-t)))
    if hits:
        yield points, refs, hits


def project_grid(path):
    # Use the stored grid centres and solve for the exact rotated AEQD transform.
    reg = json.loads((path/"candidate.json").read_text())
    project = Transformer.from_crs(4326, reg["crs"], always_xy=True)
    xy = np.load(path/"candidate_coordinates.npz")
    grid = np.stack(project.transform(xy["lon"], xy["lat"]), axis=-1)
    basis = np.array([grid[0,1]-grid[0,0], grid[1,0]-grid[0,0]])
    inv = np.linalg.inv(basis)
    def to_pixel(lonlat):
        return (np.stack(project.transform(*lonlat.T), axis=-1)-grid[0,0]) @ inv + .5
    assert np.max(abs((grid-grid[0,0]) @ inv - np.indices(grid.shape[:2])[::-1].transpose(1,2,0))) < .001
    return to_pixel


def build(root, tags_file, out, archive):
    base = root/"flood_research"
    path = base/"registration"
    project = project_grid(path)
    static = np.load(base/"stage2/static.npz")
    valid = static["complete"]
    slope = static["SL_deg"]
    relative = np.load(base/"cnn_v2/terrain.npz")["relative_11_m"]
    tags = json.loads(tags_file.read_text("utf8"))
    events = json.loads((base/"cnn_v2/split.json").read_text())["train"]
    layers = []
    tests = []
    for version in ("cnn_v1", "cnn_v2"):
        pred = np.load(base/version/"test_predictions.npz")
        tests.append(pred["event"].tolist())
        layers.append(pred["peak_m"])
    assert tests[0] == tests[1] == list(range(65,81)) and not set(events).intersection(tests[0])
    event = np.load(base/f"stage2/event{EVENT}.npz")
    sim = np.stack([np.load(base/f"stage2/event{i:02d}.npz")["Hmax6h_m"] for i in events+tests[0]])
    stack = np.concatenate((sim, *layers, np.stack([event["R1H_roll_mm"], event["R6H_mm"], slope, relative])))
    assert np.isfinite(stack[:,valid]).all()
    features, averages, peaks = [], [], []
    for f in json.loads((path/"roads.geojson").read_text("utf8"))["features"]:
        way = str(f["id"])
        if way not in tags:
            continue
        t, nodes = tags[way]
        coords = np.array(f["geometry"]["coordinates"])
        assert len(coords) == len(nodes)
        typ = t["highway"]
        structure = next((k for k in ("bridge","tunnel") if t.get(k,"no") != "no"), "")
        if not structure and t.get("layer","0") != "0":
            structure = "layer"
        cover = t.get("covered","")
        access = next((t[k] for k in ("motorcar","motor_vehicle","vehicle","access") if k in t),"yes")
        oneway = t.get("oneway","yes" if typ.startswith("motorway") or t.get("junction")=="roundabout" else "no")
        names = list(dict.fromkeys(t[k] for k in ("name:zh","name","name:en","name:zh-Hant","ref") if t.get(k)))
        for idx, (line, refs, hits) in enumerate(pieces(coords, project(coords), nodes, valid, way)):
            rows, cols, lengths = zip(*hits)
            if sum(lengths)*20 < 1:
                continue
            vals = stack[:,rows,cols]
            average = np.average(vals, axis=1, weights=lengths)
            averages.append(average[:-4])
            peaks.append(vals[:-4].max(axis=1))
            props = dict(name=names[0] if names else "未命名道路", aliases=names, nodes=refs,
                         oneway=oneway, access=access, road_type=typ, weight=WEIGHTS[typ],
                         structure=structure, cover_type=cover, post_event="", audit_flag=False,
                         pending=bool(structure or cover in ("yes","limited")),
                         context=dict(zip(("rainHour","rainTotal","slope","relative"),average[-4:].round(3).tolist())))
            features.append(dict(type="Feature", id=f"sz-{way}-{idx}", properties=props,
                                 geometry=dict(type="LineString", coordinates=line)))
    avg, peak = np.array(averages), np.array(peaks)
    rated = np.array([not f["properties"]["pending"] for f in features])
    weights = np.array([f["properties"]["weight"] for f in features])
    scores = np.round(avg * weights[:,None], 6)
    limits = breaks(scores[rated,:len(events)].ravel())
    levels = np.searchsorted(limits[:4], scores)+1
    levels[~rated] = 0
    col = len(events)+32+tests[0].index(EVENT)
    for i, feature in enumerate(features):
        feature["properties"].update(depth_m=round(avg[i,col],5), peak_m=float(peak[i,col]),
                                     score=scores[i,col], level=int(levels[i,col]))
    coords = np.array([p for f in features for p in f["geometry"]["coordinates"]])
    bbox = [*coords.min(0), *coords.max(0)]
    save(out/"futian.json", dict(type="FeatureCollection", observations=[], bbox=bbox,
                                 limits=limits, features=features))
    start = len(events)
    np.savez_compressed(archive, ids=[f["id"] for f in features], events=tests[0],
                        sources=["MIKE+", "V1", "V2"], limits=limits,
                        **{k: v[:,start:].reshape(len(features),3,16) for k,v in
                           dict(mean_m=avg, peak_m=peak, levels=levels).items()})
    print(len(features), limits, np.bincount(levels[:,col]), bbox)


def save(file, data):
    file.write_text(json.dumps(data, ensure_ascii=False, separators=(",",":"), allow_nan=False), "utf8")

def hongkong(root, out):
    # Smooth DSM over ~150 m and estimate surrounding surface gradient, not road grade.
    with rasterio.open(next((root/"shared/raw").glob("*N22_00_E114_00_DEM.tif"))) as ds:
        tile = ds.read(1, masked=True).astype(float).filled(np.nan)
        transform = ~ds.transform
        dx, dy = ds.res
    with (root/"hongkong/raw/daily_HKO_RF_2023.csv").open(encoding="utf-8-sig") as f:
        daily = [float(row[3]) for row in csv.reader(f)
                 if row[:3] in (["2023","9","7"],["2023","9","8"]) and row[4]=="C"]
    assert len(daily)==2
    result = {}
    for region in ["full-extent", *REGIONS]:
        roads = json.loads((out/f"{region}.json").read_text("utf8"))["features"]
        mids, lengths = [], []
        for road in roads:
            pts = np.array(road["geometry"]["coordinates"])
            delta = np.diff(pts, axis=0)
            dist = np.linalg.norm(delta*[102950,110740], axis=1)
            count = np.maximum(1, np.ceil(dist/15).astype(int))
            frac = (np.arange(count.sum())+.5-np.repeat(count.cumsum()-count,count))/np.repeat(count,count)
            mids.append(np.repeat(pts[:-1],count,axis=0)+np.repeat(delta,count,axis=0)*frac[:,None])
            lengths.append(np.repeat(dist/count,count))
        x,y = transform * tuple(np.concatenate(mids).T)
        x,y = x.astype(int), y.astype(int)
        def smooth(a,b):
            return sum(tile[y+b+i,x+a+j] for i in range(-2,3) for j in range(-2,3))/25
        gradient = np.hypot((smooth(1,0)-smooth(-1,0))/(2*dx*102950),
                            (smooth(0,1)-smooth(0,-1))/(2*dy*110740))
        offsets = np.cumsum([0]+[len(q) for q in lengths[:-1]])
        weights = np.concatenate(lengths)
        slopes = np.add.reduceat(np.degrees(np.arctan(gradient))*weights, offsets)/np.add.reduceat(weights, offsets)
        result[region] = {road["id"]: round(float(v),2) for road,v in zip(roads,slopes) if np.isfinite(v)}
    save(out/"hk-context.json", dict(rainTotal=round(sum(daily),1), slopes=result))


if __name__ == "__main__":
    root, tags_file, out, archive = map(Path, sys.argv[1:])
    build(root, tags_file, out, archive)
    hongkong(root, out)
