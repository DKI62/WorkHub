from io import BytesIO

from openpyxl import Workbook
import pytest

from app.services.imports import COLUMNS, MAX_COLS
from conftest import login


def workbook(headers, data):
    file = BytesIO()
    book = Workbook()
    book.active.title = "Аналитика"
    book.active.append(headers)
    for row in data:
        book.active.append(row)
    book.save(file)
    book.close()
    return file.getvalue()


def upload(client, payload, commit=False, columns=None):
    return client.post("/api/import", params={"commit": commit},
                       data={"columns": columns} if columns else {},
                       files={"file": ("demo.xlsx", payload, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


def test_import_preview_commit_repeat(demo):
    admin = login(demo, "admin01")
    data = workbook(["ID", "Заказчик", "Название", "Стоимость", "Вознаграждение"],
                    [["XLS-1", "Бюро А", "Обработать выгрузку", "10.41", "4.25"]])
    mapping = '{"external_id":"ID"}'
    preview = upload(admin, data, columns=mapping).json()
    assert preview["new"] == 1 and not preview["committed"]
    assert admin.get("/api/orders").json() == []
    result = upload(admin, data, True, mapping).json()
    assert result["new"] == 1 and result["committed"]
    order = admin.get("/api/orders").json()[0]
    assert (order["cost"], order["reward"], order["source"]) == (1041, 425, "xlsx-demo")
    assert upload(admin, data, True, mapping).json()["duplicates"] == 1
    assert len(admin.get("/api/orders").json()) == 1


@pytest.mark.parametrize(("headers", "rows", "part"), [
    (["Внешний ID", "Заказчик", "Стоимость", "Вознаграждение"], [["XLS-1", "Бюро", 6, 3]], "столбцов"),
    (list(COLUMNS.values()), [["XLS-1", "Бюро", "Заказ", "", "", -3, 2, 1]], "Сумма"),
    (list(COLUMNS.values()), [["XLS-1", "Бюро", "Заказ", "", "", 7, 8, 1]], "вознаграждение"),
    (list(COLUMNS.values()), [["XLS-1", "Бюро", "Заказ", "", "", "=2+3", 2, 1]], "Формулы"),
    (list(COLUMNS.values()), [["XLS-1", "Бюро", "Заказ", "", "", 5, 2, 1]] * 2, "повторяется"),
])
def test_import_errors_rollback_entire_file(demo, headers, rows, part):
    admin = login(demo, "admin01")
    data = workbook(headers, rows)
    preview = upload(admin, data)
    assert preview.status_code == 200
    assert any(part in item["message"] for item in preview.json()["details"])
    response = upload(admin, data, True)
    assert response.status_code == 422
    assert not response.json()["committed"]
    assert admin.get("/api/orders").json() == []


def test_corrupt_xlsx_column_and_size_limits(demo):
    admin = login(demo, "admin01")
    assert upload(admin, b"not a zip").status_code == 422
    data = workbook([str(n) for n in range(MAX_COLS + 1)], [[1] * (MAX_COLS + 1)])
    assert upload(admin, data).status_code == 413
    assert upload(admin, b"x" * (4 * 1024 * 1024 + 1)).status_code == 413

