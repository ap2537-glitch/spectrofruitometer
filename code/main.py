from fastapi import FastAPI
from models import create_db
from ui import create_ui
from nicegui import ui
from services import connect_instrument




app = FastAPI()

create_db()

@app.on_event("startup")
def on_startup():
    create_db()

# Build all NiceGUI pages on this FastAPI app
create_ui(app)  

if __name__ in {"__main__", "__mp_main__"}:
    ui.run_with(app)
    ui.run(host='127.0.0.1', port=8000, reload=False)
