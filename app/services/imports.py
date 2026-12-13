from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import Problem, write
from ..models import Direction, Order
from ..schemas import OrderInput
from ..security import Identity
from .orders import event

MAX_XLSX = 4 * 1024 * 1024
MAX_EXPANDED = 24 * 1024 * 1024
MAX_SHEETS, MAX_ROWS, MAX_COLS = 12, 1500, 30
SOURCE = "xlsx-demo"
COLUMNS = {
    "external_id": "Внешний ID", "client": "Заказчик", "title": "Название",
    "description": "Описание", "requirements": "Требования",
    "cost": "Стоимость", "reward": "Вознаграждение", "priority": "Приоритет",
}
REQUIRED = {"external_id", "client", "title", "cost", "reward"}
ParsedWorkbook = tuple[list[tuple[str, int, dict]], list[dict], int]


def xlsx_archive(content: bytes) -> None:
    if not content or len(content) > MAX_XLSX:
        raise Problem(413, "Загрузите XLSX размером до 4 МБ")
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            names = {member.filename for member in members}
            if (len(names) != len(members) or len(members) > 160
                    or sum(member.file_size for member in members) > MAX_EXPANDED):
                raise Problem(413, "Превышены лимиты архива XLSX")
            if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                raise ValueError("invalid XLSX structure")
            for member in members:
                name = member.filename.lower()
                path = PurePosixPath(name)
                if (path.is_absolute() or ".." in path.parts or "\\" in name
                        or member.flag_bits & 1 or "vbaproject" in name
                        or "externallink" in name or "/embeddings/" in name):
                    raise ValueError("unsupported archive member")
                if name.endswith((".xml", ".rels")):
                    xml = archive.read(member).replace(b"\x00", b"").lower()
                    if b"<!doctype" in xml or b"<!entity" in xml or b'targetmode="external"' in xml or b"targetmode='external'" in xml:
                        raise ValueError("unsupported XML features")
    except (BadZipFile, CompressionError, ValueError, RuntimeError, NotImplementedError, OSError) as error:
        raise Problem(422, "Некорректная или неподдерживаемая структура XLSX") from error


def mapping(payload: str) -> dict[str, str]:
    if not payload:
        return COLUMNS.copy()
    try:
        custom = json.loads(payload)
        if not isinstance(custom, dict) or not custom.keys() <= COLUMNS.keys():
            raise ValueError
        if any(not isinstance(value, str) or not 1 <= len(value.strip()) <= 100 for value in custom.values()):
            raise ValueError
        result = COLUMNS | {key: value.strip() for key, value in custom.items()}
        if len(set(result.values())) != len(result):
            raise ValueError
        return result
    except (TypeError, ValueError) as error:
        raise Problem(422, "Некорректное сопоставление столбцов") from error


def cents(value: object) -> int:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or not Decimal(0) <= amount <= Decimal(1_000_000):
            raise ValueError
        rounded = amount.quantize(Decimal("0.01"))
        if amount != rounded:
            raise ValueError
        return int(rounded * 100)
    except (InvalidOperation, ValueError) as error:
        raise ValueError("Сумма должна быть неотрицательным числом с точностью до цента") from error


def parse(content: bytes, columns: dict[str, str]) -> ParsedWorkbook:
    xlsx_archive(content)
    rows = []
    errors = []
    seen = set()
    duplicate_rows = 0

    def issue(sheet: str, row: int, message: str) -> None:
        errors.append({"sheet": sheet, "row": row, "message": message})

    try:
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if not 1 <= len(book.worksheets) <= MAX_SHEETS:
                raise Problem(413, "Превышен лимит листов XLSX")
            for sheet in book.worksheets:
                if (sheet.max_row or 0) > MAX_ROWS + 1 or (sheet.max_column or 0) > MAX_COLS:
                    raise Problem(413, "Превышен лимит строк или столбцов XLSX")
                sheet.reset_dimensions()
                positions = {}
                for row_index, cells in enumerate(sheet.iter_rows(), 1):
                    if row_index > MAX_ROWS + 1 or len(cells) > MAX_COLS:
                        raise Problem(413, "Превышен лимит строк или столбцов XLSX")
                    values = [cell.value for cell in cells]
                    if row_index == 1:
                        headings = [str(value).strip() if value is not None else "" for value in values]
                        used = [name for name in headings if name in columns.values()]
                        if len(used) != len(set(used)):
                            issue(sheet.title, 1, "Имена сопоставленных столбцов должны быть уникальны")
                            break
                        positions = {field: headings.index(name) for field, name in columns.items() if name in headings}
                        missing = REQUIRED - positions.keys()
                        if missing:
                            issue(sheet.title, 1, "Нет столбцов " + ", ".join(columns[key] for key in sorted(missing)))
                            break
                        continue
                    if not any(value is not None for value in values):
                        continue
                    if any(cell.data_type == "f" for cell in cells):
                        issue(sheet.title, row_index, "Формулы не поддерживаются")
                        continue
                    raw = {field: values[index] if index < len(values) else None for field, index in positions.items()}
                    for field in ("external_id", "client", "title", "description", "requirements"):
                        value = raw.get(field)
                        raw[field] = str(value).strip() if value is not None else ""
                    try:
                        for field in ("cost", "reward"):
                            raw[field] = cents(raw.get(field))
                        if raw.get("priority") is None:
                            raw["priority"] = 0
                        validated = OrderInput(direction_id=1, **raw)
                    except ValidationError as error:
                        issue(sheet.title, row_index, "Проверьте поля " + ", ".join(
                            ".".join(map(str, item["loc"])) or "стоимость и вознаграждение"
                            for item in error.errors(include_input=False)))
                        continue
                    except ValueError as error:
                        issue(sheet.title, row_index, str(error))
                        continue
                    if validated.external_id in seen:
                        duplicate_rows += 1
                        issue(sheet.title, row_index, "Внешний ID повторяется в файле")
                        continue
                    seen.add(validated.external_id)
                    rows.append((sheet.title, row_index, validated.model_dump(exclude={"direction_id"})))
                else:
                    if not positions:
                        issue(sheet.title, 1, "Лист пуст")
        finally:
            book.close()
    except Problem:
        raise
    except Exception as error:
        raise Problem(422, "Не удалось прочитать книгу XLSX") from error
    return rows, errors, duplicate_rows


def import_orders(db: Session, actor: Identity, parsed: ParsedWorkbook, commit: bool) -> dict:
    actor.admin()
    rows, input_errors, repeated = parsed
    errors = list(input_errors)
    with (write(db) if commit else db.begin()):
        stored = set(db.scalars(select(Order.external_id).where(Order.source == SOURCE)))
        directions = dict(db.execute(select(Direction.name, Direction.id).where(Direction.active.is_(True))).all())
        new = []
        duplicates = repeated
        for sheet, row, values in rows:
            if values["external_id"] in stored:
                duplicates += 1
            elif sheet not in directions:
                errors.append({"sheet": sheet, "row": row, "message": "Направление не найдено или отключено"})
            else:
                new.append(Order(source=SOURCE, direction_id=directions[sheet], **values))
        saved = commit and not errors
        if saved and new:
            db.add_all(new)
            event(db, "xlsx_imported", actor=actor.id, detail=f"Новых заказов: {len(new)}")
        return {"new": len(new), "duplicates": duplicates, "errors": len(errors), "details": errors,
                "committed": saved,
                "preview": [{"external_id": order.external_id, "title": order.title,
                             "cost": order.cost, "reward": order.reward} for order in new[:20]]}
