from fastapi import APIRouter
from models import Item
import deps

router = APIRouter(prefix='/items')


@router.get('/')
def list_items(limit: int = deps.DEFAULT_LIMIT):
    return [Item(title='x')][:limit]
