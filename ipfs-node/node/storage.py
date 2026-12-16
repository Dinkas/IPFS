"""где нода хранит блоки и манифесты
два варианта: в файлах на диске и в Postgres
если задана переменная DATABASE_URL, берётся Postgres, иначе файлы
"""
import logging
import os
import time
import uuid
from abc import ABC, abstractmethod
import psycopg
log = logging.getLogger(__name__)

BLOCKS = "blocks"
MANIFESTS = "manifests"
KINDS = (BLOCKS, MANIFESTS)

def check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"неизвестный тип данных: {kind}")

#любое хранилище должно иметь ровно два метода get и put
class Storage(ABC):
    @abstractmethod
    def get(self, kind: str, cid: str):
        """вернуть данные по CID или None, если у нас такого нет"""

    @abstractmethod
    def put(self, kind: str, cid: str, data: bytes) -> None:
        """сохранить данные. если такой CID уже есть, ничего не делать"""

class FileStorage(Storage):
    """каждый блок - отдельный файл с именем = CID"""

    def __init__(self, root: str):
        self.root = root #запоминаем путь к папке внутри самого объекта

#Составляем точный адрес 
    def _path(self, kind: str, cid: str) -> str:
        check_kind(kind)
        return os.path.join(self.root, kind, cid)

#Метод чтения get
    def get(self, kind: str, cid: str):
        path = self._path(kind, cid)
        if not os.path.exists(path):
            return None
        #открывает найденный файл
        with open(path, "rb") as f:
            return f.read()
#Метод записи put
    def put(self, kind: str, cid: str, data: bytes) -> None:
        path = self._path(kind, cid)
        if os.path.exists(path):
            # одинаковый CID = одинаковое содержимое, перезаписывать незачем
            return
        #os.path.dirname(path) отрезает от полного пути имя файла, оставляя только путь к папке
        os.makedirs(os.path.dirname(path), exist_ok=True)
        #пишем во временный файл и потом переименовываем.если нода упадёт
        #посреди записи, недописанный блок не будет лежать под настоящим CID
        tmp_path = f"{path}.{uuid.uuid4().hex}.tmp"
        with open(tmp_path, "wb") as f:
            f.write(data)
        os.replace(tmp_path, path)


class PostgresStorage(Storage):
    """две одинаковые таблицы: blocks и manifests, в каждой cid и data
    Имя таблицы нельзя передать через %s, поэтому оно подставляется прямо
    в строку запроса. Это безопасно только потому, что check_kind
    пропускает лишь два известных имени
    """

    def __init__(self, url: str, attempts: int = 15):
        self.url = url
        # база в docker compose может подняться чуть позже ноды, поэтому пробуем несколько раз
        for attempt in range(1, attempts + 1):
            try:
                self._create_tables()
                return
            except psycopg.OperationalError as e:
                if attempt == attempts:
                    raise
                log.warning("Postgres пока недоступен (%s), попытка %d из %d", e, attempt, attempts)
                time.sleep(2)

#открываем связь с базой
    def _connect(self) -> psycopg.Connection:
        #новое соединение на каждый запрос
        #без connect_timeout подключение к недоступной базе может висеть бесконечно
        return psycopg.connect(self.url, connect_timeout=5)

#создаем таблицы при старте
    def _create_tables(self) -> None:
        with self._connect() as conn: #открывает новое соединение с базой
            for kind in KINDS:
                #отправляет SQL-команду в базу данных на выполнение
                conn.execute(
                    f"CREATE TABLE IF NOT EXISTS {kind} ("
                    "cid TEXT PRIMARY KEY, data BYTEA NOT NULL)"
                )

#достаем блок из базы
    def get(self, kind: str, cid: str):
        check_kind(kind)
        with self._connect() as conn:
            row = conn.execute(f"SELECT data FROM {kind} WHERE cid = %s", (cid,)).fetchone()
        if row is None:
            return None
        return row[0]
#сохраняем блок в базу 
    def put(self, kind: str, cid: str, data: bytes) -> None:
        check_kind(kind)
        with self._connect() as conn:
            conn.execute(
                #если такой cid уже есть в таблице, то он просит не проигнорить
                f"INSERT INTO {kind} (cid, data) VALUES (%s, %s) ON CONFLICT (cid) DO NOTHING",
                (cid, data),
            )

#PostgresStorage, либо FileStorage
def make_storage() -> Storage: 
    #читает переменную окружения DATABASE_URL
    url = os.getenv("DATABASE_URL")
    if url:
        return PostgresStorage(url) #создает и возвращает хранилище в PostgreSQL
    return FileStorage(os.getenv("DATA_DIR", "data"))
