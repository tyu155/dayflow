from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from .auth import create_token, hash_password, require_user, verify_password
from .config import settings
from .database import Base, engine, get_db, SessionLocal
from .models import User, Task, ScheduleBlock, TimeEntry
from .schemas import LoginIn, RegisterIn, TokenOut, TaskIn, TaskPatch, TaskOut, BlockIn, BlockOut, TimerOut


# Public registration must never run with the documented placeholder credentials.
if settings.secret_key in {
    "change-this-secret-before-deploying",
    "replace-with-a-long-random-secret",
}:
    raise RuntimeError("Set a unique SECRET_KEY before deploying public Dayflow accounts.")
if settings.admin_password in {"change-me-now", "replace-this-password"}:
    raise RuntimeError("Set a private ADMIN_PASSWORD before deploying public Dayflow accounts.")


# Create new tables, then apply additive migrations for existing single-user databases.
Base.metadata.create_all(bind=engine)
with engine.begin() as conn:
    columns = {column["name"] for column in inspect(conn).get_columns("tasks")}
    if "deleted_at" not in columns:
        conn.execute(text("ALTER TABLE tasks ADD COLUMN deleted_at DATETIME NULL"))
    if "user_id" not in columns:
        conn.execute(text("ALTER TABLE tasks ADD COLUMN user_id INTEGER REFERENCES users(id)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tasks_user_id ON tasks (user_id)"))

# Preserve the existing single-user installation as the first account.
# Any unowned legacy tasks are assigned to this account exactly once.
with SessionLocal() as db:
    legacy_username = settings.admin_username.strip().lower()
    legacy_user = db.scalar(select(User).where(User.username == legacy_username))
    if legacy_user is None:
        legacy_user = User(
            username=legacy_username,
            email=None,
            password_hash=hash_password(settings.admin_password),
        )
        db.add(legacy_user)
        db.flush()
    db.execute(update(Task).where(Task.user_id.is_(None)).values(user_id=legacy_user.id))
    db.commit()


app = FastAPI(title="Dayflow API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[x.strip() for x in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/auth/register", response_model=TokenOut)
def register(data: RegisterIn, db: Session = Depends(get_db)):
    username = data.username.strip().lower()
    email = data.email.strip().lower()
    existing = db.scalar(
        select(User).where(
            (func.lower(User.username) == username) | (func.lower(User.email) == email)
        )
    )
    if existing:
        raise HTTPException(409, "Это имя пользователя или email уже заняты")
    user = User(username=username, email=email, password_hash=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Это имя пользователя или email уже заняты")
    db.refresh(user)
    return {"access_token": create_token(user.username), "username": user.username}


@app.post("/api/auth/login", response_model=TokenOut)
def login(data: LoginIn, db: Session = Depends(get_db)):
    username = data.username.strip().lower()
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Неверный логин или пароль")
    return {"access_token": create_token(user.username), "username": user.username}


@app.get("/api/tasks", response_model=list[TaskOut])
def list_tasks(
    include_templates: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    q = select(Task).where(
        Task.user_id == current_user.id,
        Task.deleted_at.is_(None),
    ).order_by(Task.created_at.desc())
    if not include_templates:
        q = q.where(Task.is_template == False)
    return db.scalars(q).all()


@app.post("/api/tasks", response_model=TaskOut)
def create_task(
    data: TaskIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    values = data.model_dump()
    if data.parent_id:
        parent = db.scalar(
            select(Task).where(Task.id == data.parent_id, Task.user_id == current_user.id)
        )
        if parent is None:
            raise HTTPException(404, "Родительская задача не найдена")
        values["is_template"] = parent.is_template
    task = Task(**values, user_id=current_user.id)
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@app.patch("/api/tasks/{task_id}", response_model=TaskOut)
def patch_task(
    task_id: int,
    data: TaskPatch,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == current_user.id)
    )
    if task is None:
        raise HTTPException(404, "Задача не найдена")
    values = data.model_dump(exclude_unset=True)
    if values.get("parent_id") == task_id:
        raise HTTPException(400, "Задача не может быть родителем самой себе")
    proposed_parent_id = values.get("parent_id", task.parent_id)
    cursor = None
    if proposed_parent_id:
        cursor = db.scalar(
            select(Task).where(
                Task.id == proposed_parent_id,
                Task.user_id == current_user.id,
            )
        )
        if cursor is None:
            raise HTTPException(404, "Родительская задача не найдена")
    while cursor:
        if cursor.id == task_id:
            raise HTTPException(400, "Нельзя создать цикл во вложенности задач")
        cursor = db.scalar(
            select(Task).where(
                Task.id == cursor.parent_id,
                Task.user_id == current_user.id,
            )
        ) if cursor.parent_id else None
    for key, value in values.items():
        setattr(task, key, value)
    if values.get("status") == "completed":
        parent = db.scalar(
            select(Task).where(
                Task.id == task.parent_id,
                Task.user_id == current_user.id,
            )
        ) if task.parent_id else None
        while parent:
            db.flush()
            if parent.children and all(child.status == "completed" for child in parent.children):
                parent.status = "completed"
                parent = db.scalar(
                    select(Task).where(
                        Task.id == parent.parent_id,
                        Task.user_id == current_user.id,
                    )
                ) if parent.parent_id else None
            else:
                break
    db.commit()
    db.refresh(task)
    return task


def _task_tree(task: Task):
    yield task
    for child in task.children:
        yield from _task_tree(child)


@app.delete("/api/tasks/{task_id}")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == current_user.id)
    )
    if task is None or task.deleted_at is not None:
        raise HTTPException(404, "Задача не найдена")
    deleted_at = datetime.now(timezone.utc)
    for item in _task_tree(task):
        item.deleted_at = deleted_at
    db.commit()
    return {"ok": True}


