from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from app.database import FILES_DIR, SessionLocal
from app.models import Asset
from app.services.assets import ensure_initial_version
from app.services.rendering import expire_sources


@pytest.mark.parametrize('kind', ['network', 'unknown'])
def test_legacy_uploaded_json_can_download_and_delete_without_forced_expiration(client, kind):
    identity = str(uuid4())
    folder = FILES_DIR / identity
    folder.mkdir()
    content = b'{"nodes":[],"edges":[]}'
    (folder / 'network.json').write_bytes(content)
    with SessionLocal() as session:
        asset = Asset(id=identity, type=kind, source_kind='upload', name='历史上传', original_name='my-network.json',
                      entry_url=f'/data-files/{identity}/network.json', byte_size=len(content), file_count=1)
        session.add(asset)
        session.flush()
        ensure_initial_version(session, asset)
        session.commit()
    expire_sources(datetime.now() + timedelta(days=365))
    response = client.get(f'/api/assets/{identity}/download')
    assert response.status_code == 200, response.text
    assert response.content == content
    assert response.headers['content-type'].startswith('application/json')
    assert 'my-network.json' in response.headers['content-disposition']
    assert client.delete(f'/api/assets/{identity}').status_code == 204
    assert not folder.exists()
