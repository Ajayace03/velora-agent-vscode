from fastapi import APIRouter
from models import User
from database import get_session

router = APIRouter(prefix='/users')


@router.get('/')
def list_users():
    return [User(name='a')]