@app.get("/api/trash", response_model=list[TaskOut])
def list_trash(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    return db.scalars(
        select(Task)
        .where(Task.user_id == current_user.id, Task.deleted_at.is_not(None))
        .order_by(Task.deleted_at.desc())
    ).all()


@app.post("/api/trash/{task_id}/restore")
def restore_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(
            Task.id == task_id,
            Task.user_id == current_user.id,
            Task.deleted_at.is_not(None),
        )
    )
    if task is None:
        raise HTTPException(404, "Удалённая задача не найдена")
    for item in _task_tree(task):
        item.deleted_at = None
    db.commit()
    return {"ok": True}


@app.delete("/api/trash/{task_id}")
def purge_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(
            Task.id == task_id,
            Task.user_id == current_user.id,
            Task.deleted_at.is_not(None),
        )
    )
    if task is None:
        raise HTTPException(404, "Удалённая задача не найдена")
    db.delete(task)
    db.commit()
    return {"ok": True}


@app.post("/api/tasks/{task_id}/schedule", response_model=BlockOut)
def schedule_task(
    task_id: int,
    data: BlockIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == current_user.id)
    )
    if task is None:
        raise HTTPException(404, "Задача не найдена")
    if data.ends_at <= data.starts_at:
        raise HTTPException(400, "Окончание должно быть позже начала")
    block = ScheduleBlock(task_id=task_id, starts_at=data.starts_at, ends_at=data.ends_at)
    db.add(block)
    task.status = "planned"
    db.commit()
    return db.scalar(
        select(ScheduleBlock)
        .options(joinedload(ScheduleBlock.task))
        .where(ScheduleBlock.id == block.id)
    )


