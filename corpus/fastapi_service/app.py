from fastapi import FastAPI
from routers_users import router as users
from routers_items import router as items

app = FastAPI()
app.include_router(users)
app.include_router(items)
