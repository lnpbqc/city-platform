import io

import numpy as np
from PIL import Image
from rasterio.io import MemoryFile
from rasterio.transform import from_origin


def upload(client, data, name='image.png'):
    task = client.post('/api/oem/tasks', json={'name': '上传影像任务'}).json()
    response = client.post(f"/api/oem/tasks/{task['id']}/images", files={'file': (name, data)})
    assert response.status_code == 201, response.text
    return task, response.json()


def test_geotiff_embedded_coordinates_and_nodata_are_preserved(client):
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=8, height=6, count=3, dtype='uint8', crs='EPSG:3857',
                transform=from_origin(12617000, 2638000, .5, .5), nodata=0) as source:
            pixels = np.full((3, 6, 8), 150, np.uint8)
            pixels[:, 2, 3] = 0
            source.write(pixels)
        _, batch = upload(client, memory.read(), 'own.tif')
    assert batch['status'] == 'positioning' and batch['image_info']['has_georeference']
    assert client.post(f"/api/oem/batches/{batch['id']}/submit").status_code == 409
    result = client.post(f"/api/oem/batches/{batch['id']}/prepare-image", json={'mode': 'embedded'})
    assert result.status_code == 200, result.text
    prepared = result.json()
    assert prepared['status'] == 'prepared'
    raw = client.get(f"/api/assets/{prepared['input_asset_id']}/download")
    with MemoryFile(raw.content) as memory, memory.open() as source:
        assert source.crs.to_epsg() == 3857 and source.shape == (6, 8)
        assert source.transform == from_origin(12617000, 2638000, .5, .5)
        assert source.dataset_mask()[2, 3] == 0
        assert source.dataset_mask()[0, 0] == 255


def points():
    return [{'x': 0, 'y': 0, 'longitude': 113.3, 'latitude': 23.001},
        {'x': 8, 'y': 0, 'longitude': 113.301, 'latitude': 23.001},
        {'x': 0, 'y': 6, 'longitude': 113.3, 'latitude': 23}]


def test_png_control_points_preview_and_inner_selection(client):
    image = Image.new('RGBA', (8, 6), (120, 70, 40, 255))
    image.putpixel((3, 2), (120, 70, 40, 0))
    buffer = io.BytesIO(); image.save(buffer, 'PNG')
    _, batch = upload(client, buffer.getvalue())
    payload = {'mode': 'control_points', 'points': points()}
    preview = client.post(f"/api/oem/batches/{batch['id']}/placement-preview", json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()['rmse_m'] < .001
    assert preview.json()['overlay_url'].startswith('data:image/png;base64,')
    payload['geometry'] = {'type': 'Polygon', 'coordinates': [[[113.3, 23], [113.301, 23], [113.3, 23.001], [113.3, 23]]]}
    prepared = client.post(f"/api/oem/batches/{batch['id']}/prepare-image", json=payload)
    assert prepared.status_code == 200, prepared.text
    raw = client.get(f"/api/assets/{prepared.json()['input_asset_id']}/download")
    with MemoryFile(raw.content) as memory, memory.open() as source:
        assert 0 < np.count_nonzero(source.dataset_mask()) < 8 * 6
        assert source.crs.to_epsg() == 3857
    invalid = {**payload, 'points': [{'x': x, 'y': 0, 'longitude': 113.3+x*.001, 'latitude': 23} for x in (0, 2, 4)]}
    rejected = client.post(f"/api/oem/batches/{batch['id']}/placement-preview", json=invalid)
    assert rejected.status_code == 422 and '共线' in rejected.text


def test_jpeg_exif_orientation_uses_the_same_pixel_coordinates_as_preview(client):
    image = Image.new('RGB', (8, 6), (120, 70, 40))
    exif = image.getexif(); exif[274] = 6
    buffer = io.BytesIO(); image.save(buffer, 'JPEG', exif=exif)
    _, batch = upload(client, buffer.getvalue(), 'rotated.jpg')
    assert batch['image_info']['width'] == 6 and batch['image_info']['height'] == 8
    thumbnail = client.get(batch['image_url'])
    assert Image.open(io.BytesIO(thumbnail.content)).size == (6, 8)
