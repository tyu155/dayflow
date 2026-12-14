from datetime import datetime, timezone
from fastapi import FastAPI, Depends, HTTPException
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import select, func, inspect, text
from .database import Base, engine, get_db
from .models import Task, ScheduleBlock, TimeEntry
from .schemas import LoginIn, TokenOut, TaskIn, TaskPatch, TaskOut, BlockIn, BlockOut, TimerOut
from .auth import create_token, require_user
from .config import settings

Base.metadata.create_all(bind=engine)
# Lightweight additive migration for existing SQLite installations.
with engine.begin() as conn:
    columns = {column["name"] for column in inspect(conn).get_columns("tasks")}
    if "deleted_at" not in columns:
        conn.execute(text("ALTER TABLE tasks ADD COLUMN deleted_at DATETIME NULL"))
app = FastAPI(title="Dayflow API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in settings.cors_origins.split(",")], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/api/health")
def health(): return {"status": "ok"}

@app.post("/api/auth/login", response_model=TokenOut)
def login(data: LoginIn):
    # Single-user deployment: credentials are configured through environment variables.
    # Single-owner installation: compare configured credentials in constant time.
    import hmac
    if data.username != settings.admin_username or not hmac.compare_digest(data.password, settings.admin_password):
        raise HTTPException(401, "Неверный логин или пароль")
    return {"access_token": create_token(data.username)}

@app.get("/api/tasks", response_model=list[TaskOut])
def list_tasks(include_templates: bool = True, db: Session = Depends(get_db), _: str = Depends(require_user)):
    q = select(Task).where(Task.deleted_at.is_(None)).order_by(Task.created_at.desc())
    if not include_templates: q = q.where(Task.is_template == False)
    return db.scalars(q).all()

@app.post("/api/tasks", response_model=TaskOut)
def create_task(data: TaskIn, db: Session = Depends(get_db), _: str = Depends(require_user)):
    if data.parent_id and not db.get(Task, data.parent_id): raise HTTPException(404, "Родительская задача не найдена")
    values = data.model_dump()
    if data.parent_id:
        parent = db.get(Task, data.parent_id)
        values["is_template"] = parent.is_template
    task = Task(**values)
    db.add(task); db.commit(); db.refresh(task); return task

