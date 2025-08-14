import os, csv, io, secrets
from fastapi import FastAPI, Request, Form, UploadFile, File, Depends
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import URLSafeSerializer, BadSignature
from starlette.middleware.sessions import SessionMiddleware
from starlette.datastructures import UploadFile as StarletteUploadFile
from sqlalchemy import select, func, delete
from sqlalchemy.orm import Session
from .database import SessionLocal, init_db
from .models import Player, Instructor, Metric, Favorite, Note

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SECRET_KEY", "dev-secret"))

# static files
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# utility
def gen_code(n: int = 6) -> str:
    return "".join(secrets.choice("0123456789") for _ in range(n))

def player_avatar_url(p: Player) -> str:
    if p.avatar_path and os.path.exists(p.avatar_path):
        return "/" + p.avatar_path.replace("\\", "/")
    return "/static/logo.svg"

@app.on_event("startup")
def on_start():
    init_db()
    os.makedirs("static/uploads", exist_ok=True)

# ---------- Routes ----------

@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    return templates.TemplateResponse("index.html", {"request": request, "title": "Login"})

@app.post("/login/player")
def login_player(request: Request, code: str = Form(...), db: Session = Depends(get_db)):
    p = db.scalar(select(Player).where(Player.login_code == code.strip()))
    if not p:
        return templates.TemplateResponse("index.html", {"request": request, "title":"Login", "error":"Invalid player code"}, status_code=401)
    request.session["player_id"] = p.id
    return RedirectResponse("/player", status_code=303)

@app.post("/login/instructor")
def login_instructor(request: Request, code: str = Form(...), db: Session = Depends(get_db)):
    inst = db.scalar(select(Instructor).where(Instructor.login_code == code.strip()))
    if not inst:
        return templates.TemplateResponse("index.html", {"request": request, "title":"Login", "error":"Invalid instructor code"}, status_code=401)
    request.session["instructor_id"] = inst.id
    return RedirectResponse("/instructor/clients", status_code=303)

@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)

# ----- Player views -----

@app.get("/player", response_class=HTMLResponse)
def player_dashboard(request: Request, db: Session = Depends(get_db)):
    pid = request.session.get("player_id")
    if not pid:
        return RedirectResponse("/", status_code=303)
    p = db.get(Player, pid)
    latest = db.scalar(select(Metric).where(Metric.player_id == pid).order_by(Metric.created_at.desc()))
    latest_note = db.scalar(select(Note).where(Note.player_id == pid, Note.share_with_player == True).order_by(Note.created_at.desc()))
    return templates.TemplateResponse("player_dashboard.html", {
        "request": request,
        "player": { "id": p.id, "first_name": p.first_name, "last_name": p.last_name, "age_group": p.age_group, "avatar_url": player_avatar_url(p) },
        "latest": latest or {},
        "latest_note": latest_note
    })

@app.get("/metrics/{player_id}.json")
def metrics_json(player_id: int, db: Session = Depends(get_db)):
    rows = db.execute(
        select(Metric.exit_velocity, Metric.created_at)
        .where(Metric.player_id == player_id)
        .order_by(Metric.created_at.desc())
        .limit(20)
    ).all()[::-1]
    labels = [r[1].strftime("%b %d") for r in rows]
    ev = [r[0] for r in rows]
    return {"labels": labels, "exit_velocity": ev}

# ----- Instructor views -----

def require_instructor(request: Request, db: Session):
    iid = request.session.get("instructor_id")
    if not iid:
        raise RedirectResponse("/", status_code=303)
    return db.get(Instructor, iid)

