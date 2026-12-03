import base64
from fastapi.testclient import TestClient
from app import app


def test_local_image_serves_original_bytes_and_rejects_non_images(tmp_path):
    client = TestClient(app)
    image = tmp_path / '画像 space.png'
    data = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')
    image.write_bytes(data)
    response = client.get('/api/local-path/image', params={'path': str(image)})
    assert response.status_code == 200
    assert response.headers['content-type'] == 'image/png'
    assert response.content == data
    image.write_text('<script>not an image</script>')
    assert client.get('/api/local-path/image', params={'path': str(image)}).status_code == 415
    assert client.get('/api/local-path/image', params={'path': 'relative.png'}).status_code == 400
    assert client.get('/api/local-path/image', params={'path': str(tmp_path/'absent.png')}).status_code == 404