@app.patch("/api/tasks/{task_id}", response_model=TaskOut)
def patch_task(task_id: int, data: TaskPatch, db: Session = Depends(get_db), _: str = Depends(require_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Задача не найдена")
    values = data.model_dump(exclude_unset=True)
    if values.get("parent_id") == task_id: raise HTTPException(400, "Задача не может быть родителем самой себе")
    proposed_parent_id = values.get("parent_id", task.parent_id)
    cursor = db.get(Task, proposed_parent_id) if proposed_parent_id else None
    while cursor:
        if cursor.id == task_id: raise HTTPException(400, "Нельзя создать цикл во вложенности задач")
        cursor = db.get(Task, cursor.parent_id) if cursor.parent_id else None
    for key, value in values.items(): setattr(task, key, value)
    if values.get("status") == "completed":
        parent = db.get(Task, task.parent_id) if task.parent_id else None
        while parent:
            db.flush()
            if parent.children and all(child.status == "completed" for child in parent.children):
                parent.status = "completed"
                parent = db.get(Task, parent.parent_id) if parent.parent_id else None
            else:
                break
    db.commit(); db.refresh(task); return task

def _task_tree(task: Task):
    yield task
    for child in task.children:
        yield from _task_tree(child)

@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    task = db.get(Task, task_id)
    if not task or task.deleted_at is not None: raise HTTPException(404, "Задача не найдена")
    deleted_at = datetime.now(timezone.utc)
    for item in _task_tree(task): item.deleted_at = deleted_at
    db.commit(); return {"ok": True}

@app.get("/api/trash", response_model=list[TaskOut])
def list_trash(db: Session = Depends(get_db), _: str = Depends(require_user)):
    return db.scalars(select(Task).where(Task.deleted_at.is_not(None)).order_by(Task.deleted_at.desc())).all()

@app.post("/api/trash/{task_id}/restore")
def restore_task(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    task = db.get(Task, task_id)
    if not task or task.deleted_at is None: raise HTTPException(404, "Удалённая задача не найдена")
    for item in _task_tree(task): item.deleted_at = None
    db.commit(); return {"ok": True}

@app.delete("/api/trash/{task_id}")
def purge_task(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    task = db.get(Task, task_id)
    if not task or task.deleted_at is None: raise HTTPException(404, "Удалённая задача не найдена")
    db.delete(task); db.commit(); return {"ok": True}

@app.post("/api/tasks/{task_id}/schedule", response_model=BlockOut)
def schedule_task(task_id: int, data: BlockIn, db: Session = Depends(get_db), _: str = Depends(require_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Задача не найдена")
    if data.ends_at <= data.starts_at: raise HTTPException(400, "Окончание должно быть позже начала")
    block = ScheduleBlock(task_id=task_id, starts_at=data.starts_at, ends_at=data.ends_at)
    db.add(block); task.status = "planned"; db.commit()
    return db.scalar(select(ScheduleBlock).options(joinedload(ScheduleBlock.task)).where(ScheduleBlock.id == block.id))

@app.get("/api/schedule", response_model=list[BlockOut])
def get_schedule(start: datetime, end: datetime, db: Session = Depends(get_db), _: str = Depends(require_user)):
    q = select(ScheduleBlock).options(joinedload(ScheduleBlock.task)).where(ScheduleBlock.starts_at < end, ScheduleBlock.ends_at > start, ScheduleBlock.task.has(Task.deleted_at.is_(None))).order_by(ScheduleBlock.starts_at)
    return db.scalars(q).unique().all()

@app.patch("/api/schedule/{block_id}", response_model=BlockOut)
def update_block(block_id: int, data: BlockIn, db: Session = Depends(get_db), _: str = Depends(require_user)):
    block = db.get(ScheduleBlock, block_id)
    if not block: raise HTTPException(404, "Блок не найден")
    if data.ends_at <= data.starts_at: raise HTTPException(400, "Окончание должно быть позже начала")
    block.starts_at = data.starts_at
    block.ends_at = data.ends_at
    db.commit()
    return db.scalar(select(ScheduleBlock).options(joinedload(ScheduleBlock.task)).where(ScheduleBlock.id == block.id))

@app.delete("/api/schedule/{block_id}")
def delete_block(block_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    block = db.get(ScheduleBlock, block_id)
    if not block: raise HTTPException(404, "Блок не найден")
    db.delete(block); db.commit(); return {"ok": True}

@app.post("/api/tasks/{task_id}/timer/start", response_model=TimerOut)
def start_timer(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    if not db.get(Task, task_id): raise HTTPException(404, "Задача не найдена")
    running = db.scalar(select(TimeEntry).where(TimeEntry.ended_at.is_(None)))
    if running: raise HTTPException(409, "Сначала останови текущий таймер")
    entry = TimeEntry(task_id=task_id, started_at=datetime.now(timezone.utc)); db.add(entry); db.commit(); db.refresh(entry); return entry

@app.post("/api/tasks/{task_id}/timer/stop", response_model=TimerOut)
def stop_timer(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    entry = db.scalar(select(TimeEntry).where(TimeEntry.task_id == task_id, TimeEntry.ended_at.is_(None)))
    if not entry: raise HTTPException(404, "Для этой задачи нет запущенного таймера")
    entry.ended_at = datetime.now(timezone.utc); db.commit(); db.refresh(entry); return entry

@app.get("/api/timer/active", response_model=TimerOut | None)
def active_timer(db: Session = Depends(get_db), _: str = Depends(require_user)):
    return db.scalar(select(TimeEntry).where(TimeEntry.ended_at.is_(None)))

@app.get("/api/stats")
def stats(db: Session = Depends(get_db), _: str = Depends(require_user)):
    rows = db.execute(select(Task.category, func.count(Task.id)).where(Task.status == "completed", Task.is_template == False).group_by(Task.category)).all()
    seconds = db.execute(select(func.sum(func.extract("epoch", TimeEntry.ended_at - TimeEntry.started_at))).where(TimeEntry.ended_at.is_not(None))).scalar() if not settings.database_url.startswith("sqlite") else None
    return {"completed_by_category": [{"category": r[0], "count": r[1]} for r in rows], "tracked_seconds": int(seconds or 0)}

@app.get("/api/export")
def export_data(db: Session = Depends(get_db), _: str = Depends(require_user)):
    tasks = db.scalars(select(Task).order_by(Task.id)).all()
    blocks = db.scalars(select(ScheduleBlock).order_by(ScheduleBlock.id)).all()
    entries = db.scalars(select(TimeEntry).order_by(TimeEntry.id)).all()
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "tasks": [{"id": t.id, "parent_id": t.parent_id, "title": t.title, "description": t.description,
                   "category": t.category, "priority": t.priority, "deadline": t.deadline.isoformat() if t.deadline else None,
                   "status": t.status, "is_template": t.is_template, "important": t.important,
                   "estimated_minutes": t.estimated_minutes, "created_at": t.created_at.isoformat()} for t in tasks],
        "schedule_blocks": [{"id": b.id, "task_id": b.task_id, "starts_at": b.starts_at.isoformat(),
                             "ends_at": b.ends_at.isoformat()} for b in blocks],
        "time_entries": [{"id": e.id, "task_id": e.task_id, "started_at": e.started_at.isoformat(),
                          "ended_at": e.ended_at.isoformat() if e.ended_at else None} for e in entries]
    }

@app.post("/api/tasks/{task_id}/complete", response_model=TaskOut)
def complete_task(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Задача не найдена")
    task.status = "completed"
    # Automatically complete ancestors when all their direct children are complete.
    parent = db.get(Task, task.parent_id) if task.parent_id else None
    while parent:
        db.flush()
        if parent.children and all(child.status == "completed" for child in parent.children):
            parent.status = "completed"
            parent = db.get(Task, parent.parent_id) if parent.parent_id else None
        else:
            break
    db.commit(); db.refresh(task); return task

@app.post("/api/templates/{task_id}/instantiate", response_model=TaskOut)
def instantiate_template(task_id: int, db: Session = Depends(get_db), _: str = Depends(require_user)):
    source = db.get(Task, task_id)
    if not source or not source.is_template:
        raise HTTPException(404, "Шаблон не найден")
    def clone(node: Task, parent_id: int | None = None):
        item = Task(title=node.title, description=node.description, category=node.category,
                    priority=node.priority, deadline=None, parent_id=parent_id,
                    status="planned", is_template=False, important=node.important,
                    estimated_minutes=node.estimated_minutes)
        db.add(item); db.flush()
        for child in node.children:
            clone(child, item.id)
        return item
    result = clone(source)
    db.commit(); db.refresh(result)
    return result


# Serve the built React application from the same origin in cloud deployments.
# In local development, Vite serves the frontend separately.
_static_dir = Path(__file__).resolve().parent.parent / "static"
if _static_dir.is_dir():
    app.mount("/", StaticFiles(directory=_static_dir, html=True), name="frontend")
