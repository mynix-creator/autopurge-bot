import asyncio, os, sqlite3, time, secrets
from contextlib import contextmanager
from urllib.parse import urlencode
import discord, httpx, uvicorn
from discord.ext import tasks
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import RedirectResponse, HTMLResponse
from itsdangerous import URLSafeSerializer, BadSignature

load_dotenv()
TOKEN=os.environ["DISCORD_TOKEN"]; CID=os.environ["DISCORD_CLIENT_ID"]
CSECRET=os.environ["DISCORD_CLIENT_SECRET"]; BASE=os.getenv("PUBLIC_BASE_URL","http://localhost:8000").rstrip("/")
DB=os.getenv("DATABASE_PATH","/data/autopurge.sqlite3"); REDIRECT=BASE+"/auth/callback"
signer=URLSafeSerializer(os.environ["SESSION_SECRET"],salt="autopurge")
bot=discord.Client(intents=discord.Intents.default()); app=FastAPI(title="AutoPurge")
last_runs={}

@contextmanager
def db():
    os.makedirs(os.path.dirname(DB) or ".",exist_ok=True)
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
    try: yield c; c.commit()
    finally: c.close()

def init_db():
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS rules(guild TEXT,channel TEXT,interval INTEGER,roles TEXT,pins INTEGER,enabled INTEGER,PRIMARY KEY(guild,channel))")
        c.execute("CREATE TABLE IF NOT EXISTS states(state TEXT PRIMARY KEY,created INTEGER)")

def session(req):
    try: return signer.loads(req.cookies.get("session",""))
    except BadSignature: return None

