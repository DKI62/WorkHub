import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from secrets import token_urlsafe
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .db import Problem, Settings, database, now, write
from .models import Direction, Ledger, LoginSession, Order, Review, State, Submission, User
from .security import PASSWORDS
from .services.finance import pdf, weekly
from .services.imports import COLUMNS
from .services.orders import event

DIRECTIONS = ("Аналитика", "Маркетинг", "Тестирование", "Контент", "Исследования", "Обработка данных", "Технические задачи")
COMPANIES = ("Студия Контурия", "Лаборатория Иней", "Компания Листопад", "Бюро Меридиана")
TASKS = (
    ("Сводка по рекламным каналам", "Проверить расхождения в выгрузке"),
    ("Разметка кампании «Фасет»", "Подготовить план размещения"),
    ("Проверка мобильной витрины", "Проверить сценарий оформления"),
    ("Карточки для коллекции «Таль»", "Обновить заголовки коллекции"),
    ("Аудит каталога конкурентов", "Собрать подборку и источники"),
    ("Нормализация товарного списка", "Сверить единицы измерения"),
    ("Проверка резервных копий", "Подготовить отчёт о проверке"),
)
NAMES = ("Мира Седова", "Лев Власов", "Яна Ильина", "Тимур Ланин", "Соня Гранова",
         "Роман Ливин", "Кира Мельник", "Илья Дымов", "Вера Лисова", "Адам Ярин",
         "Мила Холодова", "Денис Снегин", "Инга Ветрина", "Пётр Осин", "Рита Камнева",
         "Лука Полянский", "Нина Волина", "Олег Миров")


def seed(db: Session, root: Path, admin_count: int, executor_count: int, *, accounts_only: bool = False) -> Path | None:
    with db.begin():
        if db.scalar(select(func.count(User.id))):
            return None
    logins = [(f"admin{n + 1:02d}", ("Марк Берестов", "Лина Кленова")[n % 2], "admin")
              for n in range(admin_count)]
    logins += [(f"worker{n + 1:02d}", NAMES[n] if n < len(NAMES) else f"Исполнитель {n + 1:02d}", "executor")
               for n in range(executor_count)]
    passwords = [token_urlsafe(18) for _ in logins]
    users = [User(login=login, name=name, role=role, password_hash=PASSWORDS.hash(password))
             for (login, name, role), password in zip(logins, passwords, strict=True)]
    destination = root / "demo-credentials.tsv"
    file_created = False
    try:
        with write(db):
            if db.scalar(select(func.count(User.id))):
                return None
            db.add_all(users)
            directions = [Direction(name=name) for name in DIRECTIONS]
            db.add_all(directions)
            db.flush()
            chief, first = users[0], users[admin_count]
            second = users[min(admin_count + 1, len(users) - 1)]
            states = [] if accounts_only else [State.AVAILABLE] * 13 + [
                State.IN_PROGRESS, State.IN_PROGRESS, State.REWORK, State.IN_REVIEW,
                State.ACCEPTED, State.CLOSED, State.IN_PROGRESS, State.IN_REVIEW, State.ACCEPTED,
            ]
            for index, status in enumerate(states):
                direction = index % len(DIRECTIONS)
                title, requirement = TASKS[direction]
                company = COMPANIES[index % len(COMPANIES)]
                cost = 6100 + 975 * (index % 14)
                reward = cost * (40 + 5 * (index % 5)) // 100
                worker = first if index < 19 else second
                accepted = status in (State.ACCEPTED, State.CLOSED)
                order = Order(
                    external_id=f"WH-{4701 + len(states) - index}", source="seed-demo",
                    direction_id=directions[direction].id, client=company,
                    title=title if index < 7 else f"{title} · пакет {index // 7 + 1}",
                    description=f"{requirement} для проекта «{company}». Итог передать на проверку в WorkHub.",
                    requirements="Сверить входные данные с заданием\nПроверить полноту результата\nПриложить краткий итог",
                    cost=cost, reward=reward, priority=3 - index if index < 3 else 0,
                    status=status, assignee_id=worker.id if status != State.AVAILABLE else None,
                    accepted_at=now() if accepted else None,
                )
                db.add(order)
                db.flush()
                event(db, "order_created", actor=chief.id, order=order.id)
                if status != State.AVAILABLE:
                    event(db, "order_claimed", actor=worker.id, order=order.id)
                if accepted or status in (State.IN_REVIEW, State.REWORK):
                    result = Submission(order_id=order.id, author_id=worker.id,
                                        comment="Сверка завершена. Итоги занесены в журнал.")
                    db.add(result)
                    db.flush()
                    event(db, "result_submitted", actor=worker.id, order=order.id)
                    if status == State.REWORK:
                        reason = "Уточните значения в двух строках и отправьте результат повторно"
                        db.add(Review(submission_id=result.id, reviewer_id=chief.id, outcome="rework", reason=reason))
                        event(db, "review_rework", actor=chief.id, order=order.id, detail=reason)
                    if accepted:
                        outcome = "partial" if index == 18 else "full"
                        reason = "Подтверждена часть задания" if outcome == "partial" else ""
                        amount = (reward + 1) // 2 if outcome == "partial" else reward
                        db.add(Review(submission_id=result.id, reviewer_id=chief.id, outcome=outcome, reason=reason))
                        db.add(Ledger(user_id=worker.id, author_id=chief.id, order_id=order.id, kind=outcome,
                                      amount=amount, reason=reason, created_at=order.accepted_at))
                        event(db, f"review_{outcome}", actor=chief.id, order=order.id, detail=reason)
            db.flush()
            with destination.open("x", encoding="utf-8-sig", newline="") as handle:
                file_created = True
                handle.write("login\tpassword\trole\tname\n")
                for (login, name, role), password in zip(logins, passwords, strict=True):
                    handle.write(f"{login}\t{password}\t{role}\t{name}\n")
    except Exception:
        if file_created:
            destination.unlink(missing_ok=True)
        raise
    return destination