@app.get("/instructor/clients", response_class=HTMLResponse)
def instructor_clients(request: Request, db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return RedirectResponse("/", status_code=303)

    # Favorites
    fav_ids = [pid for (pid,) in db.execute(select(Favorite.player_id).where(Favorite.instructor_id == iid)).all()]
    favorites = [db.get(Player, pid) for pid in fav_ids]

    # Grouped players
    groups = ["7-9","10-12","13-15","16-18","18+"]
    grouped = {}
    for g in groups:
        players = db.execute(select(Player).where(Player.age_group == g).order_by(Player.last_name)).scalars().all()
        grouped[g] = [{
            "id": p.id,
            "first_name": p.first_name,
            "last_name": p.last_name,
            "email": p.email,
            "phone": p.phone,
            "login_code": p.login_code,
            "is_favorite": p.id in fav_ids,
            "avatar_url": player_avatar_url(p),
        } for p in players]

    banner = request.session.pop("banner", None)

    return templates.TemplateResponse("instructor_dashboard.html", {
        "request": request,
        "favorites": [{"id": p.id, "first_name": p.first_name, "last_name": p.last_name, "avatar_url": player_avatar_url(p)} for p in favorites],
        "grouped": grouped,
        "banner": banner
    })

@app.get("/instructor/player/{player_id}", response_class=HTMLResponse)
def instructor_player_detail(request: Request, player_id: int, db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return RedirectResponse("/", status_code=303)
    p = db.get(Player, player_id)
    return templates.TemplateResponse("instructor_player_detail.html", {
        "request": request,
        "player": {"id": p.id, "first_name": p.first_name, "last_name": p.last_name, "age_group": p.age_group, "avatar_url": player_avatar_url(p)}
    })

@app.post("/instructor/player/{player_id}/metrics")
def add_metric(request: Request, player_id: int,
               exit_velocity: float = Form(...),
               spin_rate: float = Form(...),
               launch_angle: float = Form(...),
               db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return RedirectResponse("/", status_code=303)
    m = Metric(player_id=player_id, exit_velocity=exit_velocity, spin_rate=spin_rate, launch_angle=launch_angle)
    db.add(m); db.commit()
    return RedirectResponse(f"/instructor/player/{player_id}", status_code=303)

@app.post("/instructor/players/create")
async def create_player(request: Request,
                        first_name: str = Form(...),
                        last_name: str = Form(...),
                        age_group: str = Form(...),
                        email: str | None = Form(None),
                        phone: str | None = Form(None),
                        avatar: UploadFile | None = File(None),
                        db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return RedirectResponse("/", status_code=303)

    code = gen_code(6)
    avatar_path = None
    if avatar and avatar.filename:
        ext = os.path.splitext(avatar.filename)[1].lower()
        fname = f"static/uploads/{secrets.token_hex(8)}{ext}"
        with open(fname, "wb") as f:
            f.write(await avatar.read())
        avatar_path = fname

    p = Player(first_name=first_name.strip(), last_name=last_name.strip(), age_group=age_group, email=email, phone=phone, login_code=code, avatar_path=avatar_path)
    db.add(p); db.commit()
    request.session["banner"] = f"Player created. Login code: {code}"
    return RedirectResponse("/instructor/clients", status_code=303)

@app.post("/instructor/players/bulk")
async def bulk_players(request: Request, csv: UploadFile = File(...), db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return RedirectResponse("/", status_code=303)

    raw = await csv.read()
    text = raw.decode("utf-8", errors="ignore")
    reader = csv_module.DictReader(io.StringIO(text)) if False else None
    # Simple CSV: first_name,last_name,email,phone,age_group
    rows = list(csv_module.reader(io.StringIO(text)))
    count = 0
    for i, row in enumerate(rows):
        if not row: continue
        if i == 0 and "first" in row[0].lower():
            # header
            continue
        try:
            first_name, last_name, email, phone, age_group = (row + ["","","","",""])[:5]
        except Exception:
            continue
        if age_group not in ["7-9","10-12","13-15","16-18","18+"]:
            age_group = "13-15"
        code = gen_code(6)
        p = Player(first_name=first_name.strip(), last_name=last_name.strip(), email=email.strip() or None, phone=phone.strip() or None, age_group=age_group, login_code=code)
        db.add(p); count += 1
    db.commit()
    request.session["banner"] = f"Imported {count} players."
    return RedirectResponse("/instructor/clients", status_code=303)

@app.post("/favorite/{player_id}")
def toggle_favorite(request: Request, player_id: int, db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return JSONResponse({"ok": False}, status_code=403)
    existing = db.scalar(select(Favorite).where(Favorite.instructor_id == iid, Favorite.player_id == player_id))
    if existing:
        db.delete(existing); db.commit()
        active = False
    else:
        db.add(Favorite(instructor_id=iid, player_id=player_id)); db.commit()
        active = True
    return {"ok": True, "active": active}

@app.post("/notes/add")
def add_note(request: Request,
             player_id: int = Form(...),
             content: str = Form(...),
             share_with_player: bool = Form(False),
             text_player: bool = Form(False),
             db: Session = Depends(get_db)):
    iid = request.session.get("instructor_id")
    if not iid:
        return RedirectResponse("/", status_code=303)
    n = Note(player_id=player_id, instructor_id=iid, content=content, share_with_player=share_with_player, text_player=text_player)
    db.add(n); db.commit()

    if text_player:
        # optional Twilio
        from twilio.rest import Client
        acc = os.environ.get("TWILIO_ACCOUNT_SID")
        tok = os.environ.get("TWILIO_AUTH_TOKEN")
        from_number = os.environ.get("TWILIO_FROM_NUMBER")
        if acc and tok and from_number:
            p = db.get(Player, player_id)
            if p and p.phone:
                try:
                    Client(acc, tok).messages.create(
                        body=f"Coach note from Hit4Power: {content}",
                        from_=from_number,
                        to=p.phone
                    )
                except Exception as e:
                    # ignore sms errors
                    pass

    return RedirectResponse(f"/instructor/player/{player_id}", status_code=303)