def page(s):
    return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>AutoPurge</title><style>body{font:16px system-ui;max-width:850px;margin:35px auto;padding:0 16px;background:#111827;color:#f9fafb}.card{background:#1f2937;padding:18px;border-radius:12px;margin:14px 0}a{color:#93c5fd}input,select,button{padding:9px;margin:5px 0;border-radius:6px}button{background:#2563eb;color:white;border:0}label{display:block;margin-top:8px}.warn{color:#fca5a5}</style><h1>AutoPurge Dashboard</h1>'+s)

async def discord_get(path,token):
    async with httpx.AsyncClient() as x:
        r=await x.get("https://discord.com/api/v10"+path,headers={"Authorization":"Bearer "+token})
    if r.status_code!=200: raise HTTPException(401,"Sesja wygasła. Zaloguj się ponownie.")
    return r.json()

async def authorized(req,gid):
    u=session(req)
    if not u: raise HTTPException(401,"Zaloguj się przez Discord.")
    gs=await discord_get("/users/@me/guilds",u["access"])
    g=next((x for x in gs if x["id"]==gid and int(x.get("permissions","0"))&((1<<5)|(1<<3))),None)
    if not g: raise HTTPException(403,"Wymagane Manage Server lub Administrator.")
    return u,g

@app.get("/",response_class=HTMLResponse)
async def home(req:Request):
    u=session(req)
    if not u: return page('<div class="card"><a href="/login">Zaloguj przez Discord</a></div>')
    gs=await discord_get("/users/@me/guilds",u["access"])
    gs=[g for g in gs if int(g.get("permissions","0"))&((1<<5)|(1<<3))]
    links="".join('<li><a href="/guild/'+g["id"]+'">'+g["name"]+'</a></li>' for g in gs)
    return page('<p>Zalogowano jako '+u["name"]+' · <a href="/logout">Wyloguj</a></p><div class="card"><h2>Serwery</h2><ul>'+links+'</ul></div>')

@app.get("/login")
async def login():
    state=secrets.token_urlsafe(24)
    with db() as c: c.execute("INSERT INTO states VALUES(?,?)",(state,int(time.time())))
    q=urlencode({"client_id":CID,"redirect_uri":REDIRECT,"response_type":"code","scope":"identify guilds","state":state})
    return RedirectResponse("https://discord.com/oauth2/authorize?"+q)

@app.get("/auth/callback")
async def callback(code:str,state:str):
    with db() as c:
        row=c.execute("SELECT created FROM states WHERE state=?",(state,)).fetchone()
        c.execute("DELETE FROM states WHERE state=?",(state,))
    if not row or time.time()-row["created"]>600: raise HTTPException(400,"Nieprawidłowy OAuth state.")
    async with httpx.AsyncClient() as x:
        t=await x.post("https://discord.com/api/v10/oauth2/token",data={"client_id":CID,"client_secret":CSECRET,"grant_type":"authorization_code","code":code,"redirect_uri":REDIRECT})
        if t.status_code!=200: raise HTTPException(400,"Logowanie Discord nie powiodło się.")
        tok=t.json(); u=(await x.get("https://discord.com/api/v10/users/@me",headers={"Authorization":"Bearer "+tok["access_token"]})).json()
    r=RedirectResponse("/"); r.set_cookie("session",signer.dumps({"name":u["username"],"access":tok["access_token"]}),httponly=True,samesite="lax",secure=BASE.startswith("https://"),max_age=3600); return r

@app.get("/logout")
async def logout():
    r=RedirectResponse("/"); r.delete_cookie("session"); return r

@app.get("/guild/{gid}",response_class=HTMLResponse)
async def dashboard(req:Request,gid:str):
    u,g=await authorized(req,gid); guild=bot.get_guild(int(gid))
    channels=guild.text_channels if guild else []
    opts="".join('<option value="'+str(ch.id)+'">#'+ch.name+'</option>' for ch in channels)
    with db() as c: rows=c.execute("SELECT * FROM rules WHERE guild=?",(gid,)).fetchall()
    cards=""
    for r in rows:
        cards+='<div class="card">Kanał ID: '+r["channel"]+'<br>Interwał: '+str(r["interval"])+' s · role: '+(r["roles"] or "wszystkie")+' · '+("aktywne" if r["enabled"] else "wstrzymane")+'<br>'
        cards+='<form method="post" action="/guild/'+gid+'/toggle"><input type="hidden" name="channel" value="'+r["channel"]+'"><button>Włącz / wstrzymaj</button></form>'
        cards+='<form method="post" action="/guild/'+gid+'/remove"><input type="hidden" name="channel" value="'+r["channel"]+'"><button>Usuń regułę</button></form></div>'
    form='<div class="card"><h3>Dodaj / zmień regułę</h3><form method="post" action="/guild/'+gid+'/save">'
    form+='<label>Kanał</label><select name="channel" required>'+opts+'</select><label>Interwał w sekundach (minimum 120)</label><input name="interval" type="number" min="120" max="86400" value="120" required>'
    form+='<label>ID ról, których wiadomości usuwać (oddziel przecinkami). Puste = wszystkie role.</label><input name="roles" style="width:95%" placeholder="np. 123456789,987654321">'
    form+='<small>Jeśli podasz role, usuwane będą tylko wiadomości członków mających co najmniej jedną z nich.</small><label><input type="checkbox" name="pins" value="1" checked> Zachowaj przypięte wiadomości</label><button>Zapisz</button></form></div>'
    return page('<p><a href="/">← Serwery</a></p><h2>'+g["name"]+'</h2>'+form+'<h3>Reguły</h3>'+(cards or "Brak reguł.")+'<p class="warn">Usuwanie jest trwałe. Najpierw przetestuj na prywatnym kanale.</p>')

@app.post("/guild/{gid}/save")
async def save(req:Request,gid:str,channel:str=Form(...),interval:int=Form(...),roles:str=Form(""),pins:str=Form("")):
    await authorized(req,gid)
    if not 120<=interval<=86400: raise HTTPException(400,"Interwał musi wynosić 120–86400 sekund.")
    ids=[v.strip() for v in roles.split(",") if v.strip()]
    if any(not v.isdigit() for v in ids): raise HTTPException(400,"ID ról muszą być liczbami.")
    with db() as c:
        c.execute("INSERT INTO rules VALUES(?,?,?,?,?,1) ON CONFLICT(guild,channel) DO UPDATE SET interval=excluded.interval,roles=excluded.roles,pins=excluded.pins,enabled=1",(gid,channel,interval,",".join(ids),1 if pins else 0))
    return RedirectResponse("/guild/"+gid,status_code=303)

@app.post("/guild/{gid}/toggle")
async def toggle(req:Request,gid:str,channel:str=Form(...)):
    await authorized(req,gid)
    with db() as c: c.execute("UPDATE rules SET enabled=1-enabled WHERE guild=? AND channel=?",(gid,channel))
    return RedirectResponse("/guild/"+gid,status_code=303)

@app.post("/guild/{gid}/remove")
async def remove(req:Request,gid:str,channel:str=Form(...)):
    await authorized(req,gid)
    with db() as c: c.execute("DELETE FROM rules WHERE guild=? AND channel=?",(gid,channel))
    return RedirectResponse("/guild/"+gid,status_code=303)

async def purge(ch,roles,pins):
    msgs=[]
    async for m in ch.history(limit=None):
        if pins and m.pinned: continue
        if roles and (not isinstance(m.author,discord.Member) or not any(r.id in roles for r in m.author.roles)): continue
        msgs.append(m)
    cutoff=discord.utils.utcnow().timestamp()-14*86400
    recent=[m for m in msgs if m.created_at.timestamp()>cutoff]
    old=[m for m in msgs if m.created_at.timestamp()<=cutoff]
    for i in range(0,len(recent),100):
        batch=recent[i:i+100]
        if len(batch)==1: await batch[0].delete()
        elif batch: await ch.delete_messages(batch,reason="Scheduled AutoPurge")
    for m in old:
        try: await m.delete(reason="Scheduled AutoPurge")
        except discord.NotFound: pass

@tasks.loop(seconds=15)
async def scheduler():
    with db() as c: rows=c.execute("SELECT * FROM rules WHERE enabled=1").fetchall()
    now=time.time()
    for r in rows:
        key=(r["guild"],r["channel"])
        if now-last_runs.get(key,0)<r["interval"]: continue
        last_runs[key]=now
        ch=bot.get_channel(int(r["channel"]))
        if isinstance(ch,discord.TextChannel):
            try: await purge(ch,{int(x) for x in r["roles"].split(",") if x},bool(r["pins"]))
            except (discord.Forbidden,discord.HTTPException) as e: print("Purge error:",e)

@scheduler.before_loop
async def before(): await bot.wait_until_ready()

@bot.event
async def on_ready():
    print("Bot ready:",bot.user)
    if not scheduler.is_running(): scheduler.start()

async def main():
    init_db()
    await asyncio.gather(bot.start(TOKEN),uvicorn.Server(uvicorn.Config(app,host="0.0.0.0",port=8000)).serve())

if __name__=="__main__": asyncio.run(main())
