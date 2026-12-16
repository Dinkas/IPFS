import io

from fastapi.testclient import TestClient
from PIL import Image

from uploader import main
from uploader.picture import make_png

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n" #даем понять, что перед нами пнг
def sample_photo(tmp_path):
    image = Image.new("RGB", (40, 20), (200, 100, 50))
    path = tmp_path / "photo.jpg"
    image.save(path, format="JPEG")
    return str(path)

def open_png(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))

#Тесты генерации картинки

def test_png_is_png(tmp_path): #функция реально возвращает в формате пнг
    assert make_png(sample_photo(tmp_path), 16).startswith(PNG_SIGNATURE)

#картинка получила нужный размер и появилась рамка
def test_resize_uses_both_sides(tmp_path):
    image = open_png(make_png(sample_photo(tmp_path), width=40, height=20))
    assert image.size == (40, 20)
    #левый верхний угол - оранжевая рамка, её не было на исходной картинке
    assert image.getpixel((0, 0)) == (255, 140, 0)


def test_same_params_same_picture(tmp_path):
    path = sample_photo(tmp_path)
    assert make_png(path, 16, 16, "orange") == make_png(path, 16, 16, "orange")#байт в байт одинаковые
    assert make_png(path, 16, 16, "orange") != make_png(path, 16, 16, "blue")#разные

#проверка цветных рамок
def test_three_frame_colors(tmp_path):
    path = sample_photo(tmp_path)
    orange = open_png(make_png(path, 16, 16, "orange")).getpixel((0, 0))
    blue = open_png(make_png(path, 16, 16, "blue")).getpixel((0, 0))
    yellow = open_png(make_png(path, 16, 16, "yellow")).getpixel((0, 0))
    assert orange == (255, 140, 0)
    assert blue == (30, 90, 230)
    assert yellow == (250, 220, 0)

#тесты отправки картинки на ноду IPFS
class FakeNodeResponse: #после отправки картинки смотрим код состояния и json
    status_code = 200
    def json(self):
        return {"cid": "a" * 64, "size": 123, "chunks": 2, "replicated_to": []}


def test_generate_sends_png_to_node(tmp_path, monkeypatch):
    sent = {} #создаем пустой словарь

#подмена настоящей отправки файла
    def fake_put(url, files, timeout):
        sent["url"] = url #запомнили адрес
        sent["data"] = files["file"][1]#и байты картинки
        return FakeNodeResponse() #притворный ответ от ноды

#доходит до строчки отправки requests.put(...) но вместо сети попадает в fake_put
    monkeypatch.setenv("PHOTO_PATH", sample_photo(tmp_path))
    monkeypatch.setattr(main.requests, "put", fake_put) #подменяем нашу функцию put на ловушку
    client = TestClient(main.app)
    resp = client.post("/generate", params={"width": 32, "tint": "orange"})

    assert resp.status_code == 200
    assert resp.json()["cid"] == "a" * 64
    assert sent["url"].endswith("/files")
    assert sent["data"].startswith(PNG_SIGNATURE)

#если файла нет на диске
def test_generate_without_photo(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_PATH", str(tmp_path / "missing.jpg"))
    client = TestClient(main.app)
    resp = client.post("/generate")
    assert resp.status_code == 404