def reset_password(db: Session, root: Path, login: str) -> Path:
    password = token_urlsafe(18)
    password_hash = PASSWORDS.hash(password)
    destination = root / f"reset-{now().strftime('%Y%m%d-%H%M%S-%f')}.tsv"
    file_created = False
    try:
        with write(db):
            user = db.scalar(select(User).where(User.login == login.strip().lower()))
            if user is None:
                raise Problem(404, "Пользователь не найден")
            user.password_hash = password_hash
            db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
            event(db, "password_reset", detail=f"#{user.id}")
            with destination.open("x", encoding="utf-8-sig", newline="") as handle:
                file_created = True
                handle.write(f"login\tpassword\n{user.login}\t{password}\n")
    except Exception:
        if file_created:
            destination.unlink(missing_ok=True)
        raise
    return destination


def workbook(path: Path) -> None:
    book = Workbook()
    book.remove(book.active)
    for index, (direction, (title, requirement)) in enumerate(zip(DIRECTIONS, TASKS, strict=True), 1):
        sheet = book.create_sheet(direction)
        sheet.append(list(COLUMNS.values()))
        for cell in sheet[1]:
            cell.fill = PatternFill("solid", fgColor="403054")
            cell.font = Font(bold=True, color="FFFFFF")
        sheet.freeze_panes = "A2"
        for column, width in zip("ABCDEFGH", (18, 23, 38, 44, 38, 17, 19, 14), strict=True):
            sheet.column_dimensions[column].width = width
        for item in range(1, 4):
            dollars = 86 + 9 * index + 7 * item
            sheet.append([
                f"XLS-{index:02d}-{item:02d}", COMPANIES[(index + item) % len(COMPANIES)],
                f"{title} · импорт {item}", "Сверить данные и приложить краткий итог.",
                requirement, dollars, dollars // 2, int(item == 1),
            ])
        sheet.auto_filter.ref = sheet.dimensions
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        book.save(handle)
    book.close()


def main() -> None:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description="Команды WorkHub")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("seed")
    init.add_argument("--admins", type=int, default=2)
    init.add_argument("--executors", type=int, default=18)
    init.add_argument("--accounts-only", action="store_true", help="Создать только пользователей и направления")
    reset = commands.add_parser("reset-password")
    reset.add_argument("login")
    export = commands.add_parser("report")
    export.add_argument("--week", type=date.fromisoformat)
    export.add_argument("--out", type=Path, required=True)
    xlsx = commands.add_parser("xlsx")
    xlsx.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cfg = Settings()
    try:
        if args.command == "xlsx":
            workbook(args.out)
            print(args.out.resolve())
            return
        factory = database(cfg)
        with factory() as db:
            if args.command == "seed":
                if not 1 <= args.admins <= 20 or not 1 <= args.executors <= 100:
                    parser.error("допустимо 1–20 администраторов и 1–100 исполнителей")
                path = seed(db, cfg.data, args.admins, args.executors, accounts_only=args.accounts_only)
                print(path if path else "Данные уже созданы, существующие пользователи сохранены")
            elif args.command == "reset-password":
                print(reset_password(db, cfg.data, args.login))
            else:
                week = args.week or datetime.now(ZoneInfo(cfg.timezone)).date()
                content = pdf(weekly(db, week, cfg.timezone))
                args.out.parent.mkdir(parents=True, exist_ok=True)
                with args.out.open("xb") as handle:
                    handle.write(content)
                print(args.out.resolve())
    except (FileExistsError, Problem) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