@app.get("/api/schedule", response_model=list[BlockOut])
def get_schedule(
    start: datetime,
    end: datetime,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    q = (
        select(ScheduleBlock)
        .options(joinedload(ScheduleBlock.task))
        .where(
            ScheduleBlock.starts_at < end,
            ScheduleBlock.ends_at > start,
            ScheduleBlock.task.has(
                (Task.user_id == current_user.id) & (Task.deleted_at.is_(None)),
            ),
        )
        .order_by(ScheduleBlock.starts_at)
    )
    return db.scalars(q).unique().all()


@app.patch("/api/schedule/{block_id}", response_model=BlockOut)
def update_block(
    block_id: int,
    data: BlockIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    block = db.scalar(
        select(ScheduleBlock)
        .join(Task, ScheduleBlock.task_id == Task.id)
        .where(ScheduleBlock.id == block_id, Task.user_id == current_user.id)
    )
    if block is None:
        raise HTTPException(404, "Блок не найден")
    if data.ends_at <= data.starts_at:
        raise HTTPException(400, "Окончание должно быть позже начала")
    block.starts_at = data.starts_at
    block.ends_at = data.ends_at
    db.commit()
    return db.scalar(
        select(ScheduleBlock)
        .options(joinedload(ScheduleBlock.task))
        .where(ScheduleBlock.id == block.id)
    )


@app.delete("/api/schedule/{block_id}")
def delete_block(
    block_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    block = db.scalar(
        select(ScheduleBlock)
        .join(Task, ScheduleBlock.task_id == Task.id)
        .where(ScheduleBlock.id == block_id, Task.user_id == current_user.id)
    )
    if block is None:
        raise HTTPException(404, "Блок не найден")
    db.delete(block)
    db.commit()
    return {"ok": True}


@app.post("/api/tasks/{task_id}/timer/start", response_model=TimerOut)
def start_timer(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == current_user.id)
    )
    if task is None:
        raise HTTPException(404, "Задача не найдена")
    running = db.scalar(
        select(TimeEntry)
        .join(Task, TimeEntry.task_id == Task.id)
        .where(TimeEntry.ended_at.is_(None), Task.user_id == current_user.id)
    )
    if running:
        raise HTTPException(409, "Сначала останови текущий таймер")
    entry = TimeEntry(task_id=task_id, started_at=datetime.now(timezone.utc))
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


@app.post("/api/tasks/{task_id}/timer/stop", response_model=TimerOut)
def stop_timer(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    entry = db.scalar(
        select(TimeEntry)
        .join(Task, TimeEntry.task_id == Task.id)
        .where(
            TimeEntry.task_id == task_id,
            TimeEntry.ended_at.is_(None),
            Task.user_id == current_user.id,
        )
    )
    if entry is None:
        raise HTTPException(404, "Для этой задачи нет запущенного таймера")
    entry.ended_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(entry)
    return entry


@app.get("/api/timer/active", response_model=TimerOut | None)
def active_timer(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    return db.scalar(
        select(TimeEntry)
        .join(Task, TimeEntry.task_id == Task.id)
        .where(TimeEntry.ended_at.is_(None), Task.user_id == current_user.id)
    )


@app.get("/api/stats")
def stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    rows = db.execute(
        select(Task.category, func.count(Task.id))
        .where(
            Task.user_id == current_user.id,
            Task.status == "completed",
            Task.is_template == False,
        )
        .group_by(Task.category)
    ).all()
    seconds = 0
    if not settings.database_url.startswith("sqlite"):
        seconds = db.scalar(
            select(func.sum(func.extract("epoch", TimeEntry.ended_at - TimeEntry.started_at)))
            .join(Task, TimeEntry.task_id == Task.id)
            .where(TimeEntry.ended_at.is_not(None), Task.user_id == current_user.id)
        ) or 0
    return {
        "completed_by_category": [
            {"category": row[0], "count": row[1]} for row in rows
        ],
        "tracked_seconds": int(seconds),
    }


@app.get("/api/export")
def export_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    tasks = db.scalars(
        select(Task).where(Task.user_id == current_user.id).order_by(Task.id)
    ).all()
    blocks = db.scalars(
        select(ScheduleBlock)
        .join(Task, ScheduleBlock.task_id == Task.id)
        .where(Task.user_id == current_user.id)
        .order_by(ScheduleBlock.id)
    ).all()
    entries = db.scalars(
        select(TimeEntry)
        .join(Task, TimeEntry.task_id == Task.id)
        .where(Task.user_id == current_user.id)
        .order_by(TimeEntry.id)
    ).all()
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "tasks": [
            {
                "id": task.id,
                "parent_id": task.parent_id,
                "title": task.title,
                "description": task.description,
                "category": task.category,
                "priority": task.priority,
                "deadline": task.deadline.isoformat() if task.deadline else None,
                "status": task.status,
                "is_template": task.is_template,
                "important": task.important,
                "estimated_minutes": task.estimated_minutes,
                "created_at": task.created_at.isoformat(),
            }
            for task in tasks
        ],
        "schedule_blocks": [
            {
                "id": block.id,
                "task_id": block.task_id,
                "starts_at": block.starts_at.isoformat(),
                "ends_at": block.ends_at.isoformat(),
            }
            for block in blocks
        ],
        "time_entries": [
            {
                "id": entry.id,
                "task_id": entry.task_id,
                "started_at": entry.started_at.isoformat(),
                "ended_at": entry.ended_at.isoformat() if entry.ended_at else None,
            }
            for entry in entries
        ],
    }


@app.post("/api/tasks/{task_id}/complete", response_model=TaskOut)
def complete_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    task = db.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == current_user.id)
    )
    if task is None:
        raise HTTPException(404, "Задача не найдена")
    task.status = "completed"
    parent = db.scalar(
        select(Task).where(
            Task.id == task.parent_id,
            Task.user_id == current_user.id,
        )
    ) if task.parent_id else None
    while parent:
        db.flush()
        if parent.children and all(child.status == "completed" for child in parent.children):
            parent.status = "completed"
            parent = db.scalar(
                select(Task).where(
                    Task.id == parent.parent_id,
                    Task.user_id == current_user.id,
                )
            ) if parent.parent_id else None
        else:
            break
    db.commit()
    db.refresh(task)
    return task


@app.post("/api/templates/{task_id}/instantiate", response_model=TaskOut)
def instantiate_template(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    source = db.scalar(
        select(Task).where(
            Task.id == task_id,
            Task.user_id == current_user.id,
            Task.is_template == True,
        )
    )
    if source is None:
        raise HTTPException(404, "Шаблон не найден")

    def clone(node: Task, parent_id: int | None = None):
        item = Task(
            user_id=current_user.id,
            title=node.title,
            description=node.description,
            category=node.category,
            priority=node.priority,
            deadline=None,
            parent_id=parent_id,
            status="planned",
            is_template=False,
            important=node.important,
            estimated_minutes=node.estimated_minutes,
        )
        db.add(item)
        db.flush()
        for child in node.children:
            clone(child, item.id)
        return item

    result = clone(source)
    db.commit()
    db.refresh(result)
    return result


# Serve the built React application from the same origin in cloud deployments.
# In local development, Vite serves the frontend separately.
_static_dir = Path(__file__).resolve().parent.parent / "static"
if _static_dir.is_dir():
    app.mount("/", StaticFiles(directory=_static_dir, html=True), name="frontend")
