# Dayflow

**Dayflow** — веб-планировщик задач с календарём, вложенными задачами, шаблонами и учётом фактического времени. Проект создан как full-stack portfolio project: React + TypeScript на клиенте, FastAPI и SQLAlchemy на сервере.

## Возможности

- Регистрация и авторизация пользователей.
- Изоляция задач и связанных данных между аккаунтами.
- Календарь в режимах день, неделя и месяц.
- Точное планирование: дата и время начала/окончания; длительность интервала вычисляется автоматически.
- Inbox для быстрых заметок и отдельный список задач без расписания.
- Категории, приоритеты, дедлайны и неограниченная вложенность подзадач.
- Шаблоны задач и создание задач из шаблонов.
- Таймер фактического времени выполнения.
- Статистика по завершённым задачам и затраченному времени.
- Корзина с восстановлением и окончательным удалением.
- Экспорт пользовательских данных в JSON.
- Светлая/тёмная тема, адаптивный интерфейс и PWA-метаданные.

## Стек

| Область | Технологии |
|---|---|
| Frontend | React 18, TypeScript, Vite |
| UI | CSS, Lucide |
| Backend | Python 3.12+, FastAPI, Pydantic |
| ORM / DB | SQLAlchemy 2, SQLite |
| Auth | JWT, scrypt password hashing |
| Deployment | Docker, Amvera |
| CI | GitHub Actions, pytest, TypeScript build |

## Архитектура

- React-приложение собирается Vite и раздаётся FastAPI из того же контейнера.
- REST API находится в `backend/app/main.py`.
- SQLAlchemy-модели и Pydantic-схемы разделены по файлам.
- Каждый защищённый запрос получает текущего пользователя из JWT; запросы к задачам и связанным сущностям ограничиваются его `user_id`.
- В production SQLite-файл должен находиться на постоянном диске: `sqlite:////data/dayflow.db`.

## Локальный запуск

Требуются Python 3.12+ и Node.js 22+.

### 1. Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Заполни `.env` уникальными значениями:

```env
DATABASE_URL=sqlite:///./dayflow.db
SECRET_KEY=<long-random-secret>
ADMIN_USERNAME=admin
ADMIN_PASSWORD=<strong-password>
CORS_ORIGINS=http://localhost:5173
```

Запуск:

```powershell
python -m uvicorn app.main:app --reload
```

API будет доступен на `http://127.0.0.1:8000`, документация — `/docs`.

### 2. Frontend

Во втором терминале:

```powershell
cd frontend
npm install
npm run dev
```

Открой `http://localhost:5173`.

## Проверки

Из корня репозитория:

```powershell
python -m pip install -r backend/requirements-dev.txt
python -m compileall -q backend/app
pytest -q backend/tests
cd frontend
npm install
npm run build
```

GitHub Actions автоматически выполняет backend compile/tests и production build frontend при push и pull request.

## Docker

Сборка из корня репозитория:

```bash
docker build -t dayflow .
docker run --rm -p 8000:80 \
  -e DATABASE_URL=sqlite:////data/dayflow.db \
  -e SECRET_KEY=<long-random-secret> \
  -e ADMIN_USERNAME=admin \
  -e ADMIN_PASSWORD=<strong-password> \
  -v dayflow-data:/data dayflow
```

Для Amvera используются Dockerfile из корня репозитория, порт 80 и постоянное хранилище, смонтированное в `/data`. Перед первым запуском задай `DATABASE_URL=sqlite:////data/dayflow.db`, уникальный `SECRET_KEY`, `ADMIN_USERNAME` и `ADMIN_PASSWORD`. Не меняй путь к существующей базе без резервной копии и переноса данных.

## Переменные окружения

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | SQLAlchemy connection string; по умолчанию локальная SQLite |
| `SECRET_KEY` | Секрет подписи JWT; обязателен уникальный ключ |
| `ADMIN_USERNAME` | Начальный legacy/admin аккаунт |
| `ADMIN_PASSWORD` | Пароль начального аккаунта |
| `CORS_ORIGINS` | Список разрешённых origin через запятую |

## Ограничения демо-версии

- Email используется как уникальный контакт, но подтверждение адреса пока не реализовано.
- Самостоятельное восстановление пароля и отправка писем не реализованы.
- Для публичного production-сервиса следует добавить rate limiting, подтверждение email, password reset и мониторинг.
- SQLite рассчитана на один экземпляр приложения; для горизонтального масштабирования нужна серверная СУБД и отдельная стратегия миграций.
- Старое поле `estimated_minutes` остаётся в схеме базы для совместимости с уже созданными данными, но больше не участвует в планировании. Временной интервал задачи задаётся календарным блоком.

## Лицензия

Лицензия пока не указана.