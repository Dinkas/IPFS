import hashlib
import logging
import os
from typing import Annotated

import requests
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, Field

from uploader import picture
from uploader.picture import Tint

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("uploader")

NODE_URL = os.getenv("IPFS_NODE_URL", "http://localhost:8001").rstrip("/")

app = FastAPI(
    title="uploader",
    version="1.0",
    description=(
        "Берёт фотографию photo.jpg, подгоняет под ширину и высоту, перекрашивает, "
        "рисует цветную рамку и отправляет PNG в ipfs-node.\n\n"
        "Один и тот же файл с теми же размерами и оттенком даёт одну и ту же картинку, "
        "поэтому и CID будет тот же."
    ),
)


class GenerateResult(BaseModel):
    cid: str
    node: str = Field(description="Куда отправили картинку")
    size: int
    chunks: int
    sha256: str = Field(description="Хэш самой картинки, чтобы потом сверить скачанный файл")


def render(
    width: Annotated[int, Query(ge=16, le=2000)] = 800,
    height: Annotated[int, Query(ge=16, le=2000)] = 600,
    tint: Annotated[Tint, Query(description="Этим цветом красится фото и рамка")] = Tint.orange,
) -> bytes:
    path = picture.photo_path()
    if not os.path.exists(path):
        raise HTTPException(404, "положите свою картинку в uploader/uploader и назовите её photo.jpg")
    try:
        return picture.make_png(path, width, height, tint.value)
    except ValueError as error:
        raise HTTPException(422, str(error))


@app.get(
    "/preview",
    summary="Посмотреть картинку без загрузки",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}, "description": "PNG"}},
)
def preview(png: Annotated[bytes, Depends(render)]):
    return Response(content=png, media_type="image/png")


@app.post("/generate", summary="Нарисовать картинку и отправить на ноду")
def generate(png: Annotated[bytes, Depends(render)]) -> GenerateResult:
    try:
        resp = requests.put(
            f"{NODE_URL}/files",
            files={"file": ("photo.png", png, "image/png")},
            timeout=60,
        )
    except requests.RequestException as e:
        raise HTTPException(502, f"нода {NODE_URL} недоступна: {e}")
    if resp.status_code != 200:
        raise HTTPException(502, f"нода ответила {resp.status_code}: {resp.text}")

    body = resp.json()
    log.info("картинка %d байт загружена, CID %s", len(png), body["cid"])
    return GenerateResult(
        cid=body["cid"],
        node=NODE_URL,
        size=len(png),
        chunks=body["chunks"],
        sha256=hashlib.sha256(png).hexdigest(),
    )
