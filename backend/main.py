from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from .models import Search, Discovery, Expansion, DiscoveryDay, DiscoveryResult
from .service import FlightService
from .discovery import DiscoveryService

app = FastAPI(title='Fly API', version='1.0.0')
service = FlightService()
discovery_service = DiscoveryService()


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse(status_code=422, content={'detail': 'Üç harfli havalimanı kodlarını, tarih aralığını ve yolcu sayısını kontrol edin.'})


@app.get('/api/health')
def health():
    return {'status': 'ok'}


@app.post('/api/search')
async def search(query: Search):
    return await service.search(query)


@app.post('/api/discover', response_model=DiscoveryResult)
async def discover(query: Discovery):
    return await discovery_service.start(service, query)


@app.post('/api/discover/{session_id}/expand', response_model=DiscoveryResult)
async def expand_discovery(session_id: str, request: Expansion):
    return await discovery_service.expand(service, session_id, request.revision)


@app.post('/api/discover/{session_id}/day', response_model=DiscoveryResult)
async def discovery_day(session_id: str, request: DiscoveryDay):
    return await discovery_service.day(service, session_id, request.date)


dist = Path(__file__).resolve().parents[1] / 'frontend' / 'dist'
if dist.exists():
    app.mount('/', StaticFiles(directory=dist, html=True), name='frontend')
