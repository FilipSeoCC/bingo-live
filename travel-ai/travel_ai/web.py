"""Prosta strona z czatem: uvicorn travel_ai.web:app"""
from __future__ import annotations

import anthropic
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import chat

app = FastAPI(title="Asystent Prowansja")
_client: anthropic.Anthropic | None = None


class Ask(BaseModel):
    question: str
    history: list[dict] = []


@app.post("/api/ask")
def ask(req: Ask) -> dict:
    global _client
    _client = _client or anthropic.Anthropic()
    # historia: tylko tekst poprzednich tur (dokumenty dobieramy na nowo do każdego pytania)
    history = [{"role": m["role"], "content": str(m["content"])} for m in req.history[-8:]
               if m.get("role") in ("user", "assistant")]
    ans = chat.answer(req.question[:1000], client=_client, history=history)
    return {"answer": ans.text, "sources": ans.sources}


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE


PAGE = """<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Asystent: Prowansja</title>
<style>
body{font:16px/1.55 system-ui,sans-serif;max-width:760px;margin:0 auto;padding:1rem;color:#222;background:#faf8f5}
h1{font-size:1.5rem;margin:.5rem 0 0} .sub{color:#666;margin:0 0 1rem}
#log{display:flex;flex-direction:column;gap:.8rem;margin-bottom:6rem}
.m{padding:.8rem 1rem;border-radius:12px;white-space:pre-wrap}
.u{background:#6b4fa0;color:#fff;align-self:flex-end;max-width:80%}
.a{background:#fff;border:1px solid #e5e0d8}
.src{font-size:.85em;color:#555;margin-top:.6rem} .src a{color:#6b4fa0}
form{position:fixed;bottom:0;left:0;right:0;background:#faf8f5;padding:1rem;border-top:1px solid #e5e0d8}
.row{max-width:760px;margin:0 auto;display:flex;gap:.5rem}
input{flex:1;padding:.8rem;border:1px solid #ccc;border-radius:10px;font:inherit}
button{padding:.8rem 1.2rem;border:0;border-radius:10px;background:#6b4fa0;color:#fff;font:inherit;cursor:pointer}
.ex{display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:1rem}
.ex button{background:#ece6f5;color:#4a3570;padding:.4rem .7rem;font-size:.9em}
</style></head><body>
<h1>Asystent: Prowansja i Lazurowe Wybrzeże</h1>
<p class="sub">Odpowiedzi na podstawie wiedzy lokalnych przewodników, ze źródłami.</p>
<div class="ex" id="ex"></div>
<div id="log"></div>
<form id="f"><div class="row"><input id="q" placeholder="Np. Gdzie zobaczyć lawendę na początku lipca?" autocomplete="off">
<button>Zapytaj</button></div></form>
<script>
const ex=["Gdzie zobaczyć lawendę na początku lipca?","Prowansja bez samochodu - gdzie się zatrzymać?",
"Co robić w Prowansji z dziećmi?","Najładniejsze wioski w Luberonie - jaka trasa na 1 dzień?"];
const log=document.getElementById('log'),q=document.getElementById('q'),hist=[];
ex.forEach(t=>{const b=document.createElement('button');b.type='button';b.textContent=t;b.onclick=()=>{q.value=t;send()};document.getElementById('ex').append(b)});
function add(cls,text){const d=document.createElement('div');d.className='m '+cls;d.textContent=text;log.append(d);d.scrollIntoView({behavior:'smooth'});return d}
async function send(){const t=q.value.trim();if(!t)return;q.value='';add('u',t);const d=add('a','Szukam…');
try{const r=await fetch('/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:t,history:hist})});
const j=await r.json();d.textContent=j.answer;
if(j.sources.length){const s=document.createElement('div');s.className='src';s.append('Źródła: ');
j.sources.forEach((x,i)=>{const a=document.createElement('a');a.href=x.url;a.target='_blank';a.rel='noopener';a.textContent='['+x.n+'] '+x.title;s.append(a);if(i<j.sources.length-1)s.append(' · ')});d.append(s)}
hist.push({role:'user',content:t},{role:'assistant',content:j.answer})}catch(e){d.textContent='Błąd: '+e}}
document.getElementById('f').onsubmit=e=>{e.preventDefault();send()};
</script></body></html>"""
